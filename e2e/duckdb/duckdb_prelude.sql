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

-- The object stores of the two catalogs. The settings of the S3 of DuckDB are
-- deprecated in 2.0, a secret is the way to go: the keys of a secret are not
-- the settings of the client and a secret can be scoped to a path.
--
-- The endpoint is the host and the port without a scheme, DuckDB builds the
-- URL of the request out of it. The URL style is 'path': with the default
-- ('vhost') the bucket goes into the host of the request and the object store
-- does not find it.
--
-- The two catalogs have an object store of their own and they share the
-- prefix 's3://warehouse/', the namespaces of a catalog are the directories
-- below it. The scope of the secret of the bar catalog is the more specific
-- one, it wins over the scope of the foo catalog for the paths of bar.
CREATE TEMPORARY SECRET foo_s3 (TYPE s3,
                                KEY_ID '${S3_ACCESS_KEY_ID}',
                                SECRET '${S3_SECRET_ACCESS_KEY}',
                                ENDPOINT '${FOO_S3_HOST}',
                                USE_SSL false,
                                URL_STYLE 'path',
                                REGION 'us-east-1',
                                SCOPE 's3://warehouse/');

-- The bar catalog has its own object store.
CREATE TEMPORARY SECRET bar_s3 (TYPE s3,
                                KEY_ID '${S3_ACCESS_KEY_ID}',
                                SECRET '${S3_SECRET_ACCESS_KEY}',
                                ENDPOINT '${BAR_S3_HOST}',
                                USE_SSL false,
                                URL_STYLE 'path',
                                REGION 'us-east-1',
                                SCOPE 's3://warehouse/ddb_bar/');

-- The catalog of the server is selected by the name of the attach: it is the
-- warehouse of the client, the server answers with the prefix of the catalog.
ATTACH 'foo' AS foo (TYPE ICEBERG, URI '${REST_URI}',
                     AUTHORIZATION_TYPE 'none', ACCESS_DELEGATION_MODE 'none');
ATTACH 'bar' AS bar (TYPE ICEBERG, URI '${REST_URI}',
                     AUTHORIZATION_TYPE 'none', ACCESS_DELEGATION_MODE 'none');
