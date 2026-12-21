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

# The tables the suites create. The registered table of the conformance suite
# shares its metadata with the table it was registered from, it is dropped
# before that one.
TABLES = {
    "foo": [("e2e_db", "e2e_table_foo"), ("e2e_db", "e2e_cap_foo"),
            ("e2e_conf", "e2e_conf_reg_foo"), ("e2e_conf", "e2e_conf_renamed_foo"),
            ("e2e_conf", "e2e_conf_foo"),
            ("e2e_conc", "e2e_conc_foo"),
            ("ddb_foo", "ddb_table"), ("ddb_foo", "ddb_part"),
            ("foo", "foo_table"), ("foo", "bar_table"),
            ("foo", "spark_feature_table"), ("foo_feature", "flink_feature_table"),
            ("trino_ns", "trino_table"),
            ("spark_props", "spark_v3_table"), ("spark_props", "spark_avro_table"),
            ("spark_props", "spark_gzip_table"),
            ("e2e_prop", "e2e_prop_ver_foo"), ("e2e_prop", "e2e_prop_fmt_foo"),
            ("e2e_prop", "e2e_prop_v4")],
    "bar": [("e2e_db", "e2e_table_bar"), ("e2e_db", "e2e_cap_bar"),
            ("e2e_conf", "e2e_conf_reg_bar"), ("e2e_conf", "e2e_conf_renamed_bar"),
            ("e2e_conf", "e2e_conf_bar"),
            ("e2e_conc", "e2e_conc_bar"),
            ("ddb_bar", "ddb_table"),
            ("bar", "bar_table"), ("bar", "foo_table"),
            ("e2e_prop", "e2e_prop_ver_bar"), ("e2e_prop", "e2e_prop_fmt_bar")],
}

# the views the suites create, the registered view comes first as well
VIEWS = {
    "foo": [("e2e_db", "e2e_view_foo"),
            ("e2e_conf", "e2e_conf_view_reg_foo"), ("e2e_conf", "e2e_conf_view_foo")],
    "bar": [("e2e_db", "e2e_view_bar"),
            ("e2e_conf", "e2e_conf_view_reg_bar"), ("e2e_conf", "e2e_conf_view_bar")],
}

# the namespaces the suites create
NAMESPACES = {
    "foo": ["e2e_db", "e2e_conf", "e2e_conc", "ddb_foo", "foo", "bar", "foo_feature",
            "trino_ns", "spark_props", "e2e_prop"],
    "bar": ["e2e_db", "e2e_conf", "e2e_conc", "ddb_bar", "foo", "bar", "e2e_prop"],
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


def drop_table(catalog, namespace, table):
    """Drop a table and the data files of it.

    The server has to read the metadata of the table to delete the data files
    of it, so a table whose metadata file is gone from the object store
    answers 500. The drop without the purge works in that case, the table
    leaves the catalog and its data files stay where they are.
    """
    status = request(
        "DELETE",
        f"/v1/{catalog}/namespaces/{namespace}/tables/{table}?purgeRequested=true")
    if status == 500:
        print(f"  warn - the data files of {catalog}.{namespace}.{table} cannot be "
              f"deleted, the table is dropped without the purge", flush=True)
        status = request("DELETE", f"/v1/{catalog}/namespaces/{namespace}/tables/{table}")
    return status


def main():
    print(f"cleaning up {REST_URI}", flush=True)
    for catalog in CATALOGS:
        # the views come first, they read the tables
        for namespace, view in VIEWS[catalog]:
            status = request("DELETE", f"/v1/{catalog}/namespaces/{namespace}/views/{view}")
            print(f"  drop view {catalog}.{namespace}.{view} -> {status}", flush=True)
        for namespace, table in TABLES[catalog]:
            # purgeRequested deletes the data files of the table as well
            status = drop_table(catalog, namespace, table)
            print(f"  drop {catalog}.{namespace}.{table} -> {status}", flush=True)
        for namespace in NAMESPACES[catalog]:
            status = request("DELETE", f"/v1/{catalog}/namespaces/{namespace}")
            print(f"  drop namespace {catalog}.{namespace} -> {status}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
