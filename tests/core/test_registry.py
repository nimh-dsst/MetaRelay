import importlib.util
from collections.abc import Callable
from typing import Any

import pydantic
import pytest

from metarelay import ConfigurationError, SchemaModel, ValidationError
from metarelay.core.registry import SchemaRegistry


class Payload(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(extra="forbid")

    name: str


class OtherPayload(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(extra="forbid")

    name: str


def test_register_and_get() -> None:
    registry = SchemaRegistry()
    spec = registry.register("app.thing", 2, Payload)
    assert registry.get("app.thing", 2) is spec
    assert ("app.thing", 2) in registry
    assert registry.schemas() == [spec]


def test_registering_the_same_model_twice_is_a_no_op() -> None:
    registry = SchemaRegistry()
    first = registry.register("app.thing", 1, Payload)
    assert registry.register("app.thing", 1, Payload) is first


def test_registering_a_different_model_under_the_same_version_fails() -> None:
    registry = SchemaRegistry()
    registry.register("app.thing", 1, Payload)
    with pytest.raises(ConfigurationError, match="already registered"):
        registry.register("app.thing", 1, OtherPayload)


MODELS = """
import enum
import pydantic


class Kind(enum.Enum):
    A = "a"


class Inner(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(extra="forbid")

    x: int


class Payload(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(extra="forbid")

    name: str
    inner: Inner | None = None
    kind: Kind | None = None
"""


def _import(tmp_path, source: str = MODELS, name: str = "reload_app.models"):
    """Import ``source`` as module ``name``: each call makes new classes, as a re-import does."""
    path = tmp_path / f"{name.replace('.', '_')}.py"
    path.write_text(source)
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_reimported_model_replaces_the_first_spec(tmp_path) -> None:
    # Streamlit and notebooks re-import a module: same model, new classes.
    registry = SchemaRegistry()
    first = _import(tmp_path)
    registry.register("app.thing", 1, first.Payload)
    again = _import(tmp_path)
    assert again.Payload is not first.Payload
    spec = registry.register("app.thing", 1, again.Payload)
    assert registry.get("app.thing", 1) is spec
    assert spec.model is again.Payload


def test_after_a_reimport_payloads_built_from_the_new_classes_validate(tmp_path) -> None:
    registry = SchemaRegistry()
    registry.register("app.thing", 1, _import(tmp_path).Payload)
    again = _import(tmp_path)
    registry.register("app.thing", 1, again.Payload)
    payload = {"name": "fiber", "inner": again.Inner(x=1), "kind": again.Kind.A}
    assert registry.validate_payload("app.thing", 1, payload) == {
        "name": "fiber",
        "inner": {"x": 1},
        "kind": "a",
    }


def test_after_a_reimport_the_edited_validator_runs(tmp_path) -> None:
    # A validator is not in the JSON Schema, so the edited model still counts
    # as the same schema; the new class must be the one that validates.
    registry = SchemaRegistry()
    registry.register("app.thing", 1, _import(tmp_path).Payload)
    edited = (
        MODELS
        + """

    @pydantic.field_validator("name")
    @classmethod
    def _not_empty(cls, value):
        if not value:
            raise ValueError("name is empty")
        return value
"""
    )
    registry.register("app.thing", 1, _import(tmp_path, edited).Payload)
    with pytest.raises(ValidationError, match="name is empty"):
        registry.validate_payload("app.thing", 1, {"name": ""})


def test_a_reimported_model_whose_fields_changed_is_refused(tmp_path) -> None:
    registry = SchemaRegistry()
    registry.register("app.thing", 1, _import(tmp_path).Payload)
    changed = MODELS.replace("    name: str\n", "    name: str\n    title: str\n")
    with pytest.raises(ConfigurationError, match=r"changed since it was registered\. Restart"):
        registry.register("app.thing", 1, _import(tmp_path, changed).Payload)


def test_the_same_fields_in_another_module_are_still_refused(tmp_path) -> None:
    registry = SchemaRegistry()
    registry.register("app.thing", 1, _import(tmp_path).Payload)
    elsewhere = _import(tmp_path, name="another_app.models")
    with pytest.raises(ConfigurationError, match="already registered with Payload"):
        registry.register("app.thing", 1, elsewhere.Payload)


VERSIONED = """
import pydantic


class V1(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(extra="forbid")

    diameter: float


class V2(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(extra="forbid")

    diameter_um: float


def v1_to_v2(payload):
    return {"diameter_um": payload["diameter"]}


MODELS = {1: V1, 2: V2}
MIGRATIONS = {1: v1_to_v2}
"""


def test_a_reimported_module_with_a_migration_registers_again(tmp_path) -> None:
    registry = SchemaRegistry()
    first = _import(tmp_path, VERSIONED)
    registry.register_versions("app.fiber", first.MODELS, first.MIGRATIONS)
    edited = VERSIONED.replace('payload["diameter"]}', 'payload["diameter"] * 2}')
    again = _import(tmp_path, edited)
    registry.register_versions("app.fiber", again.MODELS, again.MIGRATIONS)
    # The edited migration is the one that runs.
    assert registry.upgrade_payload("app.fiber", 1, {"diameter": 1}) == {"diameter_um": 2}


def test_a_migration_with_the_same_name_in_another_module_is_still_refused(tmp_path) -> None:
    registry = SchemaRegistry()
    first = _import(tmp_path, VERSIONED)
    registry.register_versions("app.fiber", first.MODELS, first.MIGRATIONS)
    elsewhere = _import(tmp_path, VERSIONED, name="another_app.models")
    with pytest.raises(ConfigurationError, match="different migration"):
        registry.register_migration("app.fiber", 1, elsewhere.v1_to_v2)


@pytest.mark.parametrize(
    "make",
    [lambda: lambda payload: payload, lambda: _nested_migration()],
    ids=["lambda", "nested"],
)
def test_a_migration_whose_name_is_not_unique_is_still_refused(make) -> None:
    # Two lambdas, or two functions defined inside another, share a name.
    registry = SchemaRegistry()
    registry.register("app.fiber", 1, V1)
    registry.register("app.fiber", 2, V2)
    registry.register_migration("app.fiber", 1, make())
    with pytest.raises(ConfigurationError, match="different migration"):
        registry.register_migration("app.fiber", 1, make())


def _nested_migration() -> Callable[[dict[str, Any]], dict[str, Any]]:
    def migrate(payload: dict[str, Any]) -> dict[str, Any]:
        return payload

    return migrate


OPAQUE = """
import pydantic


class Opaque:
    pass


class Payload(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(extra="forbid", arbitrary_types_allowed=True)

    thing: Opaque
"""

BROKEN_HOOK = """
import pydantic


class Broken(int):
    @classmethod
    def __get_pydantic_core_schema__(cls, source, handler):
        return handler(int)

    @classmethod
    def __get_pydantic_json_schema__(cls, core_schema, handler):
        raise NotImplementedError("no JSON Schema")


class Payload(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(extra="forbid")

    thing: Broken
"""


@pytest.mark.parametrize("source", [OPAQUE, BROKEN_HOOK], ids=["no-schema", "hook-raises"])
def test_a_reimported_model_without_a_json_schema_is_refused_with_our_error(
    tmp_path, source
) -> None:
    registry = SchemaRegistry()
    registry.register("app.opaque", 1, _import(tmp_path, source).Payload)
    with pytest.raises(ConfigurationError, match="already registered"):
        registry.register("app.opaque", 1, _import(tmp_path, source).Payload)


def test_versions_are_independent() -> None:
    registry = SchemaRegistry()
    registry.register("app.thing", 1, Payload)
    registry.register("app.thing", 2, OtherPayload)
    assert registry.get("app.thing", 2).model is OtherPayload


@pytest.mark.parametrize("schema_id", ["App.Thing", ""])
def test_schema_id_format_is_enforced(schema_id: str) -> None:
    with pytest.raises(ConfigurationError):
        SchemaRegistry().register(schema_id, 1, Payload)


def test_version_must_be_positive() -> None:
    with pytest.raises(ConfigurationError):
        SchemaRegistry().register("app.thing", 0, Payload)


def test_unregistered_schema_is_a_validation_error() -> None:
    with pytest.raises(ValidationError, match="not registered"):
        SchemaRegistry().get("app.missing", 1)


def test_validate_payload() -> None:
    registry = SchemaRegistry()
    registry.register("app.thing", 1, Payload)
    registry.validate_payload("app.thing", 1, {"name": "ok"})
    with pytest.raises(ValidationError, match=r"not valid for app\.thing v1"):
        registry.validate_payload("app.thing", 1, {"name": 5})


class Loose(pydantic.BaseModel):
    """Pydantic's default: unknown keys are accepted, then dropped."""

    name: str


class HoldsLoose(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(extra="forbid")

    items: list[Loose | None] = []


class Allows(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(extra="allow")

    name: str


@pytest.mark.parametrize("model", [Loose, HoldsLoose], ids=["top-level", "nested"])
def test_schemas_that_would_silently_drop_keys_are_rejected(model) -> None:
    with pytest.raises(ConfigurationError, match="Loose must set"):
        SchemaRegistry().register("app.thing", 1, model)


def test_unknown_keys_are_kept_or_rejected_never_dropped() -> None:
    registry = SchemaRegistry()
    registry.register("app.forbid", 1, Payload)
    registry.register("app.allow", 1, Allows)
    with pytest.raises(ValidationError):
        registry.validate_payload("app.forbid", 1, {"name": "x", "notes": "kept?"})
    assert registry.validate_payload("app.allow", 1, {"name": "x", "notes": "kept"}) == {
        "name": "x",
        "notes": "kept",
    }


class TestRoundTrip:
    """Normal form must validate again when it is read back (review on #17)."""

    def test_non_finite_numbers_are_refused_anywhere(self) -> None:
        bad = float("nan")

        class Inner(pydantic.BaseModel):
            model_config = pydantic.ConfigDict(extra="forbid")

            v: float

        class Free(pydantic.BaseModel):
            model_config = pydantic.ConfigDict(extra="allow")

            d: float | None = None
            inner: Inner | None = None
            anything: dict[str, Any] | None = None

        registry = SchemaRegistry()
        registry.register("app.free", 1, Free)
        # A typed field, a nested model, an Any field, and an extra key.
        for payload in ({"d": bad}, {"inner": {"v": bad}}, {"anything": {"v": bad}}, {"x": bad}):
            with pytest.raises(ValidationError, match="NaN or infinity"):
                registry.validate_payload("app.free", 1, payload)

    def test_unserializable_extra_is_a_validation_error(self) -> None:
        class Free(pydantic.BaseModel):
            model_config = pydantic.ConfigDict(extra="allow")

        registry = SchemaRegistry()
        registry.register("app.free", 1, Free)
        with pytest.raises(ValidationError, match="can't be saved as JSON"):
            registry.validate_payload("app.free", 1, {"x": object()})

    def test_validation_only_alias_is_refused(self) -> None:
        class Aliased(pydantic.BaseModel):
            model_config = pydantic.ConfigDict(extra="forbid")

            count: int = pydantic.Field(validation_alias="Count")

        with pytest.raises(ConfigurationError, match=r"read as 'Count' but saved as 'count'"):
            SchemaRegistry().register("app.aliased", 1, Aliased)

    def test_serialization_only_alias_is_refused(self) -> None:
        class Aliased(pydantic.BaseModel):
            model_config = pydantic.ConfigDict(extra="forbid")

            count: int = pydantic.Field(serialization_alias="Count")

        with pytest.raises(ConfigurationError, match=r"read as 'count' but saved as 'Count'"):
            SchemaRegistry().register("app.aliased", 1, Aliased)

    def test_alias_not_used_for_reading_is_refused(self) -> None:
        class Aliased(pydantic.BaseModel):
            model_config = pydantic.ConfigDict(
                extra="forbid", validate_by_alias=False, validate_by_name=True
            )

            count: int = pydantic.Field(alias="Count")

        with pytest.raises(ConfigurationError, match="read as 'count'"):
            SchemaRegistry().register("app.aliased", 1, Aliased)

    def test_alias_choices_are_refused(self) -> None:
        class Choices(pydantic.BaseModel):
            model_config = pydantic.ConfigDict(extra="forbid")

            count: int = pydantic.Field(validation_alias=pydantic.AliasChoices("Count", "n"))

        with pytest.raises(ConfigurationError, match="Field"):
            SchemaRegistry().register("app.choices", 1, Choices)

    def test_plain_alias_round_trips(self) -> None:
        class Aliased(pydantic.BaseModel):
            model_config = pydantic.ConfigDict(extra="forbid", populate_by_name=True)

            count: int = pydantic.Field(alias="Count")

        registry = SchemaRegistry()
        registry.register("app.alias", 1, Aliased)
        # Either spelling is accepted; the saved spelling is the alias.
        for given in ({"Count": 1}, {"count": 1}):
            normal = registry.validate_payload("app.alias", 1, given)
            assert normal == {"Count": 1}
            assert registry.validate_payload("app.alias", 1, normal) == normal

    def test_payload_that_reads_back_differently_is_refused(self) -> None:
        class Drifts(pydantic.BaseModel):
            model_config = pydantic.ConfigDict(extra="forbid")

            n: int

            @pydantic.field_serializer("n")
            def _bump(self, value: int) -> int:
                return value + 1

        registry = SchemaRegistry()
        registry.register("app.drifts", 1, Drifts)
        with pytest.raises(ValidationError, match="reads back as something different"):
            registry.validate_payload("app.drifts", 1, {"n": 1})

    def test_payload_that_would_not_read_back_is_refused_at_write(self) -> None:
        class Lossy(pydantic.BaseModel):
            model_config = pydantic.ConfigDict(extra="forbid")

            code: int

            @pydantic.field_serializer("code")
            def _as_text(self, value: int) -> str:
                return f"#{value}"

        registry = SchemaRegistry()
        registry.register("app.lossy", 1, Lossy)
        with pytest.raises(ValidationError, match="would not read back"):
            registry.validate_payload("app.lossy", 1, {"code": 7})


class V1(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(extra="forbid")

    diameter: float


class V2(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(extra="forbid")

    diameter_um: float


class V3(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(extra="forbid")

    diameter_um: float
    unit_checked: bool


def v1_to_v2(payload: dict[str, Any]) -> dict[str, Any]:
    return {"diameter_um": payload.pop("diameter")}


def v2_to_v3(payload: dict[str, Any]) -> dict[str, Any]:
    return {**payload, "unit_checked": True}


@pytest.fixture
def versioned() -> SchemaRegistry:
    registry = SchemaRegistry()
    for version, model in ((1, V1), (2, V2), (3, V3)):
        registry.register("app.fiber", version, model)
    registry.register_migration("app.fiber", 1, v1_to_v2)
    registry.register_migration("app.fiber", 2, v2_to_v3)
    return registry


class TestVersions:
    def test_versions_and_latest(self, versioned: SchemaRegistry) -> None:
        versioned.register("app.other", 4, Payload)
        assert versioned.versions("app.fiber") == [1, 2, 3]
        assert versioned.latest_version("app.fiber") == 3
        assert versioned.latest_version("app.other") == 4

    def test_unregistered_schema_has_no_versions(self) -> None:
        with pytest.raises(ValidationError, match=r"app\.missing is not registered"):
            SchemaRegistry().latest_version("app.missing")


class TestMigrations:
    def test_upgrade_runs_every_step_to_the_latest(self, versioned: SchemaRegistry) -> None:
        old = {"diameter": 400}
        upgraded = versioned.upgrade_payload("app.fiber", 1, old)
        assert upgraded == {"diameter_um": 400.0, "unit_checked": True}
        assert old == {"diameter": 400}  # v1_to_v2 pops, but not from the caller's dict

    def test_upgrade_stops_at_to_version(self, versioned: SchemaRegistry) -> None:
        upgraded = versioned.upgrade_payload("app.fiber", 1, {"diameter": 400}, to_version=2)
        assert upgraded == {"diameter_um": 400.0}

    def test_upgrade_to_the_same_version_only_validates(self, versioned: SchemaRegistry) -> None:
        given = {"diameter_um": "4", "unit_checked": 1}
        upgraded = versioned.upgrade_payload("app.fiber", 3, given)
        assert upgraded == {"diameter_um": 4.0, "unit_checked": True}

    def test_the_old_payload_must_be_valid(self, versioned: SchemaRegistry) -> None:
        with pytest.raises(ValidationError, match=r"not valid for app\.fiber v1"):
            versioned.upgrade_payload("app.fiber", 1, {"diameter_um": 400})

    def test_a_gap_in_the_chain_is_a_configuration_error(self) -> None:
        registry = SchemaRegistry()
        registry.register("app.fiber", 1, V1)
        registry.register("app.fiber", 2, V2)
        with pytest.raises(ConfigurationError, match=r"No migration .* v1 to v2"):
            registry.upgrade_payload("app.fiber", 1, {"diameter": 1})

    def test_migrations_only_go_forward(self, versioned: SchemaRegistry) -> None:
        with pytest.raises(ValidationError, match="only go forward"):
            versioned.upgrade_payload("app.fiber", 2, {"diameter_um": 1}, to_version=1)

    def test_unregistered_target_version_is_refused(self, versioned: SchemaRegistry) -> None:
        with pytest.raises(ValidationError, match=r"app\.fiber v9 is not registered"):
            versioned.upgrade_payload("app.fiber", 1, {"diameter": 1}, to_version=9)

    def test_a_migration_that_raises_is_a_validation_error(self) -> None:
        registry = SchemaRegistry()
        registry.register("app.fiber", 1, V1)
        registry.register("app.fiber", 2, V2)
        registry.register_migration("app.fiber", 1, lambda payload: {"x": payload["missing"]})
        with pytest.raises(ValidationError, match=r"v1 to v2 failed: KeyError"):
            registry.upgrade_payload("app.fiber", 1, {"diameter": 1})

    def test_a_migration_that_returns_an_invalid_payload_names_the_step(self) -> None:
        registry = SchemaRegistry()
        registry.register("app.fiber", 1, V1)
        registry.register("app.fiber", 2, V2)
        registry.register_migration("app.fiber", 1, lambda payload: payload)
        with pytest.raises(ValidationError, match=r"v1 to v2 gave an invalid payload"):
            registry.upgrade_payload("app.fiber", 1, {"diameter": 1})

    def test_each_step_is_validated_not_only_the_last(self) -> None:
        # The bad v1 to v2 result passes through v2_to_v3 unchanged, so
        # checking only the final payload would blame v2 to v3.
        registry = SchemaRegistry()
        for version, model in ((1, V1), (2, V2), (3, V3)):
            registry.register("app.fiber", version, model)
        registry.register_migration("app.fiber", 1, lambda payload: {"diameter_um": "wide"})
        registry.register_migration("app.fiber", 2, v2_to_v3)
        with pytest.raises(ValidationError, match=r"v1 to v2 gave an invalid payload") as caught:
            registry.upgrade_payload("app.fiber", 1, {"diameter": 1}, to_version=3)
        assert [d["loc"] for d in caught.value.details] == [("diameter_um",)]

    def test_both_versions_must_be_registered_first(self) -> None:
        registry = SchemaRegistry()
        registry.register("app.fiber", 1, V1)
        with pytest.raises(ConfigurationError, match="v2 is not registered"):
            registry.register_migration("app.fiber", 1, v1_to_v2)

    def test_registering_a_migration_again(self, versioned: SchemaRegistry) -> None:
        versioned.register_migration("app.fiber", 1, v1_to_v2)  # the same: a no-op
        with pytest.raises(ConfigurationError, match="different migration"):
            versioned.register_migration("app.fiber", 1, v2_to_v3)


def test_json_schema_names_the_schema_and_describes_the_payload() -> None:
    class Aliased(pydantic.BaseModel):
        model_config = pydantic.ConfigDict(extra="forbid")

        count: int = pydantic.Field(alias="Count")

    registry = SchemaRegistry()
    registry.register("app.aliased", 2, Aliased)
    exported = registry.json_schema("app.aliased", 2)
    assert exported["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert exported["x-metarelay"] == {"schema_id": "app.aliased", "schema_version": 2}
    assert exported["properties"] == {"Count": {"title": "Count", "type": "integer"}}
    assert exported["additionalProperties"] is False


def test_a_model_cannot_override_the_registry_keywords() -> None:
    class Claims(pydantic.BaseModel):
        model_config = pydantic.ConfigDict(
            extra="forbid",
            json_schema_extra={
                "$schema": "http://example.com/other",
                "x-metarelay": {"schema_id": "app.other", "schema_version": 9},
            },
        )

        name: str

    registry = SchemaRegistry()
    registry.register("app.claims", 1, Claims)
    exported = registry.json_schema("app.claims", 1)
    assert exported["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert exported["x-metarelay"] == {"schema_id": "app.claims", "schema_version": 1}


def test_a_model_json_schema_cannot_describe_is_a_configuration_error() -> None:
    class Hook(pydantic.BaseModel):
        model_config = pydantic.ConfigDict(extra="forbid")

        callback: Callable[[], None]

    registry = SchemaRegistry()
    registry.register("app.hook", 2, Hook)
    with pytest.raises(ConfigurationError, match=r"JSON Schema of app\.hook v2"):
        registry.json_schema("app.hook", 2)


def test_a_plain_model_error_message_has_no_input_values() -> None:
    registry = SchemaRegistry()
    registry.register("app.count", 1, _PlainCount)
    with pytest.raises(ValidationError) as caught:
        registry.validate_payload("app.count", 1, {"count": "hunter2-not-for-logs"})
    assert "hunter2" not in str(caught.value)
    assert caught.value.__cause__ is None
    assert "count: Input should be a valid integer" in str(caught.value)


def test_a_schema_model_error_names_the_schema() -> None:
    class Strict(SchemaModel):
        value: float

    registry = SchemaRegistry()
    registry.register("app.strict", 1, Strict)
    with pytest.raises(ValidationError, match=r"not valid for app\.strict v1: Invalid Strict"):
        registry.validate_payload("app.strict", 1, {"value": "x"})
    # SchemaModel refuses NaN itself, before it could be saved as null.
    with pytest.raises(ValidationError, match=r"not valid for app\.strict v1"):
        registry.validate_payload("app.strict", 1, {"value": float("nan")})


def test_a_schema_model_that_would_not_read_back_names_the_reason() -> None:
    class Lossy(SchemaModel):
        code: int

        @pydantic.field_serializer("code")
        def _as_text(self, value: int) -> str:
            return f"#{value}"

    registry = SchemaRegistry()
    registry.register("app.lossy", 1, Lossy)
    with pytest.raises(ValidationError, match="would not read back"):
        registry.validate_payload("app.lossy", 1, {"code": 7})


def test_register_versions_is_all_or_nothing() -> None:
    registry = SchemaRegistry()
    registry.register("app.fiber", 2, Payload)
    with pytest.raises(ConfigurationError, match=r"app\.fiber v2 is already registered"):
        registry.register_versions("app.fiber", {1: V1, 2: V2}, {1: v1_to_v2})
    assert registry.versions("app.fiber") == [2]  # v1 was not left behind
    registry.register_versions("app.other", {1: V1, 2: V2}, {1: v1_to_v2})
    assert registry.upgrade_payload("app.other", 1, {"diameter": 1}) == {"diameter_um": 1.0}


class _PlainCount(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(extra="forbid")

    count: int


class _StrictCount(SchemaModel):
    count: int


@pytest.mark.parametrize("model", [_PlainCount, _StrictCount])
def test_validate_payload_keeps_the_details_of_each_problem(model) -> None:
    registry = SchemaRegistry()
    registry.register("app.count", 1, model)
    with pytest.raises(ValidationError, match=r"not valid for app\.count v1") as caught:
        registry.validate_payload("app.count", 1, {"count": "many"})
    assert [(d["loc"], d["type"]) for d in caught.value.details] == [(("count",), "int_parsing")]
