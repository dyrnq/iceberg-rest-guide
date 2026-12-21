#!/usr/bin/env python3
"""End-to-end checks for the properties of a table: the version, the file format
and the compression codec.

The server takes the properties of a table as data and not as a policy:

  * the version of a table is checked on the create path, it has to be between 1
    and 3 there, the commit path does not check it at all,
  * the file format and the compression codec are stored as they are, the server
    does not look at their values.

The suite creates its tables over the REST protocol, it needs no data and no
client. It runs after the Spark suite: it checks the tables the Spark client
wrote, a table of the version 3, a table in avro and a table with the gzip
codec.

The table of the version 4 is left behind on purpose: the DuckDB suite reads it
and checks that the extension of the client refuses it.

Usage:  python3 e2e/properties_e2e.py
Env:    REST_URI (default http://localhost:29001/iceberg)
"""

import json
import os
import sys
import urllib.error
import urllib.request

REST_URI = os.environ.get("REST_URI", "http://localhost:29001/iceberg").rstrip("/")
CATALOGS = ("foo", "bar")
# the namespace of this suite, it holds the tables it creates
NAMESPACE = "e2e_prop"
# the table of the version on the create path, it is created again for every
# version that is tried
VERSION_TABLE = "e2e_prop_ver_{catalog}"
# the table of the format and of the codec
FORMAT_TABLE = "e2e_prop_fmt_{catalog}"
# the table of the commit path: it is upgraded to the version 4 and left behind,
# the DuckDB suite reads it
V4_TABLE = "e2e_prop_v4"
# the tables of the Spark suite: the client decides the version, the format and
# the codec of a table
SPARK_NAMESPACE = "spark_props"
SPARK_TABLES = {
    "version": "spark_v3_table",
    "format": "spark_avro_table",
    "codec": "spark_gzip_table",
}

FAILURES = []


def check(ok, message, detail=""):
    if ok:
        print(f"  ok   - {message}")
    else:
        print(f"  FAIL - {message}" + (f" ({detail})" if detail else ""))
        FAILURES.append(message)
    return ok


def request(method, path, body=None):
    """Perform an Iceberg REST call, returning (status_code, parsed_body)."""
    url = REST_URI + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as err:
        raw = err.read()
        try:
            payload = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            payload = {"raw": raw.decode("utf-8", errors="replace")}
        return err.code, payload


def describe(payload):
    """A short description of an answer, the error message of the server."""
    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, dict):
            return f"{error.get('type')}: {error.get('message')}"
    return str(payload)


def version_of(payload):
    """The format version out of the metadata of an answer."""
    return (payload or {}).get("metadata", {}).get("format-version")


def properties_of(payload):
    """The properties of the table out of the metadata of an answer."""
    return (payload or {}).get("metadata", {}).get("properties", {})


def table_request(name, properties=None):
    """The create request of a table with the given properties."""
    return {
        "name": name,
        "schema": {
            "type": "struct",
            "fields": [
                {"id": 1, "name": "id", "required": False, "type": "long"},
                {"id": 2, "name": "data", "required": False, "type": "string"},
            ],
        },
        "partition-spec": {"spec-id": 0, "fields": []},
        "properties": properties or {},
        "stage-create": False,
    }


def create_namespace(catalog):
    """The namespace of this suite, it is created once and dropped by the cleanup."""
    status, payload = request("POST", f"/v1/{catalog}/namespaces", {"namespace": [NAMESPACE]})
    return check(status in (200, 409),
                 f"[{catalog}] create namespace '{NAMESPACE}'",
                 f"got {status} {describe(payload)}")


def create_table(catalog, table, properties=None):
    """Create a table, the one of a previous run is dropped first."""
    request("DELETE", f"/v1/{catalog}/namespaces/{NAMESPACE}/tables/{table}?purgeRequested=true")
    status, payload = request(
        "POST", f"/v1/{catalog}/namespaces/{NAMESPACE}/tables",
        table_request(table, properties))
    return status, payload


def load_table(catalog, namespace, table):
    status, payload = request("GET", f"/v1/{catalog}/namespaces/{namespace}/tables/{table}")
    return status, payload


