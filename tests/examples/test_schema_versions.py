"""The schema_versions example, run as its docstring shows."""

from datetime import UTC, datetime

import pytest

import examples.schema_versions as example


def test_upgrades_the_old_record_and_prints_the_json_schema(run_module) -> None:
    result = run_module("examples.schema_versions")
    assert result.returncode == 0, result.stderr
    assert result.stdout == (
        "Upgraded to v2: {'fiber_diameter_um': 400.0, 'target_region': 'VTA'}\n"
        'JSON Schema properties: ["fiber_diameter_um", "target_region"]\n'
    )


def test_the_definition_passes_the_schema_checks() -> None:
    example.test_implant_schema()


def test_add_to_nwb_builds_with_the_schemas_builder() -> None:
    pynwb = pytest.importorskip("pynwb")
    from tests.schemas.sample_schema import LIGHT_SOURCE, LightSource

    nwbfile = pynwb.NWBFile(
        session_description="example",
        identifier="example",
        session_start_time=datetime(2026, 1, 1, tzinfo=UTC),
    )
    payload = LightSource.model_validate(LIGHT_SOURCE.examples[2][0])
    example.add_to_nwb(LIGHT_SOURCE, payload, nwbfile)
    assert list(nwbfile.devices) == ["LED 470"]
