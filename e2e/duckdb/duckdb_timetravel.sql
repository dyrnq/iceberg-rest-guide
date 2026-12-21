-- The second run of the DuckDB suite: the table is read at the snapshot it had
-- before the update, the id of the snapshot comes from the first run.
--
-- The markers in the results are asserted by e2e/run.sh.

-- the rows of the table before the update
SELECT CONCAT('E2E_DUCKDB_TIMETRAVEL_ROWS=', CAST(COUNT(*) AS VARCHAR)) AS rows
FROM foo.ddb_foo.ddb_part AT (VERSION => ${SNAPSHOT_ID});

-- the row that the update changed is the one of the old snapshot
SELECT id, data FROM foo.ddb_foo.ddb_part AT (VERSION => ${SNAPSHOT_ID}) ORDER BY id;

-- the current table holds the new value
SELECT CONCAT('E2E_DUCKDB_CURRENT_ROWS=', CAST(COUNT(*) AS VARCHAR)) AS rows
FROM foo.ddb_foo.ddb_part WHERE data = 'updated';
