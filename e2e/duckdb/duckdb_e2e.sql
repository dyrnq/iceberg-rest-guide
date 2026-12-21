-- The DuckDB end-to-end test for the Gravitino Iceberg REST server (multi
-- catalog).
--
-- DuckDB is an in process engine, it reads and writes the Iceberg tables of
-- the REST catalog with its own extension. It is the lightest of the clients
-- of the test: a single binary, no cluster.
--
-- The catalog of a table is selected by the name of the attach, the object
-- store of a catalog by the settings of the client, both are in the prelude.
--
-- The markers in the results are asserted by e2e/run.sh.

-- the two catalogs of the stack are attached
SELECT CONCAT('E2E_DUCKDB_CATALOGS=', CAST(COUNT(*) AS VARCHAR)) AS catalogs
FROM duckdb_databases() WHERE type = 'iceberg';

-- the namespace of a catalog, the location of it is derived by the server
CREATE SCHEMA IF NOT EXISTS foo.ddb_foo;
CREATE SCHEMA IF NOT EXISTS bar.ddb_bar;

-- DuckDB has no CREATE OR REPLACE, the tables of a previous run are dropped
DROP TABLE IF EXISTS foo.ddb_foo.ddb_table;
DROP TABLE IF EXISTS foo.ddb_foo.ddb_part;
DROP TABLE IF EXISTS bar.ddb_bar.ddb_table;

-- a table in the foo catalog
CREATE TABLE foo.ddb_foo.ddb_table (id BIGINT, data VARCHAR);
INSERT INTO foo.ddb_foo.ddb_table VALUES (1, 'foo-1'), (2, 'foo-2');

-- a table in the bar catalog: its object store is reached with the secret of
-- the prelude
CREATE TABLE bar.ddb_bar.ddb_table (id BIGINT, data VARCHAR);
INSERT INTO bar.ddb_bar.ddb_table VALUES (1, 'bar-1'), (3, 'bar-3');

-- the rows of both tables
SELECT * FROM foo.ddb_foo.ddb_table;
SELECT * FROM bar.ddb_bar.ddb_table;

-- the join across the two catalogs: the tables are read from two object
-- stores
SELECT CONCAT('E2E_DUCKDB_JOIN_ROWS=', CAST(COUNT(*) AS VARCHAR)) AS joined_rows
FROM foo.ddb_foo.ddb_table AS foo_table
JOIN bar.ddb_bar.ddb_table AS bar_table ON foo_table.id = bar_table.id;

-- the rows of the join
SELECT foo_table.data AS foo_data, bar_table.data AS bar_data
FROM foo.ddb_foo.ddb_table AS foo_table
JOIN bar.ddb_bar.ddb_table AS bar_table ON foo_table.id = bar_table.id;

-- a partitioned table: the partition spec is part of the metadata of the table
CREATE TABLE foo.ddb_foo.ddb_part (id BIGINT, category VARCHAR, data VARCHAR)
PARTITIONED BY (category);
INSERT INTO foo.ddb_foo.ddb_part
VALUES (1, 'books', 'book_1'), (2, 'books', 'book_2'), (3, 'music', 'music_3');

-- only the rows of the partition are read
SELECT CONCAT('E2E_DUCKDB_PARTITION_ROWS=', CAST(COUNT(*) AS VARCHAR)) AS partition_rows
FROM foo.ddb_foo.ddb_part WHERE category = 'books';

-- the rows of the partition
SELECT id, data FROM foo.ddb_foo.ddb_part WHERE category = 'books' ORDER BY id;

-- the update of a table: the writer of DuckDB is copy on write, the update
-- writes new files and the snapshot of the table before it stays
UPDATE foo.ddb_foo.ddb_part SET data = 'updated' WHERE id = 1;

SELECT CONCAT('E2E_DUCKDB_SNAPSHOTS=', CAST(COUNT(*) AS VARCHAR)) AS snapshots
FROM iceberg_snapshots('foo.ddb_foo.ddb_part');

-- the id of the snapshot before the update: the second run of the suite reads
-- the table at it, that is the time travel
SELECT CONCAT('E2E_DUCKDB_SNAPSHOT=', CAST(snapshot_id AS VARCHAR)) AS snapshot
FROM iceberg_snapshots('foo.ddb_foo.ddb_part')
ORDER BY sequence_number LIMIT 1;

-- the namespace of the bar catalog is not in the foo catalog
SELECT CONCAT('E2E_DUCKDB_LEAKED_TABLES=', CAST(COUNT(*) AS VARCHAR)) AS leaked_tables
FROM duckdb_tables() WHERE database_name = 'foo' AND schema_name = 'ddb_bar';
