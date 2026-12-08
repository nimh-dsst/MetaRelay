import datetime as dt
import enum

import pydantic
import pytest

from metarelay import Record, ValidationError, record_checksum, upgrade_record
from metarelay.core.registry import SchemaRegistry


def test_valid_record(make_record) -> None:
    record = make_record()
    assert record.schema_id == "test.fiber"
    assert record.payload == {"diameter_um": 400.0}
    assert record.updated_at.tzinfo is not None


def test_payload_is_validated_against_the_registry(make_record) -> None:
    with pytest.raises(ValidationError, match=r"not valid for test\.fiber v1"):
        make_record(payload={"diameter_um": "wide"})


def test_defaults_are_not_added_to_the_payload(make_record) -> None:
    # The model has a default for numerical_aperture, but the record must not
    # gain it: adding an optional field to a schema would change every checksum.
    assert "numerical_aperture" not in make_record().payload


class Site(enum.StrEnum):
    NAC = "NAc"


class Rich(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(extra="forbid")

    count: int
    when: dt.date | None = None
    site: Site | None = None
    label: str | None = pydantic.Field(default=None, alias="Label")


@pytest.fixture
def rich(isolated_registry):
    isolated_registry.register("test.rich", 1, Rich)

    def _make(payload: dict) -> Record:
        return Record(schema_id="test.rich", schema_version=1, record_id="r", payload=payload)

    return _make


def test_coerced_values_get_the_same_checksum(rich) -> None:
    # Pydantic accepts "3" for an int. Storing "3" would make the same
    # metadata look changed: a spurious conflict.
    assert rich({"count": "3"}).payload == {"count": 3}
    assert record_checksum(rich({"count": "3"})) == record_checksum(rich({"count": 3}))


def test_non_json_values_are_stored_as_json(rich) -> None:
    record = rich({"count": 1, "when": dt.date(2026, 11, 4), "site": Site.NAC})
    assert record.payload == {"count": 1, "when": "2026-11-04", "site": "NAc"}
    record_checksum(record)  # used to raise TypeError
    assert Record.model_validate_json(record.model_dump_json()) == record


def test_payload_keys_keep_their_aliases(rich) -> None:
    assert rich({"count": 1, "Label": "x"}).payload == {"count": 1, "Label": "x"}


@pytest.mark.parametrize("record_id", ["", "..", "a/b"], ids=["empty", "first-char", "later-char"])
def test_bad_record_ids_are_rejected(make_record, record_id: str) -> None:
    with pytest.raises(ValidationError):
        make_record(record_id=record_id)


def test_good_record_id(make_record) -> None:
    assert make_record(record_id="a.b_c-1").record_id == "a.b_c-1"


def test_unknown_envelope_fields_are_rejected(make_record) -> None:
    with pytest.raises(ValidationError):
        make_record(record_type="implant")


def test_a_custom_registry_can_be_passed_in_context(make_record) -> None:
    other = SchemaRegistry()
    data = make_record().model_dump()
    with pytest.raises(ValidationError, match="not registered"):
        Record.model_validate(data, context={"registry": other})


def test_record_round_trips_through_dump_and_json(rich) -> None:
    # Johnny's repro on #17: Record.model_validate(record.model_dump()) must work,
    # because it is the edit recipe and what every backend's read_record does.
    record = Record(
        schema_id="test.rich",
        schema_version=1,
        record_id="r1",
        payload={"count": "3", "Label": "x", "when": "2026-01-02", "site": "NAc"},
    )
    assert Record.model_validate(record.model_dump()) == record
    assert Record.model_validate_json(record.model_dump_json()) == record


class TestUpgradeRecord:
    class Old(pydantic.BaseModel):
        model_config = pydantic.ConfigDict(extra="forbid")

        diameter: float

    class New(pydantic.BaseModel):
        model_config = pydantic.ConfigDict(extra="forbid")

        diameter_um: float

    @pytest.fixture
    def registry(self) -> SchemaRegistry:
        registry = SchemaRegistry()
        registry.register("app.fiber", 1, self.Old)
        registry.register("app.fiber", 2, self.New)
        registry.register_migration("app.fiber", 1, lambda p: {"diameter_um": p["diameter"]})
        return registry

    def old_record(self, registry: SchemaRegistry) -> Record:
        return Record.model_validate(
            {
                "schema_id": "app.fiber",
                "schema_version": 1,
                "record_id": "fiber-1",
                "context": {"cohort": "A"},
                "payload": {"diameter": 400},
            },
            context={"registry": registry},
        )

    def test_upgrades_to_the_latest_and_keeps_the_envelope(self, registry) -> None:
        old = self.old_record(registry)
        new = upgrade_record(old, registry=registry)
        assert (new.schema_version, new.payload) == (2, {"diameter_um": 400.0})
        assert (new.record_id, new.context, new.updated_at) == (
            old.record_id,
            old.context,
            old.updated_at,
        )
        assert record_checksum(new) != record_checksum(old)
        assert old.schema_version == 1  # the original is untouched

    def test_a_record_at_the_target_version_is_returned_as_is(self, registry) -> None:
        old = self.old_record(registry)
        assert upgrade_record(old, to_version=1, registry=registry) is old

    def test_uses_the_default_registry(self, isolated_registry, make_record) -> None:
        isolated_registry.register("test.fiber", 2, self.New)
        isolated_registry.register_migration(
            "test.fiber", 1, lambda p: {"diameter_um": p["diameter_um"] * 2}
        )
        assert upgrade_record(make_record()).payload == {"diameter_um": 800.0}

    def test_writing_the_upgrade_with_the_old_receipt_is_an_update(
        self, isolated_registry, make_record
    ) -> None:
        # upgrade_record's docstring promises this: the new checksum is not a
        # conflict, since the destination still holds what the receipt says.
        from metarelay import LogicalPath
        from metarelay.testing import MemorySession

        isolated_registry.register("test.fiber", 2, self.New)
        isolated_registry.register_migration(
            "test.fiber", 1, lambda p: {"diameter_um": p["diameter_um"] * 2}
        )
        session, where = MemorySession(), LogicalPath(("Study",))
        session.ensure_container(where)
        old = make_record()
        old_receipt = session.write_record(where, old)

        new = upgrade_record(old)
        receipt = session.write_record(where, new, mode="upsert", prior_receipt=old_receipt)

        assert (receipt.schema_version, receipt.checksum) == (2, record_checksum(new))
        assert receipt.checksum != old_receipt.checksum
        assert session.read_record(where, "fiber-1").record == new


def test_a_bad_payload_keeps_the_details_of_each_problem() -> None:
    class Count(pydantic.BaseModel):
        model_config = pydantic.ConfigDict(extra="forbid")

        count: int

    registry = SchemaRegistry()
    registry.register("app.count", 1, Count)
    data = {
        "schema_id": "app.count",
        "schema_version": 1,
        "record_id": "c1",
        "payload": {"count": "x"},
    }
    with pytest.raises(ValidationError) as caught:
        Record.model_validate(data, context={"registry": registry})
    assert [(d["loc"], d["type"]) for d in caught.value.details] == [
        (("payload", "count"), "int_parsing")
    ]


def test_envelope_and_payload_problems_are_both_kept_and_told_apart() -> None:
    class Named(pydantic.BaseModel):
        model_config = pydantic.ConfigDict(extra="forbid")

        record_id: int

    registry = SchemaRegistry()
    registry.register("app.named", 1, Named)
    data = {
        "schema_id": "app.named",
        "schema_version": 1,
        "record_id": "not a valid id!",
        "payload": {"record_id": "x"},
    }
    with pytest.raises(ValidationError) as caught:
        Record.model_validate(data, context={"registry": registry})
    assert [(d["loc"], d["type"]) for d in caught.value.details] == [
        (("record_id",), "value_error"),
        (("payload", "record_id"), "int_parsing"),
    ]
    assert "record_id:" in str(caught.value)
    assert "payload: Payload is not valid for app.named v1" in str(caught.value)
