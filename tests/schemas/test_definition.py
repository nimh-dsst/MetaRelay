"""SchemaDefinition: the checks it makes, registering it, and loading to_nwb lazily."""

import importlib.metadata
import subprocess
import sys
from datetime import UTC, datetime
from typing import Any

import pydantic
import pytest

from metarelay import ConfigurationError, Record, SchemaRegistry, register_definition
from metarelay.schemas import SchemaDefinition
from tests.schemas.sample_schema import LIGHT_SOURCE, LightSource, LightSourceV1


class AppThing(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(extra="forbid")

    name: str


def define(**overrides: Any) -> SchemaDefinition:
    fields: dict[str, Any] = {
        "schema_id": "app.thing",
        "models": {1: AppThing},
        "examples": {1: [{"name": "x"}]},
    }
    return SchemaDefinition(**{**fields, **overrides})


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"schema_id": "App.Thing"}, "lowercase dotted names"),
        ({"models": {}}, "has no versions"),
        ({"models": {1: AppThing, 3: AppThing}}, "must be consecutive"),
        ({"models": {1: AppThing, 2: AppThing}}, r"missing from \[1\]"),
        ({"migrations": {1: dict}}, r"unexpected from \[1\]"),
        ({"examples": {1: [{"name": "x"}], 2: [{}]}}, r"unknown versions \[2\]"),
        ({"examples": {}}, "at least one example of its latest version, v1"),
        ({"to_nwb": "module_without_function"}, "must be 'package.module:function'"),
        ({"models": {0: AppThing}}, "models keys must be versions.* not 0"),
        ({"models": {"1": AppThing}}, "models keys must be versions.* not '1'"),
        ({"models": {True: AppThing}}, "models keys must be versions.* not True"),
        ({"migrations": {-1: dict}}, "migrations keys must be versions.* not -1"),
        ({"examples": {1: [{"name": "x"}], 1.5: [{}]}}, "examples keys must be versions"),
    ],
    ids=[
        "schema-id",
        "no-versions",
        "gap",
        "missing-migration",
        "extra-migration",
        "examples-for-unknown-version",
        "no-latest-example",
        "to-nwb-path",
        "version-zero",
        "version-text",
        "version-bool",
        "migration-negative",
        "example-float",
    ],
)
def test_a_definition_that_does_not_hold_together_is_refused(overrides, message) -> None:
    with pytest.raises(ConfigurationError, match=message):
        define(**overrides)


def test_definition_is_read_only_after_it_is_checked() -> None:
    models = {1: AppThing}
    definition = define(models=models)
    models[2] = AppThing  # changing the caller's dict doesn't reach the definition
    assert list(definition.models) == [1]
    with pytest.raises(TypeError):
        definition.models[2] = AppThing  # type: ignore[index]


def test_examples_are_copied_when_the_definition_is_created() -> None:
    payload = {"name": "x", "tags": ["a"]}
    definition = define(examples={1: [payload]})
    payload["name"] = "changed"
    payload["tags"].append("b")  # nested values too: the copy is deep
    assert definition.examples[1] == ({"name": "x", "tags": ["a"]},)
    with pytest.raises(TypeError):
        definition.examples[2] = ()  # type: ignore[index]


def test_latest_version_and_model() -> None:
    assert (LIGHT_SOURCE.latest_version, LIGHT_SOURCE.model) == (2, LightSource)


def test_register_definition_registers_every_version_and_migration() -> None:
    registry = SchemaRegistry()
    register_definition(LIGHT_SOURCE, registry)
    register_definition(LIGHT_SOURCE, registry)  # again: a no-op
    assert registry.get("sample.light_source", 1).model is LightSourceV1
    assert registry.versions("sample.light_source") == [1, 2]
    upgraded = registry.upgrade_payload("sample.light_source", 1, {"name": "L", "wavelength": 1})
    assert upgraded == {"name": "L", "excitation_wavelength_nm": 1.0}


def test_an_application_registers_its_definition_in_the_default_registry(
    isolated_registry: SchemaRegistry,
) -> None:
    register_definition(define())
    record = Record(schema_id="app.thing", schema_version=1, record_id="t1", payload={"name": "x"})
    assert record.payload == {"name": "x"}
    assert isolated_registry.latest_version("app.thing") == 1


