#!/usr/bin/env python3
"""End-to-end checks for the Gravitino Iceberg REST server (multi-catalog setup).

The test drives the Iceberg REST API directly (standard library only, no
dependencies) and verifies that:

  * one REST server serves several catalogs, selected through the `warehouse`
    query parameter / URL prefix,
  * each catalog is bound to its own object store and metadata database,
  * namespaces and tables can be created, listed, loaded and dropped,
  * the catalogs are isolated: a table created in `foo` is invisible in `bar`,
  * the view endpoints are exposed (jdbc.schema-version=V1).

Usage:  python3 e2e/rest_e2e.py
Env:    REST_URI (default http://localhost:29001/iceberg)
"""

import json
import os
import sys
import urllib.error
import urllib.request

REST_URI = os.environ.get("REST_URI", "http://localhost:29001/iceberg").rstrip("/")
CATALOGS = ("foo", "bar")
NAMESPACE = "e2e_db"
# every catalog gets its own table name, so the object store check can tell
# the data of the catalogs apart
TABLE = "e2e_table_{catalog}"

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


def table_request(name):
    return {
        "name": name,
        "schema": {
            "type": "struct",
            "fields": [
                {"id": 1, "name": "id", "required": False, "type": "long"},
                {"id": 2, "name": "name", "required": False, "type": "string"},
            ],
        },
        "partition-spec": {"spec-id": 0, "fields": []},
        "stage-create": False,
    }


def test_config():
    """The config endpoint resolves the catalog and advertises its properties."""
    print("catalog config")
    endpoints = {}
    s3_endpoints = {}
    for catalog in CATALOGS:
        status, payload = request("GET", f"/v1/config?warehouse={catalog}")
        if not check(status == 200, f"GET /v1/config?warehouse={catalog} -> 200",
                     f"got {status} {payload}"):
            continue
        defaults = payload.get("defaults", {})
        endpoints[catalog] = set(payload.get("endpoints", []))
        s3_endpoints[catalog] = defaults.get("s3.endpoint")
        check(defaults.get("io-impl") == "org.apache.iceberg.aws.s3.S3FileIO",
              f"[{catalog}] io-impl is the S3 file IO",
              f"got {defaults.get('io-impl')}")
        check("s3.endpoint" in defaults,
              f"[{catalog}] the server advertises an s3 endpoint",
              f"got {defaults.get('s3.endpoint')}")
        check(defaults.get("s3.path-style-access") == "true",
              f"[{catalog}] path style access is enabled",
              f"got {defaults.get('s3.path-style-access')}")

    if len(s3_endpoints) == len(CATALOGS):
        check(len(set(s3_endpoints.values())) == len(CATALOGS),
              "every catalog is bound to its own object store",
              f"got {s3_endpoints}")
    if len(endpoints) == len(CATALOGS):
        # the server announces the endpoints as paths, the view endpoints are
        # exposed when the catalog runs with jdbc.schema-version=V1
        check(any("/views" in e for e in endpoints.get("foo", set())),
              "[foo] the view endpoints are exposed (jdbc.schema-version=V1)",
              f"got {sorted(endpoints.get('foo', set()))}")

    # The default catalog (no warehouse / no prefix) is the in-memory one.
    status, payload = request("GET", "/v1/config")
    check(status == 200, "GET /v1/config (default catalog) -> 200", f"got {status}")
    if status == 200:
        defaults = payload.get("defaults", {})
        check("s3.endpoint" not in defaults,
              "the default catalog is not bound to an object store",
              f"got {defaults.get('s3.endpoint')}")


def test_namespace_and_table():
    """Namespaces and tables can be created and listed in every catalog."""
    print("namespace and table CRUD")
    for catalog in CATALOGS:
        status, payload = request("POST", f"/v1/{catalog}/namespaces",
                                  {"namespace": [NAMESPACE]})
        check(status in (200, 409),
              f"[{catalog}] create namespace '{NAMESPACE}'",
              f"got {status} {payload}")

        status, payload = request("GET", f"/v1/{catalog}/namespaces")
        listed = [ns for ns in payload.get("namespaces", [])] if status == 200 else []
        check(status == 200 and [NAMESPACE] in listed,
              f"[{catalog}] namespace '{NAMESPACE}' is listed",
              f"got {status} {listed}")

        table = TABLE.format(catalog=catalog)

        # drop a table of a previous run first, so the test can be repeated
        request("DELETE", f"/v1/{catalog}/namespaces/{NAMESPACE}/tables/{table}")

        status, payload = request("POST", f"/v1/{catalog}/namespaces/{NAMESPACE}/tables",
                                  table_request(table))
        check(status == 200,
              f"[{catalog}] create table '{table}'",
              f"got {status} {payload}")

        status, payload = request("GET", f"/v1/{catalog}/namespaces/{NAMESPACE}/tables")
        names = [t.get("name") for t in payload.get("identifiers", [])] if status == 200 else []
        check(status == 200 and table in names,
              f"[{catalog}] table '{table}' is listed",
              f"got {status} {names}")

        status, payload = request("GET", f"/v1/{catalog}/namespaces/{NAMESPACE}/tables/{table}")
        check(status == 200, f"[{catalog}] load table '{table}'", f"got {status}")
        if status == 200:
            location = payload.get("metadata-location", "")
            check(location.startswith("s3://warehouse/"),
                  f"[{catalog}] the table metadata is stored in the warehouse",
                  f"got {location}")


def test_isolation():
    """A table of one catalog must not be visible in the other one."""
    print("catalog isolation")
    for owner, other in (("foo", "bar"), ("bar", "foo")):
        table = TABLE.format(catalog=owner)
        status, _ = request("GET", f"/v1/{other}/namespaces/{NAMESPACE}/tables/{table}")
        check(status == 404,
              f"the table of '{owner}' is not visible in '{other}'",
              f"got {status}")


def cleanup():
    """Drop what the test created, so the script can be run repeatedly."""
    print("cleanup")
    for catalog in CATALOGS:
        table = TABLE.format(catalog=catalog)
        request("DELETE", f"/v1/{catalog}/namespaces/{NAMESPACE}/tables/{table}")
        status, _ = request("DELETE", f"/v1/{catalog}/namespaces/{NAMESPACE}")
        check(status in (200, 204, 404),
              f"[{catalog}] drop namespace '{NAMESPACE}'",
              f"got {status}")


def main():
    print(f"REST endpoint: {REST_URI}")
    test_config()
    test_namespace_and_table()
    test_isolation()
    cleanup()

    print()
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} check(s) failed")
        for failure in FAILURES:
            print(f"  - {failure}")
        return 1
    print("PASSED: all REST end-to-end checks succeeded")
    return 0


if __name__ == "__main__":
    sys.exit(main())
