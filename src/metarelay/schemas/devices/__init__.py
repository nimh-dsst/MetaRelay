"""Shared device models, aligned to ``ndx-ophys-devices`` 0.3.1.

Fiber photometry and microscopy both describe their hardware and their
viral constructs with these models, so the two never drift apart. Each model
maps onto the ``ndx-ophys-devices`` type named in its ``ndx_type``, and
names its fields as that type's attributes. A device's ``name`` is the name
of its object in the NWB file.

Every field is optional, so a partly filled record still validates. The
fields ``ndx-ophys-devices`` requires are marked ``x-ndx-required`` in the
JSON Schema; ``missing_ndx_fields`` lists the ones a payload still lacks,
and the NWB builders refuse it until none are missing.

Records and nested models:

- **Records** are the device instances: one physical excitation source,
  photodetector, filter, dichroic mirror, fiber, or lens, with its model
  inside it. A lab keeps these on their own, and NWB stores them on their
  own, in ``NWBFile.devices``. Each has a schema ID ``devices.<type>`` and a
  ``to_nwb`` builder.
- **Nested models** are used only inside other models: the device models
  (``*Model``), ``FiberInsertion`` and ``LensPositioning``, and the
  biology: ``ViralVector``, ``ViralVectorInjection``, ``Indicator``, and
  ``Effector``. NWB keeps the biology inside a modality's own container
  (fiber photometry's, for example), so the modality's records hold them and
  its builders place them. ``metarelay.schemas.devices.nwb.to_ndx`` builds
  them.
"""

from __future__ import annotations

import math
from datetime import date
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, Field, field_validator, model_validator

from metarelay.schemas.definition import NdxTarget, SchemaDefinition
from metarelay.schemas.ndx import (
    NWB_NAME_PATTERN,
    NdxModel,
    metarelay_extension,
    ndx_required,
)

__all__ = [
    "NDX_OPHYS_DEVICES",
    "SCHEMAS",
    "BandOpticalFilter",
    "BandOpticalFilterModel",
    "Device",
    "DeviceModel",
    "DichroicMirror",
    "DichroicMirrorModel",
    "EdgeOpticalFilter",
    "EdgeOpticalFilterModel",
    "Effector",
    "ExcitationSource",
    "ExcitationSourceModel",
    "FiberInsertion",
    "Hemisphere",
    "Indicator",
    "LensPositioning",
    "OpticalFiber",
    "OpticalFiberModel",
    "OpticalFilter",
    "OpticalFilterModel",
    "OpticalLens",
    "OpticalLensModel",
    "Photodetector",
    "PhotodetectorModel",
    "PulsedExcitationSource",
    "ViralVector",
    "ViralVectorInjection",
    "WavelengthRange",
]

NDX_OPHYS_DEVICES = NdxTarget("ndx-ophys-devices", "0.3.1")
"""The extension and version every model here maps onto."""

TO_NWB = "metarelay.schemas.devices.nwb:add_device"

Hemisphere = Literal["left", "right"]
"""The hemispheres NDX allows. Describe a bilateral injection or implant as
two objects, one per hemisphere."""


def _ordered(value: tuple[float, float]) -> tuple[float, float]:
    if value[0] > value[1]:
        raise ValueError("the first wavelength must not be greater than the second")
    return value


WavelengthRange = Annotated[
    tuple[Annotated[float, Field(gt=0)], Annotated[float, Field(gt=0)]],
    AfterValidator(_ordered),
]
"""``[low, high]`` in nanometers: both positive, low first."""

Percent = Annotated[float, Field(ge=0, le=100)]


# -- Bases (NWB core) ---------------------------------------------------------


class DeviceModel(NdxModel):
    """The fields every NWB ``DeviceModel`` has: what kind of device it is."""

    ndx_type = "DeviceModel"

    name: str | None = ndx_required(pattern=NWB_NAME_PATTERN)
    """The model's name in the NWB file, usually its common name, such as "M470F3"."""
    manufacturer: str | None = ndx_required()
    """Manufacturer of the device model."""
    model_number: str | None = None
    """Model, part, or product number."""
    description: str | None = None
    """Free-text description of the model."""


