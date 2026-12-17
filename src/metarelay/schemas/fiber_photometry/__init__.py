"""Fiber-photometry models, aligned to ``ndx-fiber-photometry`` 0.2.4.

``ndx-fiber-photometry`` defines no devices or biology of its own: it uses
``ndx-ophys-devices``. So do these models. The hardware (fibers with their
insertion, excitation sources, photodetectors, filters, dichroic mirrors)
is the ``devices.*`` records of ``metarelay.schemas.devices``, and the
biology (indicators, viral vectors, injections) is that module's nested
models. This module adds what ``ndx-fiber-photometry`` itself defines: the
``FiberPhotometry`` container, which NWB keeps in ``NWBFile.lab_meta_data``,
with its ``FiberPhotometryTable`` and its indicators.

Records and nested models:

- **Record**: ``FiberPhotometry``, schema ID
  ``fiber_photometry.fiber_photometry``. A lab keeps it for a subject or a
  session, and NWB stores it on its own. It holds the table and the
  indicators, with each indicator's injection and vector inside it.
- **Nested**: ``FiberPhotometryTable`` and its rows
  (``FiberPhotometryTableRow``). A row names its devices by their NWB
  names, since each device is a record of its own, and names its indicator,
  one of the record's ``fiber_photometry_indicators``.

Two parts of ``ndx-fiber-photometry`` are left out: the response series and
the commanded voltage series are recorded data, not metadata, so there are
no models for them. A row can still name its commanded voltage series
(``commanded_voltage_series``), which the builder finds in
``NWBFile.acquisition``.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import Field, field_validator, model_validator

from metarelay.core.errors import ErrorDetail, ValidationError
from metarelay.schemas.definition import NdxTarget, SchemaDefinition
from metarelay.schemas.devices import Indicator
from metarelay.schemas.ndx import NWB_NAME_PATTERN, NdxModel, missing_ndx_fields, ndx_required

__all__ = [
    "FIBER_PHOTOMETRY",
    "NDX_FIBER_PHOTOMETRY",
    "SCHEMAS",
    "FiberPhotometry",
    "FiberPhotometryTable",
    "FiberPhotometryTableRow",
]

NDX_FIBER_PHOTOMETRY = NdxTarget("ndx-fiber-photometry", "0.2.4")
"""The extension and version the models here map onto."""

DeviceName = Annotated[str, Field(pattern=NWB_NAME_PATTERN)]
SeriesName = Annotated[str, Field(pattern=NWB_NAME_PATTERN)]

OPTIONAL_COLUMNS = (
    "coordinates",
    "notes",
    "dichroic_mirror",
    "excitation_filter",
    "emission_filter",
    "commanded_voltage_series",
)
"""The table's optional columns. NWB needs each in every row or in none."""

_CONTAINER_GROUPS = frozenset(
    {
        "fiber_photometry_indicators",
        "fiber_photometry_viruses",
        "fiber_photometry_virus_injections",
    }
)
"""The fixed names of the groups the ``FiberPhotometry`` container holds
next to its table."""


