# Concepts

MetaRelay moves **records** to **destinations**. The ideas below are the
same for every backend.

## The pieces

| Concept | What it is |
| --- | --- |
| **Record** | A JSON document: `schema_id`, `schema_version`, `record_id`, `context` and `payload`. The payload is checked against its schema when the record is created. |
| **Schema** | A Pydantic model registered under an ID and version, for example `fiber_photometry.implant` v1. It must set `extra="forbid"` or `"allow"`, so unknown keys are never dropped silently. A `SchemaDefinition` registers every version of a schema with the migrations between them. Records are never upgraded on their own: `upgrade_record` does it when you ask. See [Schemas](schemas.md). |
| **Destination** | A URI that picks the backend: `file:///…`, `labarchives://…`, `elabftw://…`, `github://…`. |
| **Session** | An open connection to one destination. `connect(uri)` returns one. |
| **Container** | Where records live, named by a **LogicalPath** such as `("Fiber study", "Cohort A")`. Each backend maps it to what it has: folders, notebook pages, eLabFTW categories and entries. Only `ensure_container` creates one; listing, reading or writing a missing container raises `NotFoundError`, so a typo isn't mistaken for an empty container. `ensure_container(path, holds_records=True)` asks for a container that holds only records (a notebook page where the backend has one). |
| **Receipt** | What MetaRelay knows about a record after writing or reading it, including its checksum. Keep receipts (in a `SyncIndex`) to detect conflicts next time. |
| **Preview** | A readable table of the record, stored next to it, so people never have to read raw JSON. |

## Writing a record

```
             ┌────────────── your receipt from last time
             ▼
  record ──► write_record ──► compare with what's at the destination now
                                   │
          ┌────────────────────────┼─────────────────────────┐
          ▼                        ▼                         ▼
   nothing there,          same as your record,       changed by someone
   or only your own        nothing to do              else since your
   earlier version                                    receipt
          │                        │                         │
        WRITE                    SKIP                 ConflictError
```

## Write modes

| Mode | If the record already exists |
| --- | --- |
| `upsert` (default) | Update it, unless it changed at the destination since your receipt. Without a receipt, only an identical record is accepted. |
| `create` | Always `ConflictError`. |
| `force` | Overwrite it. Use only after the user chose to. |

Edits made directly to the preview (a notebook entry, or the `.md` file) also count as a
change at the destination, so they are not overwritten silently. That holds
even if you read the record after the edit: a read returns the JSON, not the
preview, so its receipt still describes the preview MetaRelay last wrote.
MetaRelay also keeps the checksum of the record as it last wrote it, so a
hand edit to the stored record itself (the `.json` file on disk or on GitHub,
the JSON attachment in LabArchives) is caught the same way, after a read too.
Writing exactly the edited record is not a conflict: nothing is lost, and
MetaRelay takes it as its own last write. Two cases are caught only if your
receipt is from before the edit:

- eLabFTW keeps the record JSON in the entry's `metadata.metarelay.records`,
  outside the body and fields it checksums, so an edit made there (in
  eLabFTW's metadata editor) is one of them.
- A record written by MetaRelay 0.3 or earlier has no stored record checksum
  until its next write.

## Handling a conflict

`ConflictError` means someone changed the record at the destination since
your receipt. MetaRelay never picks a winner. Show the person both versions
(`read_record` returns theirs), and let them choose:

- **Keep their change:** copy it into your record, then write it with
  `mode=WriteMode.FORCE`. Your record now holds both.
- **Keep yours:** write it with `mode=WriteMode.FORCE`.

`read_record` returns the stored record (the JSON), not the preview. If the
preview was also edited by hand, the stored record doesn't hold that edit,
and using it as "their version" drops the edit without a word.
`error.preview_edited` is `True` in that case, even when the conflict is
about the record itself or MetaRelay can't list the edit (`preview_diff` is
`None`). Before offering their stored version, check it, and send the person
to the preview instead.

