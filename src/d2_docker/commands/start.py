import os
import re

from d2_docker import utils

DESCRIPTION = "Start a container from an existing dhis2-data Docker image or from an exported file"


def setup(parser):
    server_xml_path = utils.get_config_file("server.xml")
    server_xml_help = "Use a custom Tomcat server.xml file. Template: {0}".format(server_xml_path)
    dhis_conf_path = utils.get_config_file("DHIS2_home/dhis.conf")
    dhis_conf_help = "Use a custom dhis.conf file. Template: {0}".format(dhis_conf_path)
    nginx_conf_path = utils.get_config_file("nginx.conf")
    nginx_conf_help = "Use a custom Nginx nginx.conf file. Template: {0}".format(nginx_conf_path)
    postgres_conf_path = utils.get_config_file("postgresql.conf")
    postgres_conf_help = "Use a custom Postgres settings file. Template: {0}".format(postgres_conf_path)

    parser.add_argument(
        "image", metavar="IMAGE_OR_EXPORT_FILE", help="Docker image or exported file"
    )
    utils.add_core_image_arg(parser)
    parser.add_argument("--auth", metavar="USER:PASSWORD", help="Dhis2 instance authentication")
    parser.add_argument(
        "-d", "--detach", action="store_true", help="Run containers on the background"
    )
    parser.add_argument(
        "-k", "--keep-containers", action="store_true", help="Keep existing containers"
    )
    parser.add_argument("--tomcat-server-xml", metavar="FILE", help=server_xml_help)
    parser.add_argument("--dhis-conf", metavar="FILE", help=dhis_conf_help)
    parser.add_argument("--nginx-conf", metavar="FILE", help=nginx_conf_help)
    parser.add_argument("--postgres-conf", metavar="FILE", help=postgres_conf_help)
    parser.add_argument("--run-sql", metavar="DIRECTORY", help="Run .sql[.gz] files in directory")
    parser.add_argument("--debug-port", metavar="PORT", help="Expose DHIS2 core debug port on localhost ([IP:]PORT, Ex: 0.0.0.0:8000 for all interfaces)")
    parser.add_argument("--db-port", metavar="PORT", help="Expose DB Postgres port on localhost ([IP:]PORT, Ex: 0.0.0.0:5432 for all interfaces)")
    parser.add_argument(
        "--run-scripts",
        metavar="DIRECTORY",
        help="Run shell scripts in folder (PRE-Tomcat; if filename ~ '^post' -> POST-Tomcat)",
    )
    parser.add_argument("--pull", action="store_true", help="Force a pull from docker hub")
    parser.add_argument("-p", "--port", type=int, metavar="N", help="Set Dhis2 instance port")
    parser.add_argument("--bind-ip", type=str, metavar="IP", help="Bind Dhis2 instance to IP")
    parser.add_argument("--deploy-path", type=str, help="Set Tomcat context.path")
    parser.add_argument("--java-opts", type=str, help="Set Tomcat JAVA_OPTS")
    parser.add_argument("--postgis-version", type=str, help="Set PostGIS database version")
    parser.add_argument("--enable-postgres-queries-logging", action="store_true",
                        help="Enable Postgres queries logging")
    parser.add_argument("--glowroot-port", metavar="PORT", help="Expose glowroot port on localhost ([IP:]PORT, Ex: 0.0.0.0:4000 for all interfaces)")
    parser.add_argument(
        "--external-db-volume",
        metavar="DIRECTORY",
        help="Directory for external database volume",
    )
    parser.add_argument(
        "--external-db-url",
        type=str,
        metavar="postgresql://user:pass@host:port/dbname",
        help="Use external PostgreSQL database"
    )
    parser.add_argument(
        "--load-dump-from-data",
        action="store_true",
        help="Load database dump from data container (only with --external-db-url)",
    )


