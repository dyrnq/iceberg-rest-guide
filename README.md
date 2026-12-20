# iceberg-rest-guide

this project is POC of gravitino iceberg-rest-server multi-catalog-support. see <https://gravitino.apache.org/docs/2.0.0/iceberg-rest-service/#multi-catalog-support>.

## credentials

the stack reads its credentials from the environment, they are described in `.env.example`:

```bash
cp .env.example .env
```

`.env` is not committed, compose picks it up automatically. The Iceberg REST server gets the same
values through its environment, the `${...}` placeholders of
`gravitino-iceberg-rest/gravitino-iceberg-rest-server.conf` are replaced when the container starts.

The passwords are only applied when the volumes are created. After you changed one of them, remove
the volumes of the stack to start over:

```bash
docker compose down --volumes
```

run

```bash
./launch.sh
```

see docker-compose.yml,there are two silo(foo- and bar-) and two postgres(foo- and bar-)

```bash
    image: docker.io/pgsty/silo:RELEASE.2026-12-16T00-00-00Z
    container_name: foo-silo
    image: docker.io/pgsty/silo:RELEASE.2026-12-16T00-00-00Z
    container_name: bar-silo
    image: postgres:12.14
    container_name: foo-postgres
    image: postgres:12.14
    container_name: bar-postgres
    image: apache/gravitino-iceberg-rest:2.0.0
    container_name: gravitino-iceberg-rest
    image: docker.io/pgsty/mc:RELEASE.2026-12-16T00-00-00Z
    container_name: foo-silo-init
    image: docker.io/pgsty/mc:RELEASE.2026-12-16T00-00-00Z
    container_name: bar-silo-init
```

```bash
docker compose ps
NAME                     IMAGE                                            COMMAND                  SERVICE                  CREATED          STATUS                    PORTS
bar-postgres             postgres:12.14                                   "docker-entrypoint.s…"   bar-postgres             17 seconds ago   Up 17 seconds (healthy)   0.0.0.0:25432->5432/tcp
bar-silo                 pgsty/silo                                       "/usr/bin/silo"          bar-silo                 17 seconds ago   Up 17 seconds (healthy)   0.0.0.0:9200->9000/tcp
bar-silo-init            pgsty/mc                                         "mc"                     bar-silo-init            17 seconds ago   Exited (0)                0.0.0.0:0->0/tcp
foo-postgres             postgres:12.14                                   "docker-entrypoint.s…"   foo-postgres             17 seconds ago   Up 17 seconds (healthy)   0.0.0.0:5432->5432/tcp
foo-silo                 pgsty/silo                                       "/usr/bin/silo"          foo-silo                 17 seconds ago   Up 17 seconds (healthy)   0.0.0.0:9000->9000/tcp
foo-silo-init            pgsty/mc                                         "mc"                     foo-silo-init            17 seconds ago   Exited (0)                0.0.0.0:0->0/tcp
gravitino-iceberg-rest   apache/gravitino-iceberg-rest:2.0.0              "/gravitino-iceberg-…"   gravitino-iceberg-rest   17 seconds ago   Up 6 seconds              0.0.0.0:29001->9001/tcp
```


```bash
gravitino.iceberg-rest.foo ---> foo-postgres(db=iceberg_rest) ---> foo-silo/warehouse
gravitino.iceberg-rest.bar ---> bar-postgres(db=iceberg_rest) ---> bar-silo/warehouse
```

## object storage: Silo instead of MinIO

