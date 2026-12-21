# the clients

The clients of the end-to-end test: the way they address the catalog, the way they reach the
object store and what they can do with the tables.

[the README](../README.md) — the paths of this page are relative to the root of the repository.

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

The object store is reached with a secret of the client. The settings of the S3 of DuckDB are
deprecated in 2.0, a secret is the way to go: the keys of a secret are not the settings of the
client and a secret can be scoped to a path. The endpoint is the host and the port **without a
scheme**, DuckDB builds the URL of the request out of it, and the URL style is `path`: with the
default (`vhost`) the bucket goes into the host of the request and the object store does not find
it.

```sql
CREATE TEMPORARY SECRET foo_s3 (TYPE s3, KEY_ID '...', SECRET '...', ENDPOINT 'foo-silo:9000',
                                USE_SSL false, URL_STYLE 'path', REGION 'us-east-1',
                                SCOPE 's3://warehouse/');
```

The two catalogs of the stack have two object stores and they share the prefix `s3://warehouse/`,
the namespaces of a catalog are the directories below it. A secret that is scoped to the path of
the namespace of the second catalog solves it: the most specific scope wins over the scope of the
foo catalog for that path.

```sql
CREATE TEMPORARY SECRET bar_s3 (TYPE s3, KEY_ID '...', SECRET '...', ENDPOINT 'bar-silo:9000',
                                USE_SSL false, URL_STYLE 'path', REGION 'us-east-1',
                                SCOPE 's3://warehouse/ddb_bar/');
```

The namespaces of the two catalogs have different names for that reason: the scope of the secret
is a path.

The secret is temporary, the keys of the client do not land in the file of the secrets of DuckDB.
Three things about it are not in the documentation of the secret, the test found them:

| the thing | what it does |
| --- | --- |
| the endpoint | the URL of the request is built out of it, the host and the port without a scheme |
| the URL style `path` | the bucket is in the path of the request, with the default (`vhost`) it is in the host of it and the object store answers `NoSuchBucket` |
| the scope | the secret is the one of the paths below it, a secret without a scope is the one of every path |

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
| the object store is reached with | the S3 settings of the client | the S3 settings of the client | its own S3 filesystem | a secret of the client |
| the file IO | the `io-impl` of the client | the `io-impl` of the client | its own | its own |
| a write | yes | yes | yes | yes, copy on write |
| a partitioned table | yes | yes | yes | yes |
| a changed schema | not tested | yes | not tested | not tested |
| a read as of a snapshot | not tested | yes | not tested | yes |
| a view | not tested | not tested | not tested | not implemented |
| a join across the two catalogs | yes | yes | yes | yes |
| the version of the tables it reads | v3, v4 | v3, v4 | v3, v4 | v3 |
| the file format it reads | parquet, avro | parquet, avro | parquet, avro | parquet |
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

The one thing the four clients do not agree on is the version of the tables they create, [the
format version of the tables](format-version.md) has the details. The same holds for the format of
the files of a table and for its codec, [the file format and the
codec](file-format.md) has the details of that.
