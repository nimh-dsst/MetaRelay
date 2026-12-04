import hashlib
import json
import traceback

import pytest

from metarelay import (
    Container,
    FileReceipt,
    LogicalPath,
    LoginChallenge,
    Receipt,
    Record,
    SyncIndex,
    ValidationError,
    record_checksum,
)
from metarelay.core.checksum import canonical_json, preview_checksum
from metarelay.core.session import StoredRecord


def make_receipt(record_id: str = "fiber-1", destination: str = "file:///tmp/x") -> Receipt:
    return Receipt(
        destination=destination,
        backend="file",
        container=Container(path=LogicalPath(("Study", "M1"))),
        record_id=record_id,
        schema_id="test.fiber",
        schema_version=1,
        checksum="abc",
        conflict_token="abc",
    )


def test_canonical_json_ignores_key_order_and_whitespace() -> None:
    assert canonical_json({"b": 1, "a": [1, 2]}) == canonical_json({"a": [1, 2], "b": 1})
    assert canonical_json({"a": "µm"}) == '{"a":"µm"}'.encode()


def test_checksum_uses_chronoxivs_recipe(make_record) -> None:
    record = make_record()
    content = {
        "schema_id": record.schema_id,
        "schema_version": record.schema_version,
        "record_id": record.record_id,
        "context": record.context,
        "payload": record.payload,
    }
    expected = hashlib.sha256(
        json.dumps(content, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()
    assert record_checksum(record) == expected


def test_checksum_ignores_updated_at(make_record) -> None:
    first = make_record()
    later = first.model_copy(update={"updated_at": first.updated_at.replace(year=2030)})
    assert record_checksum(first) == record_checksum(later)


def test_preview_checksum_is_stable() -> None:
    assert preview_checksum("<table/>") == preview_checksum("<table/>")
    assert preview_checksum("<table/>") != preview_checksum("<table />")


def test_sync_index_keys_by_destination_path_and_id() -> None:
    index = SyncIndex()
    labarchives = make_receipt(destination="labarchives://api.example.org")
    github = make_receipt(destination="github://lab/repo@main/meta")
    index.put(labarchives)
    index.put(github)
    path = LogicalPath(("Study", "M1"))
    assert index.get("labarchives://api.example.org", path, "fiber-1") == labarchives
    assert index.get("github://lab/repo@main/meta", path, "fiber-1") == github
    assert index.get("labarchives://api.example.org", path, "other") is None

    index.remove("labarchives://api.example.org", path, "fiber-1")
    assert index.get("labarchives://api.example.org", path, "fiber-1") is None


def test_looking_up_a_local_folder_by_uri_warns() -> None:
    import warnings

    index = SyncIndex()
    index.put(make_local("file:///old/place"))
    with pytest.warns(UserWarning, match="Pass the session instead") as caught:
        assert index.get("FILE:///old/place", STUDY_M1, "fiber-1") is not None
        index.remove("file:///old/place", STUDY_M1, "fiber-1")
    assert len(caught) == 2
    assert all(warning.filename == __file__ for warning in caught)  # points at the caller
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        index.get(_Folder("file:///old/place"), STUDY_M1, "fiber-1")
        index.get("github://lab/repo@main/meta", STUDY_M1, "fiber-1")


def test_keys_cannot_collide_through_separator_characters() -> None:
    from metarelay.core.receipt import receipt_key

    assert receipt_key("x://a|b", LogicalPath(("c",)), "d") != receipt_key(
        "x://a", LogicalPath(("b|c",)), "d"
    )


def test_equivalent_destination_spellings_find_the_same_receipt() -> None:
    index = SyncIndex()
    index.put(make_receipt(destination="LabArchives://API.Example.org/"))
    found = index.get("labarchives://api.example.org", LogicalPath(("Study", "M1")), "fiber-1")
    assert found is not None
    assert found.destination == "labarchives://api.example.org"


class _Folder:
    """A session as SyncIndex.get sees it: a URI and the folder's own ID."""

    def __init__(self, destination: str, destination_id: str | None = "folder-1") -> None:
        self.destination = destination
        self.destination_id = destination_id


STUDY_M1 = LogicalPath(("Study", "M1"))


def make_local(destination: str, destination_id: str | None = "folder-1", **update) -> Receipt:
    receipt = make_receipt(destination=destination)
    return receipt.model_copy(update={"destination_id": destination_id, **update})


def test_session_finds_its_receipt_after_the_folder_moves() -> None:
    index = SyncIndex()
    saved = make_local("file:///old/place")
    index.put(saved)
    moved = _Folder("file:///new/place")
    assert index.get(moved, STUDY_M1, "fiber-1") == saved
    # A bare URI can't know the folder's ID: only the exact URI matches.
    with pytest.warns(UserWarning):
        assert index.get("file:///new/place", STUDY_M1, "fiber-1") is None
    # Another folder, or another record, is not a match.
    assert index.get(_Folder("file:///new/place", "folder-2"), STUDY_M1, "fiber-1") is None
    assert index.get(moved, STUDY_M1, "fiber-2") is None
    assert index.get(moved, LogicalPath(("Study",)), "fiber-1") is None


def test_receipt_under_the_new_uri_replaces_the_one_from_before_the_move() -> None:
    index = SyncIndex()
    index.put(make_local("file:///old/place"))
    index.put(make_local("file:///old/place", record_id="fiber-2"))
    updated = make_local("file:///new/place", checksum="def")
    index.put(updated)
    assert index.get(_Folder("file:///new/place"), STUDY_M1, "fiber-1") == updated
    # Stale if the folder moved back, so it's gone; other records are kept.
    old_place = _Folder("file:///old/place", destination_id=None)
    assert index.get(old_place, STUDY_M1, "fiber-1") is None
    assert index.get(old_place, STUDY_M1, "fiber-2") is not None
    assert len(index.receipts) == 2


def test_exact_uri_wins_and_the_newest_moved_receipt_is_used() -> None:
    from datetime import timedelta

    index = SyncIndex()
    older = make_local("file:///a")
    newer = make_local("file:///b", checksum="new")
    newer = newer.model_copy(update={"synced_at": older.synced_at + timedelta(hours=1)})
    # Loaded from a file, so put's cleanup never saw both.
    index.receipts = {older.key: older, newer.key: newer}
    assert index.get(_Folder("file:///a"), STUDY_M1, "fiber-1") == older
    assert index.get(_Folder("file:///c"), STUDY_M1, "fiber-1") == newer


def test_receipt_of_another_folder_at_the_same_uri_is_not_used() -> None:
    # /x was renamed to /y, and a new folder was made at /x.
    index = SyncIndex()
    old_folder = make_local("file:///x", destination_id="folder-1")
    index.receipts[old_folder.key] = old_folder
    assert index.get(_Folder("file:///x", "folder-2"), STUDY_M1, "fiber-1") is None
    assert index.get(_Folder("file:///y", "folder-1"), STUDY_M1, "fiber-1") == old_folder
    # The new folder's own receipt, once saved, replaces the old one there.
    new_folder = make_local("file:///x", destination_id="folder-2")
    index.put(new_folder)
    assert index.get(_Folder("file:///x", "folder-2"), STUDY_M1, "fiber-1") == new_folder


def test_receipts_saved_before_destination_ids_still_match() -> None:
    # A receipts file from before destination_id existed has no such field.
    receipt = make_receipt(destination="file:///tmp/x")
    old = json.loads(receipt.model_dump_json())
    del old["destination_id"]
    index = SyncIndex.model_validate_json(json.dumps({"receipts": {receipt.key: old}}))
    found = index.get(_Folder("file:///tmp/x"), STUDY_M1, "fiber-1")
    assert found is not None and found.destination_id is None
    # The first write after the upgrade replaces it in place.
    index.put(make_local("file:///tmp/x"))
    assert len(index.receipts) == 1


def test_receipts_without_an_id_are_keyed_by_uri_only() -> None:
    index = SyncIndex()
    github = make_local("github://lab/repo@main/meta", destination_id=None)
    index.put(github)
    session = _Folder("github://lab/repo@main/other", destination_id=None)
    assert index.get(session, STUDY_M1, "fiber-1") is None
    assert index.get(_Folder("github://lab/repo@main/meta", None), STUDY_M1, "fiber-1") == github


def test_remove_with_a_session_forgets_the_moved_receipt() -> None:
    index = SyncIndex()
    index.put(make_local("file:///old/place"))
    index.remove(_Folder("file:///new/place"), STUDY_M1, "fiber-1")
    assert index.receipts == {}


# Every public model loaded from bad data raises metarelay.ValidationError,
# never pydantic's. Add a row whenever a new escape is found.
GOOD_RECEIPT = json.loads(make_receipt().model_dump_json())
MALFORMED = [
    (SyncIndex, {"receipts": {"k": {**GOOD_RECEIPT, "container": {"path": ["a/b"]}}}}),
    (SyncIndex, {"index_version": 2}),
    (Receipt, {**GOOD_RECEIPT, "destination": "not a uri"}),
    (FileReceipt, {"destination": "file:///x"}),
    (StoredRecord, {"record": {}, "receipt": GOOD_RECEIPT}),
    (Container, {"path": "a/b"}),
    (Record, {"schema_id": "test.fiber"}),
    (LoginChallenge, {"destination": "not a uri"}),
]


@pytest.mark.parametrize(("model", "data"), MALFORMED)
def test_malformed_data_is_a_metarelay_error(model, data) -> None:
    with pytest.raises(ValidationError):
        model.model_validate(data)
    with pytest.raises(ValidationError):
        model.model_validate_json(json.dumps(data))


class TestCredentialsNeverEchoed:
    """Review on #17: the error rejecting a password must not print it."""

    SECRET = "hunter2"
    URI = f"labarchives://user:{SECRET}@host"

    def _full_text(self, error: BaseException) -> str:
        # Every message a logged traceback would show: this error and its chain.
        texts = []
        seen: BaseException | None = error
        while seen is not None:
            texts.append(f"{type(seen).__name__}: {seen}")
            # What traceback printing follows: `from None` hides the context.
            hidden = seen.__suppress_context__
            seen = seen.__cause__ or (None if hidden else seen.__context__)
        assert "".join(traceback.format_exception(error))  # still printable
        return "\n".join(texts)

    def test_receipt_loaded_from_json(self) -> None:
        with pytest.raises(ValidationError) as caught:
            receipt = {
                "destination": self.URI,
                "backend": "x",
                "container": {},
                "record_id": "r",
                "schema_id": "a",
                "schema_version": 1,
                "checksum": "c",
                "conflict_token": "c",
            }
            SyncIndex.model_validate_json(json.dumps({"receipts": {"k": receipt}}))
        assert "username or password" in str(caught.value)
        assert self.SECRET not in self._full_text(caught.value)

    def test_login_challenge(self) -> None:
        with pytest.raises(ValidationError) as caught:
            LoginChallenge(destination=self.URI, auth_url="https://x", redirect_url="https://y")
        assert self.SECRET not in self._full_text(caught.value)

    def test_other_bad_values_are_not_echoed_either(self) -> None:
        with pytest.raises(ValidationError) as caught:
            Container(path=LogicalPath(("a",)), native_id=["token-abc123"])
        assert "token-abc123" not in self._full_text(caught.value)
        assert "native_id" in str(caught.value)
