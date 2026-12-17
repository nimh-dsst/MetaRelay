"""Microscopy models for planar immunostaining, aligned to ``ndx-microscopy`` 0.4.0.

The MVP DSST chose is simple planar immunostaining: still 2D images of
stained tissue slices. These models map onto the ``ndx-microscopy`` types
for that case and leave out its time series, volumetric, and segmentation
types.

There is no ``to_nwb`` builder yet. ``ndx-microscopy`` 0.4.0 needs
``ndx-ophys-devices`` 0.4, and ``ndx-fiber-photometry`` 0.2.4 can't be
installed with it. Whether the target is NWB at all is also waiting on
DANDI, which recommends BIDS for immunostaining. ADR 0005 has both. The
models record what a lab knows about each image either way.

Like fiber photometry, microscopy takes its hardware and biology from
``metarelay.schemas.devices``. Excitation sources, filters, dichroic
mirrors, and photodetectors are ``devices.*`` records, and the stains are
that module's ``Indicator``. That module is still aligned to
``ndx-ophys-devices`` 0.3.1. ``Indicator`` has the same fields in 0.4,
except the shape of a ``viral_vector_injection``. Immunostaining doesn't
use one, so the models refuse it until the devices move to 0.4.

Records and nested models:

- **Records**:

  - ``Microscope``, schema ID ``microscopy.microscope``: one microscope,
    with its model inside it. NWB stores it in ``NWBFile.devices``.
  - ``MicroscopyExperimentMetadata``, schema ID
    ``microscopy.microscopy_experiment_metadata``: the rigs and the
    indicators (stains). NWB keeps it in ``NWBFile.lab_meta_data``.
  - ``PlanarMicroscopyStaticImage``, schema ID
    ``microscopy.planar_microscopy_static_image``: what is known about one
    still image, one channel of it. The pixels are recorded data, not
    metadata, so the record doesn't hold them.

- **Nested**: ``MicroscopeModel``, ``MicroscopyRig``,
  ``MicroscopyChannel``, ``PlanarImagingSpace``, ``IlluminationPattern``,
  and ``StereotacticPosition``.

Records refer to each other by NWB name: a rig names its microscope and
devices, and an image names its rig and its channel's indicator. Records
are saved one at a time, so these names are checked only when NWB is
built.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import Field, model_validator

from metarelay.schemas.definition import NdxTarget, SchemaDefinition
from metarelay.schemas.devices import Device, DeviceModel, Indicator
from metarelay.schemas.ndx import NWB_NAME_PATTERN, NdxModel, ndx_required

__all__ = [
    "MICROSCOPE",
    "MICROSCOPY_EXPERIMENT_METADATA",
    "NDX_MICROSCOPY",
    "PLANAR_MICROSCOPY_STATIC_IMAGE",
    "SCHEMAS",
    "IlluminationPattern",
    "Microscope",
    "MicroscopeModel",
    "MicroscopyChannel",
    "MicroscopyExperimentMetadata",
    "MicroscopyRig",
    "PlanarImagingSpace",
    "PlanarMicroscopyStaticImage",
    "StereotacticPosition",
]

NDX_MICROSCOPY = NdxTarget("ndx-microscopy", "0.4.0")
"""The extension and version the models here map onto."""

NwbName = Annotated[str, Field(pattern=NWB_NAME_PATTERN)]
PositiveFloat = Annotated[float, Field(gt=0)]
PositiveInt = Annotated[int, Field(gt=0)]


# -- The microscope -------------------------------------------------------------


class MicroscopeModel(DeviceModel):
    """A model of microscope, such as a Zeiss LSM 980."""

    ndx_type = "MicroscopeModel"


class Microscope(Device):
    """One microscope."""

    ndx_type = "Microscope"

    model: MicroscopeModel | None = None
    """The microscope's model."""
    technique: str | None = None
    """Imaging technique, such as "confocal", "widefield", or "light sheet"."""


# -- Rigs -----------------------------------------------------------------------


