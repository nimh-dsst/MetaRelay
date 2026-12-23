"""The ``labarchives://`` backend, built on ``labapi``.

Install with ``pip install 'metarelay[labarchives]'``.

Logging in
    LabArchives uses a browser login (``AuthFlow.REDIRECT``)::

        config = LabArchivesConfig(akid="...", akpass="...")   # or METARELAY_LABARCHIVES_*
        challenge = begin_login("labarchives://api.labarchives.com", callback_url, config)
        # send the user to challenge.auth_url; LabArchives redirects to
        # callback_url?email=...&auth_code=...
        session = complete_login(challenge, callback_query_params, config)

    ``akid``/``akpass`` are the institution's API key pair. Requests go to
    ``https://<host>`` unless ``api_url`` says otherwise (the fake server in
    ``metarelay.testing.labarchives_fake`` is plain ``http``).

How a ``LogicalPath`` maps onto LabArchives
    - The first name is a **notebook**. ``list_containers(ROOT)`` lists the
      user's notebooks. MetaRelay never creates one: a missing notebook is
      ``NotFoundError``, so a typo doesn't make a stray notebook.
    - Names in the middle are **folders**.
    - The last name is a folder or a **page**. ``ensure_container`` creates a
      folder, or a page when called with ``holds_records=True``. Anything
      already there is used as it is. If a folder and a page share the name,
      records (``write_record``, ``read_record``, ``list_records``,
      ``write_file``) use the page and container operations use the folder,
      as Chronoxiv does. A page can't contain anything, so creating a
      container inside one raises ``ValidationError``.
    - LabArchives lets two notebooks, or two folders or two pages in one
      place, share a name (new notebooks are all "My Notebook"). MetaRelay
      never renames them. Instead a name can carry the LabArchives ID:
      ``My Notebook (nbid <ID>)`` for a notebook, ``Cohort (id <tree ID>)``
      for a folder or page. Only that form is read as an ID, so ``Run (2)``
      is an ordinary name. The ID is percent-encoded where a path name can't
      hold it (``/`` is ``%2F``). The ID wins: a page literally named
      ``Run (id 7)`` is found by that name only when no page ``Run`` has ID
      ``7``. A plain name that matches more than one is ambiguous:
      ``ConflictError``, naming the forms to use. ``<name> (id <ID>)`` with a
      ``<name>`` that exists but no such ID is a mistyped ID:
      ``NotFoundError`` naming the IDs there are, and ``ensure_container``
      creates nothing. Listings add the ID to every name that is ambiguous
      for folders or for pages, and to a node literally named like another's
      ID form, and warn with ``DuplicateNameWarning``; every listed name finds
      the node listed. ``_with_id``/``_parse_id`` own the form, and
      ``_named``, ``_unknown_id``, and ``_listed`` the rules.
    - Records and files in a page go on that page. Records in a folder (or a
      notebook) go on a page named ``MetaRelay records`` inside it, and files
      (``write_file``) on a page named ``MetaRelay files``. Those two pages
      are created on the first write and are not listed as containers. Other
      entries on any page are left alone.

How a record is stored (plan §3.3)
    Two entries on the records page:

    - a JSON **attachment**, ``<record_id>.json``, captioned
      ``MetaRelay record | <record_id> | preview <entry ID> | checksum <sha256>
      | record <record checksum>``. It is the source of truth. Its caption
      names the preview entry and holds the preview's checksum as LabArchives
      saved it at MetaRelay's last write, and the ``record_checksum`` of the
      record MetaRelay wrote, so a receipt from a read still catches a later
      hand edit to either (D7);
    - a rich-text **preview** entry: the marker
      ``<!-- metarelay-record:<record_id> -->`` followed by the record
      rendered as HTML tables (``render_preview``).

    The preview is found through the caption, so it is still found if a
    person editing it deletes the marker, or LabArchives strips HTML comments.
    The marker is the fallback, for a preview whose attachment was never
    written (a write that failed halfway) or a caption that names an entry no
    longer on the page.

    The conflict token is the SHA-256 of the attachment bytes. The receipt's
    ``preview_checksum`` covers the preview entry, so an edit made in
    LabArchives is reported as a conflict instead of overwritten (D7).

Limits
    - Conflict checks, ``create`` mode included, are best effort: LabArchives
      can only check, then write. A change made between the two can be
      overwritten, mixed with the write, or duplicated.
    - ``labapi`` cannot delete entries, so nothing here deletes anything.
    - Notebooks are listed as they were at login. A notebook created
      elsewhere appears after the next login.
    - Inside ``LabArchivesSession.operation()``, folders and pages are read
      once, so a change someone else makes to a folder already read (a new
      folder or page, a new duplicate name, a rename or move) may not be seen.
"""

from __future__ import annotations

import contextlib
import hashlib
import mimetypes
import os
import re
import unicodedata
import warnings
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Mapping
from io import BytesIO
from typing import Any
from urllib.parse import quote, unquote, urlsplit

import labapi
import requests
from lxml.etree import XMLSyntaxError
from pydantic import SecretStr, field_validator, model_validator
from pydantic_core import PydanticCustomError
from pydantic_settings import SettingsConfigDict

