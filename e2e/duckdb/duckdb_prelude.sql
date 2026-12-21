-- The header of the DuckDB suite: the extensions of the client, the object
-- store of the foo catalog and the two catalogs of the stack.
--
-- It is prepended to the script of a run, see duckdb_test in e2e/run.sh.

.mode list

-- The Iceberg extension of DuckDB needs the Avro extension, neither of them is
-- in the image, they are fetched into the cache of the run.
INSTALL avro;
INSTALL iceberg;
INSTALL httpfs;
LOAD iceberg;
LOAD httpfs;

-- The object store of the foo catalog. The settings are global and they are
-- deprecated in DuckDB 2.0, the Iceberg extension reads them anyway: a secret
-- with an endpoint is not used by it, the request would go to AWS.
--
-- The endpoint is the host and the port without a scheme, DuckDB builds the
-- URL of the request out of it.
SET s3_access_key_id = '${S3_ACCESS_KEY_ID}';
SET s3_secret_access_key = '${S3_SECRET_ACCESS_KEY}';
SET s3_region = 'us-east-1';
SET s3_url_style = 'path';
SET s3_use_ssl = false;
SET s3_endpoint = '${FOO_S3_HOST}';

-- The bar catalog has its own object store. The settings above are global, so
-- the second store is reached with a secret that is scoped to the path of its
-- namespace: the most specific scope wins over the global settings.
CREATE SECRET (TYPE s3,
               KEY_ID '${S3_ACCESS_KEY_ID}',
               SECRET '${S3_SECRET_ACCESS_KEY}',
               ENDPOINT '${BAR_S3_HOST}',
               USE_SSL false,
               REGION 'us-east-1',
               SCOPE 's3://warehouse/ddb_bar/');

-- The catalog of the server is selected by the name of the attach: it is the
-- warehouse of the client, the server answers with the prefix of the catalog.
ATTACH 'foo' AS foo (TYPE ICEBERG, URI '${REST_URI}',
                     AUTHORIZATION_TYPE 'none', ACCESS_DELEGATION_MODE 'none');
ATTACH 'bar' AS bar (TYPE ICEBERG, URI '${REST_URI}',
                     AUTHORIZATION_TYPE 'none', ACCESS_DELEGATION_MODE 'none');
