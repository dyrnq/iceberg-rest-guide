# the format version of the tables

Every table of the stack is an Iceberg table of the **v2** format. The interesting part is not
the result but **who decided it**, because the four clients do not agree on that: for two of them
the server decides, for the other two the client does.

[the README](../README.md) — the paths of this page are relative to the root of the repository.

## the version is a property, not a field of the protocol

The create table request of the Iceberg REST specification has no field for the format version.
The version travels as an ordinary **table property**, `format-version`, and the table is built
by whoever owns the metadata:

| the request | who builds the metadata | who decides the version |
| --- | --- | --- |
| `stage-create: false` | the server, it creates the table with the schema, the spec, the location and the properties of the request | the server, unless the request names a version |
| `stage-create: true` | the client, it stages the metadata and commits it later | the client, it names the version in the properties |

The server reads the version out of the properties of the request, in
`org.apache.gravitino.iceberg.common.ops.IcebergCatalogWrapper`:

```java
  private static final int MIN_FORMAT_VERSION = 1;
  private static final int MAX_FORMAT_VERSION = 3;

  static void validateTableDefinition(Schema schema, Map<String, String> properties) {
    int formatVersion = formatVersion(properties);
    ...
  }
```

The default of `formatVersion(properties)` is **2**, the same default as the Iceberg runtime of
the server (Iceberg 1.11.0, `TableMetadata.DEFAULT_TABLE_FORMAT_VERSION = 2`).

## the versions of Iceberg

The version of a table is the version of the **table format**, and the format has versions of its
own. The runtime of the server (Iceberg 1.11.0) and the runtimes of the clients (Iceberg 1.12.0)
both know them up to the version 4:

| the version | what it adds |
| --- | --- |
| **v1** | the first format of Iceberg: the data files and the schema, no snapshots and no deletes |
| **v2** | the snapshots, the row level deletes and the sequence numbers |
| **v3** | the row lineage: a row keeps its id when it is rewritten |
| **v4** | the manifest files in Parquet instead of Avro, the location of the table optional in the metadata |

The runtime of Iceberg names them in `org.apache.iceberg.TableMetadata`:

```java
  static final int DEFAULT_TABLE_FORMAT_VERSION = 2;
  static final int SUPPORTED_TABLE_FORMAT_VERSION = 4;
  static final int MIN_FORMAT_VERSION_ROW_LINEAGE = 3;
  static final int MIN_FORMAT_VERSION_PARQUET_MANIFESTS = 4;
  static final int MIN_FORMAT_VERSION_OPTIONAL_LOCATION = 4;
```

The runtime of Iceberg checks the version in two places, and both of them stop at 4. The upgrade of
a table:

```java
  // TableMetadata.Builder#upgradeFormatVersion
  Preconditions.checkArgument(
      newFormatVersion <= SUPPORTED_TABLE_FORMAT_VERSION,
      "Cannot upgrade table to unsupported format version: v%s (supported: v%s)",
      newFormatVersion,
      SUPPORTED_TABLE_FORMAT_VERSION);
```

The reading of a metadata file:

```java
  // TableMetadataParser
  Preconditions.checkArgument(
      formatVersion <= TableMetadata.SUPPORTED_TABLE_FORMAT_VERSION,
      "Cannot read unsupported version %s",
      formatVersion);
```

The two changes of the version 4 are in the code of the runtime. The manifest files of a v4 table
are written in Parquet, the ones of the older tables in Avro:

```java
  // SnapshotProducer
  this.manifestFormat =
      ops.current().formatVersion() >= TableMetadata.MIN_FORMAT_VERSION_PARQUET_MANIFESTS
          ? FileFormat.PARQUET
          : FileFormat.AVRO;
```

The location of the table is required in the metadata of v1 to v3 and optional in the metadata of
v4:

```java
  // TableMetadataParser
  String location =
      formatVersion >= TableMetadata.MIN_FORMAT_VERSION_OPTIONAL_LOCATION
          ? JsonUtil.getStringOrNull(LOCATION, node)
          : JsonUtil.getString(LOCATION, node);
```

