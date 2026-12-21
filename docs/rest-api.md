# the REST API of the server

What the Gravitino `iceberg-rest-server` answers: the endpoints of the Iceberg REST
specification, the deviations of Gravitino 2.0.0 from it and the semantics of the commit
endpoint, where the optimistic concurrency of the writers lives.

[the README](../README.md) — the paths of this page are relative to the root of the repository.

## the REST surface

The server answers on the endpoints of the [Iceberg REST
specification](https://iceberg.apache.org/docs/latest/rest-catalog/). The catalog is selected with the
prefix of the path (`/v1/foo/...`) or with the `warehouse` parameter of the config endpoint
(`GET /v1/config?warehouse=foo`).

`e2e/conformance_e2e.py` walks the whole surface and checks the answers, the error codes included. The
table below is what Gravitino 2.0.0 answers, the deviations from the specification are in **bold**:

| endpoint | Gravitino 2.0.0 | the specification asks for |
| --- | --- | --- |
| `GET /v1/config?warehouse=<catalog>` | 200, the defaults of the catalog | the same |
| `GET /v1/config?prefix=<catalog>` | 200, **the defaults are empty** | the catalog is resolved |
| `POST /v1/{prefix}/namespaces` | 200 | the same |
| `GET /v1/{prefix}/namespaces` | 200 | the same |
| `GET /v1/{prefix}/namespaces/{ns}` | 200, the name and the location of it | the same |
| `HEAD /v1/{prefix}/namespaces/{ns}` | 204 | the same |
| `POST /v1/{prefix}/namespaces/{ns}/properties` | 200, **the properties are not stored** | the properties are stored |
| `GET /v1/{prefix}/namespaces/{ns}/properties` | **405** | the properties of the namespace |
| `POST /v1/{prefix}/namespaces/{ns}/tables` | 200, the `format-version` property is checked, it has to be between 1 and 3 | the same |
| `GET /v1/{prefix}/namespaces/{ns}/tables` | 200, **`maxResults` is ignored**, `next-page-token` is `null` | the server pages the answer |
| `GET /v1/{prefix}/namespaces/{ns}/tables/{t}` | 200, the metadata of the table | the same |
| `HEAD /v1/{prefix}/namespaces/{ns}/tables/{t}` | 204 | the same |
| `POST /v1/{prefix}/namespaces/{ns}/tables/{t}` | 200, the requirements of the commit are checked, a commit that lost the race is **409** | the same |
| `POST /v1/{prefix}/tables/rename` | 204 | the same |
| `POST /v1/{prefix}/namespaces/{ns}/register` | 200 | the same |
| `POST /v1/{prefix}/namespaces/{ns}/views` | 200 | the same |
| `GET /v1/{prefix}/namespaces/{ns}/views/{v}` | 200 | the same |
| `POST /v1/{prefix}/namespaces/{ns}/register-view` | 200 | the same |
| `POST /v1/{prefix}/namespaces/{ns}/tables/{t}/metrics` | 204 | the metrics of the table |
| `POST /v1/{prefix}/namespaces/{ns}/tables/{t}/plan` | 200, the plan of the scan | the same |
| `GET /v1/{prefix}/namespaces/{ns}/tables/{t}/credentials` | **400**, there is no credential provider | the server vends the credentials |
| `GET /v1/{prefix}/namespaces/{ns}/tables/{t}/branches` | **404** | the branches of the table |
| `POST /v1/{prefix}/transactions` | **404** | the transactions of the catalog |

The error of an answer carries the type of the exception and the stack trace of the server:

```json
{
  "error": {
    "message": "Table does not exist: e2e_db.no_such_table",
    "type": "NoSuchTableException",
    "code": 404,
    "stack": ["org.apache.iceberg.exceptions.NoSuchTableException: ..."]
  }
}
```

| situation | the answer |
| --- | --- |
| a table that does not exist | 404 `NoSuchTableException` |
| a namespace that does not exist | 404 `NoSuchNamespaceException` |
| a request the server cannot parse | 400 `BadRequestException` |
| a namespace that still holds a table | 409 `NamespaceNotEmptyException` |

Two traps of the server, both of them hit when the object store is cleaned by hand:

- a table whose metadata file is gone cannot be dropped with `purgeRequested=true`: the server has to
  read the metadata to delete the data files, it answers 500 and the table stays in the catalog. A
  drop without the purge works, `e2e/cleanup.py` falls back to it.
- the server keeps the metadata of the tables in a cache. A table whose metadata file is gone is
  still served from that cache, while `HEAD` on it answers 500.

## the commit endpoint

`POST /v1/{prefix}/namespaces/{ns}/tables/{t}` commits the changes of a client to a table. The body
names the table, states what the client has read and lists the updates it wants to apply:

```json
{
  "identifier": {"namespace": ["e2e_db"], "name": "e2e_table_foo"},
  "requirements": [{"type": "assert-ref-snapshot-id", "ref": "main", "snapshot-id": 900}],
  "updates": [{"action": "set-snapshot-ref", "ref-name": "main", "type": "branch", "snapshot-id": 901}]
}
```

The requirements are the optimistic concurrency of the client: they state what the client has read.
The server checks them against the table it holds and refuses the commit when they do not hold any
more. It answers 409 `CommitFailedException` then:

| requirement | what it states | the message of the refusal |
| --- | --- | --- |
| `assert-create` | the table is new | `Requirement failed: table already exists` |
| `assert-table-uuid` | the uuid of the table | `Requirement failed: UUID does not match: expected <uuid> != <uuid>` |
| `assert-last-assigned-field-id` | the last field id of the schema | `Requirement failed: last assigned field id changed: expected id 101 != 1` |
| `assert-ref-snapshot-id` | the snapshot of a reference | `Requirement failed: branch main has changed: expected id 1000 != 900` |

A requirement the server does not know is a 400 `BadRequestException`, the same way an unknown update
action is.

The requirement of the reference is the one that keeps the writers apart. It names the reference
(`ref`, `main` here) and the snapshot the client has worked on (`snapshot-id`):

| the reference | the snapshot of the client | the answer |
| --- | --- | --- |
| it is there | the current one | 200 |
| it is there | another one | 409 `Requirement failed: branch main has changed: expected id 1000 != 900` |
| it is not there | any | 409 `Requirement failed: branch or tag nope is missing, expected 900` |
| it is there | none, the client expects a new reference | 409 `Requirement failed: branch main was created concurrently` |

A commit without a requirement is applied as it comes. Two clients that write to the same table at
the same time are both answered 200, the change of the first one is lost. The 409 is only there for
the client that states the requirement.

The server understands every update action of the specification: `upgrade-format-version`,
`add-schema`, `set-current-schema`, `add-spec`, `set-default-spec`, `add-sort-order`,
`set-default-sort-order`, `add-snapshot`, `set-snapshot-ref`, `remove-snapshots`,
`remove-snapshot-ref`, `set-location`, `set-properties`, `remove-properties`,
`remove-partition-specs`, `remove-schemas`, `add-encryption-key` and `remove-encryption-key`. The
two view actions (`add-view-version`, `set-current-view-version`) are refused for a table, and
`assign-uuid` does not replace the uuid of a table that exists (the server answers 500
`IllegalStateException`).

The `upgrade-format-version` action is the one action that is not checked: it takes the version it
is given, so a client can write a table of the version 4, although the create path stops at 3 (see
[the format version of the
tables](format-version.md#a-client-can-go-past-the-limit-of-the-server)).

`e2e/concurrency_e2e.py` checks the requirements one by one, the writer that lost the race and the
two catalogs of the stack, that are written at the same time and do not interfere with each other.

## the location of a namespace

A namespace that is created without a location gets the root of the warehouse of its catalog:
`s3://warehouse/probe_ov`. The name of the catalog is not part of it, so the same namespace name
means the same path in the two catalogs of the stack. What keeps the two apart is the object
store: the catalog `foo` writes into the bucket of `foo-silo`, the catalog `bar` into the bucket of
`bar-silo`.

A client that is configured for the endpoint of the wrong catalog reads the data files of the
other catalog, the metadata of the table comes from the server of its own catalog and the path of
the data files is the same in both stores. That is the reason why every client of the test
configures the endpoint of the object store of its own catalog (see [the
clients](clients.md#client-configuration)).
