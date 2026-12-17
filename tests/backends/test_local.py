import json
import os
import re
import shutil
import unicodedata
from pathlib import Path

import pytest

from metarelay import (
    ROOT,
    ConfigurationError,
    ConflictError,
    LogicalPath,
    NotFoundError,
    SyncIndex,
    ValidationError,
    WriteMode,
    accept_edits,
    connect,
)
from metarelay.backends.local import LocalSession, check_local_name
from metarelay.core.checksum import preview_checksum
from metarelay.core.preview import render_preview
from metarelay.testing import BackendConformance

STUDY = LogicalPath(("Study",))


class TestLocalBackend(BackendConformance):
    @pytest.fixture
    def session(self, tmp_path: Path):
        session = connect(tmp_path.as_uri())
        yield session
        session.close()

    def edit_preview(self, session, path, record_id, text) -> None:
        session.root.joinpath(*path.parts, f"{record_id}.md").write_text(text)

    def replace_in_preview(self, session, path, record_id, old, new) -> None:
        md = session.root.joinpath(*path.parts, f"{record_id}.md")
        md.write_text(md.read_text().replace(old, new))

    def edit_record(self, session, path, record) -> None:
        json_file = session.root.joinpath(*path.parts, f"{record.record_id}.json")
        json_file.write_text(record.model_dump_json(indent=2))


@pytest.fixture
def session(tmp_path: Path) -> LocalSession:
    session = connect(tmp_path.as_uri())
    session.ensure_container(STUDY)
    return session


def folder(session: LocalSession) -> Path:
    return session.root / "Study"


# Connecting


def test_connect_uses_the_entry_point(tmp_path: Path) -> None:
    session = connect(tmp_path.as_uri() + "/")
    assert isinstance(session, LocalSession)
    assert session.root == tmp_path
    assert session.destination == tmp_path.as_uri()


def test_missing_folder_is_a_configuration_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="does not exist"):
        connect((tmp_path / "typo").as_uri())


@pytest.mark.parametrize("uri", ["file://server/share", "file:///tmp?x=1", "file:///tmp#top"])
def test_rejects_hosts_queries_and_fragments(uri: str) -> None:
    with pytest.raises(ConfigurationError):
        connect(uri)


def test_localhost_is_this_computer(tmp_path: Path) -> None:
    assert connect(f"file://localhost{tmp_path.as_posix()}").root == tmp_path


# Layout on disk


def test_record_layout(session: LocalSession, make_record) -> None:
    session.write_record(STUDY, make_record())
    session.write_record(STUDY, make_record("fiber-2"))

    stored = json.loads((folder(session) / "fiber-1.json").read_text())
    assert stored["record_id"] == "fiber-1"
    assert stored["payload"] == {"diameter_um": 400.0}
    assert "| diameter_um | 400.0 |" in (folder(session) / "fiber-1.md").read_text()

    index = json.loads((folder(session) / ".metarelay" / "index.json").read_text())
    assert index == {"index_version": 1, "records": ["fiber-1", "fiber-2"], "files": []}
    # Each record keeps its own preview file.
    names = sorted(p.name for p in (folder(session) / ".metarelay" / "previews").iterdir())
    assert names == ["fiber-1", "fiber-2"]


def test_history_has_one_line_per_change(session: LocalSession, make_record) -> None:
    receipt = session.write_record(STUDY, make_record(diameter_um=400))
    session.write_record(STUDY, make_record(diameter_um=400))  # unchanged: no line
    session.write_record(STUDY, make_record(diameter_um=200), prior_receipt=receipt)
    session.write_file(STUDY, "trace.csv", b"1,2\n")

    lines = (folder(session) / ".metarelay" / "history.jsonl").read_text().splitlines()
    history = [json.loads(line) for line in lines]
    assert [(h["kind"], h["name"], h["action"]) for h in history] == [
        ("record", "fiber-1", "create"),
        ("record", "fiber-1", "update"),
        ("file", "trace.csv", "write"),
    ]
    assert history[1]["previous_checksum"] == receipt.checksum


