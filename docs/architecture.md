# Architecture

How the code is laid out, what each core file owns, and what happens on one
write. Read [concepts](concepts.md) first for the vocabulary.

## Layout

```
src/metarelay/
├── __init__.py          re-exports metarelay.core: the whole public API
├── cli.py               the metarelay command (ls, mkdir, write, read, schema export)
├── core/                backend-neutral: the public API, and it imports no backend
├── schemas/
│   ├── __init__.py      MODULES (MetaRelay's schema modules), registered on import; JSON Schema export
│   └── definition.py    SchemaDefinition: a schema's versions, migrations, examples, NDX target, to_nwb
├── backends/
│   ├── local.py         file://, the reference backend
│   ├── labarchives.py   labarchives://, built on labapi
│   ├── elabftw.py       elabftw://, built on elabapi-python
│   ├── elabftw_client.py  the eLabFTW API calls and their error mapping
│   └── github.py        github://, the Git Data API over httpx
└── testing/
    ├── memory.py              an in-memory backend for tests, the smallest backend to read
    ├── conformance.py         the suite every backend must pass (BackendConformance)
    ├── github_fake.py         a fake GitHub API server, standard library only
    ├── labarchives_fake.py    a fake LabArchives API server, standard library only
    ├── schemas.py             check_schema_definition, the checks every schema passes
    ├── labarchives_smoke.py   a live check DSST runs against real LabArchives
    └── labarchives_cassettes.py  records traffic, and compares the fake with it
```

Backends find each other through entry points, not imports. Each registers
under the `metarelay.backends` group in `pyproject.toml`, keyed by URI
scheme, and `connect()` imports only the one a URI names. So a missing extra
(no `labapi`) only matters to someone who uses that backend, and a
third-party package can add a backend without changing MetaRelay.

## What each file in `core/` owns

| File | Owns |
| --- | --- |
| `backend.py` | The `Backend` protocol and the two it splits into by login flow (`OpenBackend`, `RedirectBackend`), and `connect()`, `begin_login()`, `complete_login()`, `auth_flow()`. Finds and loads the backend for a URI scheme from entry points. Turns every loading failure into `ConfigurationError` |
| `session.py` | The `Session` protocol every backend implements, and `StoredRecord` (a record plus its receipt). Backends don't inherit from it. `isinstance(obj, Session)` checks the methods exist |
| `destination.py` | Parsing and normalizing destination URIs. Refuses a URI with a username or password in it, so credentials never land in a receipt or an error |
| `auth.py` | `AuthFlow` (none, token, redirect) and `LoginChallenge`, the plain data a redirect login passes between its two halves |
| `config.py` | `DestinationConfig` and `TokenConfig`: how credentials reach a backend. A config reads environment variables only under its own prefix, and never echoes a value in an error |
| `record.py` | `Record`, the envelope that moves between destinations. Validates its payload against the schema registry when created. `upgrade_record`, the only thing that upgrades a record to a newer schema version |
| `registry.py` | `SchemaRegistry` and `register_schema`. Validates a payload and returns its normal form, the exact JSON a backend saves. Refuses schemas that would drop unknown keys or couldn't read back what they save. Holds every version of a schema and the migrations between them, runs them (`upgrade_payload`), and exports a version's JSON Schema |
| `model.py` | `MetaRelayModel`, the base of every public model. Turns pydantic's errors into `metarelay.ValidationError`, without pydantic's input values in the message. `SchemaModel`, the base for payload models |
| `path.py` | `LogicalPath` (a tuple of names) and `Container` (a path plus the backend's own ID). Rejects only names unsafe on every backend |
| `checksum.py` | `record_checksum` (SHA-256 of canonical JSON, without `updated_at`) and `preview_checksum` |
| `conflict.py` | `WriteMode`, `WriteAction`, and `decide_write`: the one function that decides write, skip, or `ConflictError`, for every backend |
| `receipt.py` | `Receipt`, `FileReceipt`, and `SyncIndex`, the receipts an application keeps between writes |
| `preview.py` | Readable previews. A renderer turns a record into headings and tables; formatters turn those into HTML and Markdown. Backends store the result and never build markup themselves |
| `errors.py` | The error classes. Every backend translates its native errors into these, with no URL, token, or signature in the message. Also `DuplicateNameWarning`, for a listing that told same-named siblings apart |

`metarelay.schemas` sits on top of the core and imports no backend. It holds
the `SchemaDefinition` descriptor that MetaRelay's schema modules and
applications both use, and the list of MetaRelay's own modules. Importing
`metarelay` registers those in the default registry. Their `to_nwb`
builders live in separate modules, imported only when loaded, so `pynwb`
stays in the `nwb` extra. See [Schemas](schemas.md).

Rules that keep the core neutral:

- Conflict rules live only in `decide_write`. A backend works out the
  checksums of what's at the destination, then asks.
- Previews come only from `render_preview`.
- A backend raises only `metarelay` errors.

## One write, from `connect()` to the receipt

This traces the
[`save_metadata` example](../examples/save_metadata/README.md) against a
folder:

```python
session = connect("file:///Users/me/metadata")
receipt = session.write_record(where, record, prior_receipt=prior)
```

1. **`connect(uri)`** (`core/backend.py`) calls `Destination.parse(uri)`
   (`core/destination.py`), which refuses credentials in the URI and
   normalizes it: lowercase scheme and host, no trailing `/`.
2. `load_backend("file")` reads the `metarelay.backends` entry points, finds
   `file = "metarelay.backends.local:LocalBackend"`, imports it, and checks
   it has a valid `auth_flow` and the methods that flow needs: `open()` for
   `NONE` and `TOKEN` (`OpenBackend`), `begin_login()` and `complete_login()`
   for `REDIRECT` (`RedirectBackend`).
3. `LocalBackend.auth_flow` is `NONE`, so `connect()` calls
   `LocalBackend.open(destination, config)`. A `REDIRECT` backend such as
   LabArchives would raise `ConfigurationError` here, pointing to
   `begin_login()`.
4. `open()` (`backends/local.py`) checks that the folder exists, resolves
   symlinks, and returns a `LocalSession` whose destination is the folder's
   one canonical URI. Receipts are keyed by that URI, so every spelling of
   the same folder finds the same receipts. The session also reads the
   folder's `destination_id` from `.metarelay/destination.json` (made on the
   first write), so receipts are still found after the folder moves.
