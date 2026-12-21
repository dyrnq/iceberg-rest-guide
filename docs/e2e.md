# the end-to-end test

The suites that prove what the server does, one per client and per layer of the stack.

[the README](../README.md) — the paths of this page are relative to the root of the repository.

## the suites

`e2e/run.sh` starts the whole stack, runs the checks and tears it down again:

```bash
./e2e/run.sh
```

| suite | what it does |
| --- | --- |
| `e2e/rest_e2e.py` | drives the Iceberg REST API directly (standard library only): both catalogs are served, they are bound to different object stores, namespace and table CRUD works and the catalogs are isolated |
| `e2e/conformance_e2e.py` | walks the whole REST surface the server advertises in `GET /v1/config` and checks every endpoint of it: the namespaces, the tables, the views, the **rename**, the **register**, the **metrics**, the **plan** and the **error codes** (400, 404, 409). The answers that deviate from the Iceberg REST specification are listed in [the REST surface](rest-api.md#the-rest-surface) |
| `e2e/concurrency_e2e.py` | the writers that work on the same table at the same time: the **requirements** of a commit (`assert-create`, `assert-table-uuid`, `assert-last-assigned-field-id`, `assert-ref-snapshot-id`), the writer that **lost the race** (it is refused with a 409) and the two catalogs of the stack, that are written at the same time and do not interfere with each other. The findings are in [the commit endpoint](rest-api.md#the-commit-endpoint) |
| `e2e/iceberg_e2e.py` | the Iceberg features over the REST protocol: a **partitioned table** (the partition spec comes back), a **changed schema** (`add-schema` + `set-current-schema`), the **snapshots** of a table, a read **as of one of its snapshots** (time travel) and a **view** |
| `e2e/properties_e2e.py` | the properties of a table: the **version** (the create path checks it, it has to be between 1 and 3, the commit path does not check it at all, so a client can go past the limit of the server), the **file format** and the **compression codec** (the server stores them as they are, it validates nothing). It checks the tables the Spark client wrote as well. The findings are in [the format version of the tables](format-version.md) and in [the file format and the codec](file-format.md) |
| `e2e/flink/flink_e2e.sql` | the Flink multi catalog test, ported from [flink-coding](https://github.com/dyrnq/flink-coding) `sample/IcebergRestCatalogMultiSupport.scala`: two Iceberg REST catalogs on one server, tables in both of them, a **partitioned table** and a **join across the two catalogs** |
| `e2e/trino/trino_e2e.sql` | the Trino test: a federated engine that queries both catalogs of the stack with **one query**, the **join across the two catalogs** over the tables the Flink test wrote, the **isolation of the catalogs** and a **write** of a **partitioned table** into the `foo` catalog |
| `e2e/duckdb/duckdb_e2e.sql` | the DuckDB test: the lightest of the clients, a single binary without a cluster. It **writes** a table into each of the two catalogs (two object stores), **joins** them with one query, writes a **partitioned table**, **updates** it (the writer of DuckDB is copy on write) and reads the table **as of the snapshot before the update** (time travel). It reads the tables of the other suites too: the table of the **version 4** it refuses, the table **in avro** it refuses and the **gzip codec** of the file the Spark client wrote, it reads the footer of the file. The findings are in [the DuckDB client](clients.md#the-duckdb-client) |
| `e2e/spark/spark_e2e.py` | the Spark test, ported from [spark-scala-example](https://github.com/dyrnq/spark-scala-example) `sample/IcebergRestMultiSupportSimple.scala`: the same catalog setup (`catalog-impl=org.apache.iceberg.rest.RESTCatalog`, catalog addressed with `prefix`), the same tables (`foo.foo_table` and `bar.bar_table`), the same **join across the two catalogs** and the Iceberg features with a real client: a **partitioned table**, a **column added to it** and a read **as of the snapshot before that change**. It writes a table of the **version 3**, a table **in avro** and a table with the **gzip codec**: the client decides the properties of a table, the server stores them |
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
`spark`, `properties`, `duckdb`. The conformance suite walks the REST surface and the concurrency
suite checks the writers that work on the same table at the same time, both of them need no data,
so they run right after the REST checks. The Flink test runs before the Iceberg test, the snapshots
and the time travel need a table that carries data and only a table that was written to has
snapshots. The Trino test joins the tables of the Flink test, so it runs after it, and the Spark
test runs after the Trino test: it drops the tables of the Flink test in its cleanup. The property
suite runs after the Spark test, it checks the tables the Spark client wrote, and it leaves a table
of the version 4 behind for the DuckDB test. The DuckDB test writes its own data and reads the
tables of the other suites as well.

Skipping a suite: `SKIP_SPARK=1`, `SKIP_FLINK=1`, `SKIP_ICEBERG=1`, `SKIP_PROPERTIES=1`,
`SKIP_TRINO=1` and `SKIP_DUCKDB=1`. The Spark test is skipped automatically when `spark-submit` is
not available, the Trino test is skipped with the Flink test, it joins the tables of it. The
checks of the DuckDB test that need the table of the version 4 are skipped with the property suite
and the ones that need the tables of the Spark client are skipped with the Spark test.
`KEEP_STACK=1` keeps the stack running after the test.

The same tests run on every push and pull request, see `.github/workflows/e2e.yml`. The jars of the
clients (~200 MB) are cached between the runs, so a run does not download them from Maven Central,
which rate limits the runners of the CI.