def test_no_temporary_files_are_left(session: LocalSession, make_record) -> None:
    session.write_record(STUDY, make_record())
    with pytest.raises(ConflictError):
        session.write_record(STUDY, make_record(), mode=WriteMode.CREATE)
    assert not [p for p in folder(session).rglob(".tmp-*")]


# Edits made outside MetaRelay


def test_hand_edited_record_conflicts(session: LocalSession, make_record) -> None:
    receipt = session.write_record(STUDY, make_record(diameter_um=400))
    path = folder(session) / "fiber-1.json"
    path.write_text(path.read_text().replace("400.0", "300.0"))

    with pytest.raises(ConflictError):
        session.write_record(STUDY, make_record(diameter_um=200), prior_receipt=receipt)
    assert session.read_record(STUDY, "fiber-1").record.payload == {"diameter_um": 300.0}


def test_reformatting_the_json_is_not_a_change(session: LocalSession, make_record) -> None:
    receipt = session.write_record(STUDY, make_record(diameter_um=400))
    path = folder(session) / "fiber-1.json"
    path.write_text(json.dumps(json.loads(path.read_text())))

    new = session.write_record(STUDY, make_record(diameter_um=200), prior_receipt=receipt)
    assert new.checksum != receipt.checksum


def test_damaged_record_conflicts_and_force_repairs_it(session: LocalSession, make_record) -> None:
    receipt = session.write_record(STUDY, make_record())
    (folder(session) / "fiber-1.json").write_text("{not json")

    with pytest.raises(ValidationError, match=r"fiber-1\.json is not a valid record"):
        session.read_record(STUDY, "fiber-1")
    with pytest.raises(ConflictError):
        session.write_record(STUDY, make_record(), prior_receipt=receipt)
    session.write_record(STUDY, make_record(), mode=WriteMode.FORCE)
    assert session.read_record(STUDY, "fiber-1").record.payload == {"diameter_um": 400.0}


def test_deleted_record_is_written_again(session: LocalSession, make_record) -> None:
    receipt = session.write_record(STUDY, make_record())
    (folder(session) / "fiber-1.json").unlink()
    assert session.list_records(STUDY) == []
    session.write_record(STUDY, make_record(), prior_receipt=receipt)
    assert session.read_record(STUDY, "fiber-1")


def test_records_written_before_preview_files_compare_the_current_preview(
    session: LocalSession, make_record
) -> None:
    receipt = session.write_record(STUDY, make_record(diameter_um=400))
    (folder(session) / ".metarelay" / "previews" / "fiber-1").unlink()  # as older MetaRelay left it
    (folder(session) / "fiber-1.md").write_text("Edited by hand\n")
    from_read = session.read_record(STUDY, "fiber-1").receipt
    assert from_read.preview_checksum != receipt.preview_checksum  # today's preview
    session.write_record(STUDY, make_record(diameter_um=200), prior_receipt=from_read)
    # That write records the preview again, so edits after it are caught.
    assert (folder(session) / ".metarelay" / "previews" / "fiber-1").exists()


def test_records_written_before_record_files_cant_tell_until_rewritten(
    session: LocalSession, make_record
) -> None:
    session.write_record(STUDY, make_record(diameter_um=400))
    written = folder(session) / ".metarelay" / "records" / "fiber-1"
    written.unlink()  # as older MetaRelay left it
    (folder(session) / "fiber-1.json").write_text(make_record(diameter_um=420).model_dump_json())

    # As before: a receipt read after the edit can't tell it from MetaRelay's write.
    from_read = session.read_record(STUDY, "fiber-1").receipt
    session.write_record(STUDY, make_record(diameter_um=200), prior_receipt=from_read)

    # That write recorded the record, so the next hand edit is caught.
    assert written.exists()
    (folder(session) / "fiber-1.json").write_text(make_record(diameter_um=420).model_dump_json())
    from_read = session.read_record(STUDY, "fiber-1").receipt
    with pytest.raises(ConflictError, match="edited directly at the destination"):
        session.write_record(STUDY, make_record(diameter_um=300), prior_receipt=from_read)


