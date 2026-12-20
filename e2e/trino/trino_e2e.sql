-- Trino end-to-end test for the Gravitino Iceberg REST server (multi catalog).
--
-- Trino is a federated engine: it queries the two catalogs of the stack with
-- one query, the join below crosses the catalog border. The tables are the
-- ones the Flink suite writes, so the Trino test runs after it.
--
-- The name of a catalog in Trino is the name of its properties file (foo /
-- bar), the name of the namespace is the name of the database in the catalog
-- (foo / bar), so the full name of a table is foo.foo.foo_table.
--
-- The markers in the results are asserted by e2e/run.sh.

-- the data of both tables, the join across the two catalogs is below
SELECT * FROM bar.bar.bar_table;
SELECT * FROM foo.foo.foo_table;

-- the multi catalog query: a join across the two catalogs
SELECT CONCAT('E2E_TRINO_JOIN_ROWS=', CAST(COUNT(*) AS VARCHAR)) AS joined_rows,
       MAX(bar.data) AS joined_bar_data,
       MAX(foo.data) AS joined_foo_data
FROM bar.bar.bar_table AS bar
JOIN foo.foo.foo_table AS foo ON bar.foo_id = foo.id;

-- the rows of the join, the query above only counts them
SELECT bar.data AS bar_data, foo.data AS foo_data
FROM bar.bar.bar_table AS bar
JOIN foo.foo.foo_table AS foo ON bar.foo_id = foo.id;

-- the table of the bar catalog is not in the foo catalog
SELECT CONCAT('E2E_TRINO_LEAKED_TABLES=', CAST(COUNT(*) AS VARCHAR)) AS leaked_tables
FROM foo.information_schema.tables WHERE table_name = 'bar_table';

-- Trino writes into the catalog as well. The server does not derive the
-- location of a namespace, it has to be given.
CREATE SCHEMA IF NOT EXISTS foo.trino_ns WITH (location = 's3://warehouse/trino_ns/');
DROP TABLE IF EXISTS foo.trino_ns.trino_table;

-- a partitioned table: the partition spec is part of the table metadata, only
-- the rows of the partition are read
CREATE TABLE foo.trino_ns.trino_table (id BIGINT, category VARCHAR, data VARCHAR)
WITH (format = 'PARQUET', partitioning = ARRAY['category']);
INSERT INTO foo.trino_ns.trino_table VALUES
  (1, 'books', 'book_1'), (2, 'books', 'book_2'), (3, 'music', 'music_3');

SELECT CONCAT('E2E_TRINO_PARTITION_ROWS=', CAST(COUNT(*) AS VARCHAR)) AS partition_rows,
       MAX(data) AS partition_data
FROM foo.trino_ns.trino_table WHERE category = 'books';

SELECT CONCAT('E2E_TRINO_WRITE_ROWS=', CAST(COUNT(*) AS VARCHAR)) AS written_rows,
       MAX(data) AS written_data
FROM foo.trino_ns.trino_table;

-- the rows that Trino wrote
SELECT * FROM foo.trino_ns.trino_table;
