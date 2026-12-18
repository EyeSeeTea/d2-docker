import atexit
import contextlib
import subprocess
import logging
import re
import os
import shutil
import socket
import tempfile
import time
import yaml
import urllib.request
from urllib.parse import urlparse
from setuptools._distutils import dir_util
from pathlib import Path
from typing import Dict, Optional

import d2_docker
from d2_docker.glowroot import GLOWROOT_DEFAULT_PORT
from .image_name import ImageName

PROJECT_NAME_PREFIX = "d2-docker"
DHIS2_DATA_IMAGE = "dhis2-data"
IMAGE_NAME_LABEL = "com.eyeseetea.image-name"
DOCKER_COMPOSE_SERVICES = ["gateway", "core", "db"]
PROJECT_DIR = os.path.dirname(os.path.realpath(__file__))
ROOT_PATH = os.environ.get("ROOT_PATH") or PROJECT_DIR
JDWP_OPTS = "-Xdebug -Xrunjdwp:transport=dt_socket,address=0.0.0.0:8000,server=y,suspend=n"


def get_dhis2_war_url(version):
    match = (re.match(r"^(\d+.\d+)", version) if version.startswith("2.")
             else re.match(r"^(\d+)", version))
    if not match:
        raise D2DockerError("Invalid version: {}".format(version))
    short_version = match[1]
    has_no_patch_version = version == short_version
    releases_base_url = "https://releases.dhis2.org"
    path = (
        "{}/dhis.war".format(short_version)
        if has_no_patch_version
        else "{}/dhis2-stable-{}.war".format(short_version, version)
    )
    return releases_base_url + "/" + path


def docker_build(directory, tag, pull=False):
    pull_args = ["--pull"] if pull else []
    return run(["docker", "build", "--platform", "linux/amd64", *pull_args, "--tag", tag, directory])


def get_logger():
    logger_ = logging.getLogger("root")
    formatter = logging.Formatter("[d2-docker:%(levelname)s] %(message)s")
    handler = logging.StreamHandler()
    handler.setFormatter(formatter)
    logger_.addHandler(handler)
    return logger_


class D2DockerError(Exception):
    pass


def mkdir_p(path):
    """Create directory. Do nothing if it exists."""
    os.makedirs(path, exist_ok=True)


def copytree(source, dest):
    """Copy full tree path from source to dest, create dest if it does not exists."""
    dir_util.copy_tree(source, dest)


def get_core_java_dir(base_dir, major_version):
    logger.info("DHIS2 major version: {}".format(major_version or "-"))

    if not major_version:
        raise D2DockerError("Cannot get version from --version or --war")
    else:
        if major_version >= 42:
            return os.path.join(base_dir, "java-21-tomcat-10")
        elif major_version >= 41:
            return os.path.join(base_dir, "java-17")
        else:
            return os.path.join(base_dir, "java-11")
        

def get_major_version(s):
    """Return major DHIS2 version. Ex: "2.38.4" -> "38". "40.1.2" -> 40."""
    match = re.search(r"(\d+\.\d+)", s)
    if not match: return None
    parts = [int(s) for s in match.groups()[0].split(".")]
    return parts[1] if parts[0] == 2 else parts[0]


def run(
    command_parts,
    raise_on_error=True,
    env=None,
    capture_output=False,
    return_popen=False,
    universal_newlines=True,
    shell=False,
    **kwargs,
):
    """Run command and return the result subprocess object."""
    cmd = subprocess.list2cmdline(command_parts)
    if capture_output:  # Option not available for python <= 3.6, emulate
        kwargs["stdout"] = subprocess.PIPE
        kwargs["stderr"] = subprocess.PIPE

    if env:
        env_vars = ("{}={}".format(k, v) for (k, v) in env.items())
        logger.debug("Environment: {}".format(" ".join(env_vars)))

    try:
        logger.debug("Run: {}".format(cmd))
        env2 = dict(os.environ, **(env or {}))
        if return_popen:
            kwargs["universal_newlines"] = universal_newlines
            popen_cmd = cmd if shell else command_parts
            return subprocess.Popen(popen_cmd, env=env2, shell=shell, **kwargs)  # nosec
        else:
            return subprocess.run(command_parts, check=raise_on_error, env=env2, **kwargs)
    except subprocess.CalledProcessError as exc:
        msg = "Command {} failed with code {}: {}"
        raise D2DockerError(msg.format(cmd, exc.returncode, exc.stderr))