class MicroscopyRig(NdxModel):
    """The microscope and the optical devices used with it to take an image.

    Each device is named by its name in the NWB file. The microscope is a
    ``microscopy.microscope`` record; the others are ``devices.*`` records.
    The objective lens is an ``ObjectiveLens`` in ``ndx-ophys-devices`` 0.4,
    which has no record yet: ``devices.optical_lens`` maps onto 0.3.1's
    ``OpticalLens``.
    """

    ndx_type = "MicroscopyRig"

    name: str | None = ndx_required(pattern=NWB_NAME_PATTERN)
    """The rig's name in the NWB file, such as "confocal-rig"."""
    description: str | None = ndx_required()
    """What the rig is, such as "Confocal for slice imaging"."""
    microscope: NwbName | None = ndx_required()
    """Name of the microscope (a ``Microscope`` device)."""
    excitation_source: NwbName | None = None
    """Name of the excitation source (an ``ExcitationSource`` device, or a pulsed one)."""
    excitation_filter: NwbName | None = None
    """Name of the excitation filter (an ``OpticalFilter`` device, band or edge)."""
    dichroic_mirror: NwbName | None = None
    """Name of the dichroic mirror (a ``DichroicMirror`` device)."""
    photodetector: NwbName | None = None
    """Name of the photodetector (a ``Photodetector`` device)."""
    emission_filter: NwbName | None = None
    """Name of the emission filter (an ``OpticalFilter`` device, band or edge)."""
    objective_lens: NwbName | None = None
    """Name of the objective lens (an ``ObjectiveLens`` device)."""


class MicroscopyExperimentMetadata(NdxModel):
    """The rigs and indicators that images refer to.

    NWB stores it in ``NWBFile.lab_meta_data`` under the fixed name
    ``microscopy_experiment_metadata``, so it has no ``name``. For
    immunostaining, each indicator is a stain: its ``label`` names the
    antibody or dye, such as "anti-GFAP + Alexa Fluor 488".

    An indicator can't have a ``viral_vector_injection`` yet. The shared
    ``ViralVectorInjection`` has the ``ndx-ophys-devices`` 0.3.1 shape, which
    ``ndx-microscopy`` 0.4.0 can't take, and immunostaining doesn't use one.
    So NWB's ``viral_vectors`` and ``viral_vector_injections`` have no fields
    here.
    """

    ndx_type = "MicroscopyExperimentMetadata"

    microscopy_rigs: list[MicroscopyRig] | None = None
    """The rigs. Images name theirs."""
    indicators: list[Indicator] | None = None
    """The indicators, such as stains or fluorescent proteins. Image channels
    name theirs."""

    @model_validator(mode="after")
    def _no_injections_yet(self) -> MicroscopyExperimentMetadata:
        injected = [
            index
            for index, each in enumerate(self.indicators or ())
            if each.viral_vector_injection is not None
        ]
        if injected:
            raise ValueError(
                f"indicators {injected} have a viral_vector_injection, which microscopy "
                "records can't hold until the shared devices move to ndx-ophys-devices 0.4"
            )
        return self

    @model_validator(mode="after")
    def _names_are_unique(self) -> MicroscopyExperimentMetadata:
        # NWB keeps the rigs and the indicators side by side in one group, so
        # a rig and an indicator can't share a name either.
        names = [each.name for each in [*(self.microscopy_rigs or ()), *(self.indicators or ())]]
        repeated = sorted({name for name in names if name and names.count(name) > 1})
        if repeated:
            raise ValueError(
                f"rig and indicator names must all be different, but {repeated} repeat"
            )
        return self


# -- One image ------------------------------------------------------------------


class MicroscopyChannel(NdxModel):
    """The channel an image was taken in: the light, and what it showed."""

    ndx_type = "MicroscopyChannel"

    name: str | None = ndx_required(pattern=NWB_NAME_PATTERN)
    """The channel's name in the NWB file, such as "green"."""
    description: str | None = None
    """Free-text description of the channel."""
    excitation_wavelength_in_nm: float | None = ndx_required(gt=0)
    """Wavelength of the excitation light, in nanometers, such as 488."""
    emission_wavelength_in_nm: float | None = ndx_required(gt=0)
    """Wavelength of the emitted light, in nanometers, such as 520."""
    indicator: NwbName | None = ndx_required()
    """Name of the indicator (stain) this channel shows, one of the
    ``indicators`` of the ``microscopy.microscopy_experiment_metadata`` record."""


class IlluminationPattern(NdxModel):
    """How the imaged plane was lit and recorded.

    ``ndx-microscopy`` also has specific patterns (``PlaneAcquisition``,
    ``LineScan``, ``RandomAccessScan``) with fields for live imaging. The MVP
    uses this general one, which the extension offers for any other case.
    """

    ndx_type = "IlluminationPattern"

    name: str | None = ndx_required(pattern=NWB_NAME_PATTERN)
    """The pattern's name in the NWB file, such as "point-scan"."""
    description: str | None = None
    """How the image was acquired, such as "Point-scanning confocal, one
    optical section"."""


