"""Receipts: proof of a write, used to detect conflicts on the next one.

Lifted from Chronoxiv's ``SyncReceipt`` and ``LabArchivesSyncIndex``. The
LabArchives-only fields (``page_id``, ``attachment_entry_id``,
``preview_entry_id``) move into ``backend_ids``, and the notebook and
experiment IDs become a backend-neutral ``Container``.

A receipt holds two different fingerprints:

- ``checksum``: MetaRelay's fingerprint of the record content
  (``record_checksum``), the same on every backend.
- ``conflict_token``: the backend's own version marker, for example GitHub's
  blob ``sha``. The core stores it and hands it back; only the backend reads it.
"""

from __future__ import annotations

import json
import warnings
from datetime import datetime
from typing import Literal, Protocol

import pydantic
from pydantic import ConfigDict, Field, field_validator

from metarelay.core.destination import normalize_destination, validate_destination
from metarelay.core.model import MetaRelayModel, TranslatesValidationErrors
from metarelay.core.path import Container, LogicalPath

__all__ = ["FileReceipt", "Receipt", "SyncIndex", "receipt_key"]


class _Connected(Protocol):
    """A session, as ``SyncIndex.get`` uses it: its URI and, optionally, its ID."""

    @property
    def destination(self) -> str: ...


def _now() -> datetime:
    return datetime.now().astimezone()


def receipt_key(destination: str, path: LogicalPath, record_id: str) -> str:
    """The key a receipt is stored under in a ``SyncIndex``.

    Includes the destination so the same record can be synced to several
    destinations, each with its own receipt. Encoded as a JSON list so a
    ``|`` or ``/`` inside a name can't make two different keys collide.

    The destination is normalized, so ``LabArchives://host/`` finds the
    receipt saved for ``labarchives://host``.
    """
    return json.dumps(
        [normalize_destination(destination), list(path.parts), record_id], ensure_ascii=False
    )


class Receipt(MetaRelayModel):
    """What MetaRelay knows about a record after writing or reading it."""

    destination: str
    """The destination URI the record was written to, normalized."""
    backend: str
    """The backend name, for example ``"labarchives"``."""
    container: Container
    record_id: str
    schema_id: str
    schema_version: int
    checksum: str
    """``record_checksum`` of the record as it is at the destination."""
    conflict_token: str
    """The backend's own version marker. Opaque to the core."""
    preview_checksum: str | None = None
    """Fingerprint of the preview as MetaRelay last wrote it, to detect edits
    made directly in the notebook (D7, pending DSST confirmation). A receipt
    from a read carries the same value, not a fingerprint of the preview as it
    is now: reading returns the JSON, so the caller hasn't seen an edit to the
    preview, and the next write must still report it. ``None`` for receipts
    made before previews were tracked."""
    backend_ids: dict[str, str] = Field(default_factory=dict)
    """Backend-specific IDs, for example LabArchives' ``page_id`` and
    ``attachment_entry_id``."""
    destination_id: str | None = None
    """An ID the destination keeps for itself, for backends whose URI can
    change while the destination stays the same. A local folder can be moved
    or mounted at another path, so the local backend stores an ID inside it
    (``.metarelay/destination.json``). ``SyncIndex.get`` uses it to find
    this receipt after a move. ``None`` for backends whose URI names a
    server, and for receipts made before MetaRelay kept these."""
    synced_at: datetime = Field(default_factory=_now)

    _normalize_destination = field_validator("destination")(validate_destination)

    @property
    def key(self) -> str:
        return receipt_key(self.destination, self.container.path, self.record_id)


class FileReceipt(MetaRelayModel):
    """Proof of a ``write_file`` call (an analysis derivative, for example)."""

    destination: str
    backend: str
    container: Container
    name: str
    checksum: str
    """SHA-256 of the file bytes."""
    size: int
    native_id: str | None = None
    synced_at: datetime = Field(default_factory=_now)

    _normalize_destination = field_validator("destination")(validate_destination)