from metarelay.core.auth import AuthFlow, LoginChallenge
from metarelay.core.checksum import preview_checksum, record_checksum
from metarelay.core.config import DestinationConfig
from metarelay.core.conflict import WriteAction, WriteMode, decide_write
from metarelay.core.destination import Destination
from metarelay.core.errors import (
    AuthenticationError,
    BackendUnavailableError,
    ConfigurationError,
    ConflictError,
    DuplicateNameWarning,
    MetaRelayError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)
from metarelay.core.path import ROOT, Container, LogicalPath
from metarelay.core.preview import preview_diff, render_preview
from metarelay.core.receipt import FileReceipt, Receipt
from metarelay.core.record import Record
from metarelay.core.session import StoredRecord

__all__ = [
    "FILES_PAGE",
    "RECORDS_PAGE",
    "LabArchivesBackend",
    "LabArchivesConfig",
    "LabArchivesSession",
]

BACKEND_NAME = "labarchives"
RECORDS_PAGE = "MetaRelay records"
FILES_PAGE = "MetaRelay files"
RESERVED_PAGES = frozenset({RECORDS_PAGE, FILES_PAGE})
RECORD_CAPTION = "MetaRelay record | "
FILE_CAPTION = "MetaRelay file | "
JSON_TYPE = "application/json"


def _marker(record_id: str) -> str:
    # Record IDs are letters, digits, ".", "_" and "-", so they can't end the comment.
    return f"<!-- metarelay-record:{record_id} -->"


def _record_caption(
    record_id: str, preview_id: str, written_preview: str | None, written_record: str
) -> str:
    preview = f" | checksum {written_preview}" if written_preview is not None else ""
    return f"{RECORD_CAPTION}{record_id} | preview {preview_id}{preview} | record {written_record}"


def _caption_parts(caption: str) -> tuple[str, str | None, str | None, str | None] | None:
    """The record ID, preview entry ID, written preview checksum, and written
    record checksum in a caption.

    ``None`` if it isn't a record caption. Captions written by earlier
    versions have no preview ID, preview checksum, or record checksum
    (``None``). Record IDs can't contain spaces, so the `` | `` separator
    can't be part of one.
    """
    if not caption.startswith(RECORD_CAPTION):
        return None
    record_id, *fields = caption.removeprefix(RECORD_CAPTION).split(" | ")
    values = dict(field.split(" ", 1) for field in fields if " " in field)
    return record_id, values.get("preview"), values.get("checksum"), values.get("record")


class LabArchivesConfig(DestinationConfig):
    """The institution's LabArchives API key pair.

    Reads ``METARELAY_LABARCHIVES_AKID``, ``METARELAY_LABARCHIVES_AKPASS``,
    and ``METARELAY_LABARCHIVES_API_URL`` when not passed.
    """

    model_config = SettingsConfigDict(env_prefix="METARELAY_LABARCHIVES_")

    akid: str
    """The access key ID."""
    akpass: SecretStr
    """The access password. Signs every request; never sent itself."""
    api_url: str | None = None
    """Where requests go. Defaults to ``https://<host from the URI>``."""

    @field_validator("api_url")
    @classmethod
    def _check_api_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        parts = urlsplit(value)
        if parts.scheme not in {"http", "https"} or not parts.netloc:
            raise ValueError("api_url must be an http:// or https:// URL with a host")
        return value.rstrip("/")

    @model_validator(mode="before")
    @classmethod
    def _hint_at_labapi_names(cls, values: Any) -> Any:
        # labapi read ACCESS_KEYID. Name the new variables, never the value.
        if isinstance(values, dict) and "akid" not in values and os.environ.get("ACCESS_KEYID"):
            raise PydanticCustomError(
                "labapi_names",
                "missing akid. ACCESS_KEYID is labapi's name: set "
                "METARELAY_LABARCHIVES_AKID and METARELAY_LABARCHIVES_AKPASS instead",
            )
        return values


def _config(config: DestinationConfig | None) -> LabArchivesConfig:
    if config is None:
        return LabArchivesConfig()
    if not isinstance(config, LabArchivesConfig):
        raise ConfigurationError(
            f"labarchives:// needs a LabArchivesConfig, not {type(config).__name__}."
        )
    return config


def _check_destination(destination: Destination) -> None:
    if not destination.netloc:
        raise ConfigurationError(
            f"{destination.uri} has no host. Use labarchives://api.labarchives.com."
        )
    if destination.path or "?" in destination.uri or "#" in destination.uri:
        raise ConfigurationError(
            f"{destination.uri} has a path, query, or fragment. Name only the host, "
            "for example labarchives://api.labarchives.com. Notebooks are the first "
            "name in each path."
        )


# LabArchives error codes that mean more than "could not". Codes labapi turns
# into labapi.AuthenticationError (4506, 4514, 4520, 4533) never get here.
# The smoke script's deliberate bad-ID call captured 4999 ("your request
# contained bad information") from real LabArchives. That is a general code,
# so it is not mapped to NotFoundError: MetaRelay finds things by name and
# raises NotFoundError itself.
_ERROR_CODES: dict[int, type[MetaRelayError]] = {
    4547: PermissionDeniedError,  # not the notebook owner (documented by labapi)
}