The [quickstart](quickstart.md#from-python) wraps this in a `write()` helper
that stops on a conflict unless the person already chose to replace the
change.

### What a conflict check can't catch

A write checks the destination against your receipt just before it saves.
That catches changes made before the check. On the remote backends (GitHub,
LabArchives, eLabFTW) it can miss a change made between the check and the
save, because none of those services lets MetaRelay save only if the
destination is exactly as it was at the check. So on those backends a
conflict check is best effort, not a lock.

| Backend | A change made between the check and the save |
| --- | --- |
| GitHub | A new commit is caught, but a rollback of the branch is undone ([GitHub](github.md#conflicts)) |
| LabArchives | Can be overwritten, mixed with your write, or duplicated ([LabArchives](labarchives.md#edits-made-in-labarchives)) |
| eLabFTW | Can be overwritten, including edits to other records in the entry ([eLabFTW](elabftw.md#edits-made-in-elabftw)) |
| Local folder | `create` is enforced. Other modes assume one writer per container at a time |

For apps built on MetaRelay:

- Handle `ConflictError` by letting the person choose, as above.
- Don't tell people that a save rules out a clash with someone else's edit.
- Avoid saving the same record from two places at once.

### When someone edited the preview

The `ConflictError` for an edit to the preview says what changed. Its
`preview_diff` lists each table row whose value differs from what MetaRelay
wrote, and whether that list is complete. To keep the edits, `accept_edits`
copies them into the record and writes it, so the JSON and the preview agree
again:

```python
from metarelay import ConflictError, accept_edits

try:
    session.write_record(path, record, prior_receipt=receipt)
except ConflictError as error:
    diff = error.preview_diff
    if diff is None or not diff.complete:
        raise  # another kind of conflict, or changes MetaRelay can't list
    for edit in diff.edits:
        print(edit.describe())  # Metadata · fiber.core_um: '400' → '200'
    if person_accepts():
        written = accept_edits(session, path, record, diff)
        record = written[record.record_id].record  # now holds the edits
```

The JSON stays the source of truth: MetaRelay never takes a value from the
preview by itself, only when your code calls `accept_edits`. Keep the
returned record: writing your old copy again would undo the edits.

Each value goes back where the generic preview showed it (`Context` rows
into `context`, `Metadata` rows such as `fiber.core_um` into `payload`),
converted to the type it replaces, and the result is validated. If any edit
can't be applied, nothing is written and `ValidationError` says why: an edit
to a value your record also changed, an added or removed row, a value that
isn't a number where one was, or a schema with its own renderer.
`apply_edits(record, edits)` does the copying without writing.

On eLabFTW one entry holds several records, and the diff lists edits to all
of them. `accept_edits` reads the other records, applies their edits, and
writes them too, because a forced write rebuilds the whole entry. Like any
forced write, it overwrites a change someone makes at the same moment.

`complete` is `False` when someone also changed something MetaRelay can't
list, such as text added between the tables: look at the entry and copy what
you want by hand. The written values come from rendering the stored record
again, so if a MetaRelay upgrade or a schema's renderer changed how a value
reads since the last write, that row shows up as an edit too. On a local
folder or GitHub the diff lists no edits instead, as it does when someone
edited the `.json` but not the preview: MetaRelay can't tell old values from
a person's edits.

The `metarelay` command does the same: `metarelay write` lists the edits,
and `metarelay write --accept-edits` accepts them and updates your JSON file.

## Many calls in one task

When one task makes several calls, such as listing an experiment's folders
and then its records, wrap them in `with session.operation():`. Every
backend accepts it, so the same code works whatever the URI. Inside the
block a backend may reuse what an earlier call read, so changes others make
during the block may not be seen. It never reuses what a conflict check
reads, and it sees its own writes at once. Today only LabArchives reuses
anything ([LabArchives](labarchives.md#many-calls-in-a-row)); the other
backends are already fast here and run the calls as they are.

`operation()` is only for speed. It doesn't lock anything, group writes
together, or undo them if one fails. Leaving it out doesn't make a write
safer either: reads are fresher, but the gap between the conflict check and
the save is still there ([above](#what-a-conflict-check-cant-catch)).

## Errors

Every backend raises the same errors, all subclasses of `MetaRelayError`:

| Error | Means |
| --- | --- |
| `ConfigurationError` | Bad URI or config, or the backend's extra isn't installed |
| `AuthenticationError` | Login failed |
| `PermissionDeniedError` | Logged in, but not allowed |
| `BackendUnavailableError` | Couldn't reach the destination |
| `NotFoundError` | No such container or record |
| `ConflictError` | The write would overwrite someone else's change |
| `ValidationError` | A record, payload or name is invalid |

A `ValidationError` from a model also lists each problem in `details`: the
field's path (`loc`), what is wrong (`msg`) and pydantic's code for it
(`type`), so an app can show each one next to its field. For a `Record`, a
payload problem's path starts with `payload`. Neither the message nor
`details` copies the bad input in, but the problem text is passed through as
the model gives it: a validator that names the value in its own message
shows that value.

## Credentials

The LabArchives, eLabFTW, and GitHub configs read each setting you don't
pass from a `METARELAY_<BACKEND>_*` environment variable, such as
`METARELAY_GITHUB_TOKEN`. The backend pages list them. MetaRelay keeps
credentials in memory for the session and never saves them.

MetaRelay never looks for a `.env` file on its own. Name it with
`_env_file=`, a supported argument despite the underscore (it comes from
`pydantic-settings`). From the
[`credentials_env_file` example](../examples/credentials_env_file.py):

<!-- example: credentials_env_file.py#env-file -->
```python
session = connect(uri, GitHubConfig(_env_file=env_file))
```

Variables already set in the environment win over the file. Add `.env` to
your `.gitignore` so credentials are never committed.

## Backends and the conformance suite

A backend sets `name` and `auth_flow`, then implements the methods its flow
needs: `open()` for `NONE` and `TOKEN` (`OpenBackend`), or `begin_login()`
and `complete_login()` for `REDIRECT` (`RedirectBackend`). MetaRelay checks
this when it loads the backend.

A backend is done when it passes the conformance suite. It ships in
`metarelay[testing]`, so a backend in another package can run the same
checks:

```python
import pytest
from metarelay import connect
from metarelay.testing import BackendConformance


class TestMyBackend(BackendConformance):
    @pytest.fixture
    def session(self):
        session = connect("mybackend://test-server")
        yield session
        session.close()
```

`metarelay.testing.MemorySession` is an in-memory backend for testing code
that uses MetaRelay without touching disk.

## The local backend

`file:///path/to/folder` stores each container as a folder. The folder must
already exist.

- `{id}.json` is the record and the source of truth; `{id}.md` is its preview.
- `.metarelay/index.json` lists which files are records. Delete it, and it is
  rebuilt from the `.json` files.
- `.metarelay/history.jsonl` gets one line per write.
- `.metarelay/previews/{id}` and `.metarelay/records/{id}` hold the checksums
  of the preview and the record as MetaRelay last wrote them, so a hand edit
  to either file is a conflict even after a read. MetaRelay 0.3 doesn't keep
  `records/{id}`, so a 0.3 write to the same folder makes MetaRelay ignore it
  (its preview checksum no longer matches) instead of taking that write for
  a hand edit.
- Names that are unsafe on any common filesystem are rejected everywhere
  (`\ : * ? " < > |`, a trailing dot or space, `CON`, `NUL`, …). Names
  starting with `.` are reserved.
- Names are compared ignoring case and Unicode spelling, on every OS. A name
  that matches an existing one only that way (`study` next to `Study`, or
  record `Implant-M1` next to `implant-M1`) is refused, so a folder behaves
  the same on macOS, Windows and Linux.
- Every `.json` in a container is a record, except files written with
  `write_file`. A `.json` that isn't a valid record makes listing fail with
  an error naming the file, rather than the record silently disappearing.
  So give MetaRelay its own folder, not one where an app keeps other `.json`
  files.
- The same folder always gets the same destination URI (`lab data` and
  `lab%20data`, or a symlinked path, are one destination), so receipts match.
- The folder itself identifies the destination, not its path. The first write
  stores an ID in the folder's `.metarelay/destination.json`, and every
  receipt carries it as `destination_id`. Move, rename, or mount the folder
  somewhere else, and `receipts.get(session, path, record_id)` still finds
  the receipt saved under the old URI, so the next write is an update, not a
  conflict. The receipt saved after that write replaces the old one. Pass the
  session, not `session.destination`: a bare URI only matches receipts saved
  under that exact URI, and warns. `metarelay write --receipts` does this for
  you.
- Don't delete `.metarelay/destination.json`: it is the folder's identity,
  not a cache like `index.json`. Without it the next write makes a new ID,
  and receipts saved until then stop following the folder when it moves.
- Receipts saved before MetaRelay kept these IDs still match while the folder
  stays where it was. Write once at the old path before moving it.
- Copies of a folder share its ID, so they are one destination. That is what
  a folder synced to several computers needs: whichever computer wrote last,
  its receipt is the one used. For a copy you mean to keep separate, delete
  the copy's `.metarelay/destination.json` before writing to it. Conflicts
  are still decided on content, so a record changed in one copy is never
  overwritten without `force`.
- `create` is enforced even with two writers. Other modes assume one writer
  per folder at a time.