def run(args):
    check_conflicting_external_params(args)

    if args.external_db_volume:
        check_db_volume_path(args.external_db_volume)

    if args.external_db_url:
        utils.validate_external_db_connection(args.external_db_url)

    check_config_files(args)
    check_config_dirs(args)

    image_or_file = args.image
    if os.path.exists(image_or_file) and os.path.isfile(image_or_file):
        args.image = import_from_file(image_or_file)

    start(args)


def check_conflicting_external_params(args):
    if args.external_db_volume and args.external_db_url:
        msg = "--external-db-volume and --external-db-url are mutually exclusive"
        raise utils.D2DockerError(msg)
    if args.postgres_conf and args.external_db_url:
        msg = "--postgres-conf cannot be used with --external-db-url (no db container)"
        raise utils.D2DockerError(msg)
    if args.load_dump_from_data and not args.external_db_url:
        msg = "--load-dump-from-data can only be used with --external-db-url"
        raise utils.D2DockerError(msg)


def check_db_volume_path(external_db_volume):
    if not os.path.isabs(external_db_volume):
        msg = "--external-db-volume must be an absolute path: {}".format(external_db_volume)
        raise utils.D2DockerError(msg)
    if not os.path.exists(external_db_volume):
        msg = "--external-db-volume path does not exist: {}".format(external_db_volume)
        raise utils.D2DockerError(msg)


def check_db_volume_pg_major(image_name, postgis_version):
    """Fail if the existing DB volume is from another PostgreSQL major (the DB would not start)."""
    volume_pg_major = utils.get_db_volume_pg_major(image_name)
    pg_major = postgis_version.split("-")[0]  # Ex: "16-3.6-alpine" -> "16"
    if volume_pg_major and volume_pg_major != pg_major:
        same_major_postgis_version = postgis_version.replace(pg_major, volume_pg_major, 1)
        msg = (
            "The DB volume is PostgreSQL {0}, but the postgis image {1} is PostgreSQL {2}.\n"
            "  Keep PostgreSQL {0}: d2-docker start -k --postgis-version={3} {4}\n"
            '  Move to PostgreSQL {2}: see README "Change the PostgreSQL major of an instance"'
        ).format(volume_pg_major, postgis_version, pg_major, same_major_postgis_version, image_name)
        raise utils.D2DockerError(msg)


def check_db_dir_pg_major(image_name, db_dir, postgis_version):
    """Fail if the --external-db-volume directory has a DB of another PostgreSQL major (the DB would not start)."""
    dir_pg_major = utils.get_pg_major(image_name, db_dir)
    pg_major = postgis_version.split("-")[0]  # Ex: "16-3.6-alpine" -> "16"
    if dir_pg_major and dir_pg_major != pg_major:
        same_major_postgis_version = postgis_version.replace(pg_major, dir_pg_major, 1)
        msg = (
            "The DB directory {dir} is PostgreSQL {dir_major}, but the postgis image {postgis} is PostgreSQL {major}.\n"
            "  Keep PostgreSQL {dir_major}: d2-docker start -k --postgis-version={same_major_postgis}"
            " --external-db-volume={dir} {image}\n"
            "  Move to PostgreSQL {major}: start with a new empty --external-db-volume directory,"
            ' see README "Change the PostgreSQL major of an instance"'
        ).format(dir=db_dir, dir_major=dir_pg_major, postgis=postgis_version, major=pg_major,
                 same_major_postgis=same_major_postgis_version, image=image_name)
        raise utils.D2DockerError(msg)


def check_config_files(args):
    # A missing path would be bind-mounted by docker as an empty directory
    config_files = [
        ("--dhis-conf", args.dhis_conf),
        ("--tomcat-server-xml", args.tomcat_server_xml),
        ("--nginx-conf", args.nginx_conf),
        ("--postgres-conf", args.postgres_conf),
    ]
    for option, path in config_files:
        if not path:
            continue
        if not os.path.exists(path):
            msg = "{} file does not exist: {}".format(option, path)
            raise utils.D2DockerError(msg)
        if not os.path.isfile(path):
            msg = "{} must be a file, not a directory: {}".format(option, path)
            raise utils.D2DockerError(msg)

    if args.postgres_conf:
        utils.read_postgres_conf(args.postgres_conf)


