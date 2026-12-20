#!/usr/bin/env python3
"""Concurrent write checks for the Gravitino Iceberg REST server.

`e2e/rest_e2e.py` covers the catalogs, `e2e/conformance_e2e.py` the surface of
the REST API, `e2e/iceberg_e2e.py` the features of Iceberg. This suite covers
the writers that work on the same table at the same time:

  * the requirements of a commit: `assert-table-uuid`, `assert-create`,
    `assert-last-assigned-field-id` and `assert-ref-snapshot-id`,
  * the writer that lost the race: it is rejected with a 409,
  * the two catalogs of the stack: they are written at the same time and they
    do not interfere with each other.

The commits of this suite carry a snapshot that points at a manifest list that
does not exist. The server does not read it, it checks the metadata of the
table only, and the table is dropped at the end of the suite.

Usage:  python3 e2e/concurrency_e2e.py
Env:    REST_URI (default http://localhost:29001/iceberg)
"""

import json
import os
import sys
import threading
import urllib.error
import urllib.request

REST_URI = os.environ.get("REST_URI", "http://localhost:29001/iceberg").rstrip("/")
CATALOGS = ("foo", "bar")
NAMESPACE = "e2e_conc"
TABLE = "e2e_conc_{catalog}"
# the snapshot the writers start from, it is the only snapshot of the table
BASE_SNAPSHOT = 900

FAILURES = []


def check(ok, message, detail=""):
    if ok:
        print(f"  ok   - {message}")
    else:
        print(f"  FAIL - {message}" + (f" ({detail})" if detail else ""))
        FAILURES.append(message)
    return ok


def note(message, detail=""):
    """A fact about the server, it is not a check."""
    print(f"  note - {message}" + (f" ({detail})" if detail else ""))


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


def snapshot(snapshot_id, sequence, parent=-1):
    """The update that adds a snapshot to the table.

    The manifest list of the snapshot does not exist, the server does not read
    it: it checks the metadata of the table only.
    """
    return {
        "action": "add-snapshot",
        "snapshot": {
            "snapshot-id": snapshot_id,
            "parent-snapshot-id": parent,
            "sequence-number": sequence,
            "timestamp-ms": 1700000000000 + snapshot_id,
            "manifest-list": f"s3://warehouse/{NAMESPACE}/manifest-{snapshot_id}.avro",
            "summary": {"operation": "append"},
            "schema-id": 0,
        },
    }


def ref(snapshot_id):
    """The update that moves the `main` reference to a snapshot."""
    return {
        "action": "set-snapshot-ref",
        "ref-name": "main",
        "type": "branch",
        "snapshot-id": snapshot_id,
    }


def requirement(snapshot_id):
    """The requirement of a client that read the table at a snapshot.

    It is the way the Iceberg REST specification asks the client to state the
    snapshot it has worked on: the server rejects the commit when the
    reference has moved on.
    """
    return [{"type": "assert-ref-snapshot-id", "ref": "main", "snapshot-id": snapshot_id}]


def create_namespace(catalog):
    status, payload = request("POST", f"/v1/{catalog}/namespaces", {"namespace": [NAMESPACE]})
    return check(status in (200, 409),
                 f"[{catalog}] create namespace '{NAMESPACE}'",
                 f"got {status} {describe(payload)}")


def create_table(catalog, table):
    # Every test of the suite starts with a table of its own. The table is
    # dropped without the purge: the snapshots of the suite point at manifest
    # lists that do not exist, the server cannot delete the data files of them.
    request("DELETE", f"/v1/{catalog}/namespaces/{NAMESPACE}/tables/{table}")
    status, payload = request("POST", f"/v1/{catalog}/namespaces/{NAMESPACE}/tables",
                              table_request(table))
    if not check(status == 200, f"[{catalog}] create table '{table}'",
                 f"got {status} {describe(payload)}"):
        return None
    # the table needs a snapshot and a reference to it, the writers of the
    # suite start from there
    status, payload = commit(catalog, table,
                              [snapshot(BASE_SNAPSHOT, 1), ref(BASE_SNAPSHOT)])
    if not check(status == 200, f"[{catalog}] the table gets its first snapshot",
                 f"got {status} {describe(payload)}"):
        return None
    return load(catalog, table)


def load(catalog, table):
    status, payload = request("GET", f"/v1/{catalog}/namespaces/{NAMESPACE}/tables/{table}")
    return as_dict(payload).get("metadata", {})


def commit(catalog, table, updates, requirements=None):
    """Commit the updates to the table, the way a client does."""
    body = {
        "identifier": {"namespace": [NAMESPACE], "name": table},
        "updates": updates,
    }
    if requirements is not None:
        body["requirements"] = requirements
    return request("POST", f"/v1/{catalog}/namespaces/{NAMESPACE}/tables/{table}", body)