def _write_as_metarelay_0_3(session: LocalSession, record) -> None:
    """Update a record the way MetaRelay 0.3 did: no ``.metarelay/records`` file."""
    preview = render_preview(record).markdown
    (folder(session) / f"{record.record_id}.json").write_text(
        record.model_dump_json(indent=2) + "\n"
    )
    (folder(session) / f"{record.record_id}.md").write_text(preview)
    (folder(session) / ".metarelay" / "previews" / record.record_id).write_text(
        preview_checksum(preview) + "\n"
    )


def test_a_metarelay_0_3_write_to_the_same_folder_is_not_a_hand_edit(
    session: LocalSession, make_record
) -> None:
    session.write_record(STUDY, make_record(diameter_um=400))
    _write_as_metarelay_0_3(session, make_record(diameter_um=420))

    receipt = session.read_record(STUDY, "fiber-1").receipt
    session.write_record(STUDY, make_record(diameter_um=200), prior_receipt=receipt)

    # That write kept the record's checksum again, so a hand edit is caught.
    (folder(session) / "fiber-1.json").write_text(make_record(diameter_um=420).model_dump_json())
    receipt = session.read_record(STUDY, "fiber-1").receipt
    with pytest.raises(ConflictError, match="edited directly at the destination"):
        session.write_record(STUDY, make_record(diameter_um=300), prior_receipt=receipt)


def test_damaged_record_checksum_file_is_a_clear_error(session: LocalSession, make_record) -> None:
    receipt = session.write_record(STUDY, make_record())
    (folder(session) / ".metarelay" / "records" / "fiber-1").write_text("[1, 2]")
    with pytest.raises(ValidationError, match="is damaged"):
        session.write_record(STUDY, make_record(diameter_um=200), prior_receipt=receipt)


def test_damaged_preview_file_is_a_clear_error(session: LocalSession, make_record) -> None:
    receipt = session.write_record(STUDY, make_record())
    (folder(session) / ".metarelay" / "previews" / "fiber-1").write_text("[1, 2]")
    with pytest.raises(ValidationError, match="fiber-1 is damaged"):
        session.read_record(STUDY, "fiber-1")
    # Writes stop too, even forced ones, as on GitHub.
    for mode, prior in ((WriteMode.UPSERT, receipt), (WriteMode.FORCE, None)):
        with pytest.raises(ValidationError, match="fiber-1 is damaged"):
            session.write_record(
                STUDY, make_record(diameter_um=200), mode=mode, prior_receipt=prior
            )


def test_restored_preview_is_the_one_compared(session: LocalSession, make_record) -> None:
    session.write_record(STUDY, make_record())
    # An older record (no preview file) whose preview was deleted.
    (folder(session) / ".metarelay" / "previews" / "fiber-1").unlink()
    (folder(session) / "fiber-1.md").unlink()
    restored = session.write_record(STUDY, make_record())
    assert (folder(session) / "fiber-1.md").exists()
    assert restored.preview_checksum is not None
    (folder(session) / "fiber-1.md").write_text("Edited by hand\n")
    from_read = session.read_record(STUDY, "fiber-1").receipt
    assert from_read.preview_checksum == restored.preview_checksum
    with pytest.raises(ConflictError):
        session.write_record(STUDY, make_record(diameter_um=1), prior_receipt=from_read)


# Names


@pytest.mark.parametrize(
    ("name", "problem"),
    [
        ("", "empty"),
        ("what?", "contains one of"),
        ("tab\there", "control character"),
        (".hidden", "starting with '.'"),
        ("ends.", "ends with a period or space"),
        ("ends ", "ends with a period or space"),
        ("CON", "reserved device name"),
        ("nul.txt", "reserved device name"),
        ("x" * 256, "longer than 255 bytes"),
    ],
)
def test_unsafe_names_are_rejected(name: str, problem: str) -> None:
    with pytest.raises(ValidationError, match=f"can't be used on disk: .*{re.escape(problem)}"):
        check_local_name(name)


@pytest.mark.parametrize("name", ["Cohort ä", "Fiber study", "M1.v2", "CONSOLE", "notes.json"])
def test_safe_names_are_accepted(name: str) -> None:
    assert check_local_name(name) == name