class FiberPhotometryTableRow(NdxModel):
    """One row of the ``FiberPhotometryTable``: one fiber and one light path.

    The fields are the table's columns. A row names each device by its name
    in the NWB file; the builder finds it in ``NWBFile.devices``, so add the
    device records first. A row names its commanded voltage series the same
    way; the builder finds it in ``NWBFile.acquisition``. NWB needs every
    row to set the same optional columns: set a filter, a dichroic mirror,
    a commanded voltage series, ``coordinates``, or ``notes`` in all rows or
    in none.
    """

    # Not ndx_type: a row is not an NWB object of its own. Its JSON Schema
    # says "x-ndx-row-of" instead of "x-ndx-type".
    ndx_row_of = "FiberPhotometryTable"

    location: str | None = ndx_required()
    """Where the fiber is, such as "VTA"."""
    coordinates: tuple[float, float, float] | None = None
    """Coordinates of the fiber within a multi-fiber array, in millimeters.
    Leave it out for a single fiber."""
    excitation_wavelength_in_nm: float | None = ndx_required(gt=0)
    """Wavelength of the excitation light, in nanometers, such as 470."""
    emission_wavelength_in_nm: float | None = ndx_required(gt=0)
    """Wavelength of the emitted light, in nanometers, such as 520."""
    indicator: DeviceName | None = ndx_required()
    """Name of the indicator, one of the record's ``fiber_photometry_indicators``."""
    optical_fiber: DeviceName | None = ndx_required()
    """Name of the optical fiber (an ``OpticalFiber`` device)."""
    excitation_source: DeviceName | None = ndx_required()
    """Name of the excitation source (an ``ExcitationSource`` device, or a pulsed one)."""
    photodetector: DeviceName | None = ndx_required()
    """Name of the photodetector (a ``Photodetector`` device)."""
    dichroic_mirror: DeviceName | None = None
    """Name of the dichroic mirror (a ``DichroicMirror`` device)."""
    excitation_filter: DeviceName | None = None
    """Name of the excitation filter (an ``OpticalFilter`` device, band or edge)."""
    emission_filter: DeviceName | None = None
    """Name of the emission filter (an ``OpticalFilter`` device, band or edge)."""
    commanded_voltage_series: SeriesName | None = None
    """Name of the ``CommandedVoltageSeries`` that drove the excitation source
    on this path, in ``NWBFile.acquisition``. The series is recorded data, so
    the record names it and the app that recorded it adds it to the file."""
    notes: str | None = None
    """Free-text notes about this fiber and path."""


class FiberPhotometryTable(NdxModel):
    """The ``FiberPhotometryTable``: one row per fiber and light path."""

    ndx_type = "FiberPhotometryTable"

    name: str | None = ndx_required(pattern=NWB_NAME_PATTERN)
    """The table's name in the NWB file, usually "fiber_photometry_table"."""
    description: str | None = ndx_required()
    """What the table describes, such as "Fiber photometry setup for session 3"."""
    rows: list[FiberPhotometryTableRow] | None = ndx_required()
    """The rows, in order. A row's index is its row number in NWB. NWB needs
    at least one."""

    @field_validator("name")
    @classmethod
    def _not_a_container_group(cls, name: str | None) -> str | None:
        if name in _CONTAINER_GROUPS:
            raise ValueError(
                f"the table can't be named {name!r}: the FiberPhotometry container "
                "keeps that name for a group of its own"
            )
        return name

    @model_validator(mode="after")
    def _optional_columns_in_every_row_or_none(self) -> FiberPhotometryTable:
        # Only rows NWB could build are compared, so a row can be saved while
        # it is still being filled in. Once none is missing a field, every
        # row has been compared.
        complete = [
            (index, row) for index, row in enumerate(self.rows or ()) if not missing_ndx_fields(row)
        ]
        details: list[ErrorDetail] = []
        problems: list[str] = []
        for column in OPTIONAL_COLUMNS:
            given = [index for index, row in complete if getattr(row, column) is not None]
            lacking = [index for index, row in complete if getattr(row, column) is None]
            if given and lacking:
                problem = (
                    f"NWB needs {column} in every row of the fiber photometry table or in "
                    f"none, but only rows {given} have it"
                )
                problems.append(problem)
                details.extend(
                    ErrorDetail(loc=("rows", index, column), msg=problem, type="ndx_column")
                    for index in lacking
                )
        if details:
            raise ValidationError("; ".join(problems) + ".", details=details)
        return self


