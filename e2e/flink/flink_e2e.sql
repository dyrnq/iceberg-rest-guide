-- Flink end-to-end test for the Gravitino Iceberg REST server (multi catalog).
--
-- Ported from flink-coding/src/main/scala/sample/IcebergRestCatalogMultiSupport.scala:
-- two Iceberg REST catalogs (foo / bar) on one REST server, tables in both of them
-- and a query that joins across the two catalogs.
--
-- The catalog is selected with the 'prefix' option here (the way the Flink sample
-- does it), the Spark test joins the tables of this job.

CREATE CATALOG foo_rest_catalog WITH (
  'type' = 'iceberg',
  'catalog-type' = 'rest',
  'uri' = 'http://gravitino-iceberg-rest:9001/iceberg',
  'prefix' = 'foo',
  'io-impl' = 'org.apache.iceberg.aws.s3.S3FileIO',
  's3.endpoint' = 'http://foo-silo:9000',
  's3.path-style-access' = 'true',
  'client.region' = 'us-east-1',
  's3.access-key-id' = '${S3_ACCESS_KEY_ID}',
  's3.secret-access-key' = '${S3_SECRET_ACCESS_KEY}'
);

CREATE CATALOG bar_rest_catalog WITH (
  'type' = 'iceberg',
  'catalog-type' = 'rest',
  'uri' = 'http://gravitino-iceberg-rest:9001/iceberg',
  'prefix' = 'bar',
  'io-impl' = 'org.apache.iceberg.aws.s3.S3FileIO',
  's3.endpoint' = 'http://bar-silo:9000',
  's3.path-style-access' = 'true',
  'client.region' = 'us-east-1',
  's3.access-key-id' = '${S3_ACCESS_KEY_ID}',
  's3.secret-access-key' = '${S3_SECRET_ACCESS_KEY}'
);

-- the same databases and tables as the sample, they are dropped first so that a
-- run always starts with an empty table
DROP TABLE IF EXISTS foo_rest_catalog.foo.foo_table;
DROP TABLE IF EXISTS foo_rest_catalog.foo.bar_table;
DROP TABLE IF EXISTS bar_rest_catalog.bar.foo_table;
DROP TABLE IF EXISTS bar_rest_catalog.bar.bar_table;
DROP DATABASE IF EXISTS foo_rest_catalog.foo;
DROP DATABASE IF EXISTS bar_rest_catalog.bar;

CREATE DATABASE foo_rest_catalog.foo;
CREATE DATABASE bar_rest_catalog.bar;

-- a partitioned table, it has its own database: the Spark test drops the database
-- 'foo' and creates it again
DROP TABLE IF EXISTS foo_rest_catalog.foo_feature.flink_feature_table;
DROP DATABASE IF EXISTS foo_rest_catalog.foo_feature;
CREATE DATABASE foo_rest_catalog.foo_feature;

CREATE TABLE foo_rest_catalog.foo.foo_table (
  id INT NOT NULL PRIMARY KEY NOT ENFORCED,
  data STRING
);

CREATE TABLE bar_rest_catalog.bar.bar_table (
  id INT NOT NULL PRIMARY KEY NOT ENFORCED,
  data STRING,
  foo_id INT
);

INSERT INTO foo_rest_catalog.foo.foo_table (id, data) VALUES (1, 'data1');
INSERT INTO foo_rest_catalog.foo.foo_table (id, data) VALUES (2, 'data2');
INSERT INTO bar_rest_catalog.bar.bar_table (id, data, foo_id) VALUES (10, 'bar_data_10', 1);

-- a partitioned table: the partition spec is part of the table metadata, the
-- rows of a partition are read back from it
CREATE TABLE foo_rest_catalog.foo_feature.flink_feature_table (
  id INT,
  category STRING,
  data STRING
) PARTITIONED BY (category);

INSERT INTO foo_rest_catalog.foo_feature.flink_feature_table (id, category, data) VALUES
  (1, 'books', 'book_1'),
  (2, 'books', 'book_2'),
  (3, 'music', 'music_3');

SELECT * FROM foo_rest_catalog.foo_feature.flink_feature_table WHERE category = 'books';

-- the data of both tables, like the sample shows them
SELECT * FROM bar_rest_catalog.bar.bar_table;
SELECT * FROM foo_rest_catalog.foo.foo_table;

-- the multi catalog query: a join across the two catalogs.
-- The marker in the result is asserted by e2e/run.sh.
SELECT CONCAT('E2E_JOIN_ROWS=', CAST(COUNT(*) AS STRING)) AS joined_rows,
       MAX(bar.data) AS joined_bar_data,
       MAX(foo.data) AS joined_foo_data
FROM
  bar_rest_catalog.bar.bar_table AS bar,
  foo_rest_catalog.foo.foo_table AS foo
WHERE bar.foo_id = foo.id;
