"""The conformance suite: the checks every backend must pass.

The suite checks that a backend wires the shared contract up. It is not
the place for logic and its edge cases (a row of the ``decide_write`` table,
a preview-diff quirk): those belong in ``tests/core/``, once. Every method
here runs once per backend, so add one only for a rule a backend could get
wrong on its own.

A backend is done when it passes this suite. To run it against a backend,
subclass ``BackendConformance`` in a test module and provide a ``session``
fixture that returns a fresh, empty session::

    import pytest
    from metarelay.testing import BackendConformance

    class TestMyBackend(BackendConformance):
        @pytest.fixture
        def session(self, tmp_path):
            session = connect(f"mybackend://...")
            yield session
            session.close()

If the backend can simulate a person editing the readable preview directly
(D7), also override ``edit_preview`` and ``replace_in_preview``. Otherwise
those checks are skipped. If it can simulate a person editing the record's
stored JSON directly, also override ``edit_record``; otherwise the
record-edit checks are skipped.

If the backend can't create top-level containers, set ``base`` to an existing
container to run the suite inside.

If records-only containers (``holds_records=True``) can't contain other
containers on the backend, set ``records_only_is_a_leaf = True``.

The suite registers its own small schema, ``metarelay.conformance`` v1, in
the default registry, so most checks do not depend on any real schema. One
check writes every example of MetaRelay's own schemas and reads it back
unchanged, so a backend that loses part of a real payload fails.
"""

from __future__ import annotations

import contextlib
import hashlib
import uuid
from collections.abc import Callable

import pydantic
import pytest

from metarelay.core import registry as registry_module
from metarelay.core.checksum import record_checksum
from metarelay.core.conflict import WriteMode
from metarelay.core.destination import Destination
from metarelay.core.errors import ConflictError, NotFoundError, ValidationError
from metarelay.core.path import ROOT, Container, LogicalPath
from metarelay.core.preview import PreviewDiff, PreviewEdit
from metarelay.core.receipt import FileReceipt, Receipt
from metarelay.core.record import Record
from metarelay.core.session import Session, StoredRecord
from metarelay.schemas import builtin_definitions, register_definition
from metarelay.schemas.definition import SchemaDefinition

__all__ = ["CONFORMANCE_SCHEMA_ID", "BackendConformance", "ConformancePayload"]

CONFORMANCE_SCHEMA_ID = "metarelay.conformance"


class ConformancePayload(pydantic.BaseModel):
    """The payload of every record the suite writes."""

    model_config = pydantic.ConfigDict(extra="forbid")

    label: str
    value: float | None = None


RecordFactory = Callable[..., Record]

BUILTIN_EXAMPLES = [
    pytest.param(definition, version, payload, id=f"{definition.schema_id}.v{version}[{index}]")
    for definition in builtin_definitions()
    for version, payloads in sorted(definition.examples.items())
    for index, payload in enumerate(payloads)
]
"""Every example of every version of MetaRelay's own schemas. Older versions
round-trip at their own version, since records are never upgraded on their own."""


