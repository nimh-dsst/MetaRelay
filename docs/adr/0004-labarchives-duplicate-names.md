# ADR 0004: LabArchives notebooks, folders, and pages with the same name

- **Status:** Proposed 2026-12-02.
- **Issue:** [nimh-dsst/chronoxiv#66](https://github.com/nimh-dsst/chronoxiv/issues/66),
  DSST's question about duplicate names.
- **Tested against:** the fake LabArchives server in
  `metarelay.testing.labarchives_fake`. Not yet checked against real
  LabArchives, including what real IDs look like (whether they contain `/`).

## Context

A `LogicalPath` names a LabArchives notebook, then folders, then a page. Until
now, two notebooks with one name, or two folders or two pages with one name
in the same place, raised `ConflictError` with "Rename one in LabArchives
first."

DSST said duplicate names are common in LabArchives: every user gets a
default notebook named `My Notebook`, and labs copy folders. Asking people to
rename them is not workable, and MetaRelay must not rename anything itself.
DSST asked MetaRelay to "throw a warning and append the nbid".

## Decision

1. **Duplicate names are allowed.** MetaRelay never renames anything in
   LabArchives.
2. **A path name can carry the LabArchives ID**, written
   `My Notebook (nbid <ID>)` for a notebook (its notebook ID) and
   `Cohort (id <ID>)` for a folder or page (its tree ID). It works at every
   level and in every operation. Only this form carries an ID: `Run (2)` or
   `Session (2)` is an ordinary name, found and created as written. An
   earlier draft used `<name> (<ID>)`, which made creating `Session (2)`
   next to a folder `Session` fail as a mistyped ID.
3. **The ID is percent-encoded where a path name can't hold it.** `%`, `/`,
   parentheses, spaces, and control characters in an ID are written as
   `%XX` (`/` is `%2F`), and decoded on lookup. LabArchives IDs look like
   base64, which can contain `/`; without this, such a notebook would be
   left out of listings.
4. **The ID wins.** `Run (id 7)` finds the `Run` with ID `7` when there is
   one, even if another page is literally named `Run (id 7)`. Otherwise it
   finds a node literally named `Run (id 7)`.
5. **Listings add the ID where a plain name wouldn't find exactly one, and
   warn.** A node is listed under its plain name when looking that name up
   finds it and at most one folder and one page. Otherwise it is listed with
   its ID: every node sharing a name that more than one folder, or more than
   one page, has (whatever its own kind), and a node literally named like
   another node's ID form (`Run (id 7) (id 12)`). `list_containers` then
   warns with the public `DuplicateNameWarning` (a `UserWarning`). Every
   listed name finds the node listed, for records and for container
   operations, and no two nodes of one kind are listed under one name. One
   folder and one page with one name keep their plain names: records use the
   page and container operations the folder, as before.
6. **A plain name that matches more than one is still `ConflictError`**,
   but the message names the choices:
   `You have 2 notebooks named 'My Notebook'. Use 'My Notebook (nbid NB1)' or 'My Notebook (nbid NB2)', or rename one in LabArchives.`
7. **A mistyped ID is `NotFoundError`.** When `<name> (id <ID>)` matches
   nothing, but something in that place is named `<name>`, the error lists
   the names with IDs there are, and `ensure_container` creates nothing.
   Without this, a typo would create a folder literally named
   `Cohort (id typo)` next to the `Cohort` that was meant. When nothing
   there is named `<name>`, the name is new and is created as written.

8. **Names a path can't hold are listed in the ID form** (added
   2026-12-10, nimh-dsst/chronoxiv#68). A name with `/`, like a dated folder
   `11/12/2026`, or with spaces at either end used to be left out of
   listings, so an application couldn't offer it at all. It is now listed as
   `<name> (id <ID>)` with the name percent-encoded where a path can't hold
   it (`11%2F12%2F2026 (id <ID>)`), and found by that name. In the ID form
   `%` in the name is always encoded, so the name decodes back exactly; this
   changes how a duplicated name containing `%` is listed, before 0.2.0 is
   released.

## Consequences

- Paths that worked before still find the same thing, with these
  exceptions:
  - Listings show names with IDs for duplicates, so code that matched
    notebooks, folders, or pages by the plain name a listing used to show
    won't find the duplicates by it. Use the listed `container.path`, or
    the plain name where it is unique.
  - A path name literally of the form `<name> (id <ID>)` (or
    `<name> (nbid <ID>)` for a notebook) now finds the `<name>` with that ID
    when there is one, and is a `NotFoundError` when `<name>` exists with
    other IDs and nothing has the literal name, instead of creating it.
  - The `ConflictError` for an ambiguous name has new text.
- A path with an ID breaks if that notebook, folder, or page is deleted and
  recreated, since the new one has a new ID. The plain name works again once
  it is unique.
- An application that shows listings to people should catch
  `DuplicateNameWarning` and show it; [LabArchives](../labarchives.md) has
  the snippet.
- `<name> (nbid <ID>)` must name a node with that name: the ID of another
  node does not count, so `Other (nbid NB2)` is not the notebook `NB2`.
- Python shows a warning once per place in the code by default, so an
  application that lists more than once should use
  `warnings.simplefilter("always", DuplicateNameWarning)`. `metarelay ls`
  does, and prints the warning as `metarelay: warning: ...`.
- eLabFTW keeps the old rule for now: two categories with one title raise
  `ConflictError` asking for a rename (`ElabFTWSession._category`). Applying
  this decision to eLabFTW categories is a follow-up, out of scope here.
