#!/usr/bin/env python3
"""Spark end-to-end test for the Gravitino Iceberg REST server (multi-catalog setup).

Ported from spark-scala-example/src/main/scala/sample/IcebergRestMultiSupportSimple.scala:
the two Iceberg REST catalogs are configured the same way as in that sample
(`catalog-impl=org.apache.iceberg.rest.RESTCatalog`, the catalog is addressed with
`prefix`, the S3 properties are set on the client side).

The test writes a table into both catalogs and ends with the query of the sample:
a join across the two catalogs that returns the data of both of them.

Usage:  spark-submit --jars <iceberg-spark-runtime.jar> e2e/spark/spark_e2e.py
Env:    REST_URI, FOO_S3_ENDPOINT, BAR_S3_ENDPOINT, S3_ACCESS_KEY_ID, S3_SECRET_ACCESS_KEY
"""

import os
import sys

from pyspark.sql import SparkSession

REST_URI = os.environ.get("REST_URI", "http://localhost:29001/iceberg").rstrip("/")
FOO_S3_ENDPOINT = os.environ.get("FOO_S3_ENDPOINT", "http://localhost:9000")
BAR_S3_ENDPOINT = os.environ.get("BAR_S3_ENDPOINT", "http://localhost:9200")
ACCESS_KEY = os.environ.get("S3_ACCESS_KEY_ID", "")
SECRET_KEY = os.environ.get("S3_SECRET_ACCESS_KEY", "")

# the databases and tables of the sample: the foo catalog has the database foo
# with the table foo_table, the bar catalog the database bar with bar_table
FOO_DB = "foo"
BAR_DB = "bar"
FOO_TABLE = "foo_rest_catalog.foo.foo_table"
BAR_TABLE = "bar_rest_catalog.bar.bar_table"
# the table of the Iceberg features: it is partitioned, its schema is changed and
# it is read as of one of its snapshots
FEATURE_TABLE = "foo_rest_catalog.foo.spark_feature_table"
# the tables of the properties: the version, the file format and the compression
# codec of a table are properties of it, the client names them and the server
# stores them. They have a namespace of their own, the namespace 'foo' is
# dropped at the end of the test.
PROPS_NAMESPACE = "spark_props"
PROPS_DB = f"foo_rest_catalog.{PROPS_NAMESPACE}"
V3_TABLE = f"{PROPS_DB}.spark_v3_table"
AVRO_TABLE = f"{PROPS_DB}.spark_avro_table"
GZIP_TABLE = f"{PROPS_DB}.spark_gzip_table"

FAILURES = []


def check(ok, message, detail=""):
    if ok:
        print(f"  ok   - {message}", flush=True)
    else:
        print(f"  FAIL - {message}" + (f" ({detail})" if detail else ""), flush=True)
        FAILURES.append(message)
    return ok


def configure_catalogs(spark):
    """Register the two Iceberg REST catalogs, exactly like the Spark sample does.

    The catalog is addressed with the `prefix` property (the sample uses it too),
    the S3 properties point the client at the object store of that catalog: the
    endpoint the server advertises is only reachable inside the compose network.
    """
    for catalog, prefix, s3_endpoint in (
        ("foo_rest_catalog", "foo", FOO_S3_ENDPOINT),
        ("bar_rest_catalog", "bar", BAR_S3_ENDPOINT),
    ):
        spark.conf.set(f"spark.sql.catalog.{catalog}", "org.apache.iceberg.spark.SparkCatalog")
        spark.conf.set(f"spark.sql.catalog.{catalog}.catalog-impl",
                       "org.apache.iceberg.rest.RESTCatalog")
        spark.conf.set(f"spark.sql.catalog.{catalog}.uri", REST_URI)
        spark.conf.set(f"spark.sql.catalog.{catalog}.prefix", prefix)
        spark.conf.set(f"spark.sql.catalog.{catalog}.io-impl",
                       "org.apache.iceberg.aws.s3.S3FileIO")
        spark.conf.set(f"spark.sql.catalog.{catalog}.s3.endpoint", s3_endpoint)
        spark.conf.set(f"spark.sql.catalog.{catalog}.s3.path-style-access", "true")
        spark.conf.set(f"spark.sql.catalog.{catalog}.client.region", "us-east-1")
        spark.conf.set(f"spark.sql.catalog.{catalog}.s3.access-key-id", ACCESS_KEY)
        spark.conf.set(f"spark.sql.catalog.{catalog}.s3.secret-access-key", SECRET_KEY)