@contextlib.contextmanager
def _labarchives_errors(action: str) -> Iterator[None]:
    """Translate ``labapi`` and network errors into metarelay errors.

    ``labapi``'s messages can include the signed request URL, so the
    original exception is never chained or quoted unless LabArchives sent an
    error code (then the message is just the code and description).
    """
    try:
        yield
    except MetaRelayError:
        raise
    except labapi.TransportError as error:
        # No response at all (DNS, connect, TLS, proxy, timeout). labapi's
        # message is "<failure> during request to <path>", without the query.
        raise BackendUnavailableError(_unreachable(action, str(error).split(" ", 1)[0])) from None
    except labapi.AuthenticationError as error:
        detail = f": {error}" if error.error_code is not None else "."
        raise AuthenticationError(
            f"LabArchives rejected the credentials while trying to {action}{detail}"
        ) from None
    except labapi.ApiError as error:
        detail = f": {error}" if error.error_code is not None else "."
        error_class = _ERROR_CODES.get(error.error_code, BackendUnavailableError)
        raise error_class(f"LabArchives could not {action}{detail}") from None
    except (labapi.LabArchivesError, XMLSyntaxError):
        raise BackendUnavailableError(
            f"LabArchives sent a response MetaRelay did not understand while trying to {action}."
        ) from None
    except requests.RequestException as error:
        raise BackendUnavailableError(_unreachable(action, type(error).__name__)) from None


def _unreachable(action: str, failure: str) -> str:
    """The message for a request to LabArchives that got no response."""
    message = f"Could not reach LabArchives to {action} ({failure})."
    if failure == "SSLError":
        # Most often an HTTPS proxy that re-signs traffic with its own certificate.
        message += (
            " The server's certificate could not be verified. Behind an HTTPS "
            "proxy, set REQUESTS_CA_BUNDLE to the proxy's certificate bundle."
        )
    return message


def _is_container(node: Any) -> bool:
    """Folders, and pages other than a folder's own records and files pages."""
    return node.is_dir() or node.name not in RESERVED_PAGES


def _escape_name(name: str) -> str:
    r"""``name`` as labapi needs it to create a node with exactly that name.

    labapi reads ``\`` and ``/`` in a name as path escapes, so they are escaped.
    """
    return labapi.NotebookPath.escape(name)[0]


def _addressable(name: str) -> bool:
    """Whether ``name`` can be part of a LogicalPath as it is.

    LabArchives allows names a path can't hold, like a dated folder
    ``11/12/2026`` or one with spaces around it. Listings give those the ID
    form, whose name part is encoded (``_encode_name``).
    """
    try:
        LogicalPath((name,))
    except ValidationError:
        return False
    return True


def _same_name(stored: str, wanted: str) -> bool:
    """Whether a LabArchives name is ``wanted``, ignoring Unicode spelling.

    ``ä`` can be stored as one character or as ``a`` plus a combining mark;
    the local backend treats both as one name, and so does this one.
    """
    return _nfc(stored) == _nfc(wanted)


def _nfc(name: str) -> str:
    return unicodedata.normalize("NFC", name)


# A name can carry its LabArchives ID: "My Notebook (nbid <ID>)" for a notebook,
# "Cohort (id <ID>)" for a folder or page (a tree ID). Only this form is read as
# an ID, so "Session (2)" is an ordinary name. _with_id and _parse_id own it.
# In this form the name is percent-encoded where a path can't hold it
# ("11%2F12%2F2026 (id <ID>)"), and "%" always, so it decodes back exactly.
_NOTEBOOK_ID, _TREE_ID = "nbid", "id"
_WITH_ID = re.compile(r"(?P<name>.+) \((?P<tag>nbid|id) (?P<id>[^()\s]+)\)")


def _encode_id(node_id: str) -> str:
    """``node_id`` with ``%``, ``/``, parentheses, spaces, and control characters
    percent-encoded, so it fits in a path name and in the marker."""
    return "".join(
        quote(char, safe="")
        if char in "%/()" or char.isspace() or unicodedata.category(char) == "Cc"
        else char
        for char in node_id
    )


def _encode_name(name: str) -> str:
    """``name`` with ``%``, ``/``, control characters, and spaces at either end
    percent-encoded, so it fits before an ID in a path name."""
    inner = name.strip()
    start = name.index(inner) if inner else len(name)
    end = start + len(inner)

    def encoded(index: int, char: str) -> str:
        if (
            char in "%/"
            or unicodedata.category(char) == "Cc"
            or (char.isspace() and not start <= index < end)
        ):
            return quote(char, safe="")
        return char

    return "".join(encoded(index, char) for index, char in enumerate(name))


def _with_id(node: Any, tag: str) -> str:
    """``node``'s name with its ID: ``Cohort (id <ID>)``, or ``(nbid <ID>)`` for a notebook."""
    return f"{_encode_name(node.name)} ({tag} {_encode_id(node.id)})"


