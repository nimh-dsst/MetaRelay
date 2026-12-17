"""The microscopy records: what they accept and what NWB will need.

There is no to_nwb builder yet (ADR 0005). The checks every schema module
passes (examples, JSON Schema, golden files) run in test_modules.py.
"""

from __future__ import annotations

from typing import Any

import pytest

from metarelay import ValidationError
from metarelay.schemas.microscopy import (
    MICROSCOPE,
    MICROSCOPY_EXPERIMENT_METADATA,
    PLANAR_MICROSCOPY_STATIC_IMAGE,
    SCHEMAS,
    Microscope,
    MicroscopyExperimentMetadata,
    PlanarMicroscopyStaticImage,
)
from metarelay.schemas.ndx import missing_ndx_fields

MICROSCOPE_EXAMPLE = MICROSCOPE.examples[1][0]
METADATA_EXAMPLE = MICROSCOPY_EXPERIMENT_METADATA.examples[1][0]
IMAGE_EXAMPLE = PLANAR_MICROSCOPY_STATIC_IMAGE.examples[1][0]


def image(**changes: Any) -> dict[str, Any]:
    """The image example, with top-level fields changed."""
    return {**IMAGE_EXAMPLE, **changes}


def imaging_space(**changes: Any) -> dict[str, Any]:
    """The image example, with fields of its imaging space changed."""
    return image(planar_imaging_space={**IMAGE_EXAMPLE["planar_imaging_space"], **changes})


class TestRecords:
    @pytest.mark.parametrize("definition", SCHEMAS, ids=lambda each: each.schema_id)
    def test_a_partly_filled_record_validates(self, definition: Any) -> None:
        # A lab saves what it knows before every field is filled in.
        definition.model.model_validate({})

    @pytest.mark.parametrize("definition", SCHEMAS, ids=lambda each: each.schema_id)
    def test_the_example_is_complete(self, definition: Any) -> None:
        assert missing_ndx_fields(definition.model.model_validate(definition.examples[1][0])) == []

    def test_the_examples_name_each_other(self) -> None:
        # The three examples describe one image, so they can build one NWB file.
        rig = METADATA_EXAMPLE["microscopy_rigs"][0]
        assert rig["microscope"] == MICROSCOPE_EXAMPLE["name"]
        assert IMAGE_EXAMPLE["microscopy_rig"] == rig["name"]
        indicator = METADATA_EXAMPLE["indicators"][0]
        assert IMAGE_EXAMPLE["microscopy_channel"]["indicator"] == indicator["name"]


class TestMicroscope:
    def test_lists_the_model_fields_nwb_needs(self) -> None:
        microscope = Microscope.model_validate({"name": "confocal-1", "model": {}})
        assert missing_ndx_fields(microscope) == ["model.name", "model.manufacturer"]

    def test_cant_be_named_like_the_device_models_group(self) -> None:
        with pytest.raises(ValidationError, match="models"):
            Microscope.model_validate({**MICROSCOPE_EXAMPLE, "name": "models"})


class TestExperimentMetadata:
    def test_lists_missing_fields_inside_rigs_and_indicators_by_index(self) -> None:
        record = MicroscopyExperimentMetadata.model_validate(
            {"microscopy_rigs": [{"name": "rig"}], "indicators": [{"name": "stain"}]}
        )
        assert missing_ndx_fields(record) == [
            "microscopy_rigs[0].description",
            "microscopy_rigs[0].microscope",
            "indicators[0].label",
        ]

    @pytest.mark.parametrize("field", ["microscopy_rigs", "indicators"])
    def test_names_are_unique(self, field: str) -> None:
        first = METADATA_EXAMPLE[field][0]
        with pytest.raises(ValidationError, match=r"names must all be different.*repeat"):
            MicroscopyExperimentMetadata.model_validate(
                {**METADATA_EXAMPLE, field: [first, {"name": first["name"]}]}
            )

    def test_a_rig_and_an_indicator_cant_share_a_name(self) -> None:
        # NWB keeps both in one group: a file with both named "x" fails to write.
        rig = {**METADATA_EXAMPLE["microscopy_rigs"][0], "name": "x"}
        indicator = {**METADATA_EXAMPLE["indicators"][0], "name": "x"}
        with pytest.raises(ValidationError, match=r"\['x'\] repeat"):
            MicroscopyExperimentMetadata.model_validate(
                {"microscopy_rigs": [rig], "indicators": [indicator]}
            )

    @pytest.mark.parametrize("name", ["confocal/1", "."])
    def test_a_rig_names_devices_by_valid_nwb_names(self, name: str) -> None:
        rig = {**METADATA_EXAMPLE["microscopy_rigs"][0], "microscope": name}
        with pytest.raises(ValidationError):
            MicroscopyExperimentMetadata.model_validate({"microscopy_rigs": [rig]})

    def test_an_indicator_cant_have_an_injection_yet(self) -> None:
        # The shared injection has the 0.3.1 shape, which ndx-microscopy 0.4.0
        # can't take. Its name could also collide with a rig's.
        indicator = {
            **METADATA_EXAMPLE["indicators"][0],
            "viral_vector_injection": {"name": "aav-inj", "location": "VTA"},
        }
        with pytest.raises(
            ValidationError, match=r"indicators \[0\] have a viral_vector_injection"
        ):
            MicroscopyExperimentMetadata.model_validate(
                {**METADATA_EXAMPLE, "indicators": [indicator]}
            )