class BackendConformance:
    """Mix into a ``Test*`` class and provide a ``session`` fixture."""

    base: LogicalPath = ROOT
    """Where the suite creates its containers. Set it to an existing container
    when the backend can't create top-level ones (LabArchives notebooks, say)."""

    records_only_is_a_leaf: bool = False
    """True if ``ensure_container(path, holds_records=True)`` makes a container
    that can't contain other containers (a LabArchives page). The suite then
    checks that putting one inside raises ``ValidationError``; otherwise it
    checks that it works like any other container."""

    def _at(self, *names: str) -> LogicalPath:
        return LogicalPath((*self.base.parts, *names))

    @pytest.fixture
    def session(self) -> Session:
        raise NotImplementedError("Override the session fixture to return a fresh session.")

    def edit_preview(self, session: Session, path: LogicalPath, record_id: str, text: str) -> None:
        """Replace a record's preview as a person editing the entry would.

        Optional. Backends without previews, or that can't simulate an edit,
        leave this alone and the preview-edit checks are skipped.
        """
        raise NotImplementedError

    def replace_in_preview(
        self, session: Session, path: LogicalPath, record_id: str, old: str, new: str
    ) -> None:
        """Change the value ``old`` to ``new`` in a record's preview, as a person would.

        Optional, like ``edit_preview``. ``old`` appears once in the preview,
        as a table value.
        """
        raise NotImplementedError

    def edit_record(self, session: Session, path: LogicalPath, record: Record) -> None:
        """Replace a stored record's JSON with ``record``, as a person editing it
        at the destination would (not through MetaRelay).

        Optional. Backends that can't simulate the edit, or that keep the
        record where a person can't edit it, leave this alone and the
        record-edit checks are skipped.
        """
        raise NotImplementedError

    def _edit_record(self, session: Session, path: LogicalPath, record: Record) -> None:
        try:
            self.edit_record(session, path, record)
        except NotImplementedError:
            pytest.skip("This backend cannot simulate a record edit.")

    @pytest.fixture(autouse=True)
    def _conformance_schema(self) -> None:
        # Look the registry up at call time so a test that swapped it is respected.
        registry_module.default_registry.register(CONFORMANCE_SCHEMA_ID, 1, ConformancePayload)

    @pytest.fixture
    def make_record(self) -> RecordFactory:
        def _make(record_id: str = "rec-1", label: str = "first", **payload: object) -> Record:
            return Record(
                schema_id=CONFORMANCE_SCHEMA_ID,
                schema_version=1,
                record_id=record_id,
                context={"cohort": "A", "subject_id": "M1"},
                payload={"label": label, **payload},
            )

        return _make

    @pytest.fixture
    def container(self, session: Session) -> LogicalPath:
        """A fresh container, unique per test so live backends don't collide."""
        path = self._at("MetaRelay conformance", uuid.uuid4().hex[:12])
        session.ensure_container(path)
        return path

    # The protocol

    def test_is_a_session(self, session: Session) -> None:
        assert isinstance(session, Session)

    def test_destination_is_normalized(self, session: Session) -> None:
        assert Destination.parse(session.destination).uri == session.destination

    def test_close_twice_is_safe(self, session: Session) -> None:
        session.close()
        session.close()

    def test_calls_work_the_same_inside_an_operation(
        self, session: Session, container: LogicalPath, make_record
    ) -> None:
        child = container / "child"
        with session.operation():
            session.ensure_container(child)
            assert _paths(session.list_containers(container)) == {child}
            record = make_record()
            receipt = session.write_record(child, record)
            with session.operation():  # nested
                assert session.read_record(child, record.record_id).record == record
                assert [item.record for item in session.list_records(child)] == [record]
            with pytest.raises(ConflictError):
                session.write_record(child, make_record(label="second"))
        # The session works as before once the block ends, even by an error.
        with pytest.raises(NotFoundError), session.operation():
            session.read_record(child, "missing")
        updated = make_record(label="second")
        session.write_record(child, updated, prior_receipt=receipt)
        assert session.read_record(child, record.record_id).record == updated

    # Containers

    def test_ensure_container_is_idempotent(self, session: Session) -> None:
        path = self._at("Study")
        first = session.ensure_container(path)
        second = session.ensure_container(path)
        assert first.path == path
        assert second == first

    def test_ensure_container_creates_parents(self, session: Session) -> None:
        session.ensure_container(self._at("Study", "Cohort A", "M1"))
        session.ensure_container(self._at("Study", "Cohort B"))
        assert _paths(session.list_containers(self.base)) >= {self._at("Study")}
        # Listings are not recursive: M1 sits under Cohort A, not Study.
        listed = _paths(session.list_containers(self._at("Study")))
        assert listed == {self._at("Study", "Cohort A"), self._at("Study", "Cohort B")}

    def test_ensured_empty_container_lists_as_empty(self, session: Session) -> None:
        path = self._at("Empty")
        session.ensure_container(path)
        assert session.list_records(path) == []
        assert session.list_containers(path) == []
        assert path in _paths(session.list_containers(self.base))

    def test_missing_container_is_not_found(self, session: Session, make_record) -> None:
        # Only ensure_container creates containers, so a typo is reported.
        missing = self._at("Missing")
        with pytest.raises(NotFoundError):
            session.list_containers(missing)
        with pytest.raises(NotFoundError):
            session.list_records(missing)
        with pytest.raises(NotFoundError):
            session.read_record(missing, "rec-1")
        with pytest.raises(NotFoundError):
            session.write_record(missing, make_record())
        with pytest.raises(NotFoundError):
            session.write_file(missing, "trace.csv", b"data")
        assert missing not in _paths(session.list_containers(self.base))
        # Also a missing container whose parent does exist.
        session.ensure_container(self._at("Study"))
        with pytest.raises(NotFoundError):
            session.list_records(self._at("Study", "Missing"))

    # Records-only containers (ensure_container's holds_records hint)

    def test_records_only_container_is_idempotent(self, session: Session) -> None:
        path = self._at("Study", "M1")
        first = session.ensure_container(path, holds_records=True)
        second = session.ensure_container(path, holds_records=True)
        assert first.path == path
        assert second == first
        # Listings say which containers are records-only, where the backend has them.
        assert first.holds_records is self.records_only_is_a_leaf
        [listed] = session.list_containers(path.parent)
        assert listed.holds_records is self.records_only_is_a_leaf
        assert _paths(session.list_containers(self._at("Study"))) == {path}
        assert session.list_records(path) == []

    def test_records_only_container_holds_records(self, session: Session, make_record) -> None:
        path = self._at("Study", "M1")
        session.ensure_container(path, holds_records=True)
        first = make_record("rec-1")
        session.write_record(path, first)
        session.write_record(path, make_record("rec-2"))
        assert session.read_record(path, "rec-1").record == first
        assert {item.record.record_id for item in session.list_records(path)} == {"rec-1", "rec-2"}

    def test_records_only_hint_leaves_parents_ordinary(self, session: Session) -> None:
        session.ensure_container(self._at("Study", "Cohort A", "M1"), holds_records=True)
        sibling = self._at("Study", "Cohort A", "M2")
        session.ensure_container(sibling)
        assert sibling in _paths(session.list_containers(self._at("Study", "Cohort A")))

    def test_records_only_hint_does_not_change_an_existing_container(
        self, session: Session
    ) -> None:
        folder = self._at("Study")
        created = session.ensure_container(folder)
        assert created.holds_records is False
        assert session.ensure_container(folder, holds_records=True) == created
        session.ensure_container(folder / "Cohort A")  # still an ordinary container

        page = self._at("Other", "M1")
        created = session.ensure_container(page, holds_records=True)
        assert session.ensure_container(page) == created

    def test_container_inside_records_only_container(self, session: Session, make_record) -> None:
        path = self._at("Study", "M1")
        session.ensure_container(path, holds_records=True)
        record = make_record()
        session.write_record(path, record)
        child = path / "Session 1"
        if not self.records_only_is_a_leaf:
            session.ensure_container(child)
            assert _paths(session.list_containers(path)) == {child}
            return
        with pytest.raises(ValidationError):
            session.ensure_container(child)
        with pytest.raises(ValidationError):
            session.ensure_container(child / "deeper", holds_records=True)
        # Nothing half-created, and the records are untouched.
        assert session.list_containers(path) == []
        assert [item.record for item in session.list_records(path)] == [record]

    def test_names_with_spaces_and_unicode(self, session: Session, make_record) -> None:
        path = self._at("Fiber study", "Cohort ä")
        session.ensure_container(path)
        record = make_record()
        session.write_record(path, record)
        assert session.read_record(path, "rec-1").record == record

    # Records

    def test_write_then_read(self, session: Session, container: LogicalPath, make_record) -> None:
        record = make_record(value=1.5)
        receipt = session.write_record(container, record)
        stored = session.read_record(container, record.record_id)

        assert stored.record == record
        assert stored.receipt.checksum == record_checksum(record) == receipt.checksum
        assert stored.receipt.conflict_token == receipt.conflict_token

        # The receipt describes the write.
        assert receipt.destination == session.destination
        # A session with an ID of its own (a local folder) puts it on every
        # receipt, so SyncIndex.get(session, ...) finds them after a move.
        destination_id = getattr(session, "destination_id", None)
        assert receipt.destination_id == stored.receipt.destination_id == destination_id
        assert receipt.container.path == container
        assert receipt.record_id == record.record_id
        assert receipt.schema_id == record.schema_id
        assert receipt.schema_version == record.schema_version
        assert receipt.conflict_token
        assert Receipt.model_validate_json(receipt.model_dump_json()) == receipt

    @pytest.mark.parametrize(("definition", "version", "payload"), BUILTIN_EXAMPLES)
    def test_builtin_example_round_trips(
        self,
        session: Session,
        container: LogicalPath,
        definition: SchemaDefinition,
        version: int,
        payload: dict[str, object],
    ) -> None:
        # Real payloads have what the conformance schema lacks: nested models,
        # lists, dates, large and small floats, and text with "/".
        register_definition(definition, registry_module.default_registry)
        record = Record(
            schema_id=definition.schema_id,
            schema_version=version,
            record_id="example",
            payload=payload,
        )
        receipt = session.write_record(container, record)
        stored = session.read_record(container, record.record_id)

        assert stored.record == record
        assert stored.receipt.checksum == record_checksum(record) == receipt.checksum

    def test_read_missing_record(self, session: Session, container: LogicalPath) -> None:
        with pytest.raises(NotFoundError):
            session.read_record(container, "missing")

    def test_list_records(self, session: Session, container: LogicalPath, make_record) -> None:
        session.write_record(container, make_record("rec-1"))
        session.write_record(container, make_record("rec-2"))
        child = container / "child"
        session.ensure_container(child)
        in_child = make_record("rec-3")
        session.write_record(child, in_child)

        listed = session.list_records(container)
        assert all(isinstance(item, StoredRecord) for item in listed)
        assert {item.record.record_id for item in listed} == {"rec-1", "rec-2"}
        assert [item.record for item in session.list_records(child)] == [in_child]

    def test_same_id_in_two_containers(self, session: Session, make_record) -> None:
        first, second = self._at("A"), self._at("B")
        session.ensure_container(first)
        session.ensure_container(second)
        session.write_record(first, make_record(label="in A"))
        session.write_record(second, make_record(label="in B"))
        assert session.read_record(first, "rec-1").record.payload["label"] == "in A"
        assert session.read_record(second, "rec-1").record.payload["label"] == "in B"

    # Write modes and conflicts

    def test_upsert_of_identical_content_needs_no_receipt(
        self, session: Session, container: LogicalPath, make_record
    ) -> None:
        first = session.write_record(container, make_record())
        again = session.write_record(container, make_record())
        assert again.checksum == first.checksum

    def test_upsert_with_receipt_updates(
        self, session: Session, container: LogicalPath, make_record
    ) -> None:
        receipt = session.write_record(container, make_record(label="old"))
        new = session.write_record(container, make_record(label="new"), prior_receipt=receipt)
        assert session.read_record(container, "rec-1").record.payload["label"] == "new"
        assert new.checksum != receipt.checksum

    def test_receipt_from_a_read_allows_an_update(
        self, session: Session, container: LogicalPath, make_record
    ) -> None:
        session.write_record(container, make_record(label="old"))
        receipt = session.read_record(container, "rec-1").receipt
        session.write_record(container, make_record(label="new"), prior_receipt=receipt)
        assert session.read_record(container, "rec-1").record.payload["label"] == "new"

    def test_upsert_without_receipt_conflicts_with_different_record(
        self, session: Session, container: LogicalPath, make_record
    ) -> None:
        session.write_record(container, make_record(label="theirs"))
        with pytest.raises(ConflictError):
            session.write_record(container, make_record(label="mine"))
        assert session.read_record(container, "rec-1").record.payload["label"] == "theirs"

    def test_upsert_conflicts_when_remote_changed_since_receipt(
        self, session: Session, container: LogicalPath, make_record
    ) -> None:
        receipt = session.write_record(container, make_record(label="v1"))
        # Someone else changes the record at the destination.
        session.write_record(container, make_record(label="theirs"), mode=WriteMode.FORCE)
        with pytest.raises(ConflictError):
            session.write_record(container, make_record(label="mine"), prior_receipt=receipt)
        assert session.read_record(container, "rec-1").record.payload["label"] == "theirs"

    def test_a_changed_record_says_whether_its_preview_was_edited(
        self, session: Session, container: LogicalPath, make_record
    ) -> None:
        receipt = session.write_record(container, make_record(label="v1"))
        if receipt.preview_checksum is None:
            pytest.skip("This backend does not track previews.")
        # Another writer changes the record: its preview is MetaRelay's own.
        session.write_record(container, make_record(label="theirs"), mode=WriteMode.FORCE)
        with pytest.raises(ConflictError) as raised:
            session.write_record(container, make_record(label="mine"), prior_receipt=receipt)
        assert not raised.value.preview_edited
        # Then someone edits that preview by hand. The stored record doesn't
        # hold the edit, so the conflict must say the preview was edited.
        try:
            self.replace_in_preview(session, container, "rec-1", "theirs", "hand-label")
        except NotImplementedError:
            pytest.skip("This backend cannot simulate a preview edit.")
        with pytest.raises(ConflictError) as raised:
            session.write_record(container, make_record(label="mine"), prior_receipt=receipt)
        assert raised.value.preview_edited
        assert session.read_record(container, "rec-1").record.payload["label"] == "theirs"

    def test_create_writes_a_new_record(
        self, session: Session, container: LogicalPath, make_record
    ) -> None:
        record = make_record()
        session.write_record(container, record, mode=WriteMode.CREATE)
        assert session.read_record(container, "rec-1").record == record

    def test_create_refuses_an_existing_record(
        self, session: Session, container: LogicalPath, make_record
    ) -> None:
        receipt = session.write_record(container, make_record(label="first"))
        for record in (make_record(label="first"), make_record(label="second")):
            with pytest.raises(ConflictError):
                session.write_record(
                    container, record, mode=WriteMode.CREATE, prior_receipt=receipt
                )
        assert session.read_record(container, "rec-1").record.payload["label"] == "first"

    def test_force_overwrites(self, session: Session, container: LogicalPath, make_record) -> None:
        session.write_record(container, make_record(label="theirs"))
        # A string mode on purpose: local normalizes the mode itself after
        # decide_write, so string handling must be checked on every backend.
        receipt = session.write_record(container, make_record(label="mine"), mode="force")  # type: ignore[arg-type]
        assert session.read_record(container, "rec-1").record.payload["label"] == "mine"
        assert receipt.checksum == record_checksum(make_record(label="mine"))

    # Previews (D7)

    def test_preview_edit_says_what_changed(
        self, session: Session, container: LogicalPath, make_record
    ) -> None:
        receipt = session.write_record(container, make_record(label="written-label"))
        if receipt.preview_checksum is None:
            pytest.skip("This backend does not track previews.")
        try:
            self.replace_in_preview(session, container, "rec-1", "written-label", "hand-label")
        except NotImplementedError:
            pytest.skip("This backend cannot simulate a preview edit.")
        with pytest.raises(ConflictError, match="hand-label") as raised:
            session.write_record(container, make_record(label="v2"), prior_receipt=receipt)
        assert raised.value.preview_diff == PreviewDiff(
            edits=[
                PreviewEdit(
                    record_id="rec-1",
                    table="Metadata",
                    field="label",
                    written="written-label",
                    current="hand-label",
                )
            ],
            complete=True,
        )
        # Reporting the edit changes nothing: the record is still as written.
        assert session.read_record(container, "rec-1").record.payload["label"] == "written-label"

    def test_preview_edit_conflicts_even_after_a_read(
        self, session: Session, container: LogicalPath, make_record
    ) -> None:
        # Reading returns the JSON, not the preview, so the caller hasn't seen
        # the edit: the read's receipt must not accept it (D7).
        receipt = session.write_record(container, make_record(label="v1"))
        if receipt.preview_checksum is None:
            pytest.skip("This backend does not track previews.")
        try:
            self.edit_preview(session, container, "rec-1", "Edited by hand\n")
        except NotImplementedError:
            pytest.skip("This backend cannot simulate a preview edit.")
        with pytest.raises(ConflictError) as raised:
            session.write_record(container, make_record(label="v2"), prior_receipt=receipt)
        # MetaRelay can't read a preview replaced by free text, and says so.
        diff = raised.value.preview_diff
        assert diff is not None
        assert not diff.complete
        from_read = session.read_record(container, "rec-1").receipt
        [listed] = session.list_records(container)
        assert from_read.preview_checksum == receipt.preview_checksum
        assert listed.receipt.preview_checksum == receipt.preview_checksum
        with pytest.raises(ConflictError):
            session.write_record(container, make_record(label="v2"), prior_receipt=from_read)
        # force replaces the edit, and the next read reflects the new preview.
        forced = session.write_record(container, make_record(label="v2"), mode=WriteMode.FORCE)
        stored = session.read_record(container, "rec-1")
        assert stored.record.payload["label"] == "v2"
        assert stored.receipt.preview_checksum == forced.preview_checksum

    # The record edited by hand

    def test_record_edit_conflicts_even_after_a_read(
        self, session: Session, container: LogicalPath, make_record
    ) -> None:
        session.write_record(container, make_record(label="v1"))
        self._edit_record(session, container, make_record(label="hand-label"))
        # The read's receipt matches the edited record, but MetaRelay didn't
        # write it, so the caller may not have seen the edit.
        from_read = session.read_record(container, "rec-1").receipt
        with pytest.raises(ConflictError, match="edited directly at the destination"):
            session.write_record(container, make_record(label="v2"), prior_receipt=from_read)
        assert session.read_record(container, "rec-1").record.payload["label"] == "hand-label"
        session.write_record(container, make_record(label="v2"), mode=WriteMode.FORCE)
        assert session.read_record(container, "rec-1").record.payload["label"] == "v2"

    def test_writing_the_edited_record_takes_it_as_written(
        self, session: Session, container: LogicalPath, make_record
    ) -> None:
        session.write_record(container, make_record(label="v1"))
        self._edit_record(session, container, make_record(label="hand-label"))
        from_read = session.read_record(container, "rec-1").receipt
        # Writing exactly the edit changes nothing, and makes it MetaRelay's
        # own: the next write isn't refused.
        same = session.write_record(
            container, make_record(label="hand-label"), prior_receipt=from_read
        )
        assert same.conflict_token == from_read.conflict_token
        session.write_record(container, make_record(label="v2"), prior_receipt=same)
        assert session.read_record(container, "rec-1").record.payload["label"] == "v2"

    # Files

    def test_write_file(self, session: Session, container: LogicalPath) -> None:
        data = b"time,signal\n0,1.5\n"
        receipt = session.write_file(container, "trace.csv", data, media_type="text/csv")

        assert isinstance(receipt, FileReceipt)
        assert receipt.destination == session.destination
        assert receipt.container.path == container
        assert receipt.name == "trace.csv"
        assert receipt.checksum == hashlib.sha256(data).hexdigest()
        assert receipt.size == len(data)

        # Writing it again replaces it.
        receipt = session.write_file(container, "trace.csv", b"new")
        assert receipt.checksum == hashlib.sha256(b"new").hexdigest()

        # Files are not records, even a .json one (local keeps records as .json).
        session.write_file(container, "notes.json", b"{}")
        assert session.list_records(container) == []

    @pytest.mark.parametrize("name", ["rec-1.json", "rec-1.md", "REC-1.json"])
    def test_write_file_never_replaces_a_record(
        self, session: Session, container: LogicalPath, make_record, name: str
    ) -> None:
        # A backend may refuse the name, or keep files apart from records,
        # but the record must survive either way.
        record = make_record()
        session.write_record(container, record)
        with contextlib.suppress(ConflictError, ValidationError):
            session.write_file(container, name, b"{}")
        assert session.read_record(container, "rec-1").record == record
        assert [item.record for item in session.list_records(container)] == [record]

    def test_ids_that_differ_only_in_case_never_replace_each_other(
        self, session: Session, container: LogicalPath, make_record
    ) -> None:
        # Refusing Rec-1 or storing it separately are both fine; losing rec-1 isn't.
        record = make_record("rec-1", label="lower")
        session.write_record(container, record)
        with contextlib.suppress(ConflictError, ValidationError):
            session.write_record(container, make_record("Rec-1", label="upper"), mode="force")
        assert session.read_record(container, "rec-1").record == record


def _paths(containers: list[Container]) -> set[LogicalPath]:
    return {container.path for container in containers}