@contextlib.contextmanager
def possible_errors():
    try:
        yield
    except D2DockerError:
        pass


def get_free_port(start=8080, end=65535):
    for port in range(start, end):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            port_is_open = sock.connect_ex(("localhost", port)) == 0
            if not port_is_open:
                return port
    raise D2DockerError("No free open available")


def get_running_image_name():
    """Return the name of the single running d2-docker image. Otherwise, raise an D2DockerError."""
    result = run(
        [
            "docker",
            "ps",
            "--filter",
            "label=" + IMAGE_NAME_LABEL,
            '--format={{.Label "%s"}}' % IMAGE_NAME_LABEL,
        ],
        capture_output=True,
    )
    output_lines = result.stdout.decode("utf-8").splitlines()
    image_names = set(line for line in output_lines if line.strip())

    if len(image_names) == 0:
        raise D2DockerError("There are no d2-docker images running")
    elif len(image_names) == 1:
        image_name = list(image_names)[0]
        logger.info("Image is running: {}".format(image_name))
        return image_name
    else:
        names = "\n".join("  " + s for s in image_names)
        raise D2DockerError("Multiple d2-docker images running, specify one:\n{}".format(names))


def run_docker(args):
    """Run docker."""
    cmd = ["docker", *args]
    result = run(cmd, capture_output=True)
    return [s.strip() for s in result.stdout.decode("utf-8").splitlines()]


def run_docker_ps(args):
    """Run docker ps filtered by app label and return output lines."""
    cmd = ["docker", "ps", "--filter", "label=" + IMAGE_NAME_LABEL, *args]
    result = run(cmd, capture_output=True)
    return result.stdout.decode("utf-8").splitlines()


def get_image_status(image_name):
    """
    If the container for the image is not running, return:

        {
            "state": "stopped"
        }

    If it's running, return:

        {
            "state": "running",
            "containers": {
                "core": CONTAINER_CORE,
                "gateway": CONTAINER_GATEWAY,
                "db": CONTAINER_DB,
            },
            "port": PORT,
        }
    Return a Result(status=True, value=value) available port for an image.
    If it's already running, return Result(status=False, error=error).
    """
    final_image_name = image_name or get_running_image_name()
    output_lines = run_docker_ps(
        [
            "--filter",
            "label=" + IMAGE_NAME_LABEL,
            '--format={{.Label "%s"}} {{.Names}} {{.Ports}}' % IMAGE_NAME_LABEL,
        ]
    )

    containers = {}
    port = None

    for line in output_lines:
        parts = line.split(None, 2)
        if len(parts) != 3:
            continue
        image_name_part, container_name, ports = parts
        # Depending on the docker version, the container name may be stringfromimage_service-1 OR
        # stringfromimage_service_1. Split by all posible character separators.
        parts = re.split(r"[-_]", container_name)
        service = parts[-2] if len(parts) >= 2 else None

        if image_name_part == final_image_name and service:
            containers[service] = container_name
            if service == "gateway":
                port = get_port_from_docker_ports(ports)

    if containers and set(containers.keys()) == set(DOCKER_COMPOSE_SERVICES) and port:
        return {"state": "running", "containers": containers, "port": port}
    else:
        return {"state": "stopped"}


def get_port_from_docker_ports(info):
    port_re = r":(\d+)->80/tcp"
    match = re.search(port_re, info)
    port = int(match.group(1)) if match else None
    return port


def get_project_name(image_name):
    """
    Return the project name prefix from an image name.

    Example: eyeseetea/dhis2-data:2.30-ento -> eyeseetea-2-30-ento

    The final containers created have names: PROJECT_NAME_{SERVICE}_1.
    """
    clean_image_name = image_name.replace("/" + DHIS2_DATA_IMAGE, "")
    name_with_prefix = "{}-{}".format(PROJECT_NAME_PREFIX, clean_image_name)
    return re.sub(r"[^\w]", "-", name_with_prefix)