def show_catalogs(spark):
    """The `SHOW CATALOGS` / `SHOW DATABASES` steps of the sample."""
    print("catalogs and databases", flush=True)
    spark.sql("SHOW CATALOGS").show(truncate=False)
    spark.sql("SHOW DATABASES FROM foo_rest_catalog").show(truncate=False)
    spark.sql("SHOW DATABASES FROM bar_rest_catalog").show(truncate=False)


def write_and_read(spark):
    """Write a row into a table of both catalogs and read them back."""
    print("writing and reading the data", flush=True)
    for catalog, database in (("foo_rest_catalog", FOO_DB), ("bar_rest_catalog", BAR_DB)):
        spark.sql(f"DROP TABLE IF EXISTS {catalog}.{database}.foo_table")
        spark.sql(f"DROP TABLE IF EXISTS {catalog}.{database}.bar_table")
        spark.sql(f"DROP TABLE IF EXISTS {catalog}.{database}.spark_feature_table")
        spark.sql(f"DROP NAMESPACE IF EXISTS {catalog}.{database}")
        spark.sql(f"CREATE NAMESPACE {catalog}.{database}")

    # same schema as the sample: the bar table references the foo table
    spark.sql(f"CREATE TABLE {FOO_TABLE} (id BIGINT, data STRING) USING iceberg")
    spark.sql(f"CREATE TABLE {BAR_TABLE} (id BIGINT, data STRING, foo_id BIGINT) USING iceberg")

    spark.sql(f"INSERT INTO {FOO_TABLE} VALUES (1, 'data1')")
    spark.sql(f"INSERT INTO {FOO_TABLE} VALUES (2, 'data2')")
    spark.sql(f"INSERT INTO {BAR_TABLE} VALUES (10, 'bar_data_10', 1)")

    rows = spark.sql(f"SELECT * FROM {FOO_TABLE} ORDER BY id").collect()
    check(len(rows) == 2 and rows[0]["data"] == "data1" and rows[1]["data"] == "data2",
          "[foo] the rows written into the foo catalog are read back",
          f"got {rows}")
    rows = spark.sql(f"SELECT * FROM {BAR_TABLE}").collect()
    check(len(rows) == 1 and rows[0]["data"] == "bar_data_10",
          "[bar] the row written into the bar catalog is read back",
          f"got {rows}")


def join_across_catalogs(spark):
    """The query of the sample: a join across the two catalogs."""
    print("the join across the two catalogs", flush=True)
    spark.sql(f"SELECT * FROM {BAR_TABLE}").show(truncate=False)
    spark.sql(f"SELECT * FROM {FOO_TABLE}").show(truncate=False)

    joined = spark.sql(
        f"""
        SELECT bar.id AS bar_id, bar.data AS bar_data, bar.foo_id AS foo_id,
               foo.id AS joined_foo_id, foo.data AS joined_foo_data
        FROM {BAR_TABLE} AS bar, {FOO_TABLE} AS foo
        WHERE bar.foo_id = foo.id
        """
    ).collect()

    marker = f"E2E_SPARK_JOIN_ROWS={len(joined)}"
    check(marker == "E2E_SPARK_JOIN_ROWS=1",
          f"the join across the two catalogs returns one row ({marker})",
          f"got {marker}")

    if joined:
        row = joined[0]
        check(row["bar_data"] == "bar_data_10" and row["joined_foo_data"] == "data1",
              "the joined row carries the data of both catalogs",
              f"got {row}")
        print(f"  info - {marker}: id={row['bar_id']}, data={row['bar_data']}, "
              f"foo_id={row['foo_id']}, foo.id={row['joined_foo_id']}, "
              f"foo.data={row['joined_foo_data']}",
              flush=True)