The limit of Gravitino (3) is therefore below the limit of Iceberg (4): [the server refuses the
version 4 on the create path](#what-the-server-does-with-it) and [lets it through on the commit
path](#a-client-can-go-past-the-limit-of-the-server).

## what the four clients send

The requests below are the ones the clients of the end-to-end test send, they were read with a
logging proxy in front of the server (see [how the findings were made](#how-the-findings-were-made)):

| client | the request | the version |
| --- | --- | --- |
| **Flink** | `{"name":"foo_table",...,"properties":{},"stage-create":false}` | the server decides, the client says nothing |
| **Spark** | `{"name":"foo_table",...,"properties":{"owner":"spark"},"stage-create":false}` | the server decides, the client says nothing |
| **Trino** | `{"name":"trino_table","location":"s3://...","properties":{"write.format.default":"PARQUET","format-version":"2",...},"stage-create":true}` | the client decides, it asks for **v2** |
| **DuckDB** | `{"stage-create":true,"name":"ddb_table",...,"properties":{"format-version":"2","write.parquet.shred-variants":"true"}}` | the client decides, it asks for **v2** |
| the REST suites | `{"name": "e2e_table_foo", "schema": {...}, "partition-spec": {...}, "stage-create": false}` | the server decides, the client says nothing |

Flink and Spark use the Iceberg Java client, and the class that builds the request
(`org.apache.iceberg.rest.RESTSessionCatalog`) does not know the format version at all: it sends
the schema, the spec, the location and the properties, and the server builds the metadata.
Trino and DuckDB write the protocol themselves, they name the version in the properties and they
stage the metadata.

## what the server does with it

The server takes the version of the request as it is, it does not have a policy of its own. The
answers of `POST /v1/{prefix}/namespaces/{ns}/tables`:

| the properties of the request | the answer |
| --- | --- |
| no `format-version` | the table is **v2**, the default of the server |
| `"format-version": "1"` | the table is **v1** |
| `"format-version": "2"` | the table is **v2** |
| `"format-version": "3"` | the table is **v3** |
| `"format-version": "4"` | 400 `Unsupported format-version 4: must be between 1 and 3` |
| `"format-version": "x"` | 400 `Invalid format-version 'x': must be an integer` |

The limit of 3 is the one of Gravitino (`MAX_FORMAT_VERSION = 3`), it is lower than the limit of
the Iceberg runtime of the server (Iceberg 1.11.0 knows the versions up to 4, [the versions of
Iceberg](#the-versions-of-iceberg)). It is also the limit of this path only, [a client can go past
the limit of the server](#a-client-can-go-past-the-limit-of-the-server).

The version is not stored as a property of the table, it is a field of its metadata:

```json
{"format-version":2,"table-uuid":"21aa4a6b-...","location":"s3://warehouse/foo/foo_table",...}
```

Every table of the stack is a v2 table: the tables of the Flink and the Spark suite, the table of
the Trino suite, the tables of the DuckDB suite and the tables that the REST suites create over
the protocol. The difference is not visible in the metadata, it is visible in the request.

## the commits do not change the version

A write does not touch the version. The client writes the data files and the manifest list into
the object store and sends the commit to the server, the server applies the updates and writes the
new metadata:

```json
{"requirements":[{"type":"assert-table-uuid","uuid":"b4db7570-..."},
                  {"type":"assert-ref-snapshot-id","ref":"main","snapshot-id":null}],
 "updates":[{"action":"add-snapshot","snapshot":{...}},
            {"action":"set-snapshot-ref","ref-name":"main","type":"branch","snapshot-id":818085800915778268}]}
```

The version only goes up, and only when a client asks for it with the `upgrade-format-version`
update action, the server knows it (see [the commit
endpoint](rest-api.md#the-commit-endpoint)).

## a client can go past the limit of the server

The limit of 3 of the server is only on the **create** path. The commit endpoint does not check the
version at all, the `upgrade-format-version` update action takes what it is given:

```json
{"identifier":{"namespace":["probe_ov"],"name":"v2data"},
 "requirements":[{"type":"assert-table-uuid","uuid":"bca97114-2afb-4030-8126-be6f19c8c082"}],
 "updates":[{"action":"upgrade-format-version","format-version":4}]}
```

The answer is 200, and the metadata file of the table in the object store says `"format-version":4`
afterwards. A client can therefore end up with a v4 table, although it cannot create one: the
check of `IcebergCatalogWrapper` is not on the path that writes the metadata.

The runtime of the server knows the versions up to 4 (Iceberg 1.11.0, [the versions of
Iceberg](#the-versions-of-iceberg)), so the v4 table it writes is a table it can read itself. The
Iceberg runtime of the clients knows them too, the limit of Gravitino is lower than the limit of
Iceberg.

## the four clients and the versions they read

A v3 table and a v4 table, both with data in them, read by the four clients of the test:

| client | its Iceberg runtime | a v3 table | a v4 table |
| --- | --- | --- | --- |
| Flink 2.3 | Iceberg 1.12.0 | reads it | reads it |
| Spark 4.1 | Iceberg 1.12.0 | reads it | reads it |
| Trino 484 | Iceberg 1.12.0 | reads it | reads it |
| DuckDB 2.0.1 | its own extension | reads it | **refuses it** |

The extension of DuckDB stops at v3: `Iceberg format-version 4 is not supported, the highest
supported version is 3`.

Writing a v3 table works with Spark, the property of the create table request names the version:

```sql
CREATE TABLE foo_rest_catalog.probe_ov.v3data (id BIGINT, data STRING) USING iceberg
  TBLPROPERTIES ('format-version'='3');
```

A v4 table cannot be created that way, the server refuses it with the same message as on the REST
path: `Unsupported format-version 4: must be between 1 and 3`.

So a client can put the stack into a state that the lightest of the four clients cannot read: the
v4 table is a valid Iceberg table for three of them, but the extension of DuckDB stops at v3.

## the end-to-end test

`e2e/properties_e2e.py` checks the tables of this page over the REST protocol: the version on the
create path (the versions 1, 2 and 3 are accepted, the version 4 and a version that is not a
number are refused, the default of the server is 2) and the version on the commit path (the
upgrade to the version 3 and to the version 4 is applied, the server does not check it).

The table of the version 4 is left behind on purpose, the DuckDB suite reads it and checks that
the extension of the client refuses it. `e2e/spark/spark_e2e.py` writes a table of the version 3
with the Spark client and reads it back, the property suite checks that the server stored the
version 3 in the metadata of the table.

## how the findings were made

Three ways, all of them against the stack of the end-to-end test:

- **the requests**: a logging reverse proxy in front of the server. It forwards the requests and
  writes their bodies to a file, the clients of the test point at it. The create table request of
  a client is the first thing that shows whether the client names the version.
- **the metadata**: the metadata file of every table of the stack is in the object store, it holds
  the `format-version` and the properties of the table. The tables of the four clients are all
  v2, the file of each of them says so.
- **the probes**: a create table request over the REST API with a `format-version` property, the
  answer of the server and the metadata of the table that comes back tell whether the server
  honors the version of the client.