class Device(NdxModel):
    """The fields every NWB ``Device`` has: one physical device.

    NWB's deprecated ``Device.manufacturer``, ``model_number``, and
    ``model_name`` are left out: they belong on the device's ``model``.
    """

    ndx_type = "Device"

    name: str | None = ndx_required(pattern=NWB_NAME_PATTERN)
    """The device's name in the NWB file."""
    description: str | None = None
    """Free-text description of this device."""
    serial_number: str | None = None
    """Serial number of this device."""
    model: DeviceModel | None = None
    """The device's model. NWB stores it once and links each device to it."""

    @field_validator("name")
    @classmethod
    def _not_the_device_models_group(cls, name: str | None) -> str | None:
        if name == "models":
            raise ValueError(
                'a device can\'t be named "models": NWB keeps the device models '
                "under that name, next to the devices"
            )
        return name


# -- Excitation sources ---------------------------------------------------------


class ExcitationSourceModel(DeviceModel):
    """A model of light source, such as an LED or a laser."""

    ndx_type = "ExcitationSourceModel"

    source_type: str | None = ndx_required()
    """Type of source. Suggested values: LED, Gas Laser (e.g., Argon, Krypton),
    Solid-State Laser (e.g., Diode, DPSS)."""
    excitation_mode: str | None = ndx_required()
    """The type of excitation, such as "one-photon", "two-photon",
    "three-photon", or "other"."""
    wavelength_range_in_nm: WavelengthRange | None = None
    """The range of wavelengths the source can produce."""


class ExcitationSource(Device):
    """One light source, and how it was used."""

    ndx_type = "ExcitationSource"

    model: ExcitationSourceModel | None = None
    """The source's model."""
    power_in_W: float | None = Field(default=None, ge=0)
    """Incident power, in watts."""
    intensity_in_W_per_m2: float | None = Field(default=None, ge=0)
    """Intensity of the excitation, in W/m^2."""
    exposure_time_in_s: float | None = Field(default=None, ge=0)
    """Exposure time of the sample, in seconds."""


class PulsedExcitationSource(ExcitationSource):
    """One pulsed light source, such as a pulsed laser."""

    ndx_type = "PulsedExcitationSource"

    pulse_rate_in_Hz: float | None = ndx_required(gt=0)
    """Pulse rate, in hertz."""
    peak_power_in_W: float | None = Field(default=None, ge=0)
    """Incident peak power, in watts."""
    peak_pulse_energy_in_J: float | None = Field(default=None, ge=0)
    """Energy of one pulse, in joules."""


# -- Photodetectors -------------------------------------------------------------


class PhotodetectorModel(DeviceModel):
    """A model of light detector."""

    ndx_type = "PhotodetectorModel"

    detector_type: str | None = ndx_required()
    """Detector technology. Suggested values: CCD, Intensified CCD, PMT,
    Photodiode, CMOS, EBCCD, FTIR."""
    wavelength_range_in_nm: WavelengthRange | None = None
    """The range of wavelengths the detector can detect."""
    gain: float | None = None
    """Gain of the detector."""
    gain_unit: str | None = None
    """Unit of ``gain``."""


class Photodetector(Device):
    """One light detector."""

    ndx_type = "Photodetector"

    model: PhotodetectorModel | None = None
    """The detector's model."""


# -- Dichroic mirrors -----------------------------------------------------------


class DichroicMirrorModel(DeviceModel):
    """A model of dichroic mirror."""

    ndx_type = "DichroicMirrorModel"

    cut_on_wavelength_in_nm: float | None = Field(default=None, gt=0)
    """Wavelength at which the mirror starts to transmit more than it reflects."""
    cut_off_wavelength_in_nm: float | None = Field(default=None, gt=0)
    """Wavelength at which transmission shifts back to reflection."""
    reflection_band_in_nm: WavelengthRange | None = None
    """The range of wavelengths mainly reflected."""
    transmission_band_in_nm: WavelengthRange | None = None
    """The range of wavelengths mainly transmitted."""
    angle_of_incidence_in_degrees: float | None = None
    """Intended angle at which light strikes the mirror, in degrees."""


class DichroicMirror(Device):
    """One dichroic mirror."""

    ndx_type = "DichroicMirror"

    model: DichroicMirrorModel | None = None
    """The mirror's model."""


# -- Optical filters ------------------------------------------------------------


class OpticalFilterModel(DeviceModel):
    """A model of optical filter, described only by its type."""

    ndx_type = "OpticalFilterModel"

    filter_type: str | None = ndx_required()
    """Type of filter, such as "Bandpass", "Bandstop", "Longpass", or "Shortpass"."""