class StereotacticPosition(NdxModel):
    """A position in the brain, in stereotactic coordinates.

    The angles describe an approach from an entry point, which matters for a
    device or an injection. A field-of-view center usually leaves them out.
    Added in ``ndx-ophys-devices`` 0.4, so it lives here until
    ``metarelay.schemas.devices`` moves to 0.4. It has no ``name``: where it
    is used, NWB fixes the name.
    """

    ndx_type = "StereotacticPosition"

    anatomical_target: str | None = ndx_required()
    """The targeted region, such as "VTA"."""
    origin: str | None = ndx_required()
    """The origin of the coordinates, such as "bregma at the skull surface"."""
    orientation: str | None = ndx_required()
    """The axes' directions, such as "RAS" (x right, y anterior, z superior)."""
    x_in_mm: float | None = ndx_required()
    """x coordinate, in millimeters, along the first axis of ``orientation``."""
    y_in_mm: float | None = ndx_required()
    """y coordinate, in millimeters, along the second axis of ``orientation``."""
    z_in_mm: float | None = ndx_required()
    """z coordinate, in millimeters, along the third axis of ``orientation``."""
    pitch_in_deg: float | None = None
    """Tilt of the approach in the plane of the y and z axes (sagittal for
    "RAS"), in degrees. + means the target lies toward +y from the entry
    point. All angles 0 is a vertical approach."""
    yaw_in_deg: float | None = None
    """Rotation of the device around its own long axis, in degrees, for
    devices that aren't rotationally symmetric. + is counterclockwise seen
    from +z."""
    roll_in_deg: float | None = None
    """Tilt of the approach in the plane of the x and z axes (coronal for
    "RAS"), in degrees. + means the target lies toward +x from the entry
    point."""


class PlanarImagingSpace(NdxModel):
    """The flat region of tissue an image shows."""

    ndx_type = "PlanarImagingSpace"

    name: str | None = ndx_required(pattern=NWB_NAME_PATTERN)
    """The imaging space's name in the NWB file, such as "slice-3-vta"."""
    description: str | None = None
    """Free-text description, such as "Coronal slice 3, 40 um"."""
    anatomical_target: str | None = ndx_required()
    """The region imaged, such as "VTA". Use standard atlas names where you can."""
    illumination_pattern: IlluminationPattern | None = ndx_required()
    """How the plane was lit and recorded."""
    fov_center_coordinates: StereotacticPosition | None = None
    """Where the center of the field of view is in the brain."""
    pixel_size_in_um: tuple[PositiveFloat, PositiveFloat] | None = None
    """Size of one pixel, in micrometers, as (x, y), such as (0.415, 0.415)."""
    dimensions_in_pixels: tuple[PositiveInt, PositiveInt] | None = None
    """Image size in pixels, as (x, y), meaning (width, height), such as (512, 512)."""

    @model_validator(mode="after")
    def _pattern_name_fits_in_the_space(self) -> PlanarImagingSpace:
        # NWB keeps the illumination pattern inside the imaging space, next to
        # these fixed names. Refused whether or not those fields are set, so a
        # field filled in later can't break a saved record.
        name = self.illumination_pattern.name if self.illumination_pattern else None
        if name in _IMAGING_SPACE_CHILDREN:
            raise ValueError(
                f"illumination_pattern can't be named {name!r}: the imaging space keeps that "
                "name for its own field"
            )
        return self


_IMAGING_SPACE_CHILDREN = frozenset(
    {"fov_center_coordinates", "pixel_size_in_um", "dimensions_in_pixels"}
)
"""The fixed names inside an NWB imaging space that its illumination pattern can't take."""


