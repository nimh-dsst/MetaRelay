"""The shared device models: what they accept, what NWB needs, and the NWB they build.

The checks every schema module passes (examples, JSON Schema, golden files)
run in test_modules.py. These cover the rules specific to the devices.
"""

from __future__ import annotations

import math
from datetime import date
from pathlib import Path
from typing import Any, ClassVar

import pytest

from metarelay import ValidationError
from metarelay.schemas.definition import SchemaDefinition
from metarelay.schemas.devices import (
    SCHEMAS,
    BandOpticalFilter,
    ExcitationSource,
    FiberInsertion,
    Indicator,
    LensPositioning,
    OpticalFiber,
    PhotodetectorModel,
    ViralVector,
    ViralVectorInjection,
)
from metarelay.schemas.ndx import NdxModel, missing_ndx_fields
from tests.schemas.nwb_checks import assert_matches, new_nwbfile, write_and_read

BY_ID = {definition.schema_id: definition for definition in SCHEMAS}

VECTOR = {
    "name": "aav-gcamp",
    "construct_name": "AAV1-Syn-GCaMP6f",
    "manufacturer": "Addgene",
    "titer_in_vg_per_ml": 1e13,
}
UNKNOWN_TITER_VECTOR = {
    "name": "aav-gcamp-old-lot",
    "construct_name": "AAV1-Syn-GCaMP6f",
    "manufacturer": "Addgene",
    "description": "Lot 12.",
    "titer_unknown_reason": "The lot sheet was lost.",
}
INJECTION = {
    "name": "injection-vta-left",
    "location": "VTA",
    "hemisphere": "left",
    "reference": "Bregma at the cortical surface",
    "ap_in_mm": -3.1,
    "ml_in_mm": -0.5,
    "dv_in_mm": -4.4,
    "volume_in_uL": 0.45,
    "injection_date": "2026-03-02",
    "viral_vector": VECTOR,
}


def example(schema_id: str) -> dict[str, Any]:
    return dict(BY_ID[f"devices.{schema_id}"].examples[1][0])


class TestRecordModels:
    def test_a_partly_filled_record_validates(self) -> None:
        # Chronoxiv saves devices before every field is known.
        assert OpticalFiber.model_validate({}).name is None
        fiber = OpticalFiber.model_validate(
            {"name": "fiber", "model": {"core_diameter_in_um": 200}}
        )
        assert fiber.model is not None and fiber.model.numerical_aperture is None

    @pytest.mark.parametrize(
        ("model", "payload"),
        [
            (FiberInsertion, {"hemisphere": "both"}),
            (LensPositioning, {"hemisphere": "both"}),
            (ViralVectorInjection, {"hemisphere": "both"}),
        ],
        ids=["fiber-insertion", "lens-positioning", "injection"],
    )
    def test_only_the_hemispheres_ndx_allows(self, model: type[NdxModel], payload) -> None:
        with pytest.raises(ValidationError, match="hemisphere"):
            model.model_validate(payload)

    @pytest.mark.parametrize("titer", [0, -1e12, float("nan"), float("inf")])
    def test_a_titer_is_finite_and_positive(self, titer: float) -> None:
        with pytest.raises(ValidationError, match="titer_in_vg_per_ml"):
            ViralVector.model_validate({**VECTOR, "titer_in_vg_per_ml": titer})

    def test_a_titer_may_be_left_out(self) -> None:
        vector = ViralVector.model_validate({"name": "aav"})
        assert missing_ndx_fields(vector) == [
            "construct_name",
            "manufacturer",
            "titer_in_vg_per_ml",
        ]

    def test_an_unknown_titer_is_null_with_a_reason(self) -> None:
        vector = ViralVector.model_validate(UNKNOWN_TITER_VECTOR)
        assert vector.titer_in_vg_per_ml is None
        assert missing_ndx_fields(vector) == []

    def test_a_null_titer_without_a_reason_is_missing(self) -> None:
        vector = ViralVector.model_validate({**VECTOR, "titer_in_vg_per_ml": None})
        assert missing_ndx_fields(vector) == ["titer_in_vg_per_ml"]

    def test_a_reason_with_a_titer_is_refused(self) -> None:
        with pytest.raises(ValidationError, match="titer_unknown_reason is only for an unknown"):
            ViralVector.model_validate({**VECTOR, "titer_unknown_reason": "lost"})

    def test_an_empty_reason_is_refused(self) -> None:
        with pytest.raises(ValidationError, match="titer_unknown_reason"):
            ViralVector.model_validate({**UNKNOWN_TITER_VECTOR, "titer_unknown_reason": ""})

    def test_the_reason_is_marked_as_a_metarelay_extension(self) -> None:
        properties = ViralVector.model_json_schema()["properties"]
        assert properties["titer_unknown_reason"]["x-metarelay-extension"] is True
        assert "x-metarelay-extension" not in properties["titer_in_vg_per_ml"]

    @pytest.mark.parametrize("bad", [[500.0, 400.0], [0.0, 400.0], [400.0]])
    def test_a_wavelength_range_is_positive_and_ordered(self, bad: list[float]) -> None:
        with pytest.raises(ValidationError, match="wavelength_range_in_nm"):
            PhotodetectorModel.model_validate({"wavelength_range_in_nm": bad})

    @pytest.mark.parametrize("name", ["", "rig/led", "rig:led"])
    def test_a_name_must_be_one_nwb_accepts(self, name: str) -> None:
        with pytest.raises(ValidationError, match="name"):
            ExcitationSource.model_validate({"name": name})

    def test_injection_date_is_a_date(self) -> None:
        injection = ViralVectorInjection.model_validate(INJECTION)
        assert injection.injection_date == date(2026, 3, 2)
        with pytest.raises(ValidationError, match="injection_date"):
            ViralVectorInjection.model_validate({"injection_date": "March 2"})