class FiberPhotometry(NdxModel):
    """Everything ``ndx-fiber-photometry`` keeps about a recording's setup.

    ``fiber_photometry_indicators`` holds the indicators themselves, where
    NWB wraps them in a ``FiberPhotometryIndicators`` container. NWB's
    ``fiber_photometry_viruses`` and ``fiber_photometry_virus_injections``
    are not fields: the builder fills them with the injections and vectors
    the indicators link to, each built once however many indicators share
    it.
    """

    ndx_type = "FiberPhotometry"

    name: str | None = ndx_required(pattern=NWB_NAME_PATTERN)
    """The container's name in ``NWBFile.lab_meta_data``, usually "fiber_photometry"."""
    fiber_photometry_table: FiberPhotometryTable | None = ndx_required()
    """The table of fibers and light paths."""
    fiber_photometry_indicators: list[Indicator] | None = ndx_required()
    """The indicators, each with the injection that delivered it, if any.
    NWB needs at least one."""

    @model_validator(mode="after")
    def _indicator_names_are_unique(self) -> FiberPhotometry:
        names = [each.name for each in self.fiber_photometry_indicators or () if each.name]
        repeated = sorted({name for name in names if names.count(name) > 1})
        if repeated:
            raise ValueError(f"indicator names must be unique, but {repeated} repeat")
        return self

    @model_validator(mode="after")
    def _rows_name_the_record_s_indicators(self) -> FiberPhotometry:
        # Checked only once both sides are given (every indicator named), so a
        # partly filled record saves.
        names = {each.name for each in self.fiber_photometry_indicators or ()}
        if not names or None in names or self.fiber_photometry_table is None:
            return self
        details = [
            ErrorDetail(
                loc=("fiber_photometry_table", "rows", index, "indicator"),
                msg=(
                    f"Row {index} of the fiber photometry table names indicator "
                    f"{row.indicator!r}, which is not one of the record's "
                    "fiber_photometry_indicators."
                ),
                type="ndx_reference",
            )
            for index, row in enumerate(self.fiber_photometry_table.rows or ())
            if row.indicator is not None and row.indicator not in names
        ]
        if details:
            raise ValidationError(" ".join(detail["msg"] for detail in details), details=details)
        return self


FIBER_PHOTOMETRY = SchemaDefinition(
    schema_id="fiber_photometry.fiber_photometry",
    models={1: FiberPhotometry},
    examples={
        1: [
            {
                "name": "fiber_photometry",
                "fiber_photometry_table": {
                    "name": "fiber_photometry_table",
                    "description": "Fiber photometry setup for M1.",
                    "rows": [
                        {
                            "location": "VTA",
                            "excitation_wavelength_in_nm": 470.0,
                            "emission_wavelength_in_nm": 520.0,
                            "indicator": "gcamp",
                            "optical_fiber": "fiber-vta-left",
                            "excitation_source": "led-470",
                            "photodetector": "photodetector-1",
                            "dichroic_mirror": "dichroic-1",
                            "excitation_filter": "excitation-filter-470",
                            "emission_filter": "emission-filter-500",
                        }
                    ],
                },
                "fiber_photometry_indicators": [
                    {
                        "name": "gcamp",
                        "label": "GCaMP6f",
                        "manufacturer": "Addgene",
                        "viral_vector_injection": {
                            "name": "injection-vta-left",
                            "location": "VTA",
                            "hemisphere": "left",
                            "reference": "Bregma at the cortical surface",
                            "ap_in_mm": -3.1,
                            "ml_in_mm": -0.5,
                            "dv_in_mm": -4.4,
                            "volume_in_uL": 0.45,
                            "injection_date": "2026-03-02",
                            "viral_vector": {
                                "name": "aav-gcamp",
                                "construct_name": "AAV1-Syn-GCaMP6f",
                                "manufacturer": "Addgene",
                                "titer_in_vg_per_ml": 1e13,
                            },
                        },
                    }
                ],
            }
        ]
    },
    ndx=NDX_FIBER_PHOTOMETRY,
    to_nwb="metarelay.schemas.fiber_photometry.nwb:add_fiber_photometry",
)
"""The fiber-photometry record. Its example names the devices in the
``devices.*`` examples, so the two build one NWB file together."""

SCHEMAS = (FIBER_PHOTOMETRY,)
