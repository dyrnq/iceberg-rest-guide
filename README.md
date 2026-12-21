# iceberg-rest-guide

This project is a POC of the multi catalog support of the Gravitino `iceberg-rest-server`, see
<https://gravitino.apache.org/docs/2.0.0/iceberg-rest-service/#multi-catalog-support>.

One server serves two Iceberg REST catalogs, `foo` and `bar`. Every catalog has its own metadata
store and its own object store, so the catalogs stay isolated and a client can query them with one
query.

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

## client configuration

The catalog is selected with the `warehouse` property of the Iceberg REST client, its value is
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

The access key and the secret are the ones of the service account the `*-silo-init` containers
create, they are in `.env`.

The server only advertises `io-impl`, `client.region`, `s3.endpoint` and `s3.path-style-access`
to the client, the credentials have to be configured on the client side.

The Spark version of the sample is
[sample/IcebergRestMultiSupportSimple.scala](https://github.com/dyrnq/spark-scala-example/blob/main/src/main/scala/sample/IcebergRestMultiSupportSimple.scala),
the Flink version is
[sample/IcebergRestCatalogMultiSupport.scala](https://github.com/dyrnq/flink-coding/blob/main/src/main/scala/sample/IcebergRestCatalogMultiSupport.scala).

Four clients write into the two catalogs of the stack and join them with one query, [the four
clients compared](#the-four-clients-compared) puts them side by side.

Of course, we can also use multiple gravitino-iceberg-rest-server instances for multi-catalog.

## the DuckDB client

DuckDB is the fourth client of the end-to-end test and the lightest one: a single binary, no cluster.
It reads and writes the tables of the stack with its own Iceberg extension, so it shows what a
client without an Iceberg runtime of its own can do with the server.

The catalog is selected by the name of the attach, it is the `warehouse` of the client:

```sql
ATTACH 'foo' AS foo (TYPE ICEBERG, URI 'http://gravitino-iceberg-rest:9001/iceberg',
                     AUTHORIZATION_TYPE 'none', ACCESS_DELEGATION_MODE 'none');
```

The object store is reached with the S3 settings of the client. They are global and they are
deprecated in DuckDB 2.0, the Iceberg extension reads them anyway: **a secret with an endpoint is
not used by the extension**, the request would go to AWS. The endpoint is the host and the port
**without a scheme**, DuckDB builds the URL of the request out of it:

```sql
SET s3_access_key_id = '...';
SET s3_secret_access_key = '...';
SET s3_region = 'us-east-1';
SET s3_url_style = 'path';
SET s3_use_ssl = false;
SET s3_endpoint = 'foo-silo:9000';
```

The settings are global, so the two catalogs of the stack, that have two object stores, need a
second one. A secret that is scoped to the path of the namespace of the second catalog solves it:
the most specific scope wins over the global settings for that path.

```sql
CREATE SECRET (TYPE s3, KEY_ID '...', SECRET '...', ENDPOINT 'bar-silo:9000',
               USE_SSL false, REGION 'us-east-1', SCOPE 's3://warehouse/ddb_bar/');
```

The namespaces of the two catalogs have different names for that reason: the scope of the secret
is a path.

What the extension of DuckDB does not do:

| feature | DuckDB |
| --- | --- |
| views | `CREATE VIEW` is not implemented |
| deletes | the writer is copy on write, an `UPDATE` writes new files, there are no delete files |
| `CREATE OR REPLACE` | not supported, a table is dropped and created again |
| the snapshot id of a table | the `AT (VERSION => ...)` clause takes a constant, a subquery is refused, so the id is read from `iceberg_snapshots()` first |

The version matters: the writer of DuckDB 1.5.3 writes a manifest list that DuckDB 2.0.1 refuses to
read (`Manifest file '...-m0.avro' header does not match its manifest-list descriptor`). The suite
uses 2.0.1.

## the four clients compared

The four clients of the test talk to the same server over the same protocol. They differ in the way
they address the catalog, in the way they reach the object store and in what they can do with the
tables.

| | Flink 2.3 | Spark 4.1 | Trino 484 | DuckDB 2.0.1 |
| --- | --- | --- | --- | --- |
| the catalog is selected by | the `prefix` | the `prefix` | the `warehouse` and the `prefix` | the name of the attach |
| the object store is reached with | the S3 settings of the client | the S3 settings of the client | its own S3 filesystem | the global S3 settings of the client |
| the file IO | the `io-impl` of the client | the `io-impl` of the client | its own | its own |
| a write | yes | yes | yes | yes, copy on write |
| a partitioned table | yes | yes | yes | yes |
| a changed schema | not tested | yes | not tested | not tested |
| a read as of a snapshot | not tested | yes | not tested | yes |
| a view | not tested | not tested | not tested | not implemented |
| a join across the two catalogs | yes | yes | yes | yes |
| what it brings | an Iceberg runtime and a cluster | an Iceberg runtime and a JVM | its own plugin and a cluster | one binary and an extension |

What the comparison shows:

- **The object store is the business of the client.** The server vends four properties only:
  `io-impl`, `client.region`, `s3.endpoint` and `s3.path-style-access`. It vends no credentials
  (`GET /v1/{prefix}/namespaces/{ns}/tables/{t}/credentials` answers 400), and the endpoint it
  advertises is the one of the compose network, which is not reachable from outside of it. Every
  one of the four clients configures the endpoint and the credentials itself.
- **`GET /v1/config?prefix=<catalog>` answers with empty defaults.** A client that asks the server
  for the configuration of its catalog by the prefix of the path gets nothing back. The catalog of
  the server is selected by the path of the request, the configuration of the object store never
  comes from the server.
- **Only Trino needs the `warehouse` as well.** The `warehouse` is the name the config request asks
  for, the `prefix` is the path of the catalog in the URLs. The `warehouse` alone gets the default
  catalog of the server, the `prefix` alone does not tell the server which catalog the request is
  for. Flink and Spark get away with the `prefix` alone because they configure the whole object
  store themselves.
- **The catalogs are isolated for every client.** Each of them writes its tables into the object
  store of its catalog, and no client can read a table of the other catalog.
- **The richer the client, the more of the server it exercises.** The Spark suite changes the
  schema of a table and reads it back as of the snapshot before the change, the DuckDB suite
  writes a second snapshot with its copy on write update and reads the table back at the snapshot
  before it. Both go through the commit endpoint of the server with the requirements of the Iceberg
  specification. The Flink and the Trino suites are the shortest, they stay on the plain writes and
  the join.
- **The lightest client is the one with the most surprises.** DuckDB needs no cluster and no Iceberg
  runtime, but it fights with its own side: the global and deprecated S3 settings, the secret that
  has to be scoped to a path, the extension that has to be pinned to a version. The other three
  clients only have to know the properties of their engine.

## the REST surface

The server answers on the endpoints of the [Iceberg REST
specification](https://iceberg.apache.org/docs/latest/rest-catalog/). The catalog is selected with the
prefix of the path (`/v1/foo/...`) or with the `warehouse` parameter of the config endpoint
(`GET /v1/config?warehouse=foo`).

`e2e/conformance_e2e.py` walks the whole surface and checks the answers, the error codes included. The
table below is what Gravitino 2.0.0 answers, the deviations from the specification are in **bold**:

| endpoint | Gravitino 2.0.0 | the specification asks for |
| --- | --- | --- |
| `GET /v1/config?warehouse=<catalog>` | 200, the defaults of the catalog | the same |
| `GET /v1/config?prefix=<catalog>` | 200, **the defaults are empty** | the catalog is resolved |
| `POST /v1/{prefix}/namespaces` | 200 | the same |
| `GET /v1/{prefix}/namespaces` | 200 | the same |
| `GET /v1/{prefix}/namespaces/{ns}` | 200, the name and the location of it | the same |
| `HEAD /v1/{prefix}/namespaces/{ns}` | 204 | the same |
| `POST /v1/{prefix}/namespaces/{ns}/properties` | 200, **the properties are not stored** | the properties are stored |
| `GET /v1/{prefix}/namespaces/{ns}/properties` | **405** | the properties of the namespace |
| `POST /v1/{prefix}/namespaces/{ns}/tables` | 200 | the same |
| `GET /v1/{prefix}/namespaces/{ns}/tables` | 200, **`maxResults` is ignored**, `next-page-token` is `null` | the server pages the answer |
| `GET /v1/{prefix}/namespaces/{ns}/tables/{t}` | 200, the metadata of the table | the same |
| `HEAD /v1/{prefix}/namespaces/{ns}/tables/{t}` | 204 | the same |
| `POST /v1/{prefix}/namespaces/{ns}/tables/{t}` | 200, the requirements of the commit are checked, a commit that lost the race is **409** | the same |
| `POST /v1/{prefix}/tables/rename` | 204 | the same |
| `POST /v1/{prefix}/namespaces/{ns}/register` | 200 | the same |
| `POST /v1/{prefix}/namespaces/{ns}/views` | 200 | the same |
| `GET /v1/{prefix}/namespaces/{ns}/views/{v}` | 200 | the same |
| `POST /v1/{prefix}/namespaces/{ns}/register-view` | 200 | the same |
| `POST /v1/{prefix}/namespaces/{ns}/tables/{t}/metrics` | 204 | the metrics of the table |
| `POST /v1/{prefix}/namespaces/{ns}/tables/{t}/plan` | 200, the plan of the scan | the same |
| `GET /v1/{prefix}/namespaces/{ns}/tables/{t}/credentials` | **400**, there is no credential provider | the server vends the credentials |
| `GET /v1/{prefix}/namespaces/{ns}/tables/{t}/branches` | **404** | the branches of the table |
| `POST /v1/{prefix}/transactions` | **404** | the transactions of the catalog |

The error of an answer carries the type of the exception and the stack trace of the server:

```json
{
  "error": {
    "message": "Table does not exist: e2e_db.no_such_table",
    "type": "NoSuchTableException",
    "code": 404,
    "stack": ["org.apache.iceberg.exceptions.NoSuchTableException: ..."]
  }
}
```

| situation | the answer |
| --- | --- |
| a table that does not exist | 404 `NoSuchTableException` |
| a namespace that does not exist | 404 `NoSuchNamespaceException` |
| a request the server cannot parse | 400 `BadRequestException` |
| a namespace that still holds a table | 409 `NamespaceNotEmptyException` |

Two traps of the server, both of them hit when the object store is cleaned by hand:

- a table whose metadata file is gone cannot be dropped with `purgeRequested=true`: the server has to
  read the metadata to delete the data files, it answers 500 and the table stays in the catalog. A
  drop without the purge works, `e2e/cleanup.py` falls back to it.
- the server keeps the metadata of the tables in a cache. A table whose metadata file is gone is
  still served from that cache, while `HEAD` on it answers 500.

## the commit endpoint

`POST /v1/{prefix}/namespaces/{ns}/tables/{t}` commits the changes of a client to a table. The body
names the table, states what the client has read and lists the updates it wants to apply:

```json
{
  "identifier": {"namespace": ["e2e_db"], "name": "e2e_table_foo"},
  "requirements": [{"type": "assert-ref-snapshot-id", "ref": "main", "snapshot-id": 900}],
  "updates": [{"action": "set-snapshot-ref", "ref-name": "main", "type": "branch", "snapshot-id": 901}]
}
```

The requirements are the optimistic concurrency of the client: they state what the client has read.
The server checks them against the table it holds and refuses the commit when they do not hold any
more. It answers 409 `CommitFailedException` then:

| requirement | what it states | the message of the refusal |
| --- | --- | --- |
| `assert-create` | the table is new | `Requirement failed: table already exists` |
| `assert-table-uuid` | the uuid of the table | `Requirement failed: UUID does not match: expected <uuid> != <uuid>` |
| `assert-last-assigned-field-id` | the last field id of the schema | `Requirement failed: last assigned field id changed: expected id 101 != 1` |
| `assert-ref-snapshot-id` | the snapshot of a reference | `Requirement failed: branch main has changed: expected id 1000 != 900` |

A requirement the server does not know is a 400 `BadRequestException`, the same way an unknown update
action is.

The requirement of the reference is the one that keeps the writers apart. It names the reference
(`ref`, `main` here) and the snapshot the client has worked on (`snapshot-id`):

| the reference | the snapshot of the client | the answer |
| --- | --- | --- |
| it is there | the current one | 200 |
| it is there | another one | 409 `Requirement failed: branch main has changed: expected id 1000 != 900` |
| it is not there | any | 409 `Requirement failed: branch or tag nope is missing, expected 900` |
| it is there | none, the client expects a new reference | 409 `Requirement failed: branch main was created concurrently` |

A commit without a requirement is applied as it comes. Two clients that write to the same table at
the same time are both answered 200, the change of the first one is lost. The 409 is only there for
the client that states the requirement.

The server understands every update action of the specification: `upgrade-format-version`,
`add-schema`, `set-current-schema`, `add-spec`, `set-default-spec`, `add-sort-order`,
`set-default-sort-order`, `add-snapshot`, `set-snapshot-ref`, `remove-snapshots`,
`remove-snapshot-ref`, `set-location`, `set-properties`, `remove-properties`,
`remove-partition-specs`, `remove-schemas`, `add-encryption-key` and `remove-encryption-key`. The
two view actions (`add-view-version`, `set-current-view-version`) are refused for a table, and
`assign-uuid` does not replace the uuid of a table that exists (the server answers 500
`IllegalStateException`).

`e2e/concurrency_e2e.py` checks the requirements one by one, the writer that lost the race and the
two catalogs of the stack, that are written at the same time and do not interfere with each other.

## logs

The server writes its logs twice: to the console (that is what `./launch.sh logs` shows) and into
rolling files, 10MB per file, kept for 30 days:

```text
gravitino-iceberg-rest/logs/gravitino-iceberg-rest-server.log
```

The directory is mounted into the container (`/opt/gravitino-iceberg-rest-server/logs`), so the log
files survive a restart of the container.

## end-to-end test

`e2e/run.sh` starts the whole stack, runs the checks and tears it down again:

```bash
./e2e/run.sh
```

| suite | what it does |
| --- | --- |
| `e2e/rest_e2e.py` | drives the Iceberg REST API directly (standard library only): both catalogs are served, they are bound to different object stores, namespace and table CRUD works and the catalogs are isolated |
| `e2e/conformance_e2e.py` | walks the whole REST surface the server advertises in `GET /v1/config` and checks every endpoint of it: the namespaces, the tables, the views, the **rename**, the **register**, the **metrics**, the **plan** and the **error codes** (400, 404, 409). The answers that deviate from the Iceberg REST specification are listed in [the REST surface](#the-rest-surface) |
| `e2e/concurrency_e2e.py` | the writers that work on the same table at the same time: the **requirements** of a commit (`assert-create`, `assert-table-uuid`, `assert-last-assigned-field-id`, `assert-ref-snapshot-id`), the writer that **lost the race** (it is refused with a 409) and the two catalogs of the stack, that are written at the same time and do not interfere with each other. The findings are in [the commit endpoint](#the-commit-endpoint) |
| `e2e/iceberg_e2e.py` | the Iceberg features over the REST protocol: a **partitioned table** (the partition spec comes back), a **changed schema** (`add-schema` + `set-current-schema`), the **snapshots** of a table, a read **as of one of its snapshots** (time travel) and a **view** |
| `e2e/flink/flink_e2e.sql` | the Flink multi catalog test, ported from [flink-coding](https://github.com/dyrnq/flink-coding) `sample/IcebergRestCatalogMultiSupport.scala`: two Iceberg REST catalogs on one server, tables in both of them, a **partitioned table** and a **join across the two catalogs** |
| `e2e/trino/trino_e2e.sql` | the Trino test: a federated engine that queries both catalogs of the stack with **one query**, the **join across the two catalogs** over the tables the Flink test wrote, the **isolation of the catalogs** and a **write** of a **partitioned table** into the `foo` catalog |
| `e2e/duckdb/duckdb_e2e.sql` | the DuckDB test: the lightest of the clients, a single binary without a cluster. It **writes** a table into each of the two catalogs (two object stores), **joins** them with one query, writes a **partitioned table**, **updates** it (the writer of DuckDB is copy on write) and reads the table **as of the snapshot before the update** (time travel). The findings are in [the DuckDB client](#the-duckdb-client) |
| `e2e/spark/spark_e2e.py` | the Spark test, ported from [spark-scala-example](https://github.com/dyrnq/spark-scala-example) `sample/IcebergRestMultiSupportSimple.scala`: the same catalog setup (`catalog-impl=org.apache.iceberg.rest.RESTCatalog`, catalog addressed with `prefix`), the same tables (`foo.foo_table` and `bar.bar_table`), the same **join across the two catalogs** and the Iceberg features with a real client: a **partitioned table**, a **column added to it** and a read **as of the snapshot before that change** |
| `e2e/run.sh` | finally checks that every catalog wrote its data into its own object store |

The Flink test runs in the SQL client of the `apache/flink` image (Flink 2.3). The Spark test runs
with `spark-submit`, or in the `apache/spark` image (Spark 4.1) when there is no local Spark
installation. The Trino test runs in the `trinodb/trino` image (Trino 484), a single node cluster
that serves both catalogs of the stack. The DuckDB test runs in the `duckdb/duckdb` image
(DuckDB 2.0.1), the image holds the binary of the CLI only, its Iceberg extension is downloaded
into the cache of the run.

The clients talk to the server over the Iceberg REST protocol, so they do not have to run the same
Iceberg version as the server (Gravitino 2.0.0 bundles Iceberg 1.11.0). Their runtime has to match
their engine though: the Spark runtime is published per Spark and Scala version, the Flink runtime
per Flink version. The versions are in `versions.env` and can be overridden with the environment
(`FLINK_IMAGE`, `SPARK_IMAGE`, `TRINO_IMAGE`, `DUCKDB_IMAGE`, `ICEBERG_VERSION`,
`ICEBERG_SPARK_SCALA`, `ICEBERG_FLINK_VERSION` and `HADOOP_VERSION`).

The images of the clients are pulled before the suites start, they are pulled in parallel and a
pull that fails is retried, so a hiccup of the registry does not fail a suite in the middle of the
run. The jars of the clients are fetched while the images are pulled and the stack starts, they
are needed by the Flink and the Spark suite only. The extensions of the DuckDB client are fetched
the same way, they are needed by the DuckDB suite only.

The Spark and the Flink client address the catalog with the `prefix` option, the way the two
samples do it. The `warehouse` option (the way the Gravitino documentation describes it) is
covered by `e2e/rest_e2e.py`. The Trino test needs both of them, its catalog is selected by the
`warehouse` of the config request and by the `prefix` of the URLs.

Every suite is self contained: it writes its own data into the `foo` and the `bar` catalog and
joins it. The multi catalog of the stack is the one of the compose file: `foo` and `bar`.

The suites run in this order: `rest`, `conformance`, `concurrency`, `flink`, `iceberg`, `trino`,
`duckdb`, `spark`. The conformance suite walks the REST surface and the concurrency suite checks
the writers that work on the same table at the same time, both of them need no data, so they run
right after the REST checks. The Flink test runs before the Iceberg test, the snapshots and the
time travel need a table that carries data and only a table that was written to has snapshots. The
Trino test joins the tables of the Flink test, so it runs after it. The DuckDB test writes its own
data, it does not need the tables of the other suites. The Spark test runs last, it drops the
tables of the Flink test in its cleanup.

Skipping a suite: `SKIP_SPARK=1`, `SKIP_FLINK=1`, `SKIP_ICEBERG=1`, `SKIP_TRINO=1` and
`SKIP_DUCKDB=1`. The Spark test is skipped automatically when `spark-submit` is not available, the
Trino test is skipped with the Flink test, it joins the tables of it. `KEEP_STACK=1` keeps the
stack running after the test.

The same tests run on every push and pull request, see `.github/workflows/e2e.yml`. The jars of the
clients (~200 MB) are cached between the runs, so a run does not download them from Maven Central,
which rate limits the runners of the CI.
