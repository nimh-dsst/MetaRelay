# ADR 0004: LabArchives notebooks, folders, and pages with the same name

- **Status:** Proposed 2026-12-02.
- **Issue:** [nimh-dsst/chronoxiv#66](https://github.com/nimh-dsst/chronoxiv/issues/66),
  DSST's question about duplicate names.
- **Tested against:** the fake LabArchives server in
  `metarelay.testing.labarchives_fake`. Not yet checked against real
  LabArchives.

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
2. **A path name can carry the LabArchives ID**, written `<name> (<ID>)`:
   the notebook ID for a notebook, the tree ID for a folder or page. It
   works at every level and in every operation.
3. **An exact name wins.** A notebook, folder, or page literally named
   `Run (2)` is found by that name first. The ID form is tried only when
   nothing has the exact name.
4. **Listings append the ID to shared names, and warn.**
   `list_containers` lists a name that siblings of the same kind share as
   `<name> (<ID>)`, once per sibling, and warns with the public
   `DuplicateNameWarning` (a `UserWarning`). Every listed name finds what was
   listed. A folder and a page with one name keep their plain names: records
   use the page and container operations the folder, as before.
5. **A plain name that matches more than one is still `ConflictError`**,
   but the message names the choices instead of asking for a rename:
   `You have 2 notebooks named 'My Notebook'. Use 'My Notebook (NB1)' or 'My Notebook (NB2)'.`
6. **A mistyped ID is `NotFoundError`.** When `<name> (<ID>)` matches nothing,
   but something in that place is named `<name>`, the error lists the
   `<name> (<ID>)` names there are, and `ensure_container` creates nothing.
   Without this, a typo would create a folder literally named
   `Cohort (typo)` next to the `Cohort` that was meant. When nothing there
   is named `<name>`, the name is new and is created as written.

## Consequences

- Paths that worked before still work, and find the same thing.
- A path with an ID breaks if that notebook, folder, or page is deleted and
  recreated, since the new one has a new ID. The plain name works again once
  it is unique.
- An application that shows listings to people should catch
  `DuplicateNameWarning` and show it; [LabArchives](../labarchives.md) has
  the snippet.
- `<name> (<ID>)` must name a node with that name: the ID of another node
  does not count, so `Other (NB2)` is not the notebook `NB2`.
- eLabFTW keeps the old rule for now: two categories with one title raise
  `ConflictError` asking for a rename (`ElabFTWSession._category`). Applying
  this decision to eLabFTW categories is a follow-up, out of scope here.