class BandOpticalFilterModel(OpticalFilterModel):
    """A model of bandpass or bandstop filter."""

    ndx_type = "BandOpticalFilterModel"

    center_wavelength_in_nm: float | None = ndx_required(gt=0)
    """Midpoint of the band the filter transmits or blocks, in nanometers."""
    bandwidth_in_nm: float | None = ndx_required(gt=0)
    """Width of the band (full width at half maximum), in nanometers."""


class EdgeOpticalFilterModel(OpticalFilterModel):
    """A model of longpass or shortpass filter."""

    ndx_type = "EdgeOpticalFilterModel"

    cut_wavelength_in_nm: float | None = ndx_required(gt=0)
    """Wavelength at which the filter transmits half its peak, in nanometers."""
    slope_in_percent_cut_wavelength: Percent | None = None
    """Steepness of the edge, as a percentage of the cut wavelength."""
    slope_starting_transmission_in_percent: Percent | None = None
    """Percent transmission where the slope starts, such as 10."""
    slope_ending_transmission_in_percent: Percent | None = None
    """Percent transmission where the slope ends, such as 80."""


class OpticalFilter(Device):
    """One optical filter, described only by its type."""

    ndx_type = "OpticalFilter"

    model: OpticalFilterModel | None = None
    """The filter's model."""


class BandOpticalFilter(OpticalFilter):
    """One bandpass or bandstop filter."""

    ndx_type = "BandOpticalFilter"

    model: BandOpticalFilterModel | None = None
    """The filter's model."""


class EdgeOpticalFilter(OpticalFilter):
    """One longpass or shortpass filter."""

    ndx_type = "EdgeOpticalFilter"

    model: EdgeOpticalFilterModel | None = None
    """The filter's model."""


# -- Optical fibers -------------------------------------------------------------


class OpticalFiberModel(DeviceModel):
    """A model of optical fiber."""

    ndx_type = "OpticalFiberModel"

    numerical_aperture: float | None = ndx_required(gt=0)
    """Numerical aperture, such as 0.39."""
    core_diameter_in_um: float | None = Field(default=None, gt=0)
    """Core diameter, in micrometers."""
    active_length_in_mm: float | None = Field(default=None, gt=0)
    """Active length of a tapered fiber, in millimeters."""
    ferrule_name: str | None = None
    """Product name of the ferrule."""
    ferrule_model: str | None = None
    """Model or product ID of the ferrule."""
    ferrule_diameter_in_mm: float | None = Field(default=None, gt=0)
    """Ferrule diameter, in millimeters, such as 1.25 (LC) or 2.5 (FC)."""


class FiberInsertion(NdxModel):
    """Where and how a fiber was inserted into the brain. NWB names it ``fiber_insertion``."""

    ndx_type = "FiberInsertion"

    insertion_position_ap_in_mm: float | None = None
    """Anteroposterior coordinate of the insertion, in millimeters. + is anterior,
    relative to ``position_reference``."""
    insertion_position_ml_in_mm: float | None = None
    """Mediolateral coordinate of the insertion, in millimeters. + is right,
    relative to ``position_reference``."""
    insertion_position_dv_in_mm: float | None = None
    """Dorsoventral coordinate of the insertion, in millimeters. + is up,
    relative to ``position_reference``. Usually 0, the brain surface."""
    depth_in_mm: float | None = Field(default=None, ge=0)
    """Depth the fiber was driven along its insertion angle, in millimeters."""
    position_reference: str | None = None
    """The origin of the coordinates, such as "(AP, ML, DV) = (0, 0, 0)
    corresponds to bregma at the cortical surface"."""
    hemisphere: Hemisphere | None = None
    """Hemisphere of the target: left (ML < 0) or right (ML > 0)."""
    insertion_angle_yaw_in_deg: float | None = None
    """Yaw at insertion, in degrees (rotation about the dorsoventral axis,
    + turns the nose right). Rotations apply yaw, pitch, roll."""
    insertion_angle_pitch_in_deg: float | None = None
    """Pitch at insertion, in degrees (rotation about the left-right axis,
    + turns the nose up)."""
    insertion_angle_roll_in_deg: float | None = None
    """Roll at insertion, in degrees (rotation about the anteroposterior
    axis, + turns the right side down)."""