def race(commits):
    """Run the commits at the same time, return their answers in order."""
    barrier = threading.Barrier(len(commits))
    answers = [None] * len(commits)

    def run(index, one_commit):
        barrier.wait()
        answers[index] = one_commit()

    threads = [threading.Thread(target=run, args=(index, one_commit))
               for index, one_commit in enumerate(commits)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return answers


def test_requirements(catalog):
    """The requirements of a commit are checked by the server."""
    print(f"the requirements of a commit ({catalog})")
    table = TABLE.format(catalog=catalog)
    metadata = create_table(catalog, table)
    if not metadata:
        return
    uuid = metadata.get("table-uuid")
    field_id = metadata.get("last-column-id")

    status, payload = commit(catalog, table, [{"action": "set-properties", "updates": {"a": "1"}}],
                             [{"type": "assert-table-uuid", "uuid": uuid}])
    check(status == 200, f"[{catalog}] a commit with the right table uuid -> 200",
          f"got {status} {describe(payload)}")

    status, payload = commit(catalog, table, [{"action": "set-properties", "updates": {"a": "2"}}],
                             [{"type": "assert-table-uuid",
                               "uuid": "00000000-0000-0000-0000-000000000000"}])
    if check(status == 409, f"[{catalog}] a commit with a wrong table uuid -> 409",
             f"got {status} {describe(payload)}"):
        check(error(payload).get("type") == "CommitFailedException",
              f"[{catalog}] the error of a failed requirement is a CommitFailedException",
              f"got {error(payload).get('type')}")
        check("UUID does not match" in error(payload).get("message", ""),
              f"[{catalog}] the error names the uuid that was expected",
              f"got {error(payload).get('message')}")

    status, payload = commit(catalog, table, [{"action": "set-properties", "updates": {"a": "3"}}],
                             [{"type": "assert-create"}])
    if check(status == 409, f"[{catalog}] a commit that expects a new table -> 409",
             f"got {status} {describe(payload)}"):
        check("already exists" in error(payload).get("message", ""),
              f"[{catalog}] the error says that the table is there already",
              f"got {error(payload).get('message')}")

    status, payload = commit(catalog, table, [{"action": "set-properties", "updates": {"a": "4"}}],
                             [{"type": "assert-last-assigned-field-id",
                               "last-assigned-field-id": field_id + 100}])
    if check(status == 409, f"[{catalog}] a commit with a wrong field id -> 409",
             f"got {status} {describe(payload)}"):
        check("last assigned field id changed" in error(payload).get("message", ""),
              f"[{catalog}] the error names the field id that was expected",
              f"got {error(payload).get('message')}")

    status, payload = commit(catalog, table, [{"action": "set-properties", "updates": {"a": "5"}}],
                             [{"type": "assert-last-assigned-field-id",
                               "last-assigned-field-id": field_id}])
    check(status == 200, f"[{catalog}] a commit with the right field id -> 200",
          f"got {status} {describe(payload)}")


def test_reference_requirement(catalog):
    """The requirement of the reference is the one of the optimistic concurrency."""
    print(f"the requirement of the reference ({catalog})")
    table = TABLE.format(catalog=catalog)
    metadata = create_table(catalog, table)
    if not metadata:
        return
    current = metadata.get("current-snapshot-id")

    status, payload = commit(catalog, table, [{"action": "set-properties", "updates": {"b": "1"}}],
                             requirement(current))
    check(status == 200, f"[{catalog}] a commit that states the current snapshot -> 200",
          f"got {status} {describe(payload)}")

    status, payload = commit(catalog, table, [{"action": "set-properties", "updates": {"b": "2"}}],
                             requirement(current + 100))
    if check(status == 409, f"[{catalog}] a commit that states a wrong snapshot -> 409",
             f"got {status} {describe(payload)}"):
        check("has changed" in error(payload).get("message", ""),
              f"[{catalog}] the error says that the reference has moved on",
              f"got {error(payload).get('message')}")

    status, payload = commit(catalog, table, [{"action": "set-properties", "updates": {"b": "3"}}],
                             [{"type": "assert-ref-snapshot-id", "ref": "no_such_ref",
                               "snapshot-id": current}])
    if check(status == 409, f"[{catalog}] a commit that states a missing reference -> 409",
             f"got {status} {describe(payload)}"):
        check("is missing" in error(payload).get("message", ""),
              f"[{catalog}] the error says that the reference is missing",
              f"got {error(payload).get('message')}")

    status, payload = commit(catalog, table, [{"action": "set-properties", "updates": {"b": "4"}}],
                             [{"type": "assert-ref-snapshot-id", "ref": "main"}])
    if check(status == 409, f"[{catalog}] a commit that expects a new reference -> 409",
             f"got {status} {describe(payload)}"):
        check("was created concurrently" in error(payload).get("message", ""),
              f"[{catalog}] the error says that the reference was created meanwhile",
              f"got {error(payload).get('message')}")


def test_stale_writer(catalog):
    """The writer that read the table before the other one committed is rejected."""
    print(f"the writer that lost the race ({catalog})")
    table = TABLE.format(catalog=catalog)
    metadata = create_table(catalog, table)
    if not metadata:
        return
    base = metadata.get("current-snapshot-id")

    status, payload = commit(catalog, table, [snapshot(base + 1, 2), ref(base + 1)],
                             requirement(base))
    check(status == 200, f"[{catalog}] the first writer commits -> 200",
          f"got {status} {describe(payload)}")

    status, payload = commit(catalog, table, [snapshot(base + 2, 2), ref(base + 2)],
                             requirement(base))
    if check(status == 409, f"[{catalog}] the second writer commits on a stale snapshot -> 409",
             f"got {status} {describe(payload)}"):
        check(error(payload).get("type") == "CommitFailedException",
              f"[{catalog}] the error of the stale writer is a CommitFailedException",
              f"got {error(payload).get('type')}")

    metadata = load(catalog, table)
    check(metadata.get("current-snapshot-id") == base + 1,
          f"[{catalog}] the table keeps the snapshot of the first writer",
          f"got {metadata.get('current-snapshot-id')}")
    ids = [item.get("snapshot-id") for item in metadata.get("snapshots", [])]
    check(base + 2 not in ids,
          f"[{catalog}] the snapshot of the stale writer is not in the table",
          f"got {ids}")


def test_two_writers(catalog):
    """Two writers that read the same table commit at the same time."""
    print(f"two writers at the same time ({catalog})")
    table = TABLE.format(catalog=catalog)
    metadata = create_table(catalog, table)
    if not metadata:
        return
    base = metadata.get("current-snapshot-id")

    answers = race([
        lambda: commit(catalog, table, [snapshot(base + 1, 2), ref(base + 1)], requirement(base)),
        lambda: commit(catalog, table, [snapshot(base + 2, 2), ref(base + 2)], requirement(base)),
    ])
    statuses = [answer[0] for answer in answers]
    check(sorted(statuses) == [200, 409],
          f"[{catalog}] one writer wins and the other one is rejected",
          f"got {statuses}")

    for status, payload in answers:
        if status == 409:
            check(error(payload).get("type") == "CommitFailedException",
                  f"[{catalog}] the error of the writer that lost the race is a "
                  f"CommitFailedException",
                  f"got {error(payload).get('type')}")

    metadata = load(catalog, table)
    ids = [item.get("snapshot-id") for item in metadata.get("snapshots", [])]
    check(len(ids) == 2,
          f"[{catalog}] the table holds the snapshot of the winner only",
          f"got {ids}")


def test_without_requirement():
    """Two writers that state nothing are not told apart by the server."""
    print("two writers without a requirement")
    catalog = CATALOGS[0]
    table = TABLE.format(catalog=catalog)
    if not create_table(catalog, table):
        return

    answers = race([
        lambda: commit(catalog, table, [{"action": "set-properties", "updates": {"writer": "1"}}]),
        lambda: commit(catalog, table, [{"action": "set-properties", "updates": {"writer": "2"}}]),
    ])
    statuses = [answer[0] for answer in answers]
    check(sorted(statuses) == [200, 200],
          f"[{catalog}] the server accepts the two changes of the two writers",
          f"got {statuses}")
    note("the server does not tell the two writers apart, the change of the "
         "first one is lost. A client has to state the requirement of the "
         "commit to get a 409.")


def test_two_catalogs():
    """The two catalogs of the stack are written at the same time."""
    print("the two catalogs at the same time")
    tables = {}
    for catalog in CATALOGS:
        table = TABLE.format(catalog=catalog)
        metadata = create_table(catalog, table)
        if not metadata:
            return
        tables[catalog] = (table, metadata)

    base = tables[CATALOGS[0]][1].get("current-snapshot-id")
    answers = race([
        lambda: commit(CATALOGS[0], tables[CATALOGS[0]][0],
                       [snapshot(base + 1, 2), ref(base + 1)], requirement(base)),
        lambda: commit(CATALOGS[1], tables[CATALOGS[1]][0],
                       [snapshot(base + 1, 2), ref(base + 1)], requirement(base)),
    ])
    statuses = [answer[0] for answer in answers]
    check(sorted(statuses) == [200, 200],
          "the two catalogs accept their writer",
          f"got {statuses}")

    uuids = {catalog: load(catalog, tables[catalog][0]).get("table-uuid")
             for catalog in CATALOGS}
    check(len(set(uuids.values())) == len(CATALOGS),
          "the two catalogs hold their own table",
          f"got {uuids}")

    snapshots = {catalog: load(catalog, tables[catalog][0]).get("current-snapshot-id")
                 for catalog in CATALOGS}
    check(all(value == base + 1 for value in snapshots.values()),
          "the two tables have moved on to their own snapshot",
          f"got {snapshots}")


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
    for catalog in CATALOGS:
        create_namespace(catalog)
    test_requirements(CATALOGS[0])
    test_reference_requirement(CATALOGS[0])
    test_stale_writer(CATALOGS[0])
    test_two_writers(CATALOGS[0])
    test_without_requirement()
    test_two_catalogs()
    cleanup()

    print()
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} check(s) failed")
        for failure in FAILURES:
            print(f"  - {failure}")
        return 1
    print("PASSED: all concurrent write checks succeeded")
    return 0


if __name__ == "__main__":
    sys.exit(main())
