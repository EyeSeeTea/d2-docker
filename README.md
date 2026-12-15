## Requirements

- Operating System: GNU/Linux or Windows 10.
- Python >= 3.10 (3.12 recommended)
- Docker >= 20.10.13
- Docker compose >= 2.0
- RAM memory: At least 4Gb for instance, preferably 8Gb.

On Ubuntu 22.04 / 24.04:

```
$ sudo apt install docker.io docker-compose-v2 python3 python3-venv
```

On Red Hat 9 (its `python3` is 3.9, too old), install Python 3.12:

```
$ sudo dnf install python3.12
```

On Windows 10:

- Install Python: https://www.python.org/downloads
- Install Docker Desktop: https://docs.docker.com/docker-for-windows/install
- Activate WSL2 (this may require to install some other dependencies):
  ![image (20)](https://user-images.githubusercontent.com/6850223/138077958-3fb8a9a8-e829-495a-9b25-f0e347e411d1.png)

## Install

On GNU/Linux, d2-docker is installed in its own virtual environment (`/opt/d2-docker`), so it does not mix with the system Python packages, and the `d2-docker` command is linked in `/usr/local/bin`. From the d2-docker folder:

```
$ sudo python3 -m venv /opt/d2-docker        # Red Hat 9: sudo python3.12 -m venv /opt/d2-docker
$ sudo /opt/d2-docker/bin/pip install .
$ sudo ln -sf /opt/d2-docker/bin/d2-docker /usr/local/bin/d2-docker
```

To upgrade, after updating the d2-docker folder (Ex: `git pull`), pip replaces the installed version:

```
$ sudo /opt/d2-docker/bin/pip install --upgrade .
```

If you are behind a proxy, pass it to pip (or keep your `https_proxy` variable with `sudo -E`):

```
$ sudo /opt/d2-docker/bin/pip install --proxy http://PROXY:PORT .
```

If d2-docker was installed before with `python3 setup.py install`, the `ln -sf` above replaces its command. The old files in `/usr/local/lib/python3.*/dist-packages/` (`d2_docker-*.egg` and its dependencies) are not used anymore.

For Windows, open a terminal as an Administrator and run:

```
$ python -m pip install .
```

## Usage

### Setup core

First we need to create a core image for a specific version of DHIS2 we want to use (check available versions at [releases.dhis2.org](https://releases.dhis2.org/)):

```
$ d2-docker create core docker.eyeseetea.com/eyeseetea/dhis2-core:2.37.9 --version=2.37.9
```

Alternatively, you may directly specify the WAR file:

```
$ d2-docker create core docker.eyeseetea.com/eyeseetea/dhis2-core:2.37.9 --war=dhis.war
```

You can add configuration files to folder DHIS2_HOME. A typical example is to add the GEE (Google Earth Engine) credentials:

```
$ d2-docker create core docker.eyeseetea.com/eyeseetea/dhis2-core:2.37.9 --war=dhis.war --dhis2-home=/tmp/dhis-google-auth.json
```

### Create a base DHIS2 data image

Create a dhis2-data image from a .sql.gz SQL file and the apps and documents (or datavalue fileresources) directory to include:

```
$ d2-docker create data docker.eyeseetea.com/eyeseetea/dhis2-data:2.37.9-sierra --sql=sierra-db.sql.gz [--apps-dir=path/to/apps] [--documents-dir=path/to/document] [--datavalues-dir=path/to/dataValue]
```

There are demo database files at [databases.dhis2.org](https://databases.dhis2.org/) that may be used for testing purposes. The database downloaded should correspond to the core version created; if there is no database file for the created core version, a prior version of the database should work.

### Start a DHIS2 instance

Start a new container from a _dhis2-data_ base image:

```
$ d2-docker start docker.eyeseetea.com/eyeseetea/dhis2-data:2.37.9-sierra
```

Some notes:

- A d2-docker instance is composed of 4 containers: `dhis2-data` (database + apps), `dhis2-core` (tomcat + dhis.war), `postgis` (postgres with postgis support) and `nginx` (web server).
- By default, the image `dhis2-core` from the same organisation will be used, keeping the first part of the tag (using `-` as separator). For example: `eyeseetea/dhis2-data:2.30-sierra` will use core `eyeseetea/dhis2-core:2.30`. If you need a custom image to be used, use `--core-image= eyeseetea/dhis2-core:2.30-custom`.
- Once started, you can connect to the DHIS2 instance (`http://localhost:PORT`) where _PORT_ is the first available port starting from 8080. You can run many images at the same time, but not the same image more than once. You can specify the port with option `-p PORT`.
- Use option `--pull` to overwrite the local images with the images in the hub.
- Use option `--detach` to run the container in the background.
- Use option `--deploy-path` to run the container with a deploy path namespace (i.e: `--deploy-path=dhis2` serves `http://localhost:8080/dhis2`)
- Use option `-k`/`--keep-containers` to re-use existing docker containers, so data from the previous run will be kept.
- Use option `-auth` to pass the instance authentication (`USER:PASS`). It will be used to call post-tomcat scripts.
- Use option `--run-sql=DIRECTORY` to run SQL files (.sql, .sql.gz or .dump files) after the DB has been initialized. SQL files containing "strict" in their name will cause `d2-docker start` to stop if an error occurs.
- Use option `--run-scripts=DIRECTORY` to run shell scripts (.sh) from a directory within the `dhis2-core` container. By default, a script is run **after** postgres starts (`host=db`, `port=5432`) but **before** Tomcat starts; if its filename starts with prefix "post", it will be run **after** Tomcat is available. `curl` and typical shell tools are available on that Alpine Linux environment. Note that the Dhis2 endpoint is always `http://localhost:8080/${deployPath}`, regardless of the public port that the instance is exposed to.
- Use option `--java-opts="JAVA_OPTS"` to override the default JAVA_OPTS for the Tomcat process. That's tipically used to set the maximum/initial Heap Memory size (for example: `--java-opts="-Xmx3500m -Xms2500m"`)
- Use option `--postgis-version=14-3.6-alpine` to specify the PostGIS version to use. By default, the tag of `src/d2_docker/images/dhis2-db/Dockerfile` is used (`16-3.6-alpine`). A DB volume can only be opened by its own PostgreSQL major: an existing instance with another major needs this option with `-k`, see [Change the PostgreSQL major of an instance](#change-the-postgresql-major-of-an-instance). On start, the PostGIS extensions of an existing DB are upgraded to the PostGIS version of the image when needed; this cannot be undone, so the instance cannot go back to an older PostGIS image afterwards.
- Use option `--debug-port=PORT` to specify the debug port of the Tomcat process. It is published on `127.0.0.1` only, use `--debug-port=0.0.0.0:PORT` for all interfaces (the debug agent has no authentication).
- Use option `--external-db-volume=VOLUME_ABSOLUTE_PATH` to create or use a persistent volume for the database located at `VOLUME_ABSOLUTE_PATH`. The directory keeps its DB also on a start without `-k`, so its PostgreSQL major must be the one of the postgis image (`start` fails otherwise). A start without `-k` loads the dump of the image again on top of that DB (errors and duplicated rows), so use it only with an empty directory, and use `-k` to keep an existing DB.
- Use option `--external-db-url=POSTGRES_URL` to connect to an external PostgreSQL database instead of using the DB container. The URL should be in the format `postgresql://USER:PASSWORD@HOST:PORT/DBNAME`. Note that you have to configure the DB to accept connections from the docker internal network.
- The previous `--external-db-volume` and `--external-db-url` options are mutually exclusive.
- Use option `--load-dump-from-data` with `--external-db-url` to import the SQL dump to the external database. Equivalent to running without `-k`/`--keep-containers`. The receiving DB should have the appropriate config (DB owner, user permissions, postgis extension).

#### Custom DHIS2 dhis.conf

Copy the default [dhis.conf](https://github.com/EyeSeeTea/d2-docker/blob/master/src/d2_docker/config/DHIS2_home/dhis.conf) and use it as a template to create your own configuration. Then pass it to the `start` command:

```
$ d2-docker start --dhis-conf=dhis.conf ...
```

#### Custom Tomcat server.xml

Copy the default [server.xml](https://github.com/EyeSeeTea/d2-docker/blob/master/src/d2_docker/config/server.xml) and use it as a template to create your own configuration. Then pass it to the `start` command:

```
$ d2-docker start --tomcat-server-xml=server-xml.xml ...
```

Note that you should not change the catalina connector port (8080, by default). A typical configuration to use _https_ would look like this:

```
<Server port="8005" shutdown="SHUTDOWN">
    ...
    <Service name="Catalina">
        <Connector
            port="8080"
            protocol="HTTP/1.1"
            proxyPort="443"
            scheme="https"
            secure="true"
            proxyName="some-host.org"
            connectionTimeout="20000"
            URIEncoding="UTF-8"
            relaxedQueryChars='\ { } | [ ]'
            redirectPort="8443"
        />
    ...
/>
```

#### Custom Nginx nginx.conf

Copy the default [nginx.conf](https://github.com/EyeSeeTea/d2-docker/blob/master/src/d2_docker/config/nginx.conf) and use it as a template to create your own configuration. Then pass it to the `start` command:

```
$ d2-docker start --nginx-conf=nginx.conf ...
```

The file is mounted (read-only) in the gateway container, so you can edit it in the host and reload nginx with `docker exec <gateway-container> nginx -s reload`. Keep the upstream pointing to `core:8080`.

Note that the container only sees the changes when the file is written in place. Editors and tools that replace the file (vim by default, `sed -i`) leave the container with the old content and the reload does nothing: run `docker restart <gateway-container>` instead, which mounts the file again.

#### Custom Postgres settings

Copy the default [postgresql.conf](https://github.com/EyeSeeTea/d2-docker/blob/master/src/d2_docker/config/postgresql.conf) and use it as a template to create your own configuration. Then pass it to the `start` command:

```
$ d2-docker start --postgres-conf=postgresql.conf ...
```

The settings in the file (`name = value`) are passed to postgres as command-line options (`-c name=value`), so they override the image's postgresql.conf and any setting not listed keeps the image default. They are printed on start. To check the active values and where they come from:

```
$ echo "SELECT name, setting, unit, source FROM pg_settings WHERE source <> 'default';" > settings.sql
$ d2-docker run-sql settings.sql
```

Note that `jit` is not available in Postgres < 11; remove it from the file when using an older `--postgis-version`.

#### Note on custom configuration

d2-docker does not store the options an instance was started with. The custom files (`--dhis-conf`, `--tomcat-server-xml`, `--nginx-conf`, `--postgres-conf`) and options like `--enable-postgres-queries-logging` only apply to the containers created by that `start`. If the containers are recreated without them, they use the defaults again:

- `d2-docker start -k` without the options: pass them again on every start.
- `d2-docker run-sql` on a stopped instance: it starts the `db` container with the default Postgres settings.

### Run terminal shell in DHIS2 core container

```
$ d2-docker shell eyeseetea/dhis2-data:2.30-sierra
```

### Show logs for running containers

Check logs of a running container:

```
$ d2-docker logs -f eyeseetea/dhis2-data:2.30-sierra
```

_If only one d2-docker container is active, you can omit the image name._

### Commit & push an image

This will update the image from the current container (SQL dump, apps and documents):

```
$ d2-docker commit
```

You can also create a new _dhis2-data_ image from the running d2-docker containers:

```
$ d2-docker commit eyeseetea/dhis2-data:2.30-sierra-new
```

Now you can upload images to hub.docker using the command _push_:

```
$ d2-docker push eyeseetea/dhis2-data:2.30-sierra
```

### Stop a DHIS2 container instance

Stop running containers:

```
$ d2-docker stop eyeseetea/dhis2-data:2.30-sierra
```

_If only one d2-docker container is active, you can omit the image name._

### Export a DHIS2 container instance to a file

You can export all the images needed by d2-docker to a single file, ready to distribute.

Note that you must commit any changes first, since this will export images, not containers.

```
$ d2-docker export -i eyeseetea/dhis2-data:2.30-sierra dhis2-sierra
```

Now you can copy this file to any other machine, which may now use commands _import FILE_ and _start FILE_.

_If only one d2-docker container is active, you can omit the image name._

### Import a DHIS2 instance from an exported file

Use the output file from command _export_ to create all d2-docker images required:

```
$ d2-docker import dhis2-sierra.tgz
```

### Start DHIS2 instance from an exported file

You can use the same _start_ command, passing the file instead of the image name. `d2-docker` will then import the images of the file and automatically start the DHIS2 instance it contains.

```
$ d2-docker start dhis2-sierra.tgz
```

On the first run, the images will been created, but you can either run this command again or the standard `start DHIS2_DATA_IMAGE_NAME`.

### Delete image/containers linked to an instance

```
$ d2-docker rm eyeseetea/dhis2-data:2.30-sierra
```

### Copy Docker images to/from local directories

You can use a Docker image or a data directory (db + apps + documents) as source, that will create a new Docker image _eyeseetea/dhis2-data:2.30-sierra2_ and a `sierra-data/` directory:

```
$ d2-docker copy eyeseetea/dhis2-data:2.30-sierra eyeseetea/dhis2-data:2.30-sierra2 sierra-data

$ docker image ls | grep 2.30-sierra2
eyeseetea/dhis2-data      2.30-sierra2         930aced0d915        1 minutes ago      106MB

$ ls sierra-data/
apps document db.sql.gz
```

Alternatively, you can use a data directory (db + apps + documents) as source and create Docker images from it:

```
$ d2-docker copy sierra-data eyeseetea/dhis2-data:2.30-sierra3 eyeseetea/dhis2-data:2.30-sierra4
[...]

$ docker image ls | grep "2.30-sierra\(3\|4\)"
eyeseetea/dhis2-data 2.30-sierra3 930aced0d915 1 minutes ago 106MB
eyeseetea/dhis2-data 2.30-sierra4 d3a374301234 1 minutes ago 106MB
```

### List all local d2-docker data images

Lists _dhis2-data_ images present in the local repository and the container status:

```
$ d2-docker list
eyeseetea/dhis2-data:2.30-sierra RUNNING[port=8080]
eyeseetea/dhis2-data:2.30-vietnam STOPPED
eyeseetea/dhis2-data:2.30-cambodia STOPPED
```

### Run SQL file in container

Run a SQL file or open an interactive postgres session in a running Dhis2 instance:

```
$ d2-docker run-sql [-i eyeseetea/dhis2-data:2.30-sierra] some-query.sql
```

### Dump current database to SQL file in container

```
$ d2-docker run-sql [-i eyeseetea/dhis2-data:2.30-sierra] --dump
```

### Upgrade DHIS2 version

```
$ d2-docker upgrade \
    --from=eyeseetea/dhis2-data:2.30-sierra \
    --to=eyeseetea/dhis2-data:2.32-sierra \
    --migrations=upgrade-sierra/
```

Migration folder `upgrade-sierra` should then contain data to be used in each intermediate upgrade version. Supported migration data:

- DHIS2 war file: `dhis.war` (if not specified, it will be download from the releases page)
- DHIS2 home files: `dhis2-home/`
- Shell scripts (pre-tomcat): `*.sh`
- Shell scripts (post-tomcat): `post-*.sh`
- SQL files: `*.sql`

A full example might look:

```
upgrade-sierra/2.31/dhis.war
upgrade-sierra/2.31/fix-users.sql
upgrade-sierra/2.31/dhis2-home/dhis-google-auth.json
upgrade-sierra/2.31/post-metadata.sh
upgrade-sierra/2.31/some-metadata-used-by-the-script.json

upgrade-sierra/2.32/fix-org-units-geometry.sql
```

### Change the PostgreSQL major of an instance

A DB volume can only be opened by its own PostgreSQL major. To move an instance to the default major (`16-3.6-alpine`), recreate its DB from a dump:

```console
$ d2-docker commit eyeseetea/dhis2-data:2.41-sierra
$ d2-docker stop eyeseetea/dhis2-data:2.41-sierra
$ d2-docker start eyeseetea/dhis2-data:2.41-sierra
```

`commit` saves the DB and files of the running instance into the image, and `start` without `-k` removes the old volumes and loads that dump. Check that `commit` finished without errors before starting without `-k`, or keep a copy first (`d2-docker copy IMAGE IMAGE-backup`). Analytics tables are not included in the dump: regenerate them after the start.

If the instance is stopped, start it first with its current major: `d2-docker start -k --postgis-version=14-3.6-alpine IMAGE`. To keep an instance on PostgreSQL 14, always start it with that option.

With `--external-db-volume`, the DB files are in that directory and `start` without `-k` does not remove them, so the steps above would open the PostgreSQL 14 files again (and `start` fails). Start on a new empty directory instead, so that the dump is loaded into a new PostgreSQL 16 DB:

```console
$ d2-docker commit eyeseetea/dhis2-data:2.41-sierra
$ d2-docker stop eyeseetea/dhis2-data:2.41-sierra
$ mkdir /srv/pgdata-2.41-sierra-pg16
$ d2-docker start --external-db-volume=/srv/pgdata-2.41-sierra-pg16 eyeseetea/dhis2-data:2.41-sierra
```

Keep the old directory until the new instance is checked: it still holds the PostgreSQL 14 DB.

## Clean-up

Docker infrastructure (images, networks, containers, volumes) takes up a lot of hard-disk space.

Remove all local volumes not used by at least one container:

```
$ docker volume prune
```

Remove all stopped containers:

```
$ docker container prune
```

Remove all dangling images (the temporal images that have `<none>` on its name/tag):

```
$ docker image prune
```

**WARNING: Dangerous operation** Delete all stopped containers, networks, volumes, images and cache. Note, that any `dhis2-data` image still not pushed to the repository, will be also deleted whether the instance is running or nor (as it's not kept as an active container):

```
$ docker system prune -a --volumes
```

## Development

### Run d2-docker from sources

```
$ ./d2-docker-dev.sh
```

### Dockerized d2-docker (d2-container)

Create a dockerized d2-docker:

```
$ bash build-docker-container.sh
```

## Debug SQL queries

To enable SQL-query logging, start your instance with the --enable-postgres-queries-logging option.
d2-docker will log all SQL queries executed to a log named with the weekday. Example:

```
$ db_container="d2-docker-docker-eyeseetea-com-samaritans-40-4-0-sp-cpr-test-db-1"
$ docker exec -it "$db_container" tail -f /var/lib/postgresql/data/log/queries-Thu.log
```

### API Server

Start Flask server in development mode:

```
$ FLASK_ENV=development flask run
```

Usage examples:

```
$ curl http://localhost:5000/version

$ curl  -H "Content-Type: application/json" -sS http://localhost:5000/instances/start -X POST \
    -d '{"image": "docker.eyeseetea.com/samaritans/dhis2-data:2.36.8-sp-ip-training", "port": 8080, "detach": true}'
```

Currently, there are no API docs nor params validations. For each command `src/d2_docker/commands/COMMAND.py`, check function `setup` to see the supported parameters.

The API server provides a proxy to Harbor to bypass CORS issues. Configure first the harbor authentication file:

```
$ cp flaskenv.secret.template flaskenv.secret
$ # Edit flaskenv.secret
$ mkdir -p ~/.config/d2-docker/
$ cp flaskenv.secret ~/.config/d2-docker/

$ curl -sS 'http://localhost:5000/harbor/https://docker.eyeseetea.com/api/v2.0/quotas/1' | jq
```

## Glowroot

Glowroot is an open-source Java APM (Application Performance Monitoring) tool. It can help detect and diagnose application performance problems, tracing slow requests, errors, response time breakdowns, SQL capture and more.
The startup script in the core container expects a `/opt/glowroot.zip` file; if it exists, it will decompress that file and enable a default configuration for glowroot in the tomcat process.
The only needed parameter to use glowroot is the `--glowroot-port`, as the metrics are exposes through its own http connection, so the port must be opened in the container.
To use glowroot:

- start d2-docker with `--glowroot-port=<PORT>` (default port for glowroot is 4000, but any available port can be used). It is published on `127.0.0.1` only, use `--glowroot-port=0.0.0.0:<PORT>` for all interfaces.
- download the latest version of glowroot to the host machine:

```
lastversion=$(wget -q -O - https://api.github.com/repos/glowroot/glowroot/releases/latest | jq '.tag_name' | sed 's_"__g')
wget -q https://github.com/glowroot/glowroot/releases/download/$lastversion/glowroot-${lastversion#v}-dist.zip
```

- determine the core instance name (note that as there might be several d2-docker instances running, you must pick the one you want manually from the list)

```
docker ps | awk '/core.1/ {print $NF}'
```

- copy the zip file to the core container with the filename `/opt/glowroot.zip`:

```
docker cp glowroot-0.14.4-dist.zip ${core_instance_name}:/opt/glowroot.zip
```

- restart the core container:

```
docker restart ${core_instance_name}
```

Glowroot is configured to store its data for several days, so the size of its folder should be limited to some extent. This size may be further reduced editing the configuration via WebUI, but might require a restart of the container. Configuration (and glowroot historical data) will be kept unless the `/opt/glowroot` folder is deleted from the container and restarted.

To remove glowroot from a container you must:

- connect to the core container (`docker exec -it ${core_instance_name} bash`)
- inside the core container, remove the `/opt/glowroot.zip` file
- inside the core container, remove the `/opt/glowroot` folder
- inside the core container, remove the `/usr/local/tomcat/bin/setenv.sh` file. (This is not strictly necessary as the jar file will no longer exist and won't be able to start, but if it is not removed, some warnings/errors may be generated upon tomcat start)
- exit the core container and restart it (`docker restart ${core_instance_name}`)