class OpticalFiber(Device):
    """One implanted optical fiber, with where it was inserted."""

    ndx_type = "OpticalFiber"

    model: OpticalFiberModel | None = None
    """The fiber's model."""
    fiber_insertion: FiberInsertion | None = ndx_required()
    """Where and how the fiber was inserted. NWB requires it, even if empty."""


# -- Optical lenses -------------------------------------------------------------


class OpticalLensModel(DeviceModel):
    """A model of lens, such as an objective or a GRIN lens."""

    ndx_type = "OpticalLensModel"

    numerical_aperture: float | None = ndx_required(gt=0)
    """Numerical aperture, such as 0.39."""
    magnification: float | None = Field(default=None, gt=0)
    """Magnification as the manufacturer gives it, such as 60 for a 60X lens."""


class LensPositioning(NdxModel):
    """Where a lens sits relative to the brain. NWB names it ``lens_positioning``."""

    ndx_type = "LensPositioning"

    positioning_type: str | None = ndx_required()
    """How the lens is positioned. Suggested values: "inserted" (in brain
    tissue), "surface" (above the brain or a cranial window), "transcranial"
    (above intact skull)."""
    target_position_ap_in_mm: float | None = None
    """Anteroposterior coordinate of the target, in millimeters. + is anterior,
    relative to ``position_reference``."""
    target_position_ml_in_mm: float | None = None
    """Mediolateral coordinate of the target, in millimeters. + is right,
    relative to ``position_reference``."""
    target_position_dv_in_mm: float | None = None
    """Dorsoventral coordinate of the target, in millimeters. + is up,
    relative to ``position_reference``."""
    depth_in_mm: float | None = ndx_required(ge=0)
    """Depth of the lens in brain tissue along its optical axis, in
    millimeters. 0 is the brain surface."""
    working_distance_in_mm: float | None = Field(default=None, ge=0)
    """Distance from the lens front element to the brain or window surface,
    in millimeters."""
    position_reference: str | None = None
    """The origin of the coordinates, such as "(AP, ML, DV) = (0, 0, 0)
    corresponds to bregma at the cortical surface"."""
    hemisphere: Hemisphere | None = None
    """Hemisphere of the target: left (ML < 0) or right (ML > 0)."""
    optical_axis_angle_yaw_in_deg: float | None = None
    """Yaw of the optical axis, in degrees (+ turns the nose right).
    Rotations apply yaw, pitch, roll."""
    optical_axis_angle_pitch_in_deg: float | None = None
    """Pitch of the optical axis, in degrees (+ turns the nose up)."""
    optical_axis_angle_roll_in_deg: float | None = None
    """Roll of the optical axis, in degrees (+ turns the right side down)."""


class OpticalLens(Device):
    """One lens, with where it sits relative to the brain."""

    ndx_type = "OpticalLens"

    model: OpticalLensModel | None = None
    """The lens's model."""
    lens_positioning: LensPositioning | None = None
    """Where the lens sits relative to the brain."""


# -- Viral vectors, indicators, and effectors -----------------------------------


class ViralVector(NdxModel):
    """A viral vector that delivers an indicator or effector.

    A titer that is not known is recorded as a null ``titer_in_vg_per_ml``
    with a ``titer_unknown_reason``. NDX requires a titer, so NWB gets NaN,
    and the reason is added to the description.
    """

    ndx_type = "ViralVector"

    name: str | None = ndx_required(pattern=NWB_NAME_PATTERN)
    """The vector's name in the NWB file."""
    construct_name: str | None = ndx_required()
    """Name of the construct, such as "AAV-EF1a-DIO-hChR2(H134R)-EYFP"."""
    manufacturer: str | None = ndx_required()
    """Manufacturer of the vector."""
    titer_in_vg_per_ml: float | None = ndx_required(gt=0)
    """Titer, in viral genomes per milliliter, such as 1e12. Leave it null
    and give ``titer_unknown_reason`` when the titer is not known."""
    description: str | None = None
    """Free-text description of the vector."""
    titer_unknown_reason: str | None = metarelay_extension(min_length=1)
    """Why the titer is not known. A MetaRelay field, not in NDX: give it only
    with a null titer. NWB gets a NaN titer and this reason in the description."""

    @model_validator(mode="after")
    def _reason_only_without_titer(self) -> ViralVector:
        if self.titer_unknown_reason is not None and self.titer_in_vg_per_ml is not None:
            raise ValueError(
                "titer_unknown_reason is only for an unknown titer: "
                "leave titer_in_vg_per_ml null, or drop the reason"
            )
        return self

    def ndx_fields_given_otherwise(self) -> frozenset[str]:
        if self.titer_unknown_reason is not None:
            return frozenset({"titer_in_vg_per_ml"})  # unknown, with a reason
        return frozenset()

    def ndx_values(self) -> dict[str, Any]:
        if self.titer_unknown_reason is None:
            return {}
        note = f"Viral titer is unknown (NaN vg/mL): {self.titer_unknown_reason}"
        return {
            "titer_in_vg_per_ml": math.nan,
            "description": f"{self.description} {note}" if self.description else note,
        }


