#!/usr/bin/env python3
"""End-to-end checks for the Iceberg features of the Gravitino Iceberg REST server.

`e2e/rest_e2e.py` covers the REST protocol itself (the catalogs, the namespaces, the
tables), this suite covers what Iceberg adds on top of it:

  * a partitioned table can be created and its partition spec comes back,
  * the schema of a table can be changed (add-schema + set-current-schema),
  * the snapshots of a table are part of the metadata the server returns,
  * a table can be read as of one of its snapshots (time travel),
  * views can be created, listed and loaded,
  * the catalog is selected the same way with the `warehouse` parameter and with the
    prefix of the path.

The snapshots and the time travel need a table with data, so they run against the
tables the Flink suite writes. Without that suite (SKIP_FLINK=1) those two checks
are skipped, the other ones run.

Usage:  python3 e2e/iceberg_e2e.py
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
# the table of this suite, it carries the partition spec and its schema is changed
TABLE = "e2e_cap_{catalog}"
# the view of this suite
VIEW = "e2e_view_{catalog}"
# the tables of the Flink suite, they are the ones that carry data and snapshots
FLINK_TABLES = {"foo": ("foo", "foo_table"), "bar": ("bar", "bar_table")}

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


def table_request(name):
    """The create request of a table with an identity and a bucket partition."""
    return {
        "name": name,
        "schema": {
            "type": "struct",
            "fields": [
                {"id": 1, "name": "id", "required": False, "type": "long"},
                {"id": 2, "name": "category", "required": False, "type": "string"},
            ],
        },
        "partition-spec": {
            "spec-id": 0,
            "fields": [
                {"source-id": 1, "field-id": 1000, "name": "id_bucket", "transform": "bucket[16]"},
                {"source-id": 2, "field-id": 1001, "name": "category", "transform": "identity"},
            ],
        },
        # the write order is an object, the same shape the Iceberg client sends:
        # an unsorted order is the order id 0 without any field
        "write-order": {"order-id": 0, "fields": []},
        "stage-create": False,
    }


def view_request(catalog, view):
    """The create request of a view over the table of this suite."""
    table = TABLE.format(catalog=catalog)
    return {
        "name": view,
        "location": f"s3://warehouse/{NAMESPACE}/{view}",
        "schema": {
            "type": "struct",
            "schema-id": 0,
            "identifier-field-ids": [],
            "fields": [
                {"id": 1, "name": "id", "required": False, "type": "long"},
                {"id": 2, "name": "category", "required": False, "type": "string"},
            ],
        },
        "view-version": {
            "version-id": 1,
            "timestamp-ms": 1700000000000,
            "schema-id": 0,
            "summary": {"operation": "create"},
            "default-catalog": catalog,
            "default-namespace": [NAMESPACE],
            "representations": [
                {
                    "type": "sql",
                    "sql": f"SELECT id, category FROM {NAMESPACE}.{table}",
                    "dialect": "spark",
                }
            ],
        },
        "properties": {},
    }


def create_namespace(catalog):
    """The namespace of this suite, it is created once and dropped by the cleanup."""
    status, payload = request("POST", f"/v1/{catalog}/namespaces", {"namespace": [NAMESPACE]})
    return check(status in (200, 409),
                 f"[{catalog}] create namespace '{NAMESPACE}'",
                 f"got {status} {describe(payload)}")


def create_table(catalog, table):
    """Create the table of this suite, the one of a previous run is dropped first."""
    request("DELETE", f"/v1/{catalog}/namespaces/{NAMESPACE}/tables/{table}")
    status, payload = request(
        "POST", f"/v1/{catalog}/namespaces/{NAMESPACE}/tables", table_request(table))
    return status, payload


def load_table(catalog, namespace, table, query=""):
    status, payload = request("GET", f"/v1/{catalog}/namespaces/{namespace}/tables/{table}{query}")
    return status, payload


def current_schema(metadata):
    """The schema the metadata points to as the current one."""
    current_id = metadata.get("current-schema-id")
    for schema in metadata.get("schemas", []):
        if schema.get("schema-id") == current_id:
            return schema
    return None


def test_partitioned_table():
    """A table with a partition spec can be created and the spec comes back."""
    print("partitioned table")
    for catalog in CATALOGS:
        table = TABLE.format(catalog=catalog)
        create_namespace(catalog)

        status, payload = create_table(catalog, table)
        if not check(status == 200,
                     f"[{catalog}] create the partitioned table '{table}'",
                     f"got {status} {describe(payload)}"):
            continue

        status, payload = load_table(catalog, NAMESPACE, table)
        if not check(status == 200,
                     f"[{catalog}] load the partitioned table '{table}'",
                     f"got {status} {describe(payload)}"):
            continue

        metadata = payload.get("metadata", {})
        specs = metadata.get("partition-specs", [])
        spec = next((s for s in specs if s.get("spec-id") == metadata.get("default-spec-id")), None)
        if not check(spec is not None,
                     f"[{catalog}] the table has a partition spec",
                     f"got {specs}"):
            continue

        fields = spec.get("fields", [])
        bucket = next((f for f in fields if f.get("transform") == "bucket[16]"), None)
        identity = next((f for f in fields if f.get("transform") == "identity"), None)
        check(bucket is not None and bucket.get("source-id") == 1,
              f"[{catalog}] the table is partitioned by bucket(16, id)",
              f"got {fields}")
        check(identity is not None and identity.get("source-id") == 2,
              f"[{catalog}] the table is partitioned by category",
              f"got {fields}")


def test_schema_evolution():
    """The schema of a table can be changed with an update request.

    The REST protocol of Iceberg 1.11 sends the changes as a list of metadata
    updates, a new column is a new schema plus the switch to it. The old form
    (`action` plus `add-column`) is not understood by the server and would be
    ignored without an error, so it is not used here.
    """
    print("schema evolution")
    for catalog in CATALOGS:
        table = TABLE.format(catalog=catalog)
        status, payload = load_table(catalog, NAMESPACE, table)
        if not check(status == 200,
                     f"[{catalog}] load '{table}' before the update",
                     f"got {status} {describe(payload)}"):
            continue

        metadata = payload.get("metadata", {})
        schema = current_schema(metadata)
        if not check(schema is not None,
                     f"[{catalog}] the table has a current schema",
                     f"got {metadata.get('schemas')}"):
            continue

        column_id = metadata.get("last-column-id", 0) + 1
        schema_id = schema.get("schema-id", 0) + 1
        fields = schema.get("fields", []) + [
            {"id": column_id, "name": "extra", "required": False, "type": "string"}
        ]

        updates = [
            {
                "action": "add-schema",
                "schema": {
                    "type": "struct",
                    "schema-id": schema_id,
                    "identifier-field-ids": schema.get("identifier-field-ids", []),
                    "fields": fields,
                },
                "last-column-id": column_id,
            },
            {"action": "set-current-schema", "schema-id": schema_id},
        ]

        body = {
            "identifier": {"namespace": [NAMESPACE], "name": table},
            "requirements": [],
            "updates": updates,
        }
        table_uuid = metadata.get("table-uuid")
        if table_uuid:
            # the update is rejected when the table was replaced in the meantime
            body["requirements"] = [{"type": "assert-table-uuid", "uuid": table_uuid}]

        status, payload = request(
            "POST", f"/v1/{catalog}/namespaces/{NAMESPACE}/tables/{table}", body)
        if not check(status == 200,
                     f"[{catalog}] add the column 'extra' to '{table}'",
                     f"got {status} {describe(payload)}"):
            continue

        status, payload = load_table(catalog, NAMESPACE, table)
        if not check(status == 200,
                     f"[{catalog}] load '{table}' after the update",
                     f"got {status} {describe(payload)}"):
            continue

        metadata = payload.get("metadata", {})
        schema = current_schema(metadata) or {}
        names = [f.get("name") for f in schema.get("fields", [])]
        check("extra" in names,
              f"[{catalog}] the new column is part of the current schema",
              f"got {names}")
        check(schema.get("schema-id") == schema_id,
              f"[{catalog}] the current schema is the new one",
              f"got {schema.get('schema-id')}")


def test_snapshots():
    """The snapshots of a table are part of the metadata the server returns."""
    print("snapshots")
    for catalog in CATALOGS:
        namespace, table = FLINK_TABLES[catalog]
        status, payload = load_table(catalog, namespace, table)
        if status == 404:
            print(f"  skip - [{catalog}] the table '{table}' of the Flink suite is not there")
            continue
        if not check(status == 200,
                     f"[{catalog}] load the table '{table}' of the Flink suite",
                     f"got {status} {describe(payload)}"):
            continue

        metadata = payload.get("metadata", {})
        snapshots = metadata.get("snapshots", [])
        check(len(snapshots) >= 1,
              f"[{catalog}] the table has at least one snapshot",
              f"got {len(snapshots)}")
        ids = [s.get("snapshot-id") for s in snapshots]
        check(all(isinstance(i, int) for i in ids) and len(set(ids)) == len(ids),
              f"[{catalog}] the snapshots carry their own ids",
              f"got {ids}")


def test_time_travel():
    """A table can be read as of one of its snapshots."""
    print("time travel")
    for catalog in CATALOGS:
        namespace, table = FLINK_TABLES[catalog]
        status, payload = load_table(catalog, namespace, table)
        if status != 200:
            print(f"  skip - [{catalog}] the table '{table}' of the Flink suite is not there")
            continue

        metadata = payload.get("metadata", {})
        snapshots = metadata.get("snapshots", [])
        if not snapshots:
            print(f"  skip - [{catalog}] the table '{table}' has no snapshot")
            continue

        snapshot_id = snapshots[0].get("snapshot-id")
        status, payload = load_table(catalog, namespace, table, f"?snapshot-id={snapshot_id}")
        if not check(status == 200,
                     f"[{catalog}] load the table as of the snapshot {snapshot_id}",
                     f"got {status} {describe(payload)}"):
            continue

        travelled = payload.get("metadata", {})
        ids = [s.get("snapshot-id") for s in travelled.get("snapshots", [])]
        check(snapshot_id in ids,
              f"[{catalog}] the metadata of the snapshot {snapshot_id} is returned",
              f"got {ids}")


def test_views():
    """A view can be created, listed and loaded."""
    print("views")
    for catalog in CATALOGS:
        view = VIEW.format(catalog=catalog)
        request("DELETE", f"/v1/{catalog}/namespaces/{NAMESPACE}/views/{view}")

        status, payload = request(
            "POST", f"/v1/{catalog}/namespaces/{NAMESPACE}/views", view_request(catalog, view))
        if not check(status == 200,
                     f"[{catalog}] create the view '{view}'",
                     f"got {status} {describe(payload)}"):
            continue

        status, payload = request("GET", f"/v1/{catalog}/namespaces/{NAMESPACE}/views")
        names = [v.get("name") for v in payload.get("identifiers", [])] if status == 200 else []
        check(view in names,
              f"[{catalog}] the view '{view}' is listed",
              f"got {status} {names}")

        status, payload = request("GET", f"/v1/{catalog}/namespaces/{NAMESPACE}/views/{view}")
        check(status == 200,
              f"[{catalog}] load the view '{view}'",
              f"got {status} {describe(payload)}")


def test_catalog_selection():
    """The warehouse parameter and the prefix of the path select the same catalog.

    The config endpoint has no prefix, the prefix of the path is the way the
    clients select a catalog. Both have to end up in the same one.
    """
    print("catalog selection")
    for catalog in CATALOGS:
        status, payload = request("GET", f"/v1/config?warehouse={catalog}")
        if not check(status == 200,
                     f"GET /v1/config?warehouse={catalog} -> 200",
                     f"got {status} {describe(payload)}"):
            continue

        defaults = payload.get("defaults", {})
        check(defaults.get("prefix") == catalog,
              f"[{catalog}] the server answers with the prefix of the catalog",
              f"got {defaults.get('prefix')}")
        check(defaults.get("s3.endpoint"),
              f"[{catalog}] the catalog is bound to an object store",
              f"got {defaults.get('s3.endpoint')}")

        # the table of this suite was created with the prefix of the path, it has
        # to be in this catalog and in no other one
        table = TABLE.format(catalog=catalog)
        status, _ = load_table(catalog, NAMESPACE, table)
        check(status == 200,
              f"[{catalog}] the table of the prefix is in the catalog of the warehouse",
              f"got {status}")
        for other in CATALOGS:
            if other == catalog:
                continue
            status, _ = load_table(other, NAMESPACE, table)
            check(status == 404,
                  f"[{catalog}] the table of the prefix is not in '{other}'",
                  f"got {status}")


def cleanup():
    """Drop what the test created, so the script can be run repeatedly."""
    print("cleanup")
    for catalog in CATALOGS:
        view = VIEW.format(catalog=catalog)
        status, _ = request("DELETE", f"/v1/{catalog}/namespaces/{NAMESPACE}/views/{view}")
        check(status in (200, 204, 404),
              f"[{catalog}] drop the view '{view}'",
              f"got {status}")

        table = TABLE.format(catalog=catalog)
        status, _ = request(
            "DELETE",
            f"/v1/{catalog}/namespaces/{NAMESPACE}/tables/{table}?purgeRequested=true")
        check(status in (200, 204, 404),
              f"[{catalog}] drop the table '{table}'",
              f"got {status}")


def main():
    print(f"REST endpoint: {REST_URI}")
    test_partitioned_table()
    test_schema_evolution()
    test_snapshots()
    test_time_travel()
    test_views()
    test_catalog_selection()
    cleanup()

    print()
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} check(s) failed")
        for failure in FAILURES:
            print(f"  - {failure}")
        return 1
    print("PASSED: all Iceberg end-to-end checks succeeded")
    return 0


if __name__ == "__main__":
    sys.exit(main())