def test_unsafe_container_is_rejected_before_touching_disk(session: LocalSession) -> None:
    with pytest.raises(ValidationError):
        session.ensure_container(LogicalPath(("ok", "bad:name")))
    assert not (session.root / "ok").exists()


def test_reserved_record_id_is_rejected(session: LocalSession, make_record) -> None:
    with pytest.raises(ValidationError):
        session.write_record(STUDY, make_record("CON"))


def test_metarelay_folder_is_not_a_container(session: LocalSession, make_record) -> None:
    session.write_record(STUDY, make_record())
    assert session.list_containers(STUDY) == []


# Missing containers and files


def test_root_works_as_a_container(session: LocalSession, make_record) -> None:
    record = make_record()
    session.write_record(ROOT, record)
    assert [item.record for item in session.list_records(ROOT)] == [record]


def test_record_cannot_overwrite_a_file(session: LocalSession, make_record) -> None:
    session.write_file(STUDY, "fiber-1.json", b"{}")
    with pytest.raises(ValidationError):
        session.write_record(STUDY, make_record(), mode=WriteMode.FORCE)
    with pytest.raises(NotFoundError):
        session.read_record(STUDY, "fiber-1")
    assert (folder(session) / "fiber-1.json").read_bytes() == b"{}"


def test_deleted_index_is_rebuilt(session: LocalSession, make_record) -> None:
    first, second = make_record("rec-1"), make_record("rec-2")
    session.write_record(STUDY, first)
    session.write_record(STUDY, second)
    (folder(session) / ".metarelay" / "index.json").unlink()

    assert [item.record for item in session.list_records(STUDY)] == [first, second]
    session.write_record(STUDY, make_record("rec-3"))
    index = json.loads((folder(session) / ".metarelay" / "index.json").read_text())
    assert index["records"] == ["rec-1", "rec-2", "rec-3"]


def test_create_is_enforced_when_two_writers_race(
    session: LocalSession, make_record, monkeypatch
) -> None:
    from metarelay.backends import local

    session.write_record(STUDY, make_record(diameter_um=400))
    # The other writer's file appears after our check: pretend we saw nothing.
    with monkeypatch.context() as patch:
        patch.setattr(local, "_read_optional", lambda path: None)
        with pytest.raises(ConflictError):
            session.write_record(STUDY, make_record(diameter_um=200), mode=WriteMode.CREATE)
    assert session.read_record(STUDY, "fiber-1").record.payload == {"diameter_um": 400.0}


def test_record_lost_from_the_index_is_still_listed(session: LocalSession, make_record) -> None:
    session.write_record(STUDY, make_record("rec-1"))
    session.write_record(STUDY, make_record("rec-2"))
    index_file = folder(session) / ".metarelay" / "index.json"
    index = json.loads(index_file.read_text())
    index["records"] = ["rec-1"]  # a racing writer dropped rec-2
    index_file.write_text(json.dumps(index))
    assert [s.record.record_id for s in session.list_records(STUDY)] == ["rec-1", "rec-2"]


@pytest.mark.parametrize(
    "index", ['{"records": "abc", "files": []}', '{"records": [1], "files": []}', "[]"]
)
def test_index_of_the_wrong_shape_is_damaged(session: LocalSession, index: str) -> None:
    (folder(session) / ".metarelay").mkdir()
    (folder(session) / ".metarelay" / "index.json").write_text(index)
    with pytest.raises(ValidationError, match=r"damaged\. Delete it"):
        session.list_records(STUDY)


def test_unreadable_index_is_permission_denied(session: LocalSession, make_record) -> None:
    import os

    from metarelay import PermissionDeniedError

    if os.geteuid() == 0:
        pytest.skip("root can read anything")
    session.write_record(STUDY, make_record())
    index_file = folder(session) / ".metarelay" / "index.json"
    index_file.chmod(0)
    try:
        with pytest.raises(PermissionDeniedError):
            session.list_records(STUDY)
    finally:
        index_file.chmod(0o644)