def run_isolation_test(spark):
    """A table of one catalog must not be visible in the other one."""
    print("catalog isolation", flush=True)
    # the table of the foo catalog is not in the bar catalog and the other way round
    exists = spark.catalog.tableExists("bar_rest_catalog.foo.foo_table")
    check(not exists, "the table of the foo catalog is not in the bar catalog",
          f"got exists={exists}")
    exists = spark.catalog.tableExists("foo_rest_catalog.bar.bar_table")
    check(not exists, "the table of the bar catalog is not in the foo catalog",
          f"got exists={exists}")


def feature_table_test(spark):
    """The Iceberg features with a real client: partitions, a changed schema and a
    read as of one of the snapshots.

    The table is partitioned by a bucket and by a column, a column is added to it
    and the table is read as of the snapshot that was taken before that change.
    """
    print("the Iceberg features of the table", flush=True)
    spark.sql(f"DROP TABLE IF EXISTS {FEATURE_TABLE}")
    spark.sql(f"CREATE TABLE {FEATURE_TABLE} (id BIGINT, category STRING, data STRING) "
              "USING iceberg PARTITIONED BY (bucket(16, id), category)")

    spark.sql(f"INSERT INTO {FEATURE_TABLE} VALUES (1, 'books', 'book_1')")
    spark.sql(f"INSERT INTO {FEATURE_TABLE} VALUES (2, 'music', 'music_2')")

    rows = spark.sql(f"SELECT id, category, data FROM {FEATURE_TABLE} ORDER BY id").collect()
    check(len(rows) == 2 and rows[0]["data"] == "book_1" and rows[1]["data"] == "music_2",
          "[foo] the rows of the partitioned table are read back",
          f"got {rows}")

    rows = spark.sql(f"SELECT id FROM {FEATURE_TABLE} WHERE category = 'books'").collect()
    check(len(rows) == 1 and rows[0]["id"] == 1,
          "[foo] the rows of one partition are read back",
          f"got {rows}")

    # the newest snapshot of the table, it is the state before the column is added
    snapshots = spark.sql(
        f"SELECT snapshot_id FROM {FEATURE_TABLE}.snapshots ORDER BY committed_at DESC LIMIT 1"
    ).collect()
    if not check(len(snapshots) == 1,
                 "[foo] the table has a snapshot",
                 f"got {snapshots}"):
        return
    snapshot_id = snapshots[0]["snapshot_id"]

    spark.sql(f"ALTER TABLE {FEATURE_TABLE} ADD COLUMNS (extra STRING)")

    rows = spark.sql(f"SELECT extra FROM {FEATURE_TABLE}").collect()
    check(all(row["extra"] is None for row in rows),
          "[foo] the new column is part of the schema, the old rows have no value",
          f"got {rows}")

    # the snapshot of before the change does not have the new column yet
    old = spark.sql(f"SELECT * FROM {FEATURE_TABLE} VERSION AS OF {snapshot_id}")
    check("extra" not in old.columns,
          "[foo] the table of the older snapshot does not have the new column",
          f"got {old.columns}")
    rows = old.collect()
    check(len(rows) == 2,
          "[foo] the rows of the older snapshot are read back",
          f"got {rows}")