def get_core_image_name(data_image_name):
    """Return core image name from the data image.

    Examples:
        eyeseetea/dhis2-data:2.30-sierra -> eyeseetea/dhis2-core:2.30
        registry.com/eyeseetea/dhis2-data:2.30-sierra -> registry.com/eyeseetea/dhis2-core:2.30
    """
    return ImageName.from_string(data_image_name).core().get()


def run_docker_compose(
    args,
    data_image=None,
    core_image=None,
    port=None,
    load_from_data=True,
    post_sql_dir=None,
    debug_port=None,
    db_port=None,
    bind_ip=None,
    scripts_dir=None,
    deploy_path=None,
    dhis_conf=None,
    java_opts=None,
    dhis2_auth=None,
    tomcat_server=None,
    nginx_conf=None,
    postgres_conf=None,
    postgis_version=None,
    enable_postgres_queries_logging=False,
    glowroot_port=None,
    external_db_volume=None,
    external_db_url=None,
    load_dump_from_data=False,
    **kwargs,
):
    """
    Run a docker-compose command for a given image.

    If empty, check if there is one empty, and which port it's running listening to.

    The DHIS2_CORE_IMAGE is inferred from the data repo, if not specified.
    """

    args = list(args)
    final_image_name = data_image or get_running_image_name()
    project_name = get_project_name(final_image_name)
    core_image_name = core_image or get_core_image_name(data_image)
    post_sql_dir_abs = get_absdir_for_docker_volume(post_sql_dir)
    scripts_dir_abs = get_absdir_for_docker_volume(scripts_dir)

    if external_db_url and not dhis_conf:
        logger.info("External DB URL provided, updating dhis.conf")
        db_config = parse_postgres_url(external_db_url)
        if not db_config:
            raise D2DockerError("Invalid PostgreSQL URL format")

        dhis_conf_file = build_dhis_conf_from_external_db(
            jdbc_url=db_config['url'],
            username=db_config['user'],
            password=db_config['password']
        )
        dhis_conf = dhis_conf_file.name

    env_pairs = [
        ("DHIS2_DATA_IMAGE", final_image_name),
        ("DHIS2_CORE_PORT", str(port)) if port else None,
        ("DHIS2_CORE_DEBUG_PORT", get_port_mapping(debug_port, 8000)),
        # The JDWP agent has no authentication, only enable it when the debug port is requested
        ("DHIS2_CORE_DEBUG_OPTS", JDWP_OPTS if debug_port else ""),
        ("DHIS2_CORE_IP", bind_ip + ":") if bind_ip else "",
        ("DHIS2_CORE_IMAGE", core_image_name),
        ("LOAD_FROM_DATA", "yes" if load_from_data else "no"),
        # Set default values for directory, required by docker-compose volumes section
        ("POST_SQL_DIR", post_sql_dir_abs),
        ("SCRIPTS_DIR", scripts_dir_abs),
        ("DEPLOY_PATH", deploy_path or ""),
        ("JAVA_OPTS", java_opts or ""),
        ("DHIS2_AUTH", dhis2_auth or ""),
        ("TOMCAT_SERVER", get_absfile_for_docker_volume(tomcat_server)),
        ("DHIS_CONF", get_absfile_for_docker_volume(dhis_conf)),
        ("NGINX_CONF", os.path.abspath(nginx_conf) if nginx_conf
            else os.path.join(ROOT_PATH, "config", "nginx.conf")),
        ("POSTGIS_VERSION", postgis_version or get_default_postgis_version()),
        ("DB_PORT", get_port_mapping(db_port, 5432)),
        # Add ROOT_PATH from environment (required when run inside a docker)
        ("ROOT_PATH", ROOT_PATH),
        ("PSQL_ENABLE_QUERY_LOGS", "") if not enable_postgres_queries_logging else None,
        ("GLOWROOT_PORT", get_port_mapping(glowroot_port, GLOWROOT_DEFAULT_PORT)),
        ("EXTERNAL_DB_VOLUME", external_db_volume) if external_db_volume else None,
        ("EXTERNAL_DB_URL", external_db_url) if external_db_url else None,
        ("LOAD_DUMP_FROM_DATA", "yes" if load_dump_from_data else "no"),
    ]
    env = dict((k, v) for (k, v) in [pair for pair in env_pairs if pair] if v is not None)

    postgres_command = get_postgres_command(
        postgres_conf, enable_postgres_queries_logging, log=(args[:1] == ["up"])
    )

    def process_yaml(data):
        # Removes ports for "core" service in docker-compose if the environmental variables are not established
        core = data["services"]["core"]
        env_ports = ["DHIS2_CORE_DEBUG_PORT", "GLOWROOT_PORT"]
        for env_port in env_ports:
            if env_port not in env:
                core["ports"] = [port for port in core["ports"] if env_port not in port]
        # Same for the "db" service: only publish the DB port with --db-port
        if "DB_PORT" not in env:
            data["services"]["db"].pop("ports", None)
        if "EXTERNAL_DB_VOLUME" in env:
            data["volumes"]["pgdata"] = {
                'driver': 'local',
                'driver_opts': {
                    'type': 'none',
                    'o': 'bind',
                    'device': external_db_volume
                }
            }
        if "db" in data["services"]:
            data["services"]["db"]["command"] = postgres_command
        if "EXTERNAL_DB_URL" in env:
            del data["services"]["db"]
            del data["volumes"]["pgdata"]
            core = data["services"]["core"]
            core["depends_on"] = [dep for dep in core["depends_on"] if dep != "db"]
            core["extra_hosts"] = ["host.docker.internal:host-gateway"]

        return data

    temp_compose = build_docker_compose(process_yaml)

    return run(["docker", "compose", "-f", temp_compose.name, "-p", project_name, *args], env=env, **kwargs)