class ViralVectorInjection(NdxModel):
    """One injection of a viral vector, into one hemisphere."""

    ndx_type = "ViralVectorInjection"

    name: str | None = ndx_required(pattern=NWB_NAME_PATTERN)
    """The injection's name in the NWB file."""
    location: str | None = ndx_required()
    """Name of the targeted location."""
    hemisphere: Hemisphere | None = ndx_required()
    """Hemisphere of the target. Describe a bilateral injection as two injections."""
    reference: str | None = ndx_required()
    """Reference point of the coordinates, such as "Bregma at the cortical surface"."""
    ap_in_mm: float | None = ndx_required()
    """Anteroposterior coordinate, in millimeters. + is anterior."""
    ml_in_mm: float | None = ndx_required()
    """Mediolateral coordinate, in millimeters. + is right."""
    dv_in_mm: float | None = ndx_required()
    """Dorsoventral coordinate, in millimeters. + is dorsal."""
    volume_in_uL: float | None = ndx_required(gt=0)
    """Injected volume, in microliters, such as 0.45."""
    viral_vector: ViralVector | None = ndx_required()
    """The vector injected."""
    description: str | None = None
    """Free-text description of the injection."""
    pitch_in_deg: float | None = None
    """Pitch of the injection, in degrees (+ turns the nose up)."""
    yaw_in_deg: float | None = None
    """Yaw of the injection, in degrees (+ turns the nose right)."""
    roll_in_deg: float | None = None
    """Roll of the injection, in degrees (+ turns the right side down)."""
    stereotactic_rotation_in_deg: float | None = None
    """Stereotactic rotation, in degrees."""
    stereotactic_tilt_in_deg: float | None = None
    """Stereotactic tilt, in degrees."""
    injection_date: date | None = None
    """Date of the injection. NWB stores it as ISO 8601 text."""


class Indicator(NdxModel):
    """An indicator, such as GCaMP, and the injection that delivered it."""

    ndx_type = "Indicator"

    name: str | None = ndx_required(pattern=NWB_NAME_PATTERN)
    """The indicator's name in the NWB file."""
    label: str | None = ndx_required()
    """The indicator's standard notation, such as "GCaMP6f"."""
    description: str | None = None
    """Free-text description of the indicator."""
    manufacturer: str | None = None
    """Manufacturer of the indicator."""
    viral_vector_injection: ViralVectorInjection | None = None
    """The injection that delivered the indicator, if any."""


class Effector(NdxModel):
    """An effector or opsin, such as ChR2, and the injection that delivered it."""

    ndx_type = "Effector"

    name: str | None = ndx_required(pattern=NWB_NAME_PATTERN)
    """The effector's name in the NWB file."""
    label: str | None = ndx_required()
    """The effector's standard notation, such as "hChR2(H134R)"."""
    description: str | None = None
    """Free-text description of the effector."""
    manufacturer: str | None = None
    """Manufacturer of the effector."""
    viral_vector_injection: ViralVectorInjection | None = None
    """The injection that delivered the effector, if any."""


# -- Records --------------------------------------------------------------------


def _record(schema_id: str, model: type[Device], example: dict[str, object]) -> SchemaDefinition:
    return SchemaDefinition(
        schema_id=f"devices.{schema_id}",
        models={1: model},
        examples={1: [example]},
        ndx=NDX_OPHYS_DEVICES,
        to_nwb=TO_NWB,
    )


_LED_MODEL = {
    "name": "M470F3",
    "manufacturer": "Thorlabs",
    "description": "Fiber-coupled LED",
    "source_type": "LED",
    "excitation_mode": "one-photon",
    "wavelength_range_in_nm": [450.0, 490.0],
}