class PlanarMicroscopyStaticImage(NdxModel):
    """What is known about one still 2D image, in one channel.

    The pixels are not here: they are recorded data, and the app that has
    the image file adds them when it builds NWB. An image with several
    stains in separate channels is one record per channel.
    """

    ndx_type = "PlanarMicroscopyStaticImage"

    name: str | None = ndx_required(pattern=NWB_NAME_PATTERN)
    """The image's name in the NWB file, such as "slice-3-gfap"."""
    description: str | None = ndx_required()
    """What the image shows, such as "GFAP immunostaining, coronal slice 3"."""
    microscopy_rig: NwbName | None = ndx_required()
    """Name of the rig that took the image, one of the ``microscopy_rigs`` of
    the ``microscopy.microscopy_experiment_metadata`` record."""
    microscopy_channel: MicroscopyChannel | None = ndx_required()
    """The channel the image was taken in."""
    planar_imaging_space: PlanarImagingSpace | None = ndx_required()
    """The region of tissue the image shows."""

    @model_validator(mode="after")
    def _channel_and_space_names_fit_in_the_image(self) -> PlanarMicroscopyStaticImage:
        # NWB keeps the channel and the imaging space inside the image, next
        # to its "data" and its "microscopy_rig" link, so all four need
        # different names.
        children = {
            "microscopy_channel": self.microscopy_channel,
            "planar_imaging_space": self.planar_imaging_space,
        }
        names = {field: child.name for field, child in children.items() if child and child.name}
        for field, name in names.items():
            if name in _IMAGE_CHILDREN:
                raise ValueError(
                    f"{field} can't be named {name!r}: the image keeps that name for its own {name}"
                )
        if len(names) == 2 and len(set(names.values())) == 1:
            raise ValueError(
                "microscopy_channel and planar_imaging_space need different names, "
                f"but both are {names['microscopy_channel']!r}"
            )
        return self


_IMAGE_CHILDREN = frozenset({"data", "microscopy_rig"})
"""The fixed names inside an NWB image that a channel or imaging space can't take."""


# -- Records --------------------------------------------------------------------

MICROSCOPE = SchemaDefinition(
    schema_id="microscopy.microscope",
    models={1: Microscope},
    examples={
        1: [
            {
                "name": "confocal-1",
                "serial_number": "LSM-2231",
                "technique": "confocal",
                "model": {"name": "LSM 980", "manufacturer": "Zeiss"},
            }
        ]
    },
    ndx=NDX_MICROSCOPY,
)
"""The microscope record."""

MICROSCOPY_EXPERIMENT_METADATA = SchemaDefinition(
    schema_id="microscopy.microscopy_experiment_metadata",
    models={1: MicroscopyExperimentMetadata},
    examples={
        1: [
            {
                "microscopy_rigs": [
                    {
                        "name": "confocal-rig",
                        "description": "Confocal for slice imaging",
                        "microscope": "confocal-1",
                        "excitation_source": "laser-488",
                        "photodetector": "pmt-1",
                        "objective_lens": "objective-20x",
                    }
                ],
                "indicators": [
                    {
                        "name": "gfap-af488",
                        "label": "anti-GFAP + Alexa Fluor 488",
                        "description": (
                            "Primary: rabbit anti-GFAP, 1:1000. "
                            "Secondary: goat anti-rabbit Alexa Fluor 488, 1:500."
                        ),
                    }
                ],
            }
        ]
    },
    ndx=NDX_MICROSCOPY,
)
"""The rigs and stains record. Its rig names the microscope in the
``microscopy.microscope`` example."""

PLANAR_MICROSCOPY_STATIC_IMAGE = SchemaDefinition(
    schema_id="microscopy.planar_microscopy_static_image",
    models={1: PlanarMicroscopyStaticImage},
    examples={
        1: [
            {
                "name": "slice-3-gfap",
                "description": "GFAP immunostaining, coronal slice 3",
                "microscopy_rig": "confocal-rig",
                "microscopy_channel": {
                    "name": "green",
                    "excitation_wavelength_in_nm": 488.0,
                    "emission_wavelength_in_nm": 520.0,
                    "indicator": "gfap-af488",
                },
                "planar_imaging_space": {
                    "name": "slice-3-vta",
                    "description": "Coronal slice 3, 40 um",
                    "anatomical_target": "VTA",
                    "illumination_pattern": {
                        "name": "point-scan",
                        "description": "Point-scanning confocal, one optical section",
                    },
                    "fov_center_coordinates": {
                        "anatomical_target": "VTA",
                        "origin": "bregma at the skull surface",
                        "orientation": "RAS",
                        "x_in_mm": 0.5,
                        "y_in_mm": -3.1,
                        "z_in_mm": -4.4,
                    },
                    "pixel_size_in_um": [0.415, 0.415],
                    "dimensions_in_pixels": [512, 512],
                },
            }
        ]
    },
    ndx=NDX_MICROSCOPY,
)
"""The image record. It names the rig and the indicator in the
``microscopy.microscopy_experiment_metadata`` example."""

SCHEMAS = (MICROSCOPE, MICROSCOPY_EXPERIMENT_METADATA, PLANAR_MICROSCOPY_STATIC_IMAGE)