def test_version_on_create():
    """The create path checks the version: it has to be between 1 and 3.

    The limit is the one of Gravitino (MAX_FORMAT_VERSION = 3), it is lower than
    the limit of the Iceberg runtime of the server. The default of the server is
    the default of Iceberg, the version 2.
    """
    print("the version on the create path")
    catalog = "foo"
    table = VERSION_TABLE.format(catalog=catalog)
    create_namespace(catalog)

    # no property: the server decides, the default is 2
    status, payload = create_table(catalog, table)
    if check(status == 200,
             f"[{catalog}] create '{table}' without a version",
             f"got {status} {describe(payload)}"):
        check(version_of(payload) == 2,
              f"[{catalog}] the default version of the server is 2",
              f"got {version_of(payload)}")

    # the version the client names is the version of the table
    for version in ("1", "2", "3"):
        status, payload = create_table(catalog, table, {"format-version": version})
        if not check(status == 200,
                     f"[{catalog}] create '{table}' with the version {version}",
                     f"got {status} {describe(payload)}"):
            continue
        check(version_of(payload) == int(version),
              f"[{catalog}] the table is a table of the version {version}",
              f"got {version_of(payload)}")

    # the version 4 is refused
    status, payload = create_table(catalog, table, {"format-version": "4"})
    check(status == 400,
          f"[{catalog}] create '{table}' with the version 4 is refused",
          f"got {status} {describe(payload)}")
    check("must be between 1 and 3" in describe(payload),
          f"[{catalog}] the answer names the limit of the server",
          f"got {describe(payload)}")

    # a version that is not a number is refused
    status, payload = create_table(catalog, table, {"format-version": "x"})
    check(status == 400,
          f"[{catalog}] create '{table}' with the version 'x' is refused",
          f"got {status} {describe(payload)}")
    check("must be an integer" in describe(payload),
          f"[{catalog}] the answer names the type of the version",
          f"got {describe(payload)}")


def test_version_on_commit():
    """The commit path does not check the version: a client goes past the limit.

    The `upgrade-format-version` update takes the version it is given, so a
    client can end up with a table of the version 4 although it cannot create
    one. The table is left behind, the DuckDB suite reads it.
    """
    print("the version on the commit path")
    catalog = "foo"
    create_namespace(catalog)

    status, payload = create_table(catalog, V4_TABLE)
    if not check(status == 200,
                 f"[{catalog}] create '{V4_TABLE}'",
                 f"got {status} {describe(payload)}"):
        return

    table_uuid = payload.get("metadata", {}).get("table-uuid")
    for version in (3, 4):
        body = {
            "identifier": {"namespace": [NAMESPACE], "name": V4_TABLE},
            "requirements": [{"type": "assert-table-uuid", "uuid": table_uuid}],
            "updates": [{"action": "upgrade-format-version", "format-version": version}],
        }
        status, payload = request(
            "POST", f"/v1/{catalog}/namespaces/{NAMESPACE}/tables/{V4_TABLE}", body)
        if not check(status == 200,
                     f"[{catalog}] upgrade '{V4_TABLE}' to the version {version}",
                     f"got {status} {describe(payload)}"):
            continue
        check(version_of(payload) == version,
              f"[{catalog}] the table is a table of the version {version}",
              f"got {version_of(payload)}")

    # the table of the version 4 is in the catalog, the DuckDB suite reads it
    status, payload = load_table(catalog, NAMESPACE, V4_TABLE)
    check(status == 200 and version_of(payload) == 4,
          f"[{catalog}] the table of the version 4 is in the catalog",
          f"got {status} {version_of(payload)}")