def test_ids_that_differ_only_in_case_are_refused(session: LocalSession, make_record) -> None:
    # Same behavior on every OS: on a Mac these would be one file, and
    # --mode force would replace the other record.
    original = make_record("Fiber-1")
    session.write_record(STUDY, original)
    for mode in WriteMode:
        with pytest.raises(ValidationError, match="differs only in case"):
            session.write_record(STUDY, make_record("fiber-1"), mode=mode)
    with pytest.raises(NotFoundError):
        session.read_record(STUDY, "fiber-1")
    assert session.read_record(STUDY, "Fiber-1").record == original
    assert [p.name for p in folder(session).glob("*.json")] == ["Fiber-1.json"]


def test_files_get_normal_permissions(session: LocalSession, make_record) -> None:
    import os

    umask = os.umask(0)
    os.umask(umask)
    session.write_record(STUDY, make_record())
    session.write_file(STUDY, "trace.csv", b"1")
    for name in ("fiber-1.json", "fiber-1.md", "trace.csv", ".metarelay/index.json"):
        assert (folder(session) / name).stat().st_mode & 0o777 == 0o666 & ~umask, name


def test_create_works_without_hard_links(session: LocalSession, make_record, monkeypatch):
    import os

    def no_links(*args):
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(os, "link", no_links)
    record = make_record()
    session.write_record(STUDY, record, mode=WriteMode.CREATE)
    assert session.read_record(STUDY, "fiber-1").record == record
    with pytest.raises(ConflictError):
        session.write_record(STUDY, make_record(diameter_um=1), mode=WriteMode.CREATE)


@pytest.mark.parametrize("name", ["fiber-1.json", "fiber-1.md", "FIBER-1.JSON"])
def test_file_cannot_overwrite_a_record_even_if_unindexed(
    session: LocalSession, make_record, name: str
) -> None:
    session.write_record(STUDY, make_record())
    index_file = folder(session) / ".metarelay" / "index.json"
    index_file.write_text('{"records": [], "files": []}')  # entry lost
    with pytest.raises(ValidationError):
        session.write_file(STUDY, name, b"{}")
    assert session.read_record(STUDY, "fiber-1")


def test_rewriting_your_own_json_file_is_allowed(session: LocalSession) -> None:
    session.write_file(STUDY, "summary.json", b"{}")
    session.write_file(STUDY, "summary.json", b"[]")
    assert (folder(session) / "summary.json").read_bytes() == b"[]"


# Review of #18: one name rule on every OS


def test_file_named_like_a_record_in_another_case_is_refused(
    session: LocalSession, make_record
) -> None:
    # On Linux, Rec-1.json was a separate file that then locked rec-1 out.
    record = make_record("rec-1")
    session.write_record(STUDY, record)
    with pytest.raises(ValidationError):
        session.write_file(STUDY, "Rec-1.json", b"{}")
    assert session.read_record(STUDY, "rec-1").record == record
    session.write_record(STUDY, make_record("rec-1", diameter_um=1), mode=WriteMode.FORCE)


def test_missing_preview_name_still_belongs_to_the_record(
    session: LocalSession, make_record
) -> None:
    session.write_record(STUDY, make_record("rec-1"))
    (folder(session) / "rec-1.md").unlink()
    with pytest.raises(ValidationError, match="record's file name"):
        session.write_file(STUDY, "rec-1.md", b"notes")
    session.write_record(STUDY, make_record("rec-1", diameter_um=1), mode=WriteMode.FORCE)


def test_damaged_record_fails_loudly_without_an_index(session: LocalSession, make_record) -> None:
    session.write_record(STUDY, make_record("rec-1"))
    session.write_record(STUDY, make_record("rec-2"))
    (folder(session) / "rec-2.json").write_text("{truncated")
    shutil.rmtree(folder(session) / ".metarelay")
    with pytest.raises(ValidationError, match=r"rec-2\.json is not a valid record"):
        session.list_records(STUDY)


def test_unindexed_damaged_record_fails_loudly(session: LocalSession, make_record) -> None:
    session.write_record(STUDY, make_record("rec-1"))
    (folder(session) / "rec-9.json").write_text("{}")  # copied in by hand
    with pytest.raises(ValidationError, match=r"rec-9\.json"):
        session.list_records(STUDY)


