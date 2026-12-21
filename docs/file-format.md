# the file format and the codec of the tables

The format of the data files and the compression codec are **table properties**, like the format
version: the client decides them, the server stores them and validates nothing.

[the README](../README.md) — the paths of this page are relative to the root of the repository.

## the format and the codec are properties

| the property | what it is |
| --- | --- |
| `write.format.default` | the format of the data files: `parquet` (the default), `avro`, `orc` |
| `write.parquet.compression-codec` | the codec of the parquet files: `zstd` (the default), `snappy`, `gzip` |

They travel in the `properties` of the create table request, the server stores them verbatim in the
metadata of the table and hands them back to every client that loads the table. The server writes
**no data file**: the client writes the data files, the manifest files and the manifest list, the
server writes the metadata file that points at the manifest list. The format of the data is
therefore decided by the client, and it is the client that has to be able to read it again.

## what the server does with them

| the properties of the request | the answer |
| --- | --- |
| no properties | the table gets `write.parquet.compression-codec: zstd`, the default of Iceberg |
| `"write.format.default": "avro"` | the table gets it, and the default codec on top of it |
| `"write.parquet.compression-codec": "snappy"` | the table gets it, and no default codec |
| `"write.format.default": "banana"` | **200**, the table is created with `banana` in it |

The server does not check the values, `banana` is a format as far as it is concerned. The failure
comes later, in the client that writes the table: Spark refuses the write with `Invalid file
format: banana`, the table itself is registered and can be read, it is empty.

## the files in the object store

The choice of the client shows up in the object store:

| the table | the data file | the codec of the parquet file |
| --- | --- | --- |
| `write.format.default=avro`, written by Trino | `trino_avro/data/20261221_042129_00003_92kf9-….avro` | |
| `write.parquet.compression-codec=gzip`, written by Spark | `codec_gzip_spark/data/00000-3-43067493-….parquet` | `GZIP` |
| `write.parquet.compression-codec=snappy`, written by Flink | `flink_snappy/data/00000-0-02cff918-….parquet` | `SNAPPY` |
| nothing, written by DuckDB | `ddb_table/data/01a296d2-….parquet` | `ZSTD` |

The codec of the parquet files was read with the `parquet_metadata()` function of DuckDB, it names
the compression of the column chunks of the file.

## the four clients and the format

| client | the format it writes | the format it reads |
| --- | --- | --- |
| Flink 2.3 | the property of the table | parquet, avro |
| Spark 4.1 | the property of the table | parquet, avro |
| Trino 484 | the property of the table | parquet, avro |
| DuckDB 2.0.1 | parquet, it knows no other format | **parquet only** |

DuckDB is the one that breaks: its Iceberg extension reads parquet and nothing else, a table in
avro answers `File format 'AVRO' not supported, only supports 'parquet' currently`. The other three
read the table of the format their neighbour wrote. The refusal of DuckDB comes when the data
files are read: a query that only counts the rows is answered out of the manifest of the table,
`SELECT COUNT(*)` works on a table in avro, `SELECT *` does not.

The property is the same for the version of the table, the format of the files of a table and the
version of a table travel the same way: [the format version of the
tables](format-version.md) has the details.

## the end-to-end test

`e2e/properties_e2e.py` checks the properties over the REST protocol: the server stores the
format and the codec as they are, it adds the default codec of Iceberg when the client says
nothing about it and it accepts a format it does not know.

`e2e/spark/spark_e2e.py` writes a table in avro and a table with the gzip codec with the Spark
client and reads them back, the property suite checks that the server stored the properties of
them. The DuckDB suite reads the file with the gzip codec, the footer of the parquet file names
the compression of its column chunks, and it refuses the table in avro: its extension reads
parquet and nothing else.
