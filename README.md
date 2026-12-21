# iceberg-rest-guide

This project is a POC of the multi catalog support of the Gravitino `iceberg-rest-server`, see
<https://gravitino.apache.org/docs/2.0.0/iceberg-rest-service/#multi-catalog-support>.

One server serves two Iceberg REST catalogs, `foo` and `bar`. Every catalog has its own metadata
store and its own object store.

## what this shows

- **One server, two catalogs.** `foo` and `bar` have their own metadata store and their own object
  store. The catalogs do not see each other, and a client queries both of them with one query.
- **What the server answers, and where it differs from the specification.** The endpoints of the
  Iceberg REST specification, the answers of Gravitino 2.0.0 and the deviations from the
  specification: [the REST surface](docs/rest-api.md#the-rest-surface).
- **The optimistic concurrency of the writers.** The requirements of a commit, the writer that
  loses the race and the two catalogs that are written at the same time:
  [the commit endpoint](docs/rest-api.md#the-commit-endpoint).
- **Four clients, one protocol.** Flink, Spark, Trino and DuckDB address the catalog and reach the
  object store in four different ways, and all of them join the two catalogs:
  [the four clients compared](docs/clients.md#the-four-clients-compared).
- **Who decides the version of a table.** The version is a table property, not a field of the
  protocol, so the server takes it from the request: two of the clients name it, the other two
  leave it to the server: [the format version of the tables](docs/format-version.md).
- **The format of the files is the business of the client.** The file format and the compression
  codec are table properties too, the server stores them without a check:
  [the file format and the codec](docs/file-format.md).
- **The end-to-end test that proves it.** The REST surface, the concurrency, the four clients, the
  version and the format of the tables and the object stores:
  [the end-to-end test](docs/e2e.md).

## credentials

The stack reads its credentials from the environment, they are described in `.env.example`:

```bash
cp .env.example .env
```

`.env` is not committed, compose picks it up automatically. The Iceberg REST server gets the same
values through its environment, the `${...}` placeholders of
`gravitino-iceberg-rest/gravitino-iceberg-rest-server.conf` are replaced when the container starts.

The passwords are only applied when the volumes are created. After you changed one of them, remove
the volumes of the stack to start over:

```bash
./launch.sh --remove-volumes
```

## versions

The versions of the images and of the jars are in `versions.env`, it is the only place where they
are written down. `launch.sh` and `e2e/run.sh` load that file and export the variables, the
compose files read them from the environment. A value of the environment wins over the file, so one
image can be replaced for a single run:

```bash
GRAVITINO_IMAGE=apache/gravitino-iceberg-rest:2.0.1 ./launch.sh
```

| variable | what it is |
| --- | --- |
| `SILO_IMAGE` | the object store of the two catalogs (PGSTY Silo) |
| `MC_IMAGE` | the client of the object store, it creates the bucket and the service account |
| `POSTGRES_IMAGE` | the metadata store of the two catalogs |
| `GRAVITINO_IMAGE` | the Iceberg REST server |
| `FLINK_IMAGE` | the Flink cluster of the end-to-end test |
| `SPARK_IMAGE` | the Spark client of the end-to-end test |
| `TRINO_IMAGE` | the Trino cluster of the end-to-end test |
| `DUCKDB_IMAGE` | the DuckDB client of the end-to-end test |
| `ICEBERG_VERSION` | the version of the Iceberg runtime of the clients |
| `ICEBERG_SPARK_SCALA` | the Spark and Scala version the Iceberg runtime is published for |
| `ICEBERG_FLINK_VERSION` | the Flink version the Iceberg runtime is published for |
| `HADOOP_VERSION` | the Hadoop version of the Flink client |

## run

```bash
./launch.sh
```

The stack starts in the background, `./launch.sh --foreground` follows its logs.
`./launch.sh --remove` stops it and keeps the volumes, `./launch.sh --remove-volumes` stops it and
deletes the data. Every other argument is a command of docker compose, `./launch.sh ps` shows the
containers:

```console
$ ./launch.sh ps -a
NAME                     IMAGE                                               COMMAND                  SERVICE                  CREATED         STATUS                     PORTS
bar-postgres             postgres:12.14                                      "docker-entrypoint.s…"   bar-postgres             3 minutes ago   Up 3 minutes (healthy)     0.0.0.0:25432->5432/tcp
bar-silo                 docker.io/pgsty/silo:RELEASE.2026-12-16T00-00-00Z   "/usr/bin/docker-ent…"   bar-silo                 3 minutes ago   Up 3 minutes (healthy)     0.0.0.0:9200->9000/tcp, 0.0.0.0:9201->9001/tcp
bar-silo-init            docker.io/pgsty/mc:RELEASE.2026-12-16T00-00-00Z     "/bin/sh -c ' mc adm…"   bar-silo-init            3 minutes ago   Exited (0) 3 minutes ago
foo-postgres             postgres:12.14                                      "docker-entrypoint.s…"   foo-postgres             3 minutes ago   Up 3 minutes (healthy)     0.0.0.0:5432->5432/tcp
foo-silo                 docker.io/pgsty/silo:RELEASE.2026-12-16T00-00-00Z   "/usr/bin/docker-ent…"   foo-silo                 3 minutes ago   Up 3 minutes (healthy)     0.0.0.0:9000-9001->9000-9001/tcp
foo-silo-init            docker.io/pgsty/mc:RELEASE.2026-12-16T00-00-00Z     "/bin/sh -c ' mc adm…"   foo-silo-init            3 minutes ago   Exited (0) 3 minutes ago
gravitino-iceberg-rest   apache/gravitino-iceberg-rest:2.0.0                 "/gravitino-iceberg-…"   gravitino-iceberg-rest   3 minutes ago   Up 2 minutes (healthy)     0.0.0.0:29001->9001/tcp
```

`docker-compose.yml` describes two object stores (`foo-silo` and `bar-silo`), two postgres
instances (`foo-postgres` and `bar-postgres`) and the Iceberg REST server:

| service | image | what it is |
| --- | --- | --- |
| `foo-silo`, `bar-silo` | `${SILO_IMAGE}` | the object store of a catalog |
| `foo-silo-init`, `bar-silo-init` | `${MC_IMAGE}` | creates the bucket and the service account of a catalog |
| `foo-postgres`, `bar-postgres` | `${POSTGRES_IMAGE}` | the metadata store of a catalog |
| `gravitino-iceberg-rest` | `${GRAVITINO_IMAGE}` | the Iceberg REST server, it serves both catalogs |

Every catalog is a metadata store and an object store:

```text
gravitino.iceberg-rest.foo ---> foo-postgres(db=iceberg_rest) ---> foo-silo/warehouse
gravitino.iceberg-rest.bar ---> bar-postgres(db=iceberg_rest) ---> bar-silo/warehouse
```

## object storage: Silo instead of MinIO

The object stores are [PGSTY Silo](https://silo.pgsty.com) images, a maintained fork of the
open-source MinIO server (upstream stopped the community distribution). Silo keeps the S3 API,
the `MINIO_*` environment variables and the `server /data --console-address` CLI, so it is a
drop-in replacement for `minio/minio`:

```text
    image: minio/minio      ->  image: ${SILO_IMAGE}   (docker.io/pgsty/silo:RELEASE.2026-12-16T00-00-00Z)
    image: minio/mc        ->  image: ${MC_IMAGE}     (docker.io/pgsty/mc:RELEASE.2026-12-16T00-00-00Z)
```

Notes:

- the release tag is pinned on purpose, `latest` is available as well
- the `pgsty/mc` image keeps the `mc` command as entrypoint, the client is also bundled in the
  server image as `mcli`
- the bucket and the service account are created by the two one-shot `*-silo-init` containers.
  they run to completion before the REST server starts, so the `warehouse` bucket always exists
  when the catalog writes to it
- the client of a Spark/Flink job has to reach the object stores through the published host
  ports (`9000` for foo, `9200` for bar), the endpoint the server advertises
  (`http://foo-silo:9000`) is only reachable inside the compose network

## logs

The server writes its logs twice: to the console (that is what `./launch.sh logs` shows) and into
rolling files, 10MB per file, kept for 30 days:

```text
gravitino-iceberg-rest/logs/gravitino-iceberg-rest-server.log
```

The directory is mounted into the container (`/opt/gravitino-iceberg-rest-server/logs`), so the log
files survive a restart of the container.

## the documentation

| page | what it holds |
| --- | --- |
| [docs/clients.md](docs/clients.md) | the client configuration, the DuckDB client and the four clients compared |
| [docs/rest-api.md](docs/rest-api.md) | the REST surface of the server and the commit endpoint |
| [docs/format-version.md](docs/format-version.md) | the format version of the tables and who decides it |
| [docs/file-format.md](docs/file-format.md) | the file format and the compression codec of the tables |
| [docs/e2e.md](docs/e2e.md) | the suites of the end-to-end test and what every one of them checks |