def test_format_and_codec():
    """The format and the codec are stored as they are, the server checks nothing.

    The server writes no data file, the client does. The format and the codec
    of the files are therefore properties of the table, the server stores them
    as they are and adds the default codec of Iceberg when the client says
    nothing about it.
    """
    print("the format and the codec")
    for catalog in CATALOGS:
        table = FORMAT_TABLE.format(catalog=catalog)
        create_namespace(catalog)

        # no properties: the server adds the default codec of Iceberg
        status, payload = create_table(catalog, table)
        if not check(status == 200,
                     f"[{catalog}] create '{table}' without properties",
                     f"got {status} {describe(payload)}"):
            continue
        properties = properties_of(payload)
        check(properties.get("write.parquet.compression-codec") == "zstd",
              f"[{catalog}] the server adds the default codec of Iceberg",
              f"got {properties}")
        check("write.format.default" not in properties,
              f"[{catalog}] the server does not name a format",
              f"got {properties}")

        # the format of the request is stored as it is, the default codec on top
        status, payload = create_table(catalog, table, {"write.format.default": "avro"})
        if not check(status == 200,
                     f"[{catalog}] create '{table}' in avro",
                     f"got {status} {describe(payload)}"):
            continue
        properties = properties_of(payload)
        check(properties.get("write.format.default") == "avro",
              f"[{catalog}] the table is a table in avro",
              f"got {properties}")
        check(properties.get("write.parquet.compression-codec") == "zstd",
              f"[{catalog}] the default codec is on top of the format",
              f"got {properties}")

        # the codec of the request is stored as it is, no default codec on top
        status, payload = create_table(
            catalog, table, {"write.parquet.compression-codec": "snappy"})
        if not check(status == 200,
                     f"[{catalog}] create '{table}' with the codec snappy",
                     f"got {status} {describe(payload)}"):
            continue
        properties = properties_of(payload)
        check(properties.get("write.parquet.compression-codec") == "snappy",
              f"[{catalog}] the table is a table with the codec snappy",
              f"got {properties}")
        check("write.format.default" not in properties,
              f"[{catalog}] the server does not name a format",
              f"got {properties}")

        # a format the server does not know is stored as it is
        status, payload = create_table(catalog, table, {"write.format.default": "banana"})
        if not check(status == 200,
                     f"[{catalog}] create '{table}' with the format banana",
                     f"got {status} {describe(payload)}"):
            continue
        check(properties_of(payload).get("write.format.default") == "banana",
              f"[{catalog}] the table is a table in banana",
              f"got {properties_of(payload)}")


def test_the_tables_of_the_spark_client():
    """The tables the Spark client wrote carry the version and the format it named.

    The client decides, the server stores: the metadata of the tables of the
    Spark suite carries the version 3, the format avro and the codec gzip.
    """
    print("the tables of the Spark client")
    catalog = "foo"

    status, payload = load_table(catalog, SPARK_NAMESPACE, SPARK_TABLES["version"])
    if status == 404:
        print(f"  skip - the tables of the Spark suite are not there")
        return
    if not check(status == 200,
                 f"[{catalog}] load the table '{SPARK_TABLES['version']}' of the Spark suite",
                 f"got {status} {describe(payload)}"):
        return
    check(version_of(payload) == 3,
          f"[{catalog}] the table of the Spark client is a table of the version 3",
          f"got {version_of(payload)}")

    status, payload = load_table(catalog, SPARK_NAMESPACE, SPARK_TABLES["format"])
    if not check(status == 200,
                 f"[{catalog}] load the table '{SPARK_TABLES['format']}' of the Spark suite",
                 f"got {status} {describe(payload)}"):
        return
    check(properties_of(payload).get("write.format.default") == "avro",
          f"[{catalog}] the table of the Spark client is a table in avro",
          f"got {properties_of(payload)}")

    status, payload = load_table(catalog, SPARK_NAMESPACE, SPARK_TABLES["codec"])
    if not check(status == 200,
                 f"[{catalog}] load the table '{SPARK_TABLES['codec']}' of the Spark suite",
                 f"got {status} {describe(payload)}"):
        return
    check(properties_of(payload).get("write.parquet.compression-codec") == "gzip",
          f"[{catalog}] the table of the Spark client is a table with the codec gzip",
          f"got {properties_of(payload)}")


def cleanup():
    """Drop what the test created, so the script can be run repeatedly.

    The table of the version 4 stays: the DuckDB suite reads it.
    """
    print("cleanup")
    for catalog in CATALOGS:
        table = VERSION_TABLE.format(catalog=catalog)
        status, _ = request(
            "DELETE",
            f"/v1/{catalog}/namespaces/{NAMESPACE}/tables/{table}?purgeRequested=true")
        check(status in (200, 204, 404),
              f"[{catalog}] drop the table '{table}'",
              f"got {status}")

        table = FORMAT_TABLE.format(catalog=catalog)
        status, _ = request(
            "DELETE",
            f"/v1/{catalog}/namespaces/{NAMESPACE}/tables/{table}?purgeRequested=true")
        check(status in (200, 204, 404),
              f"[{catalog}] drop the table '{table}'",
              f"got {status}")


def main():
    print(f"REST endpoint: {REST_URI}")
    test_version_on_create()
    test_version_on_commit()
    test_format_and_codec()
    test_the_tables_of_the_spark_client()
    cleanup()

    print()
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} check(s) failed")
        for failure in FAILURES:
            print(f"  - {failure}")
        return 1
    print("PASSED: all table property end-to-end checks succeeded")
    return 0


if __name__ == "__main__":
    sys.exit(main())