def _parse_id(wanted: str, tag: str) -> tuple[str, str] | None:
    """The name and ID in ``wanted`` if it is ``_with_id``'s form for ``tag``, else ``None``."""
    match = _WITH_ID.fullmatch(wanted)
    if match is None or match["tag"] != tag:
        return None
    return unquote(match["name"]), unquote(match["id"])


def _named(nodes: Iterable[Any], wanted: str, tag: str) -> list[Any]:
    """The notebooks, folders, or pages among ``nodes`` that ``wanted`` names.

    ``wanted`` is a name, or ``<name> (<tag> <ID>)`` for the one with that
    name and ID. The ID wins: a page literally named ``Run (id 7)`` is found
    by that name only when no page ``Run`` has ID ``7``.
    """
    nodes = list(nodes)
    if marked := _parse_id(wanted, tag):
        name, node_id = marked
        by_id = [node for node in nodes if node.id == node_id and _same_name(node.name, name)]
        if by_id:
            return by_id
    return [node for node in nodes if _same_name(node.name, wanted)]


def _listed(nodes: Iterable[Any], tag: str) -> list[tuple[str, Any]]:
    """Each node with the name MetaRelay lists it under.

    A node keeps its plain name when a path can hold it and looking that
    name up finds it and at most one folder and one page (records use the
    page, container operations the folder). Otherwise it is listed
    ``_with_id``: a name a path can't hold (``11/12/2026``), every node
    sharing a name that is ambiguous for either kind, and a node literally
    named like another node's ID form. So every listed name finds the node
    listed, and no two nodes of one kind are listed under one name.
    """
    nodes = list(nodes)
    by_name: dict[str, list[Any]] = defaultdict(list)
    for node in nodes:
        by_name[_nfc(node.name)].append(node)

    def plain(node: Any) -> bool:
        marked = _parse_id(node.name, tag)
        near = by_name[_nfc(node.name)] + (by_name[_nfc(marked[0])] if marked else [])
        found = _named(near, node.name, tag)
        kinds = Counter(other.is_dir() for other in found)
        return (
            _addressable(node.name)
            and any(other is node for other in found)
            and max(kinds.values()) == 1
        )

    return [(node.name if plain(node) else _with_id(node, tag), node) for node in nodes]


def _choices(nodes: list[Any], tag: str) -> str:
    """``nodes`` ``_with_id``, for an error to offer: ``'A (id 1)' or 'A (id 2)'``."""
    names = [repr(_with_id(node, tag)) for node in nodes]
    if len(names) <= 2:
        return " or ".join(names)
    return "one of " + ", ".join(names)


def _ambiguous(matches: list[Any], tag: str, kind: str, wanted: str, where: str) -> ConflictError:
    """The error for a plain name that more than one notebook, folder, or page has."""
    return ConflictError(
        f"{where} {len(matches)} {kind}s named {wanted!r}. "
        f"Use {_choices(matches, tag)}, or rename one in LabArchives."
    )


def _unknown_id(
    nodes: Iterable[Any], wanted: str, tag: str, kind: str, where: str
) -> NotFoundError | None:
    """The error for ``<name> (<tag> <ID>)`` when ``<name>`` exists but not with that ID.

    Call it only when ``_named`` found nothing. A mistyped ID would otherwise
    read as a new name, and ``ensure_container`` would create a folder
    literally called ``Cohort (id typo)`` next to the ``Cohort`` that was meant.
    ``None`` when nothing among ``nodes`` is named ``<name>``: then ``wanted``
    is a new name.
    """
    marked = _parse_id(wanted, tag)
    if marked is None:
        return None
    name, node_id = marked
    same = [node for node in nodes if _same_name(node.name, name)]
    if not same:
        return None
    return NotFoundError(
        f"{where} no {kind} named {name!r} with ID {node_id!r}. Use {_choices(same, tag)}."
    )


def _container(path: LogicalPath, node: Any) -> Container:
    return Container(path=path, native_id=node.id, holds_records=not node.is_dir())


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _download(entry: Any) -> bytes:
    attachment = entry.content
    attachment.seek(0)
    return attachment.read()


def _check_file_name(name: str) -> str:
    if (
        not name.strip()
        or name != name.strip()
        or "/" in name
        or any(unicodedata.category(char) == "Cc" for char in name)
    ):
        raise ValidationError(f"File name {name!r} can't be used in LabArchives.")
    return name


