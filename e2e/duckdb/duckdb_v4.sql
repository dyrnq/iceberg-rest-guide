-- The third run of the DuckDB suite: the table of the version 4.
--
-- The properties suite upgraded the table with the commit endpoint, the create
-- path of the server would have refused it. The extension of DuckDB stops at
-- the version 3, so the run has to fail. The message of the client is asserted
-- by e2e/run.sh.

SELECT COUNT(*) FROM foo.e2e_prop.e2e_prop_v4;
