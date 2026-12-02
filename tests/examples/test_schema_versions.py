"""The schema_versions example, run as its docstring shows."""

from metarelay.testing import check_schema_definition


def test_upgrades_the_old_record_and_prints_the_json_schema(run_module) -> None:
    result = run_module("examples.schema_versions")
    assert result.returncode == 0, result.stderr
    assert result.stdout == (
        "Upgraded to v2: {'fiber_diameter_um': 400.0, 'target_region': 'VTA'}\n"
        'JSON Schema properties: ["fiber_diameter_um", "target_region"]\n'
    )


def test_the_definition_passes_the_schema_checks() -> None:
    from examples.schema_versions import IMPLANT

    check_schema_definition(IMPLANT)