class TestMissingNdxFields:
    def test_every_example_is_complete(self) -> None:
        for definition in SCHEMAS:
            payload = definition.model.model_validate(definition.examples[1][0])
            assert missing_ndx_fields(payload) == [], definition.schema_id

    def test_lists_missing_fields_in_nested_models_by_path(self) -> None:
        fiber = OpticalFiber.model_validate({"name": "fiber", "model": {"name": "MFC"}})
        assert missing_ndx_fields(fiber) == [
            "model.manufacturer",
            "model.numerical_aperture",
            "fiber_insertion",
        ]

    def test_an_optional_model_left_out_is_not_missing(self) -> None:
        assert missing_ndx_fields(BandOpticalFilter(name="filter")) == []

    def test_follows_links_to_other_objects(self) -> None:
        injection = {**INJECTION, "viral_vector": {"name": "aav"}}
        indicator = Indicator.model_validate({"name": "gcamp", "viral_vector_injection": injection})
        assert missing_ndx_fields(indicator) == [
            "label",
            "viral_vector_injection.viral_vector.construct_name",
            "viral_vector_injection.viral_vector.manufacturer",
            "viral_vector_injection.viral_vector.titer_in_vg_per_ml",
        ]


# -- NWB ------------------------------------------------------------------------


@pytest.fixture
def nwbfile() -> Any:
    return new_nwbfile()


@pytest.mark.parametrize("definition", SCHEMAS, ids=lambda definition: definition.schema_id)
def test_each_record_builds_the_matching_ndx_device(
    definition: SchemaDefinition, nwbfile: Any, tmp_path: Path
) -> None:
    payload = definition.model.model_validate(definition.examples[1][0])
    definition.load_to_nwb()(payload, nwbfile)
    io, read = write_and_read(nwbfile, tmp_path / "devices.nwb")
    try:
        device = read.devices[payload.name]
        assert type(device).__name__ == payload.ndx_type
        assert_matches(device, payload)
        assert read.device_models[payload.model.name] is device.model
    finally:
        io.close()