def get_default_postgis_version():
    """Return the tag of the default DB image (FROM line of images/dhis2-db/Dockerfile)."""
    dockerfile = os.path.join(PROJECT_DIR, "images", "dhis2-db", "Dockerfile")
    with open(dockerfile) as dockerfile_fd:
        match = re.search(r"^FROM postgis/postgis:(\S+)", dockerfile_fd.read(), re.MULTILINE)
    if not match:
        raise D2DockerError("Cannot get the default postgis image from {}".format(dockerfile))
    return match.group(1)


def get_db_volume_pg_major(image_name):
    """Return the PostgreSQL major of the instance DB volume (its PG_VERSION file), None if there is no volume."""
    volume = get_project_name(image_name) + "_pgdata"
    if run(["docker", "volume", "inspect", volume], capture_output=True, raise_on_error=False).returncode != 0:
        return None
    return get_pg_major(image_name, volume)


def get_pg_major(image_name, volume_or_dir):
    """Return the PostgreSQL major of a DB volume or directory (its PG_VERSION file), None if it has no DB yet."""
    # The DB files are only readable by the postgres user: read them from a container of the data image (alpine-based)
    result = run(
        ["docker", "run", "--rm", "-v", volume_or_dir + ":/pgdata:ro", "--entrypoint", "sh", image_name,
         "-c", "if [ -f /pgdata/PG_VERSION ]; then cat /pgdata/PG_VERSION; fi"],
        capture_output=True,
    )
    return result.stdout.decode("utf-8").strip() or None


def get_port_mapping(port, container_port):
    """Publish the port on localhost only, unless an IP is given (Ex: 0.0.0.0:8000)."""
    if not port:
        return None
    elif ":" in str(port):
        return "{}:{}".format(port, container_port)
    else:
        return "127.0.0.1:{}:{}".format(port, container_port)


def build_docker_compose(process_yaml):
    docker_compose_path = os.path.join(ROOT_PATH, "docker-compose.yml")

    with open(docker_compose_path, 'r') as file:
        data = yaml.safe_load(file)

    data_processed = process_yaml(data)

    with tempfile.NamedTemporaryFile(mode='w', delete=False, suffix='.yml') as temp_compose:
        yaml_contents = yaml.dump(data_processed)
        temp_compose.write(yaml_contents)

    atexit.register(lambda: os.remove(temp_compose.name))
    logger.debug("Docker compose file: {}".format(temp_compose.name))

    return temp_compose