SCHEMAS = (
    _record(
        "excitation_source",
        ExcitationSource,
        {
            "name": "led-470",
            "serial_number": "LED-0042",
            "power_in_W": 0.0002,
            "model": _LED_MODEL,
        },
    ),
    _record(
        "pulsed_excitation_source",
        PulsedExcitationSource,
        {
            "name": "laser-920",
            "pulse_rate_in_Hz": 80_000_000.0,
            "peak_power_in_W": 1.5,
            "model": {
                "name": "Chameleon Discovery",
                "manufacturer": "Coherent",
                "source_type": "Solid-State Laser",
                "excitation_mode": "two-photon",
                "wavelength_range_in_nm": [660.0, 1320.0],
            },
        },
    ),
    _record(
        "photodetector",
        Photodetector,
        {
            "name": "photodetector-1",
            "serial_number": "PD-7",
            "model": {
                "name": "DFD_FOA_FC",
                "manufacturer": "Doric Lenses",
                "detector_type": "Photodiode",
                "wavelength_range_in_nm": [400.0, 900.0],
                "gain": 1.0,
                "gain_unit": "x",
            },
        },
    ),
    _record(
        "dichroic_mirror",
        DichroicMirror,
        {
            "name": "dichroic-1",
            "model": {
                "name": "DMLP490R",
                "manufacturer": "Thorlabs",
                "cut_on_wavelength_in_nm": 490.0,
                "reflection_band_in_nm": [380.0, 475.0],
                "transmission_band_in_nm": [505.0, 800.0],
                "angle_of_incidence_in_degrees": 45.0,
            },
        },
    ),
    _record(
        "optical_filter",
        OpticalFilter,
        {
            "name": "neutral-filter",
            "model": {"name": "NE10A", "manufacturer": "Thorlabs", "filter_type": "Bandpass"},
        },
    ),
    _record(
        "band_optical_filter",
        BandOpticalFilter,
        {
            "name": "excitation-filter-470",
            "model": {
                "name": "FB470-10",
                "manufacturer": "Thorlabs",
                "filter_type": "Bandpass",
                "center_wavelength_in_nm": 470.0,
                "bandwidth_in_nm": 10.0,
            },
        },
    ),
    _record(
        "edge_optical_filter",
        EdgeOpticalFilter,
        {
            "name": "emission-filter-500",
            "model": {
                "name": "FELH0500",
                "manufacturer": "Thorlabs",
                "filter_type": "Longpass",
                "cut_wavelength_in_nm": 500.0,
                "slope_in_percent_cut_wavelength": 1.0,
                "slope_starting_transmission_in_percent": 10.0,
                "slope_ending_transmission_in_percent": 80.0,
            },
        },
    ),
    _record(
        "optical_fiber",
        OpticalFiber,
        {
            "name": "fiber-vta-left",
            "serial_number": "F-118",
            "model": {
                "name": "MFC_400-430-0.66",
                "manufacturer": "Doric Lenses",
                "numerical_aperture": 0.66,
                "core_diameter_in_um": 400.0,
                "ferrule_name": "MF2.5",
                "ferrule_diameter_in_mm": 2.5,
            },
            "fiber_insertion": {
                "insertion_position_ap_in_mm": -3.1,
                "insertion_position_ml_in_mm": -0.5,
                "insertion_position_dv_in_mm": 0.0,
                "depth_in_mm": 4.2,
                "position_reference": "(AP, ML, DV) = (0, 0, 0) is bregma at the cortical surface",
                "hemisphere": "left",
                "insertion_angle_pitch_in_deg": 0.0,
            },
        },
    ),
    _record(
        "optical_lens",
        OpticalLens,
        {
            "name": "grin-lens-1",
            "model": {
                "name": "ProView 1050-004595",
                "manufacturer": "Inscopix",
                "numerical_aperture": 0.5,
                "magnification": 1.0,
            },
            "lens_positioning": {
                "positioning_type": "inserted",
                "target_position_ap_in_mm": 1.7,
                "target_position_ml_in_mm": 1.0,
                "target_position_dv_in_mm": -4.5,
                "depth_in_mm": 4.4,
                "position_reference": "bregma at the skull surface",
                "hemisphere": "right",
            },
        },
    ),
)
"""One record schema per device instance type, each at version 1."""