class TestAddDevice:
    def test_an_incomplete_device_names_what_ndx_needs(self, nwbfile: Any) -> None:
        from metarelay.schemas.devices.nwb import add_device

        fiber = OpticalFiber.model_validate({"name": "fiber", "model": {"name": "MFC"}})
        with pytest.raises(ValidationError) as caught:
            add_device(fiber, nwbfile)
        message = str(caught.value)
        assert "OpticalFiber" in message
        assert "model.manufacturer, model.numerical_aperture, fiber_insertion" in message
        assert len(nwbfile.devices) == len(nwbfile.device_models) == 0

    def test_devices_that_share_a_model_add_it_once(self, nwbfile: Any, tmp_path: Path) -> None:
        from metarelay.schemas.devices.nwb import add_device

        first = ExcitationSource.model_validate(example("excitation_source"))
        second = first.model_copy(update={"name": "led-470-b"})
        add_device(first, nwbfile)
        add_device(second, nwbfile)
        io, read = write_and_read(nwbfile, tmp_path / "shared.nwb")
        try:
            assert list(read.device_models) == ["M470F3"]
            assert read.devices["led-470"].model is read.devices["led-470-b"].model
        finally:
            io.close()

    def test_a_model_read_back_from_a_file_is_reused(self, nwbfile: Any, tmp_path: Path) -> None:
        import pynwb

        from metarelay.schemas.devices.nwb import add_device

        first = ExcitationSource.model_validate(example("excitation_source"))
        add_device(first, nwbfile)
        path = tmp_path / "append.nwb"
        io, _ = write_and_read(nwbfile, path)
        io.close()
        with pynwb.NWBHDF5IO(path, "a") as io:
            read = io.read()  # the model's wavelength range is an array now
            add_device(first.model_copy(update={"name": "led-470-b"}), read)
            assert read.devices["led-470-b"].model is read.device_models["M470F3"]

    def test_a_device_without_a_model(self, nwbfile: Any) -> None:
        from metarelay.schemas.devices.nwb import add_device

        add_device(ExcitationSource(name="led"), nwbfile)
        assert nwbfile.devices["led"].model is None

    def test_a_plain_device_builds_the_nwb_core_types(self, nwbfile: Any) -> None:
        from pynwb.device import Device as NwbDevice

        from metarelay.schemas.devices import Device
        from metarelay.schemas.devices.nwb import add_device

        payload = Device.model_validate(
            {"name": "camera", "model": {"name": "BFS-U3", "manufacturer": "FLIR"}}
        )
        built = add_device(payload, nwbfile)
        assert type(built) is NwbDevice
        assert_matches(built, payload)

    def test_a_different_model_under_the_same_name_is_refused(self, nwbfile: Any) -> None:
        from metarelay.schemas.devices.nwb import add_device

        first = ExcitationSource.model_validate(example("excitation_source"))
        changed = first.model.model_copy(update={"wavelength_range_in_nm": (460.0, 480.0)})
        add_device(first, nwbfile)
        with pytest.raises(ValidationError, match="different device model named 'M470F3'"):
            add_device(first.model_copy(update={"name": "other", "model": changed}), nwbfile)
        assert list(nwbfile.devices) == ["led-470"]

    def test_a_second_device_with_the_same_name_is_refused(self, nwbfile: Any) -> None:
        from metarelay.schemas.devices.nwb import add_device

        source = ExcitationSource.model_validate(example("excitation_source"))
        add_device(source, nwbfile)
        with pytest.raises(ValidationError, match="already has a device named 'led-470'"):
            add_device(source, nwbfile)


class VectorList(NdxModel):
    """Test-only: a model with a list of models, as a table's rows will be."""

    ndx_type: ClassVar[str] = "VectorList"
    vectors: list[ViralVector] | None = None