def properties_table_test(spark):
    """The version, the file format and the codec of a table are its properties.

    The client names them and the server stores them, it writes no data file
    itself. This suite writes a table of the version 3, a table in avro and a
    table with the gzip codec, and reads them back. The server side of it is
    checked by e2e/properties_e2e.py, the lightest client reads the files back
    in e2e/duckdb.
    """
    print("the version, the format and the codec of the tables", flush=True)
    for table in (V3_TABLE, AVRO_TABLE, GZIP_TABLE):
        spark.sql(f"DROP TABLE IF EXISTS {table}")
    spark.sql(f"DROP NAMESPACE IF EXISTS {PROPS_DB}")
    spark.sql(f"CREATE NAMESPACE {PROPS_DB}")

    # the version of the table: the client asks for the version 3. The create
    # path of the server stops at the version 3, it accepts this one.
    spark.sql(f"CREATE TABLE {V3_TABLE} (id BIGINT, data STRING) USING iceberg "
              "TBLPROPERTIES ('format-version'='3')")
    spark.sql(f"INSERT INTO {V3_TABLE} VALUES (1, 'v3_1')")
    rows = spark.sql(f"SELECT id, data FROM {V3_TABLE}").collect()
    check(len(rows) == 1 and rows[0]["data"] == "v3_1",
          "[foo] the rows of the table of the version 3 are read back",
          f"got {rows}")

    # the format of the files: the client asks for avro
    spark.sql(f"CREATE TABLE {AVRO_TABLE} (id BIGINT, data STRING) USING iceberg "
              "TBLPROPERTIES ('write.format.default'='avro')")
    spark.sql(f"INSERT INTO {AVRO_TABLE} VALUES (1, 'avro_1')")
    rows = spark.sql(f"SELECT id, data FROM {AVRO_TABLE}").collect()
    check(len(rows) == 1 and rows[0]["data"] == "avro_1",
          "[foo] the rows of the table in avro are read back",
          f"got {rows}")
    formats = spark.sql(f"SELECT DISTINCT file_format FROM {AVRO_TABLE}.files").collect()
    check([row["file_format"] for row in formats] == ["AVRO"],
          "[foo] the data file of the table is in avro",
          f"got {formats}")

    # the codec of the files: the client asks for gzip
    spark.sql(f"CREATE TABLE {GZIP_TABLE} (id BIGINT, data STRING) USING iceberg "
              "TBLPROPERTIES ('write.parquet.compression-codec'='gzip')")
    spark.sql(f"INSERT INTO {GZIP_TABLE} VALUES (1, 'gzip_1')")
    rows = spark.sql(f"SELECT id, data FROM {GZIP_TABLE}").collect()
    check(len(rows) == 1 and rows[0]["data"] == "gzip_1",
          "[foo] the rows of the table with the gzip codec are read back",
          f"got {rows}")


def cleanup(spark):
    print("cleanup", flush=True)
    for catalog, database in (("foo_rest_catalog", FOO_DB), ("bar_rest_catalog", BAR_DB)):
        try:
            spark.sql(f"DROP TABLE IF EXISTS {catalog}.{database}.foo_table")
            spark.sql(f"DROP TABLE IF EXISTS {catalog}.{database}.bar_table")
            spark.sql(f"DROP TABLE IF EXISTS {catalog}.{database}.spark_feature_table")
            spark.sql(f"DROP NAMESPACE IF EXISTS {catalog}.{database}")
        except Exception as err:  # noqa: BLE001 - cleanup must not mask failures
            print(f"  warn - cleanup of '{catalog}' failed: {err}", flush=True)


def main():
    print(f"REST endpoint: {REST_URI}", flush=True)
    spark = SparkSession.builder.appName("iceberg-rest-e2e").getOrCreate()
    spark.sparkContext.setLogLevel("WARN")

    try:
        configure_catalogs(spark)
        show_catalogs(spark)
        write_and_read(spark)
        join_across_catalogs(spark)
        run_isolation_test(spark)
        feature_table_test(spark)
        properties_table_test(spark)
    finally:
        cleanup(spark)
        spark.stop()

    print("", flush=True)
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} check(s) failed", flush=True)
        for failure in FAILURES:
            print(f"  - {failure}", flush=True)
        return 1
    print("PASSED: all Spark end-to-end checks succeeded", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