class LabArchivesSession:
    """A logged-in LabArchives user. Made by ``complete_login``."""

    def __init__(self, client: labapi.Client, user: labapi.User, destination: str) -> None:
        self._client = client
        self._user = user
        self._destination = destination
        self._closed = False
        self._operations = 0  # how many operation() blocks are open
        self._read_notebooks: set[str] = set()  # IDs read fresh in the open operation

    @contextlib.contextmanager
    def operation(self) -> Iterator[None]:
        """Read each notebook and folder level at most once inside this block.

        Only for speed: it doesn't lock anything, group writes, or undo them.

        Outside it, every call reads the notebook fresh from LabArchives.
        Inside it, the first call that reaches a notebook reads it, and later
        calls reuse those folder levels, so a batch of calls under one
        experiment costs one ``get_tree_level`` request per level instead of
        one per level per call. Folders and pages this session creates are
        seen at once. Entries on a page are still read fresh by every call,
        so conflict checks are unchanged, and a folder or page not found in
        what was read is looked up again before it is created or reported
        missing. A change someone else makes to a folder already read may not
        be seen: a new folder or page missing from ``list_containers``, a new
        duplicate name, or a rename or move. A write still goes to a moved
        folder, wherever it now is. Blocks can nest; the outermost one sets the bounds. The
        block covers every call on this session, so use a session from one
        thread at a time.
        """
        if not self._operations:
            self._read_notebooks.clear()
        self._operations += 1
        try:
            yield
        finally:
            self._operations -= 1

    @property
    def destination(self) -> str:
        return self._destination

    def list_containers(self, parent: LogicalPath = ROOT) -> list[Container]:
        with _labarchives_errors(f"list {self._describe(parent)}"):
            if parent == ROOT:
                listed = _listed(self._user.notebooks.all_values(), _NOTEBOOK_ID)
                containers = [
                    Container(path=LogicalPath((name,)), native_id=notebook.id)
                    for name, notebook in listed
                ]
                shared = "More than one of your notebooks has the same name"
            else:
                _, node = self._walk(parent, create=False)
                if not node.is_dir():
                    return []
                listed = _listed(
                    (child for child in node.children if _is_container(child)), _TREE_ID
                )
                containers = [_container(parent / name, child) for name, child in listed]
                shared = (
                    f"More than one folder or page in {self._describe(parent)} has the same name"
                )
        with_ids = [(name, node) for name, node in listed if name != node.name]
        if with_ids:
            reasons = []
            if any(_addressable(node.name) for _, node in with_ids):
                reasons.append(shared)
            if not all(_addressable(node.name) for _, node in with_ids):
                reasons.append("some names can't be path names as they are")
            reason = ", and ".join(reasons)
            warnings.warn(
                f"{reason[0].upper()}{reason[1:]}, so MetaRelay lists them with their "
                f"LabArchives IDs: {', '.join(repr(name) for name, _ in with_ids)}. "
                "Use these names to address them. Nothing was renamed in LabArchives.",
                DuplicateNameWarning,
                stacklevel=2,
            )
        return containers

    def ensure_container(self, path: LogicalPath, *, holds_records: bool = False) -> Container:
        if path == ROOT:
            return Container(path=ROOT)
        page_wanted = holds_records and len(path.parts) > 1  # a notebook is never a page
        if page_wanted and path.name in RESERVED_PAGES:
            raise ValidationError(
                f"{path.name!r} is the name of the page where a folder keeps its "
                f"{'records' if path.name == RECORDS_PAGE else 'files'}. Choose another name."
            )
        with _labarchives_errors(f"create {self._describe(path)}"):
            _, node = self._walk(path, create=True, prefer_page=page_wanted)
            return _container(path, node)

    def write_record(
        self,
        path: LogicalPath,
        record: Record,
        *,
        mode: WriteMode = WriteMode.UPSERT,
        prior_receipt: Receipt | None = None,
    ) -> Receipt:
        if path == ROOT:
            raise ValidationError("Records go inside a notebook, not at the root.")
        if prior_receipt is not None and prior_receipt.record_id != record.record_id:
            # Its preview ID would point this write at the other record's preview.
            raise ValidationError(
                f"prior_receipt is for {prior_receipt.record_id!r}, not {record.record_id!r}."
            )
        where = f"write {record.record_id!r} in {self._describe(path)}"
        with _labarchives_errors(where):
            notebook, node = self._walk(path, create=False, prefer_page=True)
            page = self._records_page(node, create=False)
            # The receipt's preview ID is a second way to find the preview, after
            # the caption: a person editing it may have removed the marker.
            known_preview = (
                prior_receipt.backend_ids.get("preview_entry_id") if prior_receipt else None
            )
            attachment_entry, preview_entry, written, written_record = (
                self._find(page, record.record_id, known_preview)
                if page
                else (None, None, None, None)
            )
            remote_checksum = remote_bytes = None
            if attachment_entry is not None:
                remote_bytes = _download(attachment_entry)
                remote_checksum = self._checksum_of(remote_bytes)
            action = decide_write(  # also rejects an unknown mode
                mode=mode,
                local_checksum=record_checksum(record),
                remote_checksum=remote_checksum,
                prior_receipt=prior_receipt,
                remote_preview_checksum=(
                    preview_checksum(preview_entry.content) if preview_entry else None
                ),
                written_preview_checksum=written,
                written_checksum=written_record,
                # LabArchives cleans up stored HTML, so this is best effort.
                preview_diff=lambda: preview_diff(
                    remote_bytes,
                    preview_entry.content if preview_entry else None,
                    format="html",
                ),
            )

            html = _marker(record.record_id) + render_preview(record).html
            if page is None:
                page = self._records_page(node, create=True)
            filename = f"{record.record_id}.json"
            if action is WriteAction.WRITE:
                # The preview goes first: the attachment's caption names it and
                # records its checksum as LabArchives saved it. If the
                # attachment then fails, the next write finds this preview by
                # its marker; its checksum no longer matches the caption, so
                # that write reports a conflict until it is forced.
                if preview_entry is None:
                    preview_entry = page.entries.create(labapi.TextEntry, html)
                elif preview_entry.content != html:
                    preview_entry.content = html
                written = self._saved_checksum(page, preview_entry.id)
                data = (record.model_dump_json(indent=2) + "\n").encode()
                caption = _record_caption(
                    record.record_id, preview_entry.id, written, record_checksum(record)
                )
                attachment = labapi.Attachment(BytesIO(data), JSON_TYPE, filename, caption)
                if attachment_entry is not None:
                    attachment_entry.content = attachment
                else:
                    page.entries.create(labapi.AttachmentEntry, attachment)
            elif preview_entry is None or written_record not in {None, remote_checksum}:
                # Same content: leave it alone, but restore a missing preview
                # and point the caption at it, and take the record as
                # MetaRelay's own if it was edited to exactly this content
                # (the same bytes, re-uploaded). An edited preview is not touched.
                if preview_entry is None:
                    preview_entry = page.entries.create(labapi.TextEntry, html)
                    written = self._saved_checksum(page, preview_entry.id)
                caption = _record_caption(
                    record.record_id, preview_entry.id, written, remote_checksum
                )
                attachment_entry.content = labapi.Attachment(
                    BytesIO(remote_bytes), JSON_TYPE, filename, caption
                )

            page.refresh()
            return self._read(path, notebook, node, page, record.record_id).receipt

    def read_record(self, path: LogicalPath, record_id: str) -> StoredRecord:
        missing = NotFoundError(f"No record {record_id!r} in {self._describe(path)}.")
        if path == ROOT:
            raise missing
        with _labarchives_errors(f"read {record_id!r} in {self._describe(path)}"):
            notebook, node = self._walk(path, create=False, prefer_page=True)
            page = self._records_page(node, create=False)
            if page is None:
                raise missing
            return self._read(path, notebook, node, page, record_id)

    def list_records(self, path: LogicalPath) -> list[StoredRecord]:
        if path == ROOT:
            return []
        with _labarchives_errors(f"list the records in {self._describe(path)}"):
            notebook, node = self._walk(path, create=False, prefer_page=True)
            page = self._records_page(node, create=False)
            if page is None:
                return []
            ids = {
                parts[0]
                for entry in page.entries
                if isinstance(entry, labapi.AttachmentEntry)
                and (parts := _caption_parts(entry.caption)) is not None
            }
            return [self._read(path, notebook, node, page, record_id) for record_id in sorted(ids)]

    def write_file(
        self,
        path: LogicalPath,
        name: str,
        data: bytes,
        *,
        media_type: str | None = None,
    ) -> FileReceipt:
        _check_file_name(name)
        if path == ROOT:
            raise ValidationError("Files go inside a notebook, not at the root.")
        with _labarchives_errors(f"write {name!r} in {self._describe(path)}"):
            _, node = self._walk(path, create=False, prefer_page=True)
            page = self._page(node, FILES_PAGE, create=True) if node.is_dir() else node.refresh()
            caption = FILE_CAPTION + name
            matches = [
                entry
                for entry in page.entries
                if isinstance(entry, labapi.AttachmentEntry) and entry.caption == caption
            ]
            if len(matches) > 1:
                raise ConflictError(
                    f"The {page.name!r} page in {self._describe(path)} has more than one "
                    f"{name!r}. Remove the extra entries in LabArchives first."
                )
            content_type = media_type or mimetypes.guess_type(name)[0]
            attachment = labapi.Attachment(
                BytesIO(data), content_type or "application/octet-stream", name, caption
            )
            if matches:
                entry = matches[0]
                entry.content = attachment
            else:
                entry = page.entries.create(labapi.AttachmentEntry, attachment)
            return FileReceipt(
                destination=self.destination,
                backend=BACKEND_NAME,
                container=_container(path, node),
                name=name,
                checksum=_sha256(data),
                size=len(data),
                native_id=entry.id,
            )

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self._client.close()

    # Finding things

    def _describe(self, path: LogicalPath) -> str:
        return repr(str(path)) if path != ROOT else "the notebook list"

    def _walk(
        self, path: LogicalPath, *, create: bool, prefer_page: bool = False
    ) -> tuple[Any, Any]:
        """The notebook and the notebook, folder, or page at ``path``.

        If the last name is both a folder and a page, ``prefer_page`` picks
        the page (for records) and otherwise the folder. With ``create``,
        makes missing folders, and a page for the last name if
        ``prefer_page``; never a notebook. Re-reads every level, because
        ``labapi`` caches what it has seen and someone may have changed the
        notebook since. Inside ``operation()``, re-reads a notebook only the
        first time, and a level only when a name isn't found there, so a
        miss is never decided from a stale listing.
        """
        notebook_name, *names = path.parts
        all_notebooks = list(self._user.notebooks.all_values())
        notebooks = _named(all_notebooks, notebook_name, _NOTEBOOK_ID)
        if len(notebooks) > 1:
            raise _ambiguous(notebooks, _NOTEBOOK_ID, "notebook", notebook_name, "You have")
        if not notebooks:
            wrong_id = _unknown_id(
                all_notebooks, notebook_name, _NOTEBOOK_ID, "notebook", "You have"
            )
            if wrong_id:
                raise wrong_id
            raise NotFoundError(
                f"No notebook named {notebook_name!r}. Create it in LabArchives first; "
                "MetaRelay doesn't create notebooks."
            )
        notebook = notebooks[0]
        # Fresh: everything below `node` is read from LabArchives on first use.
        fresh = not self._operations or notebook.id not in self._read_notebooks
        if fresh:
            notebook.refresh()
            if self._operations:
                self._read_notebooks.add(notebook.id)

        node = notebook
        for depth, name in enumerate(names, start=2):
            here = LogicalPath(path.parts[:depth])
            last = depth == len(path.parts)
            children = [child for child in node.children if _is_container(child)]
            named = _named(children, name, _TREE_ID)
            if not named and not fresh:
                # Before creating it or reporting it missing, check that someone
                # (or a create whose reply was lost) didn't add it since.
                node.refresh()
                fresh = True
                children = [child for child in node.children if _is_container(child)]
                named = _named(children, name, _TREE_ID)
            where = f"{str(here.parent)!r} has"
            if not named and (
                wrong_id := _unknown_id(children, name, _TREE_ID, "folder or page", where)
            ):
                raise wrong_id
            dirs = [child for child in named if child.is_dir()]
            pages = [child for child in named if not child.is_dir()]
            # Middle names can only be folders. For the last name, records use a
            # page and everything else a folder, when both exist.
            use_pages = bool(pages) and (not dirs or (last and prefer_page))
            matches, kind = (pages, "page") if use_pages else (dirs, "folder")
            if len(matches) > 1:
                raise _ambiguous(matches, _TREE_ID, kind, name, where)
            if matches and (last or not use_pages):
                node = matches[0]
            elif matches:
                child = path.parts[depth]
                if create:
                    raise ValidationError(
                        f"{str(here)!r} is a page, which holds records only, so it can't "
                        f"contain {child!r}."
                    )
                raise NotFoundError(
                    f"Container {str(path)!r} does not exist: {str(here)!r} is a page."
                )
            elif create:
                escaped = _escape_name(name)
                page = last and prefer_page
                node = node.create(
                    labapi.NotebookPage if page else labapi.NotebookDirectory, escaped
                )
            else:
                raise NotFoundError(f"Container {str(here)!r} does not exist. Create it first.")
        return notebook, node

    def _records_page(self, node: Any, *, create: bool) -> Any | None:
        """The page that holds records for the container ``node``."""
        if not node.is_dir():
            return node.refresh()  # its entries, even inside operation()
        return self._page(node, RECORDS_PAGE, create=create)

    def _page(self, node: Any, name: str, *, create: bool) -> Any | None:
        """The folder's own page called ``name`` (records or files).

        Two writers can each find no page and each make one. So after making
        it, read the folder again, and when there are several, every writer
        settles on the same one: the one with entries, or else the lowest ID.
        The extra page stays, empty; labapi can't delete a page, only move it
        to a visible "API Deleted Items" folder.

        Inside ``operation()`` the folder's listing may be stale, so a missing
        page is checked with a fresh read: a write must not take a page
        someone else just made for empty and skip the conflict check.
        """
        pages = self._pages_named(node, name)
        if not pages and self._operations:
            node.refresh()
            pages = self._pages_named(node, name)
        if not pages and create:
            node.create(labapi.NotebookPage, name)
            node.refresh()
            pages = self._pages_named(node, name)
        if len(pages) <= 1:
            return pages[0] if pages else None
        in_use = [page for page in pages if len(page.entries)]
        if len(in_use) > 1:
            raise ConflictError(
                f"More than one page named {name!r} in {node.name!r} has entries. "
                "Move them onto one page in LabArchives first."
            )
        return in_use[0] if in_use else min(pages, key=lambda page: page.id)

    @staticmethod
    def _pages_named(node: Any, name: str) -> list[Any]:
        # Refreshed so their entries are read fresh, even inside operation().
        return [
            child.refresh() for child in node.children if not child.is_dir() and child.name == name
        ]

    def _saved_checksum(self, page: Any, entry_id: str) -> str:
        """``preview_checksum`` of a text entry as LabArchives saved it."""
        page.refresh()
        found = [entry for entry in page.entries if entry.id == entry_id]
        if len(found) != 1:
            raise BackendUnavailableError(
                f"LabArchives did not return entry {entry_id} right after saving it. "
                "Try again; if MetaRelay then reports an edit, write with mode='force'."
            )
        return preview_checksum(found[0].content)

    def _find(
        self, page: Any, record_id: str, preview_id: str | None = None
    ) -> tuple[Any | None, Any | None, str | None, str | None]:
        """The record's attachment entry, preview entry, written preview
        checksum, and written record checksum.

        The preview is the text entry the attachment's caption names, then the
        one ``preview_id`` (from a receipt) names, then the one that starts
        with the record's marker; the first of those on the page wins. The
        written checksum is the caption's, when the caption names the preview
        that was found; otherwise ``None``. The written record checksum is the
        caption's, or ``None`` for a caption from an earlier version.
        """
        marker = _marker(record_id)
        attachments, texts, marked = [], {}, []
        for entry in page.entries:
            if isinstance(entry, labapi.AttachmentEntry):
                parts = _caption_parts(entry.caption)
                if parts is not None and parts[0] == record_id:
                    attachments.append((entry, *parts[1:]))
            elif isinstance(entry, labapi.TextEntry):
                texts[entry.id] = entry
                if entry.content.startswith(marker):
                    marked.append(entry)
        _, named, written, written_record = (
            attachments[0] if len(attachments) == 1 else (None, None, None, None)
        )
        known = next((texts[eid] for eid in (named, preview_id) if eid in texts), None)
        previews = [known] if known is not None else marked
        if len(attachments) > 1 or len(previews) > 1:
            raise ConflictError(
                f"The {page.name!r} page has more than one entry for record {record_id!r}. "
                "Remove the extra entries in LabArchives first."
            )
        preview = previews[0] if previews else None
        if preview is None or preview.id != named:
            written = None
        return (attachments[0][0] if attachments else None, preview, written, written_record)

    def _checksum_of(self, data: bytes) -> str:
        """``record_checksum`` of an attachment, or a value that matches nothing."""
        try:
            return record_checksum(Record.model_validate_json(data))
        except ValidationError:
            return f"unreadable:{_sha256(data)}"

    def _read(
        self, path: LogicalPath, notebook: Any, node: Any, page: Any, record_id: str
    ) -> StoredRecord:
        attachment_entry, preview_entry, written, _ = self._find(page, record_id)
        if attachment_entry is None:
            raise NotFoundError(f"No record {record_id!r} in {self._describe(path)}.")
        data = _download(attachment_entry)
        where = f"The attachment for {record_id!r} in {self._describe(path)}"
        try:
            record = Record.model_validate_json(data)
        except ValidationError as error:
            raise ValidationError(f"{where} is not a valid record: {error}") from error
        if record.record_id != record_id:
            raise ValidationError(f"{where} holds record {record.record_id!r}.")
        backend_ids = {
            "notebook_id": notebook.id,
            "page_id": page.id,
            "attachment_entry_id": attachment_entry.id,
        }
        if preview_entry is not None:
            backend_ids["preview_entry_id"] = preview_entry.id
        receipt = Receipt(
            destination=self.destination,
            backend=BACKEND_NAME,
            container=_container(path, node),
            record_id=record.record_id,
            schema_id=record.schema_id,
            schema_version=record.schema_version,
            checksum=record_checksum(record),
            conflict_token=_sha256(data),
            # As MetaRelay last wrote it, so a hand edit still conflicts after a
            # read. If the caption names another entry, use the current one.
            preview_checksum=written
            or (preview_checksum(preview_entry.content) if preview_entry else None),
            backend_ids=backend_ids,
        )
        return StoredRecord(record=record, receipt=receipt)