def validate_external_db_connection(db_url):
    """Validate connection to external PostgreSQL database."""
    logger.info("Validating external database connection...")
    try:
        psql_cmd = ["psql", "-d", db_url, "-c", "SELECT now();"]
        run(psql_cmd, capture_output=True)
        logger.info("External database validation successful")
    except Exception as e:
        raise D2DockerError(f"External database validation failed: {e}")


def parse_postgres_url(url: str) -> Optional[Dict[str, str]]:
    """Parse PostgreSQL connection URL.

    Args:
        url (str): PostgreSQL connection URL in the format postgresql://user:pass@host:port/dbname

    Raises:
        D2DockerError: If the URL is invalid.

    Returns:
        Optional[Dict[str, str]]: Dictionary with keys 'url', 'user', 'password' or None if url is empty.
    """
    if not url:
        return None

    try:
        parsed = urlparse(url)
        if parsed.scheme not in ['postgresql']:
            raise D2DockerError(f"Invalid PostgreSQL URL scheme: {parsed.scheme}")

        if None in [parsed.username, parsed.password, parsed.hostname, parsed.path]:
            raise D2DockerError(f"Missing components in PostgreSQL URL: {url}")

        hostname = "host.docker.internal" if parsed.hostname == "localhost" else parsed.hostname

        port = ":"+str(parsed.port) if parsed.port else ""

        return {
            'url': "jdbc:"+parsed.scheme+"://"+str(hostname)+port+parsed.path,
            'user': str(parsed.username),
            'password': str(parsed.password),
        }
    except Exception as e:
        raise D2DockerError(f"Failed to parse PostgreSQL URL: {e}")


POSTGRES_QUERY_LOGS_SETTINGS = [
    ("logging_collector", "on"),
    ("log_statement", "all"),
    ("log_filename", "queries-%a.log"),
]


def get_postgres_command(postgres_conf=None, enable_queries_logging=False, log=False):
    """Return the command for the db service: postgres -c name=value ..."""
    conf_path = postgres_conf or get_config_file("postgresql.conf")
    settings = read_postgres_conf(conf_path)
    if enable_queries_logging:
        settings += POSTGRES_QUERY_LOGS_SETTINGS
    if log:
        logger.info("Postgres config: {}".format(conf_path))
        for name, value in settings:
            logger.info("  {} = {}".format(name, value))

    command = ["postgres"]
    for name, value in settings:
        # Escape $ so docker compose does not interpolate it
        command += ["-c", "{}={}".format(name, value.replace("$", "$$"))]
    return command


def read_postgres_conf(path):
    """Parse a postgresql.conf-like file into a list of (name, value) pairs."""
    line_re = re.compile(r"^\s*([\w.]+)\s*=?\s*('(?:[^']|'')*'|[^\s#']*)\s*(#.*)?$")
    settings = []
    with open(path, encoding="utf-8") as conf_file:
        for line_number, line in enumerate(conf_file, 1):
            if not line.strip() or line.strip().startswith("#"):
                continue
            match = line_re.match(line)
            if not match:
                msg = "Invalid line {} in postgres config {}: {}".format(line_number, path, line.strip())
                raise D2DockerError(msg)
            name, value = match.group(1), match.group(2)
            if name in ["include", "include_if_exists", "include_dir"]:
                raise D2DockerError("Directive not supported in postgres config: {}".format(name))
            if value.startswith("'"):
                value = value[1:-1].replace("''", "'")
            settings.append((name, value))
    return settings


def build_dhis_conf_from_external_db(jdbc_url, username, password):
    base_config_path = os.path.join(ROOT_PATH, "config", "DHIS2_home", "dhis.conf")
    with open(base_config_path, 'r') as file:
        config = file.read()

    # Update connection URL
    config = re.sub(
        r'^connection\.url\s*=.*$',
        f'connection.url = {jdbc_url}',
        config,
        flags=re.MULTILINE
    )

    if username:
        config = re.sub(
            r'^connection\.username\s*=.*$',
            f'connection.username = {username}',
            config,
            flags=re.MULTILINE
        )

    if password:
        config = re.sub(
            r'^connection\.password\s*=.*$',
            f'connection.password = {password}',
            config,
            flags=re.MULTILINE
        )

    with tempfile.NamedTemporaryFile(mode='w', delete=False, suffix='.conf') as temp_conf:
        temp_conf.write(config)

    os.chmod(temp_conf.name, 0o644)

    atexit.register(lambda: os.remove(temp_conf.name))
    return temp_conf


