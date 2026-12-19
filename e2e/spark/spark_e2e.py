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
        spark.sql(f"DROP NAMESPACE IF EXISTS {catalog}.{database}")
        spark.sql(f"CREATE NAMESPACE {catalog}.{database}")

    # same schema as the sample: the bar table references the foo table
    spark.sql(f"CREATE TABLE {FOO_TABLE} (id BIGINT, data STRING) USING iceberg")
    spark.sql(f"CREATE TABLE {BAR_TABLE} (id BIGINT, data STRING, foo_id BIGINT) USING iceberg")

    spark.sql(f"INSERT INTO {FOO_TABLE} VALUES (1, 'data1')")
    spark.sql(f"INSERT INTO {FOO_TABLE} VALUES (2, 'data2')")
    spark.sql(f"INSERT INTO {BAR_TABLE} VALUES (10, 'bar_data_10', 1)")

    rows = spark.sql(f"SELECT * FROM {FOO_TABLE}").collect()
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
        SELECT CONCAT('E2E_SPARK_JOIN_ROWS=', CAST(COUNT(*) AS STRING)) AS marker,
               bar.id AS bar_id, bar.data AS bar_data, bar.foo_id AS foo_id,
               foo.id AS joined_foo_id, foo.data AS joined_foo_data
        FROM {BAR_TABLE} AS bar, {FOO_TABLE} AS foo
        WHERE bar.foo_id = foo.id
        """
    ).collect()

    value = joined[0]["marker"] if joined else "<no row>"
    check(value == "E2E_SPARK_JOIN_ROWS=1",
          f"the join across the two catalogs returns one row ({value})",
          f"got {value}")

    if joined:
        row = joined[0]
        check(row["bar_data"] == "bar_data_10" and row["joined_foo_data"] == "data1",
              "the joined row carries the data of both catalogs",
              f"got {row}")
        print(f"  info - the joined row: id={row['bar_id']}, "
              f"data={row['bar_data']}, foo_id={row['foo_id']}, "
              f"foo.id={row['joined_foo_id']}, foo.data={row['joined_foo_data']}",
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


def cleanup(spark):
    print("cleanup", flush=True)
    for catalog, database in (("foo_rest_catalog", FOO_DB), ("bar_rest_catalog", BAR_DB)):
        try:
            spark.sql(f"DROP TABLE IF EXISTS {catalog}.{database}.foo_table")
            spark.sql(f"DROP TABLE IF EXISTS {catalog}.{database}.bar_table")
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
