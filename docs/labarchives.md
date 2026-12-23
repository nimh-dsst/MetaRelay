# LabArchives

The `labarchives://` backend writes records into LabArchives notebooks through
[`labapi`](https://github.com/nimh-dsst/labapi).

```bash
pip install 'metarelay[labarchives]'
```

## Logging in

LabArchives uses a browser login, so there is no `connect()`. Use
`begin_login` and `complete_login` instead. This comes from the shared login
helper the [examples](examples.md) use, `examples/login.py`:

<!-- example: login.py#browser-login -->
```python
challenge = begin_login(uri, callback_url, config)
# The person logs in at challenge.auth_url. LabArchives then sends their
# browser to callback_url?email=...&auth_code=..., and those query
# parameters finish the login.
redirected = browser(challenge.auth_url)
params = dict(parse_qsl(urlsplit(redirected).query))
session = complete_login(challenge, params, config)
```

`browser` stands for whatever gets the person to `challenge.auth_url` and
returns the address LabArchives sent them back to. A web app redirects to the
link and serves `callback_url` itself. A terminal script prints the link and
asks the person to paste the address (`ask_in_terminal` in the helper).

`config` is a `LabArchivesConfig` holding the institution's API key pair:

```python
from metarelay.backends.labarchives import LabArchivesConfig

config = LabArchivesConfig(akid="...", akpass="...")
```

### Credentials

`LabArchivesConfig()`, or `None` in place of a config, reads
`METARELAY_LABARCHIVES_AKID`, `METARELAY_LABARCHIVES_AKPASS`, and
`METARELAY_LABARCHIVES_API_URL` for anything not passed:

```sh
# .env
METARELAY_LABARCHIVES_AKID=...
METARELAY_LABARCHIVES_AKPASS=...
```

MetaRelay reads a `.env` file only when you name it: see
[Credentials](concepts.md#credentials).

**Moving from `labapi`'s `.env` (ChronoXIV).** `labapi.Client()` loads `.env`
by itself and reads `ACCESS_KEYID`, `ACCESS_PWD`, and `API_URL`. MetaRelay
doesn't accept those names, since they are too generic to be sure they mean
LabArchives. Rename them to `METARELAY_LABARCHIVES_AKID`,
`METARELAY_LABARCHIVES_AKPASS`, and `METARELAY_LABARCHIVES_API_URL`, and pass
the file with `_env_file=`. If `ACCESS_KEYID` is set in the environment and the new key isn't,
the `ConfigurationError` names the new variables.

### From the command line

The `metarelay` command logs in the same way. Set the key pair in the
environment first (see [Credentials](#credentials)):

```sh
metarelay ls labarchives://api.labarchives.com
```

It prints a login link to standard error. Open it in any browser, on this
computer or another one, and log in. The browser then goes to an address that
won't load. Copy that address and paste it at the prompt. It isn't shown as
you paste. This works over SSH too.

No login is saved, so each command asks again. Without a terminal to paste
into (a cron job, say), the command stops with an error instead of waiting.

## Opening a notebook

From the
[`open_labarchives_notebook` example](../examples/open_labarchives_notebook/README.md),
with `notebook` a notebook name and `inside` a `LogicalPath` within it
(`ROOT` for the notebook itself):

<!-- example: open_labarchives_notebook/open_labarchives_notebook.py#open-notebook -->
```python
# A LabArchives session's top-level containers are the account's notebooks.
notebooks = [container.name for container in session.list_containers(ROOT)]
if notebook not in notebooks:
    raise NotFoundError(f"No notebook named {notebook!r}. Yours: {', '.join(notebooks)}.")

# One operation reads each folder on the way to `where` once for both
# calls below, instead of once per call.
where = LogicalPath((notebook, *inside.parts))
with session.operation():
    # Folders and pages inside it. holds_records is True for a page.
    containers = session.list_containers(where)

    # Records are found by caption, on the page itself or on the
    # "MetaRelay records" page of a folder.
    records = {stored.record.record_id: stored for stored in session.list_records(where)}
```

## Where things go

| MetaRelay | LabArchives |
| --- | --- |
| First path name (`"Lab Notebook"`) | A notebook. It must already exist: MetaRelay never creates notebooks, so a typo is `NotFoundError` instead of a stray notebook |
| Names in the middle | Folders |
| The last name | A folder, or a page. `ensure_container(path, holds_records=True)` creates a page; without it, a folder |
| Records and files in a page | On that page |
| Records in a folder or notebook | On the `MetaRelay records` page inside it, created on the first write |
| Files (`write_file`) in a folder or notebook | On the `MetaRelay files` page inside it |
| One record | A rich-text entry that shows the record as tables, plus a JSON attachment `<record_id>.json` captioned `MetaRelay record \| <record_id> \| preview <entry ID> \| checksum <sha256> \| record <checksum>`: it names that entry, and records the entry's checksum and the record's checksum as of MetaRelay's last write |

Pages made in LabArchives count too: if `Equipment` is a page, records written
to `("Lab Notebook", "Study", "Equipment")` go on it. A page can't contain
anything, so creating a container inside one raises `ValidationError`.
Listings mark pages with `Container.holds_records`.

If a folder and a page in the same place share a name (a cohort folder named
`Equipment` next to the `Equipment` page, say), records use the page and
container operations use the folder.

### Notebooks, folders, and pages with the same name

LabArchives lets two notebooks share a name, and two folders or two pages in
the same place. It is common: LabArchives names new notebooks `My Notebook`.
MetaRelay never renames anything in LabArchives. Instead, a name in a path
can carry the LabArchives ID: `My Notebook (nbid <ID>)` for a notebook, with
its notebook ID, and `Cohort (id <ID>)` for a folder or page, with its tree
ID. [ADR 0004](adr/0004-labarchives-duplicate-names.md) records why.

- Only that form carries an ID. `Session (2)` or `Run (7)` is an ordinary
  name, found and created as written, even next to a folder named
  `Session`. So is `Cohort (nbid 5)` for a folder: `nbid` is for notebooks.
- `list_containers` adds the ID to a name that more than one notebook, more
  than one folder, or more than one page in that place has. It adds it to
  every node with that name, whatever its kind, and warns with
  `DuplicateNameWarning`. Names nothing else shares are listed as they are,
  and one folder and one page with the same name keep their plain name, as
  above. Every listed name works as a path name, so `container.path` from a
  listing finds that container, for records and for container operations.
- A plain name that more than one notebook (or folder, or page) has raises
  `ConflictError`, which names the ones to use instead:
  `You have 2 notebooks named 'My Notebook'. Use 'My Notebook (nbid NB1)' or 'My Notebook (nbid NB2)', or rename one in LabArchives.`
- The ID wins. If pages `Run` with IDs 7 and 9 sit next to a page someone
  literally named `Run (id 7)`, the path name `Run (id 7)` finds page 7. The
  literal page is listed with its own ID added, `Run (id 7) (id 12)`, so no
  two nodes are listed under one name. A name like `Run (id 8)` finds a page
  literally named so when no page `Run` has ID 8.
- A mistyped ID raises `NotFoundError`, which names the IDs there are, and
  `ensure_container` creates nothing:
  `'Lab Notebook/Study' has no folder or page named 'Cohort' with ID 'typo'. Use 'Cohort (id 1234)' or 'Cohort (id 5678)'.`
  This applies when something in that place has the name before the
  parentheses. Otherwise the name is new, and `ensure_container` creates it
  as written.
- An ID is percent-encoded where a path name can't hold it: `/` is written
  `%2F`, and `%`, parentheses, spaces, and control characters are encoded
  too. Listings already show IDs that way. LabArchives IDs look like base64,
  which can contain `/`.
- A name a path can't hold as it is (one with `/`, like a dated folder
  `11/12/2026`, or with spaces at either end) is listed with its ID too, and
  listing it warns with `DuplicateNameWarning`. In the ID form the name is
  percent-encoded where it has to be: `11%2F12%2F2026 (id <ID>)`. `%` in the
  name is always encoded (`50%25 done (id <ID>)`), so the name decodes back
  exactly; a name listed plainly, like `50% done`, is written as it is.

To show the warning to a user, catch it. Python shows a warning once per
place in the code by default, so set it to `"always"` to see it on every
listing:

```python
import warnings

from metarelay import DuplicateNameWarning

with warnings.catch_warnings(record=True) as caught:
    warnings.simplefilter("always", DuplicateNameWarning)
    notebooks = session.list_containers(ROOT)
notes = [str(w.message) for w in caught if issubclass(w.category, DuplicateNameWarning)]
```

`metarelay ls` does this, and prints each warning as `metarelay: warning: ...`.

The `MetaRelay records` and `MetaRelay files` pages belong to their folder,
so they aren't listed as containers and can't be created with
`holds_records=True`. Other entries on any page are left alone.

Records Chronoxiv wrote before it used MetaRelay (`ChronoXIV metadata | ...`
captions) are a different format and aren't read here. Chronoxiv's own
migration converts them.

## Errors

LabArchives error 4547 (not the notebook's owner) raises
`PermissionDeniedError`; bad credentials and expired sessions raise
`AuthenticationError`. Any other LabArchives error, and network failures,
raise `BackendUnavailableError`. That includes error 4999 ("your request
contained bad information"), which is what LabArchives answers for an ID that
names nothing. It is a general code, so MetaRelay does not read it as "not
found". MetaRelay finds things by name and raises `NotFoundError` itself.

A request that got no response says why, never with the signed request URL:
`Could not reach LabArchives to list 'Lab Notebook/Study' (ConnectionError).`
For a certificate that couldn't be verified (`SSLError`), usually an HTTPS
proxy that re-signs traffic, the message adds that `REQUESTS_CA_BUNDLE`
should name the proxy's certificate bundle.

The backend needs `labapi` 1.3.0 or later. 1.2.0 is the first that finds the
error LabArchives puts inside the API class's root element
(`<tree-tools><error>...`), without which a bad login would not raise
`AuthenticationError`; 1.3.0 reports a request with no response as its own
`TransportError`, which MetaRelay turns into the message above.

## Edits made in LabArchives

The JSON attachment is the source of truth. If someone changes it (uploads a
new version), or edits the table entry, in LabArchives, the next write raises
`ConflictError` instead of overwriting their change. That holds even if they
deleted everything in the table entry (the attachment's caption names the
entry), and even if your code read the record after the edit. The caption
stores the checksums of the table entry and of the record from MetaRelay's
last write, so MetaRelay compares with what it wrote, not with what your
code last read. Keep the edit by copying it into the record, or replace it
with `mode="force"`. Writing exactly the edited record is not a conflict:
nothing is lost, and MetaRelay keeps it as its own last write.

The check reads the page just before the write saves to it, and LabArchives
has no way to save only if nothing changed. So a change made between the
check and the save can be lost:

- **Overwritten.** Someone else's edit to the table entry or attachment is
  replaced with no `ConflictError`.
- **Mixed.** The table entry and the attachment are saved by separate
  requests. Two writers at once can leave one writer's table next to the
  other's attachment.
- **Duplicated.** Two writers creating the same record at once can both add
  it.

See [Concepts](concepts.md#what-a-conflict-check-cant-catch).

Records written by MetaRelay 0.3 or earlier have no record checksum in their
caption. For those, an edit to the attachment is caught only if your receipt
is from before the edit. The next write adds the checksum.

The error's `preview_diff` lists the values that changed in the table entry
([Concepts](concepts.md#when-someone-edited-the-preview)). LabArchives rewrites the HTML it
stores, so MetaRelay reads only the text of headings and table cells. That
is best effort: if LabArchives changes the markup more than that, the list
may be empty or marked incomplete.

## Many calls in a row

Each call finds its path by reading the notebook and every folder on the way
down, one request per level, so it sees what others changed a moment ago.
When a task makes several calls under the same folders, such as opening an
experiment or syncing its records, group them in `session.operation()`:

```text
with session.operation():
    containers = session.list_containers(where)
    records = session.list_records(where)
```

Inside the block, each notebook and folder is read once, by the first call
that reaches it, and later calls reuse it. The
[example above](#opening-a-notebook) does this. Folders and pages the session
creates in the block are seen at once, and duplicate names already in what
was read raise the same errors. Entries on a page are still read by every call, so conflict checks
are unchanged. When a folder or page isn't in what was read, MetaRelay reads
that level again before creating it or reporting it missing, so a folder or
records page someone else just made is found, not made twice.

What the block can miss is a change someone else makes to a folder already
read: a new folder or page missing from `list_containers`, a new duplicate
name, or a rename or move. A write still goes to a moved folder, wherever it now is,
even LabArchives' "API Deleted Items" folder, and reports success. So keep a
block to one task, and don't hold one open while waiting on a person. The
block covers every call on the session, so use a session from one thread at
a time. Outside a block, every call reads fresh.

The block is only for speed. It doesn't lock anything, group writes together,
or undo them if one fails. Leaving it out doesn't make a write safer: the gap
between the conflict check and the save is still there
([above](#edits-made-in-labarchives)).

Every backend accepts `operation()`, so code that works with any backend can
use it too ([Concepts](concepts.md#many-calls-in-one-task)).

## Developing without a LabArchives account

`docker compose up` starts a fake LabArchives server on port 8080 (set
`FAKE_LABARCHIVES_PORT` to change it, and use the same port in
`METARELAY_LABARCHIVES_API_URL` and the `labarchives://` URI below). It speaks the same API as
LabArchives for everything `labapi` uses, and its login page logs you in as
`demo@example.org` immediately:

```bash
docker compose up -d
export METARELAY_LABARCHIVES_AKID=fake-akid METARELAY_LABARCHIVES_AKPASS=fake-akpass
export METARELAY_LABARCHIVES_API_URL=http://localhost:8080
python -m metarelay.testing.labarchives_smoke --uri labarchives://localhost:8080 \
    --notebook "Test notebook" --auto-login
```

The starting notebooks come from `docker/fake-labarchives/seed.json`.
To log in and open a notebook from your own code instead, run the
[`open_labarchives_notebook` example](../examples/open_labarchives_notebook/README.md)
against the same fake.
Tests use the same fake in-process:
`metarelay.testing.labarchives_fake.FakeLabArchives` and `serve_fake`.

## Checking against real LabArchives (DSST)

The fake is built from reading `labapi`, so DSST checks it against the real
service before the backend is accepted:

```bash
export METARELAY_LABARCHIVES_AKID=... METARELAY_LABARCHIVES_AKPASS=...
python -m metarelay.testing.labarchives_smoke --notebook "<a test notebook>" \
    --record recording.json
```

It writes into a new `MetaRelay smoke tests/run <time>` folder (remove it
afterwards; `labapi` cannot delete) and saves the traffic as a cassette. A
cassette holds no real data: recording redacts secrets and replaces IDs,
timestamps, your name, ORCID, and IP address, share links, and the name of
every notebook, folder, and page the script did not create with fake values.
If LabArchives sends an element the recorder has no rule for, it writes no
cassette and names the element, so nothing passes through unchecked.
Review the cassette anyway, then add it to
`tests/cassettes/labarchives/`. The test suite compares it with the fake
and fails wherever the fake sends something LabArchives doesn't, or answers
the deliberate missing-folder request with a different error code.

Add `--check-edits` to also edit a preview by hand when it pauses: change the
label `second` to `edited`, and nothing else. It checks that MetaRelay
refuses to overwrite the edit, that the conflict names exactly that change,
and that accepting it copies it into the record. LabArchives rewrites stored
HTML, so this is the check that reading edits works on the real thing. The run
also reports whether LabArchives keeps HTML comments in entries. MetaRelay
finds a record's preview through the attachment's caption, so it works either
way; the comment is only a fallback.