def get_config_path(default_filename, path):
    return os.path.abspath(path) if path else get_config_file(default_filename)


def get_absdir_for_docker_volume(directory):
    """Return absolute path for given directory, with fallback to empty directory."""
    if not directory:
        empty_directory = os.path.join(ROOT_PATH, ".empty")
        return empty_directory
    elif not Path(directory).is_dir():
        raise D2DockerError("Should be a directory: {}".format(directory))
    else:
        return os.path.abspath(directory)


def get_absfile_for_docker_volume(file_path):
    """Return absolute path for given file, with fallback to empty file."""
    if not file_path:
        return os.path.join(ROOT_PATH, ".empty", "placeholder")
    else:
        return os.path.abspath(file_path)


def get_item_type(name):
    """
    Return "docker-image" if name matches the pattern '[REGISTRY_URL/]ORG/{DHIS2_DATA_IMAGE}:TAG',
    otherwise assume it's a folder.
    """
    namespace_split = name.split("/")
    parts_count = len(namespace_split)

    if parts_count < 2 or parts_count > 3:
        return "folder"
    else:
        image_name = namespace_split[-1]
        name_tag_split = image_name.split(":")
        if len(name_tag_split) == 2 and name_tag_split[0] == DHIS2_DATA_IMAGE:
            return "docker-image"
        else:
            return "folder"


def get_docker_directory(image_type, args=None):
    """Return docker directory for dhis2-data."""
    subdir = "images/dhis2-core" if image_type == "core" else "images/dhis2-data"
    basedir = args and args.dhis2_docker_images_directory or PROJECT_DIR
    docker_dir = os.path.join(basedir, subdir)

    if not Path(docker_dir).is_dir():
        raise D2DockerError("Docker directory not found: {}".format(docker_dir))
    else:
        logger.debug("Docker directory: {}".format(docker_dir))
        return docker_dir


def get_temp_base_directory(args):
    """Check if the argument --temp-directory is a valid directory and return its value. If empty, return None.
    Args:
        args (Namespace): ArgumentParser Namespace.
    Raises:
        D2DockerError: If the directory does not exist.
    Returns:
        temp_base_dir (str | None): --temp-directory value or None.
    """

    temp_base_dir: Optional[str] = None
    if args and args.temp_directory:
        temp_base_dir = str(args.temp_directory)

        if not Path(temp_base_dir).is_dir():
            raise D2DockerError(f"Temporal base directory not found: {temp_base_dir}")

        logger.debug("Temporal directories base: %s", temp_base_dir)

    return temp_base_dir


def build_image_from_source(docker_dir, source_image, dest_image, temp_dir: Optional[str] = None, folders=None):
    """Build a docker image from source local directory."""
    status = get_image_status(source_image)
    if status["state"] != "running":
        raise D2DockerError("Container must be running to build image")

    with tempfile.TemporaryDirectory(dir=temp_dir) as temp_dir_root:
        logger.info("Create temporal directory: {}".format(temp_dir_root))
        temp_dir = os.path.join(temp_dir_root, "contents")

        logger.info("Copy base docker files: {}".format(docker_dir))
        copytree(docker_dir, temp_dir)
        export_data_from_running_containers(source_image, status["containers"], temp_dir, folders=folders)
        docker_build(temp_dir, dest_image)


def copy_image(docker_dir, source_image, dest_image, temp_dir: Optional[str] = None):
    """Build a docker image using another one as template."""
    with tempfile.TemporaryDirectory(dir=temp_dir) as temp_dir_root:
        logger.info("Create temporal directory: {}".format(temp_dir_root))
        temp_dir = os.path.join(temp_dir_root, "contents")

        logger.info("Copy base docker files: {}".format(docker_dir))
        copytree(docker_dir, temp_dir)
        export_data_from_image(source_image, temp_dir)
        docker_build(temp_dir, dest_image)