class LabArchivesBackend:
    """The ``labarchives://`` backend. Registered under ``metarelay.backends``."""

    name = BACKEND_NAME
    auth_flow = AuthFlow.REDIRECT

    def open(self, destination: Destination, config: DestinationConfig | None) -> Any:
        raise ConfigurationError(
            "labarchives:// needs a browser login. Use begin_login() and complete_login()."
        )

    def begin_login(
        self, destination: Destination, redirect_url: str, config: DestinationConfig | None
    ) -> LoginChallenge:
        _check_destination(destination)
        client = self._client(destination, _config(config))
        try:
            with _labarchives_errors("start the login"):
                auth_url = client.generate_auth_url(redirect_url)
        finally:
            client.close()
        return LoginChallenge(
            destination=destination.uri, auth_url=auth_url, redirect_url=redirect_url
        )

    def complete_login(
        self,
        challenge: LoginChallenge,
        params: Mapping[str, str],
        config: DestinationConfig | None,
    ) -> LabArchivesSession:
        destination = Destination.parse(challenge.destination)
        _check_destination(destination)
        if params.get("error"):
            raise AuthenticationError(f"LabArchives login failed: {params['error']}")
        email, auth_code = params.get("email"), params.get("auth_code")
        if not email or not auth_code:
            raise AuthenticationError(
                "The LabArchives login response is incomplete: it needs both "
                "'email' and 'auth_code'. Log in again."
            )
        client = self._client(destination, _config(config))
        try:
            with _labarchives_errors("log in"):
                user = client.login(email, auth_code)
        except BaseException:
            client.close()
            raise
        return LabArchivesSession(client, user, destination.uri)

    def _client(self, destination: Destination, config: LabArchivesConfig) -> labapi.Client:
        api_url = config.api_url or f"https://{destination.netloc}"
        with _labarchives_errors("connect"):
            return labapi.Client(api_url, config.akid, config.akpass.get_secret_value())