the object stores are [PGSTY Silo](https://silo.pgsty.com) images, a maintained fork of the
open-source MinIO server (upstream stopped the community distribution). Silo keeps the S3 API,
the `MINIO_*` environment variables and the `server /data --console-address` CLI, so it is a
drop-in replacement for `minio/minio`:

```bash
    image: minio/minio      ->  image: docker.io/pgsty/silo:RELEASE.2026-12-16T00-00-00Z
    image: minio/mc        ->  image: docker.io/pgsty/mc:RELEASE.2026-12-16T00-00-00Z
```

notes:

- the release tag is pinned on purpose, `latest` is available as well
- the `pgsty/mc` image keeps the `mc` command as entrypoint, the client is also bundled in the
  server image as `mcli`
- the bucket and the service account are created by the two one-shot `*-silo-init` containers.
  they run to completion before the REST server starts, so the `warehouse` bucket always exists
  when the catalog writes to it
- the client of a Spark/Flink job has to reach the object stores through the published host
  ports (`9000` for foo, `9200` for bar), the endpoint the server advertises
  (`http://foo-silo:9000`) is only reachable inside the compose network

## client configuration

the catalog is selected with the `warehouse` property of the Iceberg REST client, its value is
the catalog name (`foo` / `bar`):

```bash
--conf spark.sql.catalog.foo.type=rest \
--conf spark.sql.catalog.foo.uri=http://127.0.0.1:29001/iceberg/ \
--conf spark.sql.catalog.foo.warehouse=foo \
--conf spark.sql.catalog.foo.io-impl=org.apache.iceberg.aws.s3.S3FileIO \
--conf spark.sql.catalog.foo.s3.endpoint=http://127.0.0.1:9000 \
--conf spark.sql.catalog.foo.s3.path-style-access=true \
--conf spark.sql.catalog.foo.s3.access-key-id=${S3_ACCESS_KEY_ID} \
--conf spark.sql.catalog.foo.s3.secret-access-key=${S3_SECRET_ACCESS_KEY}
```

the access key and the secret are the ones of the service account the `*-silo-init` containers
create, they are in `.env`.

the server only advertises `io-impl`, `client.region`, `s3.endpoint` and `s3.path-style-access`
to the client, the credentials have to be configured on the client side.

spark version [sample/IcebergRestMultiSupportSimple.scala](https://github.com/dyrnq/spark-scala-example/blob/main/src/main/scala/sample/IcebergRestMultiSupportSimple.scala)

flink version [sample/IcebergRestCatalogMultiSupport.scala](https://github.com/dyrnq/flink-coding/blob/main/src/main/scala/sample/IcebergRestCatalogMultiSupport.scala)


Of course, we can also use multiple gravitino-iceberg-rest-server instances for multi-catalog.

## logs

the server writes its logs twice: to the console (that is what `docker compose logs` shows) and
into rolling files, 10MB per file, kept for 30 days:

```
gravitino-iceberg-rest/logs/gravitino-iceberg-rest-server.log
```

the directory is mounted into the container (`/opt/gravitino-iceberg-rest-server/logs`), so the
log files survive a restart of the container.

## end-to-end test

`e2e/run.sh` starts the whole stack, runs the checks and tears it down again:

```bash
./e2e/run.sh
```

| suite | what it does |
| --- | --- |
| `e2e/rest_e2e.py` | drives the Iceberg REST API directly (standard library only): both catalogs are served, they are bound to different object stores, namespace and table CRUD works and the catalogs are isolated |
| `e2e/iceberg_e2e.py` | the Iceberg features over the REST protocol: a **partitioned table** (the partition spec comes back), a **changed schema** (`add-schema` + `set-current-schema`), the **snapshots** of a table, a read **as of one of its snapshots** (time travel) and a **view** |
| `e2e/flink/flink_e2e.sql` | the Flink multi catalog test, ported from [flink-coding](https://github.com/dyrnq/flink-coding) `sample/IcebergRestCatalogMultiSupport.scala`: two Iceberg REST catalogs on one server, tables in both of them, a **partitioned table** and a **join across the two catalogs** |
| `e2e/trino/trino_e2e.sql` | the Trino test: a federated engine that queries both catalogs of the stack with **one query**, the **join across the two catalogs** over the tables the Flink test wrote, the **isolation of the catalogs** and a **write** of a **partitioned table** into the `foo` catalog |
| `e2e/spark/spark_e2e.py` | the Spark test, ported from [spark-scala-example](https://github.com/dyrnq/spark-scala-example) `sample/IcebergRestMultiSupportSimple.scala`: the same catalog setup (`catalog-impl=org.apache.iceberg.rest.RESTCatalog`, catalog addressed with `prefix`), the same tables (`foo.foo_table` and `bar.bar_table`), the same **join across the two catalogs** and the Iceberg features with a real client: a **partitioned table**, a **column added to it** and a read **as of the snapshot before that change** |
| `e2e/run.sh` | finally checks that every catalog wrote its data into its own object store |

The Flink test runs in the SQL client of the `apache/flink` image (Flink 2.3). The Spark test runs
with `spark-submit`, or in the `apache/spark` image (Spark 4.1) when there is no local Spark
installation. The Trino test runs in the `trinodb/trino` image (Trino 484), a single node cluster
that serves both catalogs of the stack.

The clients talk to the server over the Iceberg REST protocol, so they do not have to run the same
Iceberg version as the server (Gravitino 2.0.0 bundles Iceberg 1.11.0). Their runtime has to match
their engine though: the Spark runtime is published per Spark and Scala version, the Flink runtime
per Flink version. The versions are in `e2e/run.sh` and can be overridden with the environment
(`FLINK_IMAGE`, `SPARK_IMAGE`, `TRINO_IMAGE`, `ICEBERG_VERSION`, `ICEBERG_SPARK_SCALA`,
`ICEBERG_FLINK_VERSION` and `HADOOP_VERSION`).

The Spark and the Flink client address the catalog with the `prefix` option, the way the two
samples do it. The `warehouse` option (the way the Gravitino documentation describes it) is
covered by `e2e/rest_e2e.py`. The Trino test needs both of them, its catalog is selected by the
`warehouse` of the config request and by the `prefix` of the URLs.

Every suite is self contained: it writes its own data into the `foo` and `bar` catalogs and joins
it. The multi catalog of the stack is the one of the compose file, the `foo` and the `bar`
catalog.

The suites run in this order: `rest`, `flink`, `iceberg`, `trino`, `spark`. The Flink test runs before
the Iceberg test, the snapshots and the time travel need a table that carries data and only a
table that was written to has snapshots. The Trino test joins the tables of the Flink test, so it
runs after it. The Spark test runs last, it drops the tables of the Flink test in its cleanup.

Skipping a suite: `SKIP_SPARK=1`, `SKIP_FLINK=1`, `SKIP_ICEBERG=1` and `SKIP_TRINO=1`. The Spark
test is skipped automatically when `spark-submit` is not available, the Trino test is skipped with
the Flink test, it joins the tables of it. `KEEP_STACK=1` keeps the stack running after the test.

The same tests run on every push and pull request, see `.github/workflows/e2e.yml`.