def build_image_from_directory(docker_dir, data_dir, dest_image_name, temp_dir: Optional[str] = None):
    """Build docker image from data (db + apps + documents) directory."""
    with tempfile.TemporaryDirectory(dir=temp_dir) as temp_dir_root:
        logger.info("Create temporal directory: {}".format(temp_dir_root))
        temp_dir = os.path.join(temp_dir_root, "contents")

        logger.info("Copy base docker files: {}".format(docker_dir))
        copytree(docker_dir, temp_dir)

        logger.info("Copy data: {} -> {}".format(data_dir, temp_dir))
        copytree(data_dir, temp_dir)
        docker_build(temp_dir, dest_image_name)


def export_data_from_image(source_image, dest_path):
    logger.info("Export data from image: {} -> {}".format(source_image, dest_path))
    result = run(["docker", "create", source_image], capture_output=True)
    container_id = result.stdout.decode("utf8").splitlines()[0]
    mkdir_p(dest_path)
    try:
        run(["docker", "cp", container_id + ":" + "/data/db", dest_path])
        # Old images may not have all the folders
        for folder in default_folders:
            with possible_errors():
                run(["docker", "cp", container_id + ":" + "/data/" + folder, dest_path])
    finally:
        run(["docker", "rm", "-v", container_id])

# https://github.com/dhis2/dhis2-core/blob/master/dhis-2/dhis-api/src/main/java/org/hisp/dhis/fileresource/FileResourceDomain.java#L35


default_folders = [
    "apps",
    "dataValue",
    "pushAnalysis",
    "document",
    "messageAttachment",
    "userAvatar",
    "organisationUnit",
    "icon",
    "jobData"
]


def export_data_from_running_containers(image_name, containers, destination, folders=None):
    """Export data (db + apps + documents) from a running Docker container to some folder."""
    logger.info("Copy Dhis2 apps")
    mkdir_p(destination)

    if folders is None:
        folders = default_folders

    # Note: source files/ folders may not exists

    def copy(folder):
        logger.info("Include folder: {}".format(folder))
        source = "{}:/DHIS2_home/files/{}/".format(containers["core"], folder)
        run(["docker", "cp", source, destination], raise_on_error=False)

    for folder in folders:
        copy(folder)

    db_path = os.path.join(destination, "db", "db.sql.gz")
    export_database(image_name, db_path)


def export_database(image_name, db_path):
    """Export Dhis2 database into a gzipped file."""
    logger.info("Dump DB: {}".format(db_path))
    mkdir_p(os.path.dirname(db_path))

    with open(db_path, "wb") as db_file:
        pg_dump = "set -o pipefail; " + " ".join(get_pg_dump_command())
        # -T: Disable pseudo-tty allocation. Otherwise the compressed output pipe is corrupted.
        cmd = ["exec", "-T", "db", "bash", "-c", pg_dump]
        run_docker_compose(cmd, image_name, stdout=db_file)


def get_pg_dump_command(exclude_table=True, compress=True):
    cmd = ["pg_dump", "-U", "dhis", "dhis2"]

    if exclude_table:
        cmd += ["--exclude-table", "'analytics*'"]

    if compress:
        cmd += ["|", "gzip"]

    return cmd


def load_images_file(input_file):
    """Load docker images from local file."""
    return run(["docker", "load", "-i", input_file], capture_output=True)


def push_image(image_name):
    """Push Docker image to the repository."""
    return run(["docker", "push", image_name])


def pull_image(image_name):
    """Pull Docker image from the repository."""
    return run(["docker", "pull", image_name])


def save_images(image_names, output_file_path):
    """Save list of Docker images into a local file."""
    run(["docker", "save", *image_names, "-o", output_file_path])


def add_image_arg(parser):
    parser.add_argument("-i", "--image", metavar="IMAGE", type=str, help="Docker dhis2-data image")


def add_core_image_arg(parser):
    parser.add_argument(
        "-c", "--core-image", type=str, metavar="DOCKER_CORE_IMAGE", help="Docker dhis2-core image"
    )