def check_config_dirs(args):
    # Validate early: otherwise the error is only raised after "down --volumes"
    config_dirs = [
        ("--run-sql", args.run_sql),
        ("--run-scripts", args.run_scripts),
    ]
    for option, path in config_dirs:
        if not path:
            continue
        if not os.path.exists(path):
            msg = "{} directory does not exist: {}".format(option, path)
            raise utils.D2DockerError(msg)
        if not os.path.isdir(path):
            msg = "{} must be a directory, not a file: {}".format(option, path)
            raise utils.D2DockerError(msg)


def import_from_file(images_path):
    dhis2_data_image_re = "/{}:".format(utils.DHIS2_DATA_IMAGE)
    result = utils.load_images_file(images_path)
    lines = result.stdout.decode("utf-8").splitlines()
    lines_splitted = [line.split() for line in lines]
    dhis2_data_images = [
        parts[-1] for parts in lines_splitted if parts and re.search(dhis2_data_image_re, parts[-1])
    ]
    if dhis2_data_images:
        return dhis2_data_images[0]
    else:
        msg = "Cannot find dhis2 data image (pattern={})".format(dhis2_data_image_re)
        raise utils.D2DockerError(msg)


def start(args):
    image_name = args.image
    utils.logger.info("Start image: {}".format(image_name))
    result = utils.get_image_status(image_name)
    if result["state"] == "running":
        msg = "Container already runnning for image {}".format(result["containers"]["db"])
        raise utils.D2DockerError(msg)
    port = args.port or utils.get_free_port()
    utils.logger.info("Port: {}".format(port))
    core_image = args.core_image
    override_containers = not args.keep_containers

    postgis_version = args.postgis_version or utils.get_default_postgis_version()
    if args.external_db_volume:
        # The directory keeps its DB also on a start without -k
        check_db_dir_pg_major(image_name, args.external_db_volume, postgis_version)
    elif args.keep_containers and not args.external_db_url:
        check_db_volume_pg_major(image_name, postgis_version)

    if args.pull:
        utils.run_docker_compose(["pull"], image_name, core_image=core_image,
                                 external_db_volume=args.external_db_volume)

    if override_containers:
        utils.run_docker_compose(["down", "--volumes"], image_name, core_image=core_image,
                                 external_db_volume=args.external_db_volume,
                                 external_db_url=args.external_db_url)

    up_args = filter(
        bool, ["--force-recreate" if override_containers else None, "-d" if args.detach else None]
    )

    deploy_path = "/" + re.sub("^/*", "", args.deploy_path) if args.deploy_path else ""

    with utils.stop_docker_on_interrupt(image_name, core_image):
        utils.run_docker_compose(
            ["up", *up_args],
            image_name,
            port=port,
            bind_ip=args.bind_ip,
            core_image=core_image,
            load_from_data=override_containers,
            post_sql_dir=args.run_sql,
            debug_port=args.debug_port,
            db_port=args.db_port,
            scripts_dir=args.run_scripts,
            deploy_path=deploy_path,
            dhis2_auth=args.auth,
            tomcat_server=args.tomcat_server_xml,
            dhis_conf=args.dhis_conf,
            nginx_conf=args.nginx_conf,
            postgres_conf=args.postgres_conf,
            java_opts=args.java_opts,
            postgis_version=args.postgis_version,
            enable_postgres_queries_logging=args.enable_postgres_queries_logging,
            glowroot_port=args.glowroot_port,
            external_db_volume=args.external_db_volume,
            external_db_url=args.external_db_url,
            load_dump_from_data=args.load_dump_from_data,
        )

    if args.detach:
        utils.logger.info("Detaching... run d2-docker logs to see logs")
