-- The fifth run of the DuckDB suite: the codec of the file the Spark client
-- wrote.
--
-- The Spark client wrote the table with the property
-- 'write.parquet.compression-codec' = 'gzip'. The footer of the parquet file
-- names the compression of its column chunks, that is the proof that the codec
-- of the table is the codec of the file.
--
-- The path of the file is the one of the table: the namespace has no catalog
-- in it, the table of the Spark suite is in the warehouse of the foo catalog.
--
-- The marker in the results is asserted by e2e/run.sh.

SELECT DISTINCT CONCAT('E2E_DUCKDB_CODEC=', compression) AS codec
FROM parquet_metadata('s3://warehouse/spark_props/spark_gzip_table/data/*.parquet');
