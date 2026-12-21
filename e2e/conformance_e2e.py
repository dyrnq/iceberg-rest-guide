#!/usr/bin/env python3
"""Conformance checks for the REST surface of the Gravitino Iceberg REST server.

`e2e/rest_e2e.py` covers the catalogs, `e2e/iceberg_e2e.py` the features of
Iceberg. This suite walks the surface the server advertises in `GET /v1/config`
and checks every endpoint of it, the answers that are not the ones of the
Iceberg REST specification included:

  * the namespace endpoints: get, head, the properties,
  * the table endpoints: get, head, list, rename, register,
  * the view endpoints: get, head, list, register,
  * the endpoints of the specification the server does not implement,
  * the error codes of the answers (400, 404, 409) and the shape of the error.

The deviations of the server from the specification are marked with `dev`, they
are listed in docs/rest-api.md. They do not fail the suite: they are the behavior
of the server, the tests keep them visible.

Usage:  python3 e2e/conformance_e2e.py
Env:    REST_URI (default http://localhost:29001/iceberg)
"""

import json
import os
import sys
import urllib.error
import urllib.request

REST_URI = os.environ.get("REST_URI", "http://localhost:29001/iceberg").rstrip("/")
CATALOGS = ("foo", "bar")
NAMESPACE = "e2e_conf"
# the table of this suite, it is renamed and registered as well
TABLE = "e2e_conf_{catalog}"
RENAMED = "e2e_conf_renamed_{catalog}"
REGISTERED = "e2e_conf_reg_{catalog}"
# the views of this suite, one of them is registered as well
VIEW = "e2e_conf_view_{catalog}"
REGISTERED_VIEW = "e2e_conf_view_reg_{catalog}"

FAILURES = []
DEVIATIONS = []


def check(ok, message, detail=""):
    if ok:
        print(f"  ok   - {message}")
    else:
        print(f"  FAIL - {message}" + (f" ({detail})" if detail else ""))
        FAILURES.append(message)
    return ok


def deviation(present, message, detail=""):
    """Report a known deviation from the Iceberg REST specification.

    The deviation is the behavior of the server, it does not fail the suite.
    When the server starts to behave like the specification, the note says so
    and docs/rest-api.md has to be updated.
    """
    if present:
        print(f"  dev  - {message}" + (f" ({detail})" if detail else ""))
        DEVIATIONS.append(message)
    else:
        print(f"  note - {message} is gone, docs/rest-api.md has to be updated")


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
        error = as_dict(payload).get("error")
        if isinstance(error, dict):
            return f"{error.get('type')}: {error.get('message')}"
    return str(payload)


def error(payload):
    """The error of an answer, the server puts it into the `error` key."""
    if isinstance(payload, dict):
        value = as_dict(payload).get("error")
        if isinstance(value, dict):
            return value
    return {}


def as_dict(payload):
    """The body of an answer, an empty one when the server answered nothing."""
    return payload if isinstance(payload, dict) else {}


def table_request(name):
    """The request that creates the table of this suite."""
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
        "write-order": {"order-id": 0, "fields": []},
        "stage-create": False,
    }