class TestImage:
    def test_lists_missing_fields_of_the_channel_and_imaging_space(self) -> None:
        record = PlanarMicroscopyStaticImage.model_validate(
            image(
                microscopy_channel={"name": "green"},
                planar_imaging_space={"name": "space", "illumination_pattern": {}},
            )
        )
        assert missing_ndx_fields(record) == [
            "microscopy_channel.excitation_wavelength_in_nm",
            "microscopy_channel.emission_wavelength_in_nm",
            "microscopy_channel.indicator",
            "planar_imaging_space.anatomical_target",
            "planar_imaging_space.illumination_pattern.name",
        ]

    def test_a_field_of_view_position_needs_every_coordinate(self) -> None:
        record = PlanarMicroscopyStaticImage.model_validate(
            imaging_space(fov_center_coordinates={"anatomical_target": "VTA"})
        )
        assert missing_ndx_fields(record) == [
            "planar_imaging_space.fov_center_coordinates.origin",
            "planar_imaging_space.fov_center_coordinates.orientation",
            "planar_imaging_space.fov_center_coordinates.x_in_mm",
            "planar_imaging_space.fov_center_coordinates.y_in_mm",
            "planar_imaging_space.fov_center_coordinates.z_in_mm",
        ]

    @pytest.mark.parametrize("wavelength", [0, -488.0])
    def test_wavelengths_are_positive(self, wavelength: float) -> None:
        channel = {**IMAGE_EXAMPLE["microscopy_channel"], "excitation_wavelength_in_nm": wavelength}
        with pytest.raises(ValidationError):
            PlanarMicroscopyStaticImage.model_validate(image(microscopy_channel=channel))

    @pytest.mark.parametrize(
        "changes",
        [
            {"pixel_size_in_um": [0.0, 0.4]},
            {"pixel_size_in_um": [0.4]},
            {"dimensions_in_pixels": [512, 0]},
            {"dimensions_in_pixels": [512.5, 512]},
            {"dimensions_in_pixels": [512, 512, 3]},
        ],
        ids=["zero-pixel", "one-pixel-axis", "zero-width", "fractional", "three-axes"],
    )
    def test_pixel_size_and_dimensions_are_two_positive_values(
        self, changes: dict[str, Any]
    ) -> None:
        with pytest.raises(ValidationError):
            PlanarMicroscopyStaticImage.model_validate(imaging_space(**changes))

    @pytest.mark.parametrize("field", ["microscopy_channel", "planar_imaging_space"])
    @pytest.mark.parametrize("name", ["data", "microscopy_rig"])
    def test_the_channel_and_space_cant_take_the_image_s_own_names(
        self, field: str, name: str
    ) -> None:
        # NWB fails to write an image whose channel or imaging space is named
        # like its pixels ("data") or its rig link.
        child = {**IMAGE_EXAMPLE[field], "name": name}
        with pytest.raises(ValidationError, match=rf"{field} can't be named '{name}'"):
            PlanarMicroscopyStaticImage.model_validate(image(**{field: child}))

    def test_the_channel_and_space_need_different_names(self) -> None:
        channel = {**IMAGE_EXAMPLE["microscopy_channel"], "name": "slice"}
        space = {**IMAGE_EXAMPLE["planar_imaging_space"], "name": "slice"}
        with pytest.raises(ValidationError, match="need different names"):
            PlanarMicroscopyStaticImage.model_validate(
                image(microscopy_channel=channel, planar_imaging_space=space)
            )

    @pytest.mark.parametrize(
        "name", ["fov_center_coordinates", "pixel_size_in_um", "dimensions_in_pixels"]
    )
    def test_the_illumination_pattern_cant_take_the_space_s_own_names(self, name: str) -> None:
        # NWB fails to write these, or writes the file and drops the field-of-view
        # position, so the file can't be read back.
        pattern = {**IMAGE_EXAMPLE["planar_imaging_space"]["illumination_pattern"], "name": name}
        with pytest.raises(ValidationError, match=rf"illumination_pattern can't be named '{name}'"):
            PlanarMicroscopyStaticImage.model_validate(imaging_space(illumination_pattern=pattern))

    def test_has_no_field_for_the_pixels(self) -> None:
        # The pixels are recorded data. The app adds them when it builds NWB.
        with pytest.raises(ValidationError):
            PlanarMicroscopyStaticImage.model_validate(image(data=[[0, 1], [1, 0]]))
