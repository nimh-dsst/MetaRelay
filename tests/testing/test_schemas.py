"""``check_schema_definition`` fails for each kind of broken schema module.

Every schema module relies on it, so each check it promises has a case here
that only it would catch.
"""

from typing import Any

import pytest

from metarelay import ConfigurationError, SchemaModel, ValidationError
from metarelay.schemas import SchemaDefinition
from metarelay.testing import check_schema_definition


class FiberV1(SchemaModel):
    diameter: float


class Fiber(SchemaModel):
    diameter_um: float


def renamed(payload: dict[str, Any]) -> dict[str, Any]:
    return {"diameter_um": payload.pop("diameter")}


def dropped(payload: dict[str, Any]) -> dict[str, Any]:
    return {}  # loses the diameter, which v2 requires


def fiber(**overrides: Any) -> SchemaDefinition:
    fields: dict[str, Any] = {
        "schema_id": "app.fiber",
        "models": {1: FiberV1, 2: Fiber},
        "migrations": {1: renamed},
        "examples": {1: [{"diameter": 400}], 2: [{"diameter_um": 400.0}]},
    }
    return SchemaDefinition(**{**fields, **overrides})


def test_a_sound_definition_passes() -> None:
    check_schema_definition(fiber())


def test_an_invalid_latest_example_fails() -> None:
    broken = fiber(examples={1: [{"diameter": 400}], 2: [{"diameter_um": "wide"}]})
    with pytest.raises(ValidationError, match=r"not valid for app\.fiber v2"):
        check_schema_definition(broken)


def test_an_invalid_old_example_fails() -> None:
    broken = fiber(examples={1: [{"diameter": "wide"}], 2: [{"diameter_um": 400.0}]})
    with pytest.raises(ValidationError, match=r"not valid for app\.fiber v1"):
        check_schema_definition(broken)


def test_a_migration_whose_result_the_next_version_rejects_fails() -> None:
    with pytest.raises(ValidationError, match=r"v1 to v2 gave an invalid payload"):
        check_schema_definition(fiber(migrations={1: dropped}))


def test_a_to_nwb_that_names_a_missing_module_fails() -> None:
    pytest.importorskip("pynwb")
    broken = fiber(to_nwb="tests.testing.no_such_builder:add_fiber")
    with pytest.raises(ConfigurationError, match="no_such_builder, which does not exist"):
        check_schema_definition(broken)