class TestToNwb:
    def test_missing_pynwb_names_the_extra(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setitem(sys.modules, "pynwb", None)
        with pytest.raises(ConfigurationError, match=r"needs pynwb\. .*metarelay\[nwb\]"):
            LIGHT_SOURCE.load_to_nwb()

    @pytest.mark.parametrize(
        "missing",
        ["hdmf", "hdmf.build", "pynwb.ophys", "ndx_ophys_devices", "ndx_fiber_photometry"],
    )
    def test_a_missing_nwb_package_names_the_extra(
        self, monkeypatch: pytest.MonkeyPatch, missing: str
    ) -> None:
        monkeypatch.setattr("importlib.util.find_spec", lambda name: object())

        def fail(name: str) -> None:
            raise ModuleNotFoundError(f"No module named {missing!r}", name=missing)

        monkeypatch.setattr("importlib.import_module", fail)
        with pytest.raises(ConfigurationError, match=rf"needs {missing}, .*metarelay\[nwb\]"):
            LIGHT_SOURCE.load_to_nwb()

    def test_a_module_the_extra_does_not_install_is_only_named(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("importlib.util.find_spec", lambda name: object())
        definition = define(to_nwb="tests.schemas.sample_missing_extension:build")
        with pytest.raises(ConfigurationError, match="needs ndx_not_installed_anywhere") as raised:
            definition.load_to_nwb()
        assert "metarelay[nwb]" not in str(raised.value)

    @pytest.mark.parametrize(
        ("error", "message", "hint"),
        [
            (
                ImportError(
                    "cannot import name 'OpticalFiber' from 'pynwb.ophys'", name="pynwb.ophys"
                ),
                r"cannot import name 'OpticalFiber'.*incompatible versions",
                True,
            ),
            (
                ImportError("cannot import name 'helper' from 'mylab.util'", name="mylab.util"),
                r"cannot import name 'helper' from 'mylab.util'$",
                False,
            ),
            (
                NameError("name 'undefined_name' is not defined"),
                r"NameError: name 'undefined_name' is not defined$",
                False,
            ),
        ],
        ids=["nwb-version-mismatch", "import-error-elsewhere", "bug-in-builder"],
    )
    def test_a_builder_module_that_fails_to_import_keeps_the_cause(
        self, monkeypatch: pytest.MonkeyPatch, error: Exception, message: str, hint: bool
    ) -> None:
        monkeypatch.setattr("importlib.util.find_spec", lambda name: object())

        def fail(name: str) -> None:
            raise error

        monkeypatch.setattr("importlib.import_module", fail)
        with pytest.raises(ConfigurationError, match=message) as raised:
            LIGHT_SOURCE.load_to_nwb()
        assert "tests.schemas.sample_schema_nwb" in str(raised.value)
        assert raised.value.__cause__ is error
        assert ("metarelay[nwb]" in str(raised.value)) is hint

    def test_a_missing_module_without_a_name_is_reported_as_is(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("importlib.util.find_spec", lambda name: object())

        def fail(name: str) -> None:
            raise ModuleNotFoundError("No module named 'x'")

        monkeypatch.setattr("importlib.import_module", fail)
        with pytest.raises(ConfigurationError, match="No module named 'x'") as raised:
            LIGHT_SOURCE.load_to_nwb()
        assert "None" not in str(raised.value)

    def test_unreadable_metadata_still_shows_the_hint(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("importlib.util.find_spec", lambda name: object())

        def no_metadata(name: str) -> None:
            raise importlib.metadata.PackageNotFoundError(name)

        def fail(name: str) -> None:
            raise ModuleNotFoundError("No module named 'ndx_anything'", name="ndx_anything")

        monkeypatch.setattr("importlib.metadata.requires", no_metadata)
        monkeypatch.setattr("importlib.import_module", fail)
        with pytest.raises(ConfigurationError, match=r"needs ndx_anything, .*metarelay\[nwb\]"):
            LIGHT_SOURCE.load_to_nwb()

    def test_a_wrong_builder_path_is_not_blamed_on_the_extra(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("importlib.util.find_spec", lambda name: object())
        definition = define(to_nwb="tests.schemas.no_such_module:build")
        with pytest.raises(ConfigurationError, match="no_such_module, which does not exist"):
            definition.load_to_nwb()

    def test_no_builder(self) -> None:
        with pytest.raises(ConfigurationError, match="has no to_nwb builder"):
            define().load_to_nwb()

    def test_a_builder_that_is_not_a_function(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("importlib.util.find_spec", lambda name: object())
        with pytest.raises(ConfigurationError, match="is not a function"):
            define(to_nwb="tests.schemas.sample_schema:SCHEMAS").load_to_nwb()

    def test_the_builder_adds_to_an_nwb_file(self) -> None:
        pynwb = pytest.importorskip("pynwb")
        nwbfile = pynwb.NWBFile(
            session_description="test",
            identifier="test",
            session_start_time=datetime(2026, 1, 1, tzinfo=UTC),
        )
        payload = LightSource.model_validate(LIGHT_SOURCE.examples[2][0])
        LIGHT_SOURCE.load_to_nwb()(payload, nwbfile)
        assert nwbfile.devices["LED 470"].description == "470.0 nm light source"


def test_importing_metarelay_does_not_import_pynwb() -> None:
    # A fresh interpreter: this one may have imported pynwb for another test.
    code = "import sys, metarelay, metarelay.schemas; assert 'pynwb' not in sys.modules"
    subprocess.run([sys.executable, "-c", code], check=True, timeout=60)