def test_record_file_holding_another_id_fails_loudly(session: LocalSession, make_record) -> None:
    session.write_record(STUDY, make_record("rec-1"))
    (folder(session) / "rec-1.json").rename(folder(session) / "rec-2.json")
    with pytest.raises(ValidationError, match="holds record 'rec-1', not 'rec-2'"):
        session.list_records(STUDY)


@pytest.mark.parametrize("spelling", ["raw", "encoded", "symlink"])
def test_one_folder_has_one_destination(tmp_path: Path, make_record, spelling: str) -> None:
    # Receipts are keyed by destination, so every spelling must match.
    real = tmp_path / "lab data"
    real.mkdir()
    canonical = connect(real.as_uri()).destination
    if spelling == "raw":
        uri = f"file://{real.as_posix()}"
    elif spelling == "encoded":
        uri = real.as_uri()
    else:
        (tmp_path / "alias").symlink_to(real)
        uri = (tmp_path / "alias").as_uri()
    session = connect(uri)
    assert session.destination == canonical

    session.ensure_container(STUDY)
    receipt = connect(canonical).write_record(STUDY, make_record(diameter_um=400))
    session.write_record(STUDY, make_record(diameter_um=200), prior_receipt=receipt)


# Moving the folder (#53)


def test_folder_gets_its_id_on_the_first_write_not_on_read(tmp_path: Path, make_record) -> None:
    root = tmp_path / "dest"
    root.mkdir()
    reader = connect(root.as_uri())
    assert reader.destination_id is None
    reader.list_containers()
    assert list(root.iterdir()) == []  # reading never changes the folder

    writer = connect(root.as_uri())
    writer.ensure_container(STUDY)
    receipt = writer.write_record(STUDY, make_record())
    stored = json.loads((root / ".metarelay" / "destination.json").read_text())
    assert receipt.destination_id == writer.destination_id == stored["destination_id"]
    # A session opened before the first write picks up the same ID.
    reader.write_record(STUDY, make_record())
    assert reader.destination_id == writer.destination_id
    assert (
        connect(root.as_uri()).read_record(STUDY, "fiber-1").receipt.destination_id
        == receipt.destination_id
    )


def test_receipts_survive_moving_the_folder(tmp_path: Path, make_record) -> None:
    old = tmp_path / "lab data"
    old.mkdir()
    session = connect(old.as_uri())
    session.ensure_container(STUDY)
    receipts = SyncIndex()
    receipts.put(session.write_record(STUDY, make_record(diameter_um=400)))

    new = old.rename(tmp_path / "renamed")
    moved = connect(new.as_uri())
    assert moved.destination != session.destination
    assert moved.destination_id == session.destination_id
    prior = receipts.get(moved, STUDY, "fiber-1")
    receipt = moved.write_record(STUDY, make_record(diameter_um=200), prior_receipt=prior)
    receipts.put(receipt)

    assert receipt.destination == moved.destination
    assert list(receipts.receipts.values()) == [receipt]
    assert moved.read_record(STUDY, "fiber-1").record.payload["diameter_um"] == 200


def test_a_synced_folder_is_one_destination(tmp_path: Path, make_record) -> None:
    # One folder synced to two computers, mounted at a different path on each,
    # with one receipts file (kept in the synced workspace).
    first, second = tmp_path / "laptop", tmp_path / "desktop"
    first.mkdir()
    laptop = connect(first.as_uri())
    laptop.ensure_container(STUDY)
    receipts = SyncIndex()
    receipts.put(laptop.write_record(STUDY, make_record(diameter_um=400)))
    shutil.copytree(first, second)  # the sync

    desktop = connect(second.as_uri())
    prior = receipts.get(desktop, STUDY, "fiber-1")
    receipts.put(desktop.write_record(STUDY, make_record(diameter_um=300), prior_receipt=prior))
    shutil.rmtree(first)
    shutil.copytree(second, first)  # the sync back

    prior = receipts.get(laptop, STUDY, "fiber-1")
    receipts.put(laptop.write_record(STUDY, make_record(diameter_um=200), prior_receipt=prior))
    assert len(receipts.receipts) == 1