class SyncIndex(TranslatesValidationErrors, pydantic.BaseModel):
    """Every receipt an application holds, saved with its workspace.

    Plain data: the application decides where to store it (Chronoxiv keeps it
    next to the workspace as JSON).
    """

    model_config = ConfigDict(extra="forbid")

    index_version: Literal[1] = 1
    receipts: dict[str, Receipt] = Field(default_factory=dict)

    def get(
        self, destination: str | _Connected, path: LogicalPath, record_id: str
    ) -> Receipt | None:
        """The receipt for ``record_id`` at ``path`` in ``destination``, if any.

        Pass the session rather than ``session.destination`` so receipts are
        still found after a local folder moves. With a session, a receipt
        saved under another URI is returned when it carries the session's
        ``destination_id``: the same folder, mounted somewhere else.

        Copies of a folder share its ID, so they count as one destination: a
        folder synced to several computers (OneDrive, Dropbox, a network
        drive mounted at different paths) uses the receipt from whichever
        wrote last. To make a copy a destination of its own, delete its
        ``.metarelay/destination.json`` before writing to it.

        Reading the session's ``destination_id`` can touch its storage, so
        with a session this can raise the session's errors (a local folder's
        ``PermissionDeniedError``, say).

        Warns if ``destination`` is a ``file://`` URI string: that lookup
        can't follow the folder if it moves.
        """
        _warn_if_local_uri(destination)
        return self._find(destination, path, record_id)

    def _find(
        self, destination: str | _Connected, path: LogicalPath, record_id: str
    ) -> Receipt | None:
        uri = destination if isinstance(destination, str) else destination.destination
        found = self.receipts.get(receipt_key(uri, path, record_id))
        destination_id = getattr(destination, "destination_id", None)
        if destination_id is None:
            return found
        if found is not None and found.destination_id in {None, destination_id}:
            return found
        # Under this URI there is none, or one for another folder that used
        # to be here: look for this folder's own receipt under another URI.
        return self._moved(destination_id, path, record_id)

    def put(self, receipt: Receipt) -> None:
        """Keep ``receipt``, replacing the one for the same record.

        A receipt for the same record saved under the destination's old URI
        (same ``destination_id``) is dropped: it describes the folder before
        it moved, and would be stale if the folder moved back.
        """
        if receipt.destination_id is not None:
            for stale in self._same_record(
                receipt.destination_id, receipt.container.path, receipt.record_id
            ):
                del self.receipts[stale.key]
        self.receipts[receipt.key] = receipt

    def remove(self, destination: str | _Connected, path: LogicalPath, record_id: str) -> None:
        """Forget the receipt ``get`` would return for these arguments."""
        _warn_if_local_uri(destination)
        found = self._find(destination, path, record_id)
        if found is not None:
            del self.receipts[found.key]

    def _moved(self, destination_id: str, path: LogicalPath, record_id: str) -> Receipt | None:
        """The receipt for this record in the destination with this ID, under any URI.

        If several match (copies of a folder are out of scope, but a receipts
        file can hold one), the most recent wins.
        """
        matches = self._same_record(destination_id, path, record_id)
        return max(matches, key=lambda receipt: receipt.synced_at, default=None)

    def _same_record(self, destination_id: str, path: LogicalPath, record_id: str) -> list[Receipt]:
        return [
            receipt
            for receipt in self.receipts.values()
            if receipt.destination_id == destination_id
            and receipt.record_id == record_id
            and receipt.container.path == path
        ]


def _warn_if_local_uri(destination: str | _Connected) -> None:
    """Warn when a local folder is looked up by URI, which can't follow a move."""
    if isinstance(destination, str) and destination[:7].lower() == "file://":
        warnings.warn(
            "Looking up a file:// receipt by URI finds it only while the folder "
            "stays at that path. Pass the session instead, so the receipt is "
            "still found after the folder moves.",
            UserWarning,
            stacklevel=3,
        )