5. Before the write, **`Record(...)`** (`core/record.py`) validated the
   envelope and passed the payload to
   `default_registry.validate_payload` (`core/registry.py`), which stored it
   in normal form.
6. **`session.write_record(where, record, prior_receipt=prior)`** walks to
   the container's folder. A missing folder is `NotFoundError`, since only
   `ensure_container` creates one.
7. It reads what is there now: the record's `.json` and its `.md` preview.
   It computes `record_checksum` of the stored record and `preview_checksum`
   of the stored preview (`core/checksum.py`).
8. **`decide_write`** (`core/conflict.py`) compares those with the new
   record's checksum and with `prior`:
   - `force` mode: write;
   - nothing there: write (unless its entry was edited, below);
   - `create` mode with a record there: `ConflictError`;
   - content other than the new record's or the one `prior` describes:
     `ConflictError`;
   - a record that differs from the one MetaRelay last wrote there
     (`written_checksum`: here `.metarelay/records/<id>`; GitHub keeps it
     in `.metarelay.json`, LabArchives in the attachment's caption), unless
     it is the new record's content: `ConflictError`, even when `prior` was
     read after the edit;
   - a preview edited since `prior`: `ConflictError`;
   - otherwise, skip if the content is already the same, or write.

   Where several records share one preview (an eLabFTW entry), the backend
   passes `entry_edited` instead: a hand edit anywhere in the entry is a
   `ConflictError` for every write into it, new records too, until `force`.

   On `ConflictError` nothing is written.
9. On write, `render_preview(record).markdown` (`core/preview.py`) builds the
   table. The `.json` and `.md` are written atomically, then the folder's
   `.metarelay/` index, preview and record checksums, and history line are
   updated. On skip, a record edited by hand to exactly the new content gets
   its record checksum updated, so later writes don't conflict.
10. `write_record` reads the record back and returns its **`Receipt`**
    (`core/receipt.py`): destination, container, record ID, schema,
    `checksum`, the backend's `conflict_token` (here the SHA-256 of the
    `.json` file), `preview_checksum`, and the folder's `destination_id`.
11. The caller keeps it with `SyncIndex.put(receipt)`, keyed by destination,
    path, and record ID, and next time passes
    `SyncIndex.get(session, path, record_id)` as `prior_receipt`. Given the
    session, `get` falls back to a receipt with the same `destination_id`
    saved under an older URI.

LabArchives follows the same steps from step 6, with notebook pages for
folders and entries for files. Its login replaces steps 3 and 4:
`begin_login()` returns a link, and `complete_login()` turns the redirect's
query parameters into a `LabArchivesSession`.

eLabFTW and GitHub also follow the same steps from step 6, with experiments
and commits. Both are `TOKEN` backends, so step 3 calls their `open()`
with the token from the config, as it does for the local backend.