def test_deleting_a_copys_id_makes_it_a_destination_of_its_own(tmp_path: Path, make_record) -> None:
    original = tmp_path / "a"
    original.mkdir()
    session = connect(original.as_uri())
    session.ensure_container(STUDY)
    receipts = SyncIndex()
    receipts.put(session.write_record(STUDY, make_record(diameter_um=400)))
    copy = Path(shutil.copytree(original, tmp_path / "b"))
    (copy / ".metarelay" / "destination.json").unlink()

    separate = connect(copy.as_uri())
    receipts.put(separate.write_record(STUDY, make_record(diameter_um=400)))
    assert separate.destination_id not in {None, session.destination_id}
    assert len(receipts.receipts) == 2
    prior = receipts.get(session, STUDY, "fiber-1")
    session.write_record(STUDY, make_record(diameter_um=200), prior_receipt=prior)


def test_two_writers_making_the_id_at_once_agree(tmp_path: Path, make_record, monkeypatch) -> None:
    import metarelay.backends.local as local

    session = connect(tmp_path.as_uri())
    session.ensure_container(STUDY)
    theirs = {"destination_id": "made-by-the-other-writer"}
    real_write = local._write_atomic

    def other_writer_first(target: Path, data: bytes, *, exclusive: bool = False) -> None:
        if target.name == "destination.json" and not target.exists():
            target.write_text(json.dumps(theirs))  # the other writer, just in time
        real_write(target, data, exclusive=exclusive)

    monkeypatch.setattr(local, "_write_atomic", other_writer_first)
    receipt = session.write_record(STUDY, make_record())
    assert receipt.destination_id == session.destination_id == theirs["destination_id"]
    assert json.loads((tmp_path / ".metarelay" / "destination.json").read_text()) == theirs


def test_a_refused_write_makes_no_id(tmp_path: Path, make_record) -> None:
    (tmp_path / "Study").mkdir()
    (tmp_path / "Study" / "fiber-1.json").write_text(make_record(diameter_um=1).model_dump_json())
    with pytest.raises(ConflictError):
        connect(tmp_path.as_uri()).write_record(STUDY, make_record(diameter_um=2))
    assert not (tmp_path / ".metarelay").exists()


def test_a_copied_folder_still_refuses_changes_made_there(tmp_path: Path, make_record) -> None:
    # Copies share the ID (detecting them is out of scope), but conflicts are
    # still decided on content, so a copy edited elsewhere is never overwritten.
    original = tmp_path / "a"
    original.mkdir()
    session = connect(original.as_uri())
    session.ensure_container(STUDY)
    receipts = SyncIndex()
    receipts.put(session.write_record(STUDY, make_record(diameter_um=400)))
    copy = Path(shutil.copytree(original, tmp_path / "b"))
    connect(copy.as_uri()).write_record(STUDY, make_record(diameter_um=300), mode=WriteMode.FORCE)

    other = connect(copy.as_uri())
    with pytest.raises(ConflictError, match="changed at the destination"):
        other.write_record(
            STUDY, make_record(diameter_um=200), prior_receipt=receipts.get(other, STUDY, "fiber-1")
        )


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="needs POSIX permissions")
def test_write_without_permission_for_the_id_still_works(tmp_path: Path, make_record) -> None:
    session = connect(tmp_path.as_uri())
    session.ensure_container(STUDY)
    tmp_path.chmod(0o555)  # the containers stay writable, the folder doesn't
    try:
        receipt = session.write_record(STUDY, make_record())
    finally:
        tmp_path.chmod(0o755)
    assert receipt.destination_id is None
    assert not (tmp_path / ".metarelay" / "destination.json").exists()


def test_session_opened_earlier_sees_the_id_another_writer_made(
    tmp_path: Path, make_record
) -> None:
    reader = connect(tmp_path.as_uri())
    writer = connect(tmp_path.as_uri())
    writer.ensure_container(STUDY)
    writer.write_record(STUDY, make_record())
    receipt = reader.read_record(STUDY, "fiber-1").receipt
    assert receipt.destination_id == writer.destination_id is not None


