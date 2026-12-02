"""Every schema module passes the same checks, and its JSON Schema matches the golden files.

The checks run on every module in ``metarelay.schemas.MODULES``, so a new
module is covered as soon as it is listed there, and on the sample module,
so the checks themselves are exercised before MetaRelay ships one.
"""

import json
import subprocess
import sys
from pathlib import Path

import jsonschema
import pytest

from metarelay import ConfigurationError, SchemaRegistry
from metarelay.schemas import (
    MODULES,
    SchemaDefinition,
    builtin_definitions,
    export_json_schemas,
    register_builtin_schemas,
    register_definition,
)
from metarelay.testing import check_schema_definition

GOLDEN = Path(__file__).parent / "golden"
SAMPLE = "tests.schemas.sample_schema"
DEFINITIONS = builtin_definitions((*MODULES, SAMPLE))


@pytest.fixture(params=DEFINITIONS, ids=lambda definition: definition.schema_id)
def definition(request: pytest.FixtureRequest) -> SchemaDefinition:
    return request.param


def test_definition_holds_together(definition: SchemaDefinition) -> None:
    check_schema_definition(definition)


def test_examples_are_valid_against_the_exported_json_schema(
    definition: SchemaDefinition,
) -> None:
    # What a non-Python consumer sees must accept what MetaRelay accepts.
    registry = SchemaRegistry()
    register_definition(definition, registry)
    for version, examples in definition.examples.items():
        exported = registry.json_schema(definition.schema_id, version)
        for example in examples:
            jsonschema.validate(example, exported)


def test_register_builtin_schemas_registers_every_listed_module(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("metarelay.schemas.MODULES", (SAMPLE,))
    registry = SchemaRegistry()
    register_builtin_schemas(registry)
    assert registry.versions("sample.light_source") == [1, 2]


def test_importing_metarelay_registers_the_builtin_schemas() -> None:
    # A fresh interpreter, since tests/conftest.py replaces the default registry.
    code = (
        "from metarelay.core.registry import default_registry as r\n"
        "from metarelay.schemas import builtin_definitions\n"
        "assert all((d.schema_id, v) in r for d in builtin_definitions() for v in d.models)"
    )
    subprocess.run([sys.executable, "-c", code], check=True, timeout=60)


def test_json_schemas_match_the_golden_files() -> None:
    registry = SchemaRegistry()
    for each in builtin_definitions():
        register_definition(each, registry)
    expected = export_json_schemas(registry)
    golden = {path.name: path.read_text(encoding="utf-8") for path in GOLDEN.glob("*.json")}
    assert golden == expected, (
        "The JSON Schema export changed. If that was on purpose, regenerate the golden "
        "files as tests/schemas/golden/README.md says."
    )


def test_export_writes_one_file_per_version() -> None:
    registry = SchemaRegistry()
    register_definition(builtin_definitions((SAMPLE,))[0], registry)
    files = export_json_schemas(registry)
    assert list(files) == [
        "sample.light_source.v1.schema.json",
        "sample.light_source.v2.schema.json",
    ]
    v2 = json.loads(files["sample.light_source.v2.schema.json"])
    assert v2 == registry.json_schema("sample.light_source", 2)
    # A field docstring becomes its description (SchemaModel's use_attribute_docstrings).
    described = v2["properties"]["excitation_wavelength_nm"]["description"]
    assert described == "Peak excitation wavelength, in nanometers."


def test_a_module_without_schemas_is_refused() -> None:
    with pytest.raises(ConfigurationError, match="must export SCHEMAS"):
        builtin_definitions(("json",))
