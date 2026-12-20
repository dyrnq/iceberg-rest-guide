#!/usr/bin/env python3
"""Removes the tables and namespaces the end-to-end test uses.

The test suites write into the `foo` and `bar` catalogs of the stack. They drop
their tables before they write, this script removes what a run that was
interrupted left behind, so that every run starts with the same state and the
results of the suites are comparable.

Usage:  python3 e2e/cleanup.py
Env:    REST_URI (default http://localhost:29001/iceberg)
"""

import os
import sys
import urllib.error
import urllib.request

REST_URI = os.environ.get("REST_URI", "http://localhost:29001/iceberg").rstrip("/")

CATALOGS = ("foo", "bar")

# the tables the suites create
TABLES = {
    "foo": [("e2e_db", "e2e_table_foo"), ("e2e_db", "e2e_cap_foo"),
            ("foo", "foo_table"), ("foo", "bar_table"),
            ("foo", "spark_feature_table"), ("foo_feature", "flink_feature_table"),
            ("trino_ns", "trino_table")],
    "bar": [("e2e_db", "e2e_table_bar"), ("e2e_db", "e2e_cap_bar"),
            ("bar", "bar_table"), ("bar", "foo_table")],
}

# the views the suites create
VIEWS = {
    "foo": [("e2e_db", "e2e_view_foo")],
    "bar": [("e2e_db", "e2e_view_bar")],
}

# the namespaces the suites create
NAMESPACES = {
    "foo": ["e2e_db", "foo", "bar", "foo_feature", "trino_ns"],
    "bar": ["e2e_db", "foo", "bar"],
}


def request(method, path):
    url = REST_URI + path
    req = urllib.request.Request(url, method=method)
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            resp.read()
            return resp.status
    except urllib.error.HTTPError as err:
        err.read()
        return err.code
    except urllib.error.URLError as err:
        print(f"  warn - {path}: {err}", flush=True)
        return 0


def main():
    print(f"cleaning up {REST_URI}", flush=True)
    for catalog in CATALOGS:
        # the views come first, they read the tables
        for namespace, view in VIEWS[catalog]:
            status = request("DELETE", f"/v1/{catalog}/namespaces/{namespace}/views/{view}")
            print(f"  drop view {catalog}.{namespace}.{view} -> {status}", flush=True)
        for namespace, table in TABLES[catalog]:
            # purgeRequested deletes the data files of the table as well
            status = request(
                "DELETE",
                f"/v1/{catalog}/namespaces/{namespace}/tables/{table}?purgeRequested=true")
            print(f"  drop {catalog}.{namespace}.{table} -> {status}", flush=True)
        for namespace in NAMESPACES[catalog]:
            status = request("DELETE", f"/v1/{catalog}/namespaces/{namespace}")
            print(f"  drop namespace {catalog}.{namespace} -> {status}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