@pytest.mark.parametrize(
    "content", ["{", "[]", "{}", '{"destination_id": ""}', '{"destination_id": 3}']
)
def test_damaged_destination_file_fails_loudly(tmp_path: Path, content: str) -> None:
    (tmp_path / ".metarelay").mkdir()
    (tmp_path / ".metarelay" / "destination.json").write_text(content)
    with pytest.raises(ValidationError, match=r"destination\.json is damaged\. Delete it"):
        connect(tmp_path.as_uri())


def test_unicode_spellings_of_a_container_are_one_container(
    session: LocalSession, make_record
) -> None:
    nfd = LogicalPath((unicodedata.normalize("NFD", "Kohorte ä"),))
    nfc = LogicalPath((unicodedata.normalize("NFC", "Kohorte ä"),))
    assert nfd != nfc
    session.ensure_container(nfd)
    assert session.ensure_container(nfc).path == nfc
    record = make_record()
    receipt = session.write_record(nfc, record)
    assert receipt.container.path == nfc
    assert [c.path for c in session.list_containers(ROOT) if "Kohorte" in str(c.path)] == [nfc]
    assert session.read_record(nfd, "fiber-1").record == record
    session.write_record(nfd, make_record(diameter_um=1), prior_receipt=receipt)


def test_container_that_differs_only_in_case_is_refused(session: LocalSession) -> None:
    with pytest.raises(ValidationError, match="differs only in case"):
        session.ensure_container(LogicalPath(("study",)))
    with pytest.raises(ValidationError, match="differs only in case"):
        session.list_records(LogicalPath(("STUDY",)))


def test_container_under_a_file_names_the_file(session: LocalSession) -> None:
    session.write_file(STUDY, "trace.csv", b"1")
    with pytest.raises(ValidationError, match=r"'Study/trace\.csv' is a file, not a folder"):
        session.ensure_container(LogicalPath(("Study", "trace.csv", "sub")))


def test_folder_with_a_record_name_is_refused(session: LocalSession, make_record) -> None:
    (folder(session) / "fiber-1.json").mkdir()
    with pytest.raises(ValidationError, match="is a folder"):
        session.write_record(STUDY, make_record())


@pytest.mark.parametrize("length", [250, 251])
def test_record_id_too_long_for_a_file_name(
    session: LocalSession, make_record, length: int
) -> None:
    record_id = "r" * length
    if length <= 250:
        session.write_record(STUDY, make_record(record_id))
        assert session.read_record(STUDY, record_id)
        return
    with pytest.raises(ValidationError):
        session.write_record(STUDY, make_record(record_id))
    with pytest.raises(NotFoundError):
        session.read_record(STUDY, record_id)


@pytest.mark.parametrize("extra", ["", "\nA note added under the tables.\n"])
def test_an_edit_to_a_stale_preview_cannot_be_accepted(
    session: LocalSession, make_record, extra: str
) -> None:
    """When the .json was edited without its preview, the preview still
    shows the old record. Its old values must not read as a person's edits:
    accepting them would undo the change to the .json. Also when the preview
    has a change MetaRelay can't list."""
    session.write_record(STUDY, make_record(diameter_um=400))
    record_file = folder(session) / "fiber-1.json"
    data = json.loads(record_file.read_text())
    data["payload"]["diameter_um"] = 300.0
    record_file.write_text(json.dumps(data, indent=2) + "\n")
    md = folder(session) / "fiber-1.md"
    md.write_text(md.read_text().replace("| subject_id | M1 |", "| subject_id | M2 |") + extra)

    read = session.read_record(STUDY, "fiber-1")
    with pytest.raises(ConflictError, match="preview was edited") as raised:
        session.write_record(STUDY, make_record(diameter_um=300), prior_receipt=read.receipt)
    diff = raised.value.preview_diff
    assert diff is not None and not diff.complete
    assert diff.edits == []
    assert "diameter_um" not in str(raised.value)
    with pytest.raises(ConflictError, match="can't list"):
        accept_edits(session, STUDY, make_record(diameter_um=300), diff)
    assert session.read_record(STUDY, "fiber-1").record.payload == {"diameter_um": 300.0}