@contextlib.contextmanager
def running_containers(image_name, *up_args, **run_docker_compose_kwargs):
    """Start docker compose services for an image in a context manager and stop it afterwards."""
    try:
        run_docker_compose(["up", "-d", *up_args], image_name, **run_docker_compose_kwargs)
        status = get_image_status(image_name)
        if status["state"] != "running":
            raise D2DockerError("Could not run image: {}".format(image_name))
        else:
            yield status
    finally:
        run_docker_compose(["stop", *up_args], image_name)


def noop(value):
    """Do nothing with-statament context."""

    @contextlib.contextmanager
    def _yielder(*_args, **_kwargs):
        yield value

    return _yielder


@contextlib.contextmanager
def stop_docker_on_interrupt(data_image, core_image):
    try:
        yield
    except KeyboardInterrupt:
        logger.info("Control+C pressed, stopping containers")
        run_docker_compose(["stop"], data_image, core_image=core_image)


@contextlib.contextmanager
def temporal_build_directory(source_dir, temp_dir: Optional[str] = None):
    with tempfile.TemporaryDirectory(dir=temp_dir) as build_dir:
        logger.debug("Temporal directory: {}".format(build_dir))
        copytree(source_dir, build_dir)
        yield build_dir


def wait_for_server(port):
    url = "http://localhost:{}".format(port)

    while True:
        # This functions is called right after a "docker up", which takes a little to be able to start the nginx (and way longer for the tomcat to be ready),
        # so to avoid calling before nginx can accept connections (and raising an exception) just move the sleep to be the first step
        time.sleep(5)
        try:
            logger.debug("wait_for_server:url={}".format(url))
            urllib.request.urlopen(url)  # nosec
            logger.debug("wait_for_server:ok")
            return True
        except urllib.request.HTTPError as exc:
            if exc.code == 404:
                return False
            else:
                logger.debug("wait_for_server:http-error: {}".format(exc.code))
        except urllib.request.URLError as exc:
            logger.debug("wait_for_server:url-error: {}".format(exc.reason))



def create_core(
    *,
    docker_dir,
    image,
    version=None,
    war=None,
    dhis2_home_paths=None,
):
    logger.info("Create core image: {}".format(image))

    with temporal_build_directory(docker_dir) as build_dir:
        war_path = os.path.join(build_dir, "dhis.war")
        if war:
            logger.debug("Copy WAR file: {} -> {}".format(war, war_path))
            shutil.copy(war, war_path)
        elif version:
            war_url = get_dhis2_war_url(version)
            logger.info("Download file: {}".format(war_url))
            urllib.request.urlretrieve(war_url, war_path)  # nosec
        else:
            raise D2DockerError("One option is required: --version | --war")

        dhis2_home_path = os.path.join(build_dir, "dhis2-home-files")
        mkdir_p(dhis2_home_path)

        for source_home_file in dhis2_home_paths or []:
            logger.debug("Copy home file: {} -> {}".format(source_home_file, dhis2_home_path))
            shutil.copy(source_home_file, dhis2_home_path)

        # Always refresh the base image so rebuilt tags (e.g. Java fixes) are picked up
        docker_build(build_dir, image, pull=True)


def get_config_file(filename):
    d2_docker_path = os.path.abspath(d2_docker.__path__[0])
    return os.path.join(d2_docker_path, "config", filename)


def dict_clean(d):
    return dict((k, v) for (k, v) in d.items() if v)


def dict_remove(d, key):
    return dict((k, v) for (k, v) in d.items() if k != key)


def dict_merge(d1, d2):
    return {**d1, **d2}


def stream_from_popen(popen):
    for stdout_line in iter(popen.stdout.readline, ""):
        yield stdout_line
    popen.stdout.close()
    return_code = popen.wait()

    if return_code:
        raise subprocess.CalledProcessError(return_code, "command")


def stream_binary_from_popen(popen):
    while True:
        data = popen.stdout.read(100_000)
        if not data:
            break
        yield data

    popen.stdout.close()
    return_code = popen.wait()

    if return_code:
        raise subprocess.CalledProcessError(return_code, "command")


logger = get_logger()