def view_request(catalog, view, table):
    """The request that creates a view over the table of this suite."""
    return {
        "name": view,
        "location": f"s3://warehouse/{NAMESPACE}/{view}",
        "schema": {
            "type": "struct",
            "schema-id": 0,
            "identifier-field-ids": [],
            "fields": [
                {"id": 1, "name": "id", "required": False, "type": "long"},
                {"id": 2, "name": "data", "required": False, "type": "string"},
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
                    "sql": f"SELECT id, data FROM {NAMESPACE}.{table}",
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


def load_table(catalog, table):
    return request("GET", f"/v1/{catalog}/namespaces/{NAMESPACE}/tables/{table}")


def test_namespace_endpoints(catalog):
    """The endpoints of a namespace: get, head and the properties."""
    print(f"namespace endpoints ({catalog})")
    create_namespace(catalog)

    status, payload = request("GET", f"/v1/{catalog}/namespaces/{NAMESPACE}")
    if check(status == 200,
             f"[{catalog}] GET the namespace -> 200",
             f"got {status} {describe(payload)}"):
        check(as_dict(payload).get("namespace") == [NAMESPACE],
              f"[{catalog}] the namespace answers with its name",
              f"got {as_dict(payload).get('namespace')}")
        location = as_dict(payload).get("properties", {}).get("location", "")
        check(location.startswith("s3://warehouse/"),
              f"[{catalog}] the namespace has a location in the warehouse",
              f"got {location}")

    status, _ = request("HEAD", f"/v1/{catalog}/namespaces/{NAMESPACE}")
    check(status == 204, f"[{catalog}] HEAD the namespace -> 204", f"got {status}")

    # The specification has an endpoint that reads the properties of a
    # namespace, the server does not implement it.
    status, payload = request("GET", f"/v1/{catalog}/namespaces/{NAMESPACE}/properties")
    deviation(status == 405,
              f"[{catalog}] the properties of a namespace cannot be read (405)",
              f"got {status} {describe(payload)}")

    # The endpoint that writes them answers 200, but the properties do not
    # show up afterwards.
    status, payload = request("POST", f"/v1/{catalog}/namespaces/{NAMESPACE}/properties",
                              {"properties": {"owner": "e2e"}})
    check(status == 200,
          f"[{catalog}] POST the properties of a namespace -> 200",
          f"got {status} {describe(payload)}")
    if status == 200:
        check(set(as_dict(payload)) == {"removed", "updated", "missing"},
              f"[{catalog}] the answer of the properties has the three lists",
              f"got {sorted(payload)}")

    status, payload = request("GET", f"/v1/{catalog}/namespaces/{NAMESPACE}")
    properties = as_dict(payload).get("properties", {}) if status == 200 else {}
    deviation("owner" not in properties,
              f"[{catalog}] the properties of a namespace are not stored",
              f"got {sorted(properties)}")


def test_table_endpoints(catalog):
    """The endpoints of a table: create, list, get, head."""
    print(f"table endpoints ({catalog})")
    table = TABLE.format(catalog=catalog)

    # the table of a previous run is dropped first, so the suite can be repeated
    request("DELETE", f"/v1/{catalog}/namespaces/{NAMESPACE}/tables/{table}")

    status, payload = request("POST", f"/v1/{catalog}/namespaces/{NAMESPACE}/tables",
                              table_request(table))
    if not check(status == 200,
                 f"[{catalog}] create the table '{table}'",
                 f"got {status} {describe(payload)}"):
        return

    status, payload = request("GET", f"/v1/{catalog}/namespaces/{NAMESPACE}/tables")
    names = [t.get("name") for t in as_dict(payload).get("identifiers", [])] if status == 200 else []
    check(status == 200 and table in names,
          f"[{catalog}] the table '{table}' is listed",
          f"got {status} {names}")

    status, payload = load_table(catalog, table)
    if check(status == 200,
             f"[{catalog}] load the table '{table}'",
             f"got {status} {describe(payload)}"):
        check(as_dict(payload).get("metadata-location", "").startswith("s3://warehouse/"),
              f"[{catalog}] the metadata of the table is in the warehouse",
              f"got {as_dict(payload).get('metadata-location')}")
        check(as_dict(payload).get("metadata", {}).get("format-version") == 2,
              f"[{catalog}] the table is written in the format version 2",
              f"got {as_dict(payload).get('metadata', {}).get('format-version')}")

    status, _ = request("HEAD", f"/v1/{catalog}/namespaces/{NAMESPACE}/tables/{table}")
    check(status == 204, f"[{catalog}] HEAD the table -> 204", f"got {status}")


def test_rename(catalog):
    """A table can be renamed, the old name is gone afterwards."""
    print(f"rename a table ({catalog})")
    table = TABLE.format(catalog=catalog)
    renamed = RENAMED.format(catalog=catalog)
    request("DELETE", f"/v1/{catalog}/namespaces/{NAMESPACE}/tables/{renamed}")

    status, payload = request("POST", f"/v1/{catalog}/tables/rename",
                              {"source": {"namespace": [NAMESPACE], "name": table},
                               "destination": {"namespace": [NAMESPACE], "name": renamed}})
    if not check(status == 204,
                 f"[{catalog}] rename '{table}' -> '{renamed}'",
                 f"got {status} {describe(payload)}"):
        return

    status, _ = load_table(catalog, renamed)
    check(status == 200, f"[{catalog}] the table has the new name", f"got {status}")

    status, payload = load_table(catalog, table)
    check(status == 404, f"[{catalog}] the old name is gone", f"got {status}")
    check(error(payload).get("type") == "NoSuchTableException",
          f"[{catalog}] the error of the old name is a NoSuchTableException",
          f"got {error(payload).get('type')}")


def test_register(catalog):
    """A table of the catalog can be registered under a second name."""
    print(f"register a table ({catalog})")
    renamed = RENAMED.format(catalog=catalog)
    registered = REGISTERED.format(catalog=catalog)
    request("DELETE", f"/v1/{catalog}/namespaces/{NAMESPACE}/tables/{registered}")

    status, payload = load_table(catalog, renamed)
    if not check(status == 200,
                 f"[{catalog}] load '{renamed}' before the registration",
                 f"got {status} {describe(payload)}"):
        return

    metadata = as_dict(payload).get("metadata", {})
    body = {
        "name": registered,
        "metadata-location": as_dict(payload).get("metadata-location"),
        "schema": None,
        "partition-spec": (metadata.get("partition-specs") or [{"spec-id": 0, "fields": []}])[0],
        "write-order": {"order-id": 0, "fields": []},
        "stage-create": False,
    }
    status, payload = request("POST", f"/v1/{catalog}/namespaces/{NAMESPACE}/register", body)
    if not check(status == 200,
                 f"[{catalog}] register '{registered}' -> 200",
                 f"got {status} {describe(payload)}"):
        return

    status, payload = load_table(catalog, registered)
    check(status == 200, f"[{catalog}] the registered table can be loaded", f"got {status}")

    status, _ = request("HEAD", f"/v1/{catalog}/namespaces/{NAMESPACE}/tables/{registered}")
    check(status == 204, f"[{catalog}] HEAD the registered table -> 204", f"got {status}")

    status, payload = request("GET", f"/v1/{catalog}/namespaces/{NAMESPACE}/tables")
    names = [t.get("name") for t in as_dict(payload).get("identifiers", [])] if status == 200 else []
    check(registered in names,
          f"[{catalog}] the registered table is listed",
          f"got {names}")

    # A metadata location that does not exist is refused.
    body = dict(body)
    body["name"] = f"{registered}_broken"
    body["metadata-location"] = f"s3://warehouse/{NAMESPACE}/nope/metadata/00000-x.metadata.json"
    status, payload = request("POST", f"/v1/{catalog}/namespaces/{NAMESPACE}/register", body)
    check(status == 400,
          f"[{catalog}] register a table with a metadata location that does not exist -> 400",
          f"got {status} {describe(payload)}")


def test_view_endpoints(catalog):
    """The endpoints of a view: create, list, get, head and register."""
    print(f"view endpoints ({catalog})")
    table = RENAMED.format(catalog=catalog)
    view = VIEW.format(catalog=catalog)
    registered = REGISTERED_VIEW.format(catalog=catalog)

    request("DELETE", f"/v1/{catalog}/namespaces/{NAMESPACE}/views/{view}")
    request("DELETE", f"/v1/{catalog}/namespaces/{NAMESPACE}/views/{registered}")

    status, payload = request("POST", f"/v1/{catalog}/namespaces/{NAMESPACE}/views",
                              view_request(catalog, view, table))
    if not check(status == 200,
                 f"[{catalog}] create the view '{view}'",
                 f"got {status} {describe(payload)}"):
        return

    status, payload = request("GET", f"/v1/{catalog}/namespaces/{NAMESPACE}/views")
    names = [v.get("name") for v in as_dict(payload).get("identifiers", [])] if status == 200 else []
    check(status == 200 and view in names,
          f"[{catalog}] the view '{view}' is listed",
          f"got {status} {names}")

    status, payload = request("GET", f"/v1/{catalog}/namespaces/{NAMESPACE}/views/{view}")
    if check(status == 200,
             f"[{catalog}] load the view '{view}'",
             f"got {status} {describe(payload)}"):
        check(as_dict(payload).get("metadata-location", "").startswith("s3://warehouse/"),
              f"[{catalog}] the metadata of the view is in the warehouse",
              f"got {as_dict(payload).get('metadata-location')}")

    status, _ = request("HEAD", f"/v1/{catalog}/namespaces/{NAMESPACE}/views/{view}")
    check(status == 204, f"[{catalog}] HEAD the view -> 204", f"got {status}")

    # A view can be registered under a second name as well.
    body = {
        "name": registered,
        "metadata-location": as_dict(payload).get("metadata-location"),
        "schema": {
            "type": "struct",
            "schema-id": 0,
            "identifier-field-ids": [],
            "fields": [
                {"id": 1, "name": "id", "required": False, "type": "long"},
                {"id": 2, "name": "data", "required": False, "type": "string"},
            ],
        },
        "view-version": view_request(catalog, view, table)["view-version"],
        "properties": {},
    }
    status, payload = request("POST", f"/v1/{catalog}/namespaces/{NAMESPACE}/register-view", body)
    check(status == 200,
          f"[{catalog}] register the view '{registered}' -> 200",
          f"got {status} {describe(payload)}")

    status, payload = request("GET", f"/v1/{catalog}/namespaces/{NAMESPACE}/views/{registered}")
    check(status == 200, f"[{catalog}] the registered view can be loaded", f"got {status}")


def test_table_extras(catalog):
    """The endpoints of a table that are not about the table itself.

    They are checked in one catalog: they are the same code for every catalog
    of the server.
    """
    print(f"the extra endpoints of a table ({catalog})")
    table = RENAMED.format(catalog=catalog)

    status, payload = load_table(catalog, table)
    if not check(status == 200,
                 f"[{catalog}] load '{table}'",
                 f"got {status} {describe(payload)}"):
        return
    schema_id = as_dict(payload).get("metadata", {}).get("current-schema-id", 0)

    # The metrics of a table: the answer is empty, the server does not
    # collect the metrics of the table.
    body = {
        "report-type": "scan-report",
        "table-name": table,
        "schema-id": schema_id,
        "snapshot-id": -1,
        "filter": False,
        "projected-field-names": ["id"],
        "projected-field-ids": [1],
        "metrics": {},
        "limit": 100,
    }
    status, payload = request("POST", f"/v1/{catalog}/namespaces/{NAMESPACE}/tables/{table}/metrics",
                              body)
    check(status in (200, 204),
          f"[{catalog}] report the metrics of the table",
          f"got {status} {describe(payload)}")

    # The credentials of a table: the server does not vend credentials, it
    # has no credential provider.
    status, payload = request("GET", f"/v1/{catalog}/namespaces/{NAMESPACE}/tables/{table}/credentials")
    deviation(status == 400,
              f"[{catalog}] the credentials of a table are not vended (400)",
              f"got {status} {describe(payload)}")

    # The plan of a scan of the table.
    body = {"plan-steps": [{"table-snapshot-id": -1, "table-filter": []}], "mode": "all"}
    status, payload = request("POST", f"/v1/{catalog}/namespaces/{NAMESPACE}/tables/{table}/plan",
                              body)
    if check(status == 200,
             f"[{catalog}] plan a scan of the table",
             f"got {status} {describe(payload)}"):
        check(as_dict(payload).get("status") == "completed",
              f"[{catalog}] the plan is completed",
              f"got {as_dict(payload).get('status')}")

    # The branches of a table: the server does not implement them.
    status, payload = request("GET", f"/v1/{catalog}/namespaces/{NAMESPACE}/tables/{table}/branches")
    deviation(status == 404,
              f"[{catalog}] the branches of a table are not implemented (404)",
              f"got {status} {describe(payload)}")

    # The transactions of the catalog: the server does not implement them.
    status, payload = request("POST", f"/v1/{catalog}/transactions", {"table-name": table})
    deviation(status == 404,
              f"[{catalog}] the transactions of a catalog are not implemented (404)",
              f"got {status} {describe(payload)}")


def test_config():
    """The config endpoint resolves a catalog with the warehouse parameter."""
    print("the config endpoint")
    catalog = CATALOGS[0]

    status, payload = request("GET", f"/v1/config?warehouse={catalog}")
    check(status == 200, f"GET /v1/config?warehouse={catalog} -> 200", f"got {status}")
    defaults = as_dict(payload).get("defaults", {}) if status == 200 else {}
    check(defaults.get("prefix") == catalog,
          f"the server answers with the prefix of the catalog",
          f"got {defaults.get('prefix')}")

    # The prefix parameter does not resolve the catalog, the defaults of the
    # catalog are empty.
    status, payload = request("GET", f"/v1/config?prefix={catalog}")
    defaults = as_dict(payload).get("defaults", {}) if status == 200 else {}
    deviation(defaults == {},
              f"the prefix parameter does not resolve the catalog (the defaults are empty)",
              f"got {defaults}")


def test_pagination():
    """The server does not page the answers of the list endpoints."""
    print("the pagination")
    catalog = CATALOGS[0]
    status, payload = request("GET", f"/v1/{catalog}/namespaces/{NAMESPACE}/tables?maxResults=1")
    if not check(status == 200,
                 f"list the tables with maxResults=1",
                 f"got {status} {describe(payload)}"):
        return
    identifiers = as_dict(payload).get("identifiers", [])
    deviation(len(identifiers) > 1,
              f"the server ignores maxResults and answers with every table",
              f"got {len(identifiers)} table(s)")
    deviation(as_dict(payload).get("next-page-token") is None,
              f"the answer of the list has no next page token",
              f"got {as_dict(payload).get('next-page-token')}")


def test_error_codes():
    """The error codes and the shape of the errors."""
    print("the error codes")
    catalog = CATALOGS[0]

    status, payload = request("GET", f"/v1/{catalog}/namespaces/{NAMESPACE}/tables/does_not_exist")
    if check(status == 404, f"load a table that does not exist -> 404", f"got {status}"):
        detail = error(payload)
        check(detail.get("type") == "NoSuchTableException",
              f"the error of a missing table is a NoSuchTableException",
              f"got {detail.get('type')}")
        check(detail.get("code") == 404,
              f"the error carries the status code",
              f"got {detail.get('code')}")
        check(bool(detail.get("message")),
              f"the error carries a message",
              f"got {detail.get('message')}")

    status, payload = request("GET", f"/v1/{catalog}/namespaces/does_not_exist")
    if check(status == 404, f"load a namespace that does not exist -> 404", f"got {status}"):
        check(error(payload).get("type") == "NoSuchNamespaceException",
              f"the error of a missing namespace is a NoSuchNamespaceException",
              f"got {error(payload).get('type')}")

    status, payload = request("HEAD", f"/v1/{catalog}/namespaces/{NAMESPACE}/tables/does_not_exist")
    check(status == 404, f"HEAD a table that does not exist -> 404", f"got {status}")

    status, payload = request("DELETE", f"/v1/{catalog}/namespaces/does_not_exist")
    check(status == 404, f"drop a namespace that does not exist -> 404", f"got {status}")

    status, payload = request("POST", f"/v1/{catalog}/tables/rename",
                              {"source": {"namespace": [NAMESPACE], "name": "does_not_exist"},
                               "destination": {"namespace": [NAMESPACE], "name": "whatever"}})
    check(status == 404, f"rename a table that does not exist -> 404", f"got {status}")

    status, payload = request("POST", f"/v1/{catalog}/namespaces", {"namespace": []})
    check(status == 400, f"create a namespace without a name -> 400", f"got {status}")

    status, payload = request("POST", f"/v1/{catalog}/namespaces/{NAMESPACE}/tables",
                              {"name": "broken", "schema": {"type": "struct", "fields": [
                                  {"id": 1, "name": "id", "required": False, "type": "nosuchtype"}]},
                               "partition-spec": {"spec-id": 0, "fields": []},
                               "write-order": {"order-id": 0, "fields": []},
                               "stage-create": False})
    check(status == 400, f"create a table with an unknown type -> 400", f"got {status}")

    status, payload = request("GET", f"/v1/{catalog}/no_such_endpoint")
    check(status == 404, f"an endpoint that does not exist -> 404", f"got {status}")

    # A namespace that still holds a table cannot be dropped.
    status, payload = request("DELETE", f"/v1/{catalog}/namespaces/{NAMESPACE}")
    if check(status == 409, f"drop a namespace that is not empty -> 409", f"got {status}"):
        check(error(payload).get("type") == "NamespaceNotEmptyException",
              f"the error of a namespace that is not empty is a NamespaceNotEmptyException",
              f"got {error(payload).get('type')}")


def cleanup():
    """Drop what the test created, so the script can be run repeatedly."""
    print("cleanup")
    for catalog in CATALOGS:
        # The registered view shares its metadata with the view it was
        # registered from, it has to go before that one.
        for view in (REGISTERED_VIEW, VIEW):
            view = view.format(catalog=catalog)
            request("DELETE", f"/v1/{catalog}/namespaces/{NAMESPACE}/views/{view}")

        # The same for the registered table.
        for table in (REGISTERED, RENAMED, TABLE):
            table = table.format(catalog=catalog)
            request("DELETE", f"/v1/{catalog}/namespaces/{NAMESPACE}/tables/{table}")

        status, _ = request("DELETE", f"/v1/{catalog}/namespaces/{NAMESPACE}")
        check(status in (200, 204, 404),
              f"[{catalog}] drop namespace '{NAMESPACE}'",
              f"got {status}")


def deviation_kinds():
    """The deviations of the suite, without the catalog they were found in."""
    kinds = []
    for item in DEVIATIONS:
        kind = item.split("] ", 1)[-1]
        if kind not in kinds:
            kinds.append(kind)
    return kinds


def main():
    print(f"REST endpoint: {REST_URI}")
    for catalog in CATALOGS:
        test_namespace_endpoints(catalog)
        test_table_endpoints(catalog)
        test_rename(catalog)
        test_register(catalog)
        test_view_endpoints(catalog)
    test_table_extras(CATALOGS[0])
    test_config()
    test_pagination()
    test_error_codes()
    cleanup()

    print()
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} check(s) failed")
        for failure in FAILURES:
            print(f"  - {failure}")
        return 1
    if DEVIATIONS:
        print(f"PASSED: all conformance checks succeeded, "
              f"{len(deviation_kinds())} known deviation(s) of the Iceberg REST "
              f"specification, see docs/rest-api.md")
        for kind in deviation_kinds():
            print(f"  - {kind}")
        return 0
    print("PASSED: all conformance checks succeeded")
    return 0


if __name__ == "__main__":
    sys.exit(main())