class TestToNdx:
    def test_builds_linked_objects(self, nwbfile: Any) -> None:
        from metarelay.schemas.devices.nwb import to_ndx

        indicator = Indicator.model_validate(
            {"name": "gcamp", "label": "GCaMP6f", "viral_vector_injection": INJECTION}
        )
        built = to_ndx(indicator)
        assert type(built).__name__ == "Indicator"
        assert_matches(built, indicator)
        assert built.viral_vector_injection.injection_date == "2026-03-02"

    @pytest.mark.parametrize(
        ("description", "expected"),
        [
            ("Lot 12.", "Lot 12. Viral titer is unknown (NaN vg/mL): The lot sheet was lost."),
            (None, "Viral titer is unknown (NaN vg/mL): The lot sheet was lost."),
        ],
        ids=["after-description", "no-description"],
    )
    def test_an_unknown_titer_is_nan_with_the_reason_in_the_description(
        self, nwbfile: Any, description: str | None, expected: str
    ) -> None:
        # test_fiber_photometry.py checks the NaN and reason written to a file and read back.
        from metarelay.schemas.devices.nwb import to_ndx

        vector = ViralVector.model_validate({**UNKNOWN_TITER_VECTOR, "description": description})
        built = to_ndx(vector)
        assert math.isnan(built.titer_in_vg_per_ml)
        assert built.description == expected
        assert not hasattr(built, "titer_unknown_reason")

    def test_reuse_builds_a_shared_object_once(self, nwbfile: Any) -> None:
        from metarelay.schemas.devices.nwb import to_ndx

        reuse: dict = {}
        left = to_ndx(ViralVectorInjection.model_validate(INJECTION), reuse)
        right = to_ndx(
            ViralVectorInjection.model_validate(
                {**INJECTION, "name": "injection-vta-right", "hemisphere": "right"}
            ),
            reuse,
        )
        assert left is not right
        assert left.viral_vector is right.viral_vector
        assert to_ndx(ViralVectorInjection.model_validate(INJECTION), reuse) is left

    def test_without_reuse_each_call_builds_anew(self, nwbfile: Any) -> None:
        from metarelay.schemas.devices.nwb import to_ndx

        injection = ViralVectorInjection.model_validate(INJECTION)
        assert to_ndx(injection) is not to_ndx(injection)

    def test_reuse_refuses_a_different_object_under_the_same_name(self, nwbfile: Any) -> None:
        from metarelay.schemas.devices.nwb import to_ndx

        reuse: dict = {}
        to_ndx(ViralVector.model_validate(VECTOR), reuse)
        changed = ViralVector.model_validate({**VECTOR, "titer_in_vg_per_ml": 2e13})
        with pytest.raises(
            ValidationError, match=r"Two different ViralVector objects .* 'aav-gcamp'"
        ):
            to_ndx(changed, reuse)

    def test_an_unknown_titer_reaches_a_linked_vector(self, nwbfile: Any) -> None:
        from metarelay.schemas.devices.nwb import to_ndx

        injection = {**INJECTION, "viral_vector": UNKNOWN_TITER_VECTOR}
        built = to_ndx(ViralVectorInjection.model_validate(injection))
        assert math.isnan(built.viral_vector.titer_in_vg_per_ml)

    def test_an_incomplete_object_names_what_ndx_needs(self, nwbfile: Any) -> None:
        from metarelay.schemas.devices.nwb import to_ndx

        with pytest.raises(ValidationError, match=r"ViralVectorInjection .* needs viral_vector,"):
            to_ndx(ViralVectorInjection.model_validate({**INJECTION, "viral_vector": None}))

    def test_a_device_goes_through_add_device(self, nwbfile: Any) -> None:
        from metarelay.schemas.devices.nwb import to_ndx

        with pytest.raises(ValidationError, match="with add_device"):
            to_ndx(ExcitationSource.model_validate(example("excitation_source")))

    def test_models_in_a_list_are_built_too(self, nwbfile: Any) -> None:
        import ndx_ophys_devices

        from metarelay.schemas.devices.nwb import _ndx_kwargs

        vectors = [ViralVector.model_validate(VECTOR), ViralVector.model_validate(VECTOR)]
        built = _ndx_kwargs(VectorList(vectors=vectors))["vectors"]
        assert len(built) == 2
        assert all(isinstance(each, ndx_ophys_devices.ViralVector) for each in built)
        assert built[0].construct_name == "AAV1-Syn-GCaMP6f"
