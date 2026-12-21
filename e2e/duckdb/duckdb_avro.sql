-- The fourth run of the DuckDB suite: the table in avro.
--
-- The Spark client wrote it with the property 'write.format.default' = 'avro'.
-- The extension of DuckDB reads parquet and nothing else, so the run has to
-- fail. The rows are read and not counted: the number of the rows is in the
-- manifest of the table, a query that only counts them does not read the data
-- files and it succeeds.
--
-- The message of the client is asserted by e2e/run.sh.

SELECT id, data FROM foo.spark_props.spark_avro_table;
