"""Build the ``ndx-fiber-photometry`` container from a ``fiber_photometry`` record.

Imports ``pynwb`` and ``ndx-fiber-photometry``, so it is imported only when
the builder is loaded (``SchemaDefinition.load_to_nwb``) or imported on
purpose. Install them with ``pip install 'metarelay[nwb]'``.
"""

from __future__ import annotations

from typing import Any

import ndx_fiber_photometry
import ndx_ophys_devices
import pynwb

from metarelay.core.errors import ValidationError
from metarelay.schemas.devices import (
    DichroicMirror,
    ExcitationSource,
    OpticalFiber,
    OpticalFilter,
    Photodetector,
)
from metarelay.schemas.devices.nwb import Reuse, to_ndx
from metarelay.schemas.fiber_photometry import (
    FiberPhotometry,
    FiberPhotometryTable,
    FiberPhotometryTableRow,
)
from metarelay.schemas.ndx import require_ndx_fields

__all__ = ["add_fiber_photometry"]

_DEVICE_COLUMNS = {
    "optical_fiber": OpticalFiber,
    "excitation_source": ExcitationSource,
    "photodetector": Photodetector,
    "dichroic_mirror": DichroicMirror,
    "excitation_filter": OpticalFilter,
    "emission_filter": OpticalFilter,
}
"""Each column that names a device, and the device type it must name.
A subtype (a pulsed source, a band or edge filter) is accepted too."""

_OPTIONAL_COLUMNS = (
    "coordinates",
    "notes",
    "dichroic_mirror",
    "excitation_filter",
    "emission_filter",
)


def add_fiber_photometry(payload: FiberPhotometry, nwbfile: pynwb.NWBFile) -> Any:
    """Add the ``FiberPhotometry`` container to ``nwbfile.lab_meta_data``, and return it.

    The devices the table names must already be in ``nwbfile.devices``: add
    the ``devices.*`` records first. The indicators' injections and vectors
    go in ``fiber_photometry_virus_injections`` and
    ``fiber_photometry_viruses``. An injection or vector that several
    indicators share is built once, as long as every copy of it is the
    same; a different one under the same name raises ``ValidationError``.

    A payload that lacks a field NWB requires, a row that names a device or
    indicator that isn't there, or a name already in ``lab_meta_data``
    raises ``ValidationError``, and leaves the file as it was.
    """
    require_ndx_fields(payload)
    if payload.name in nwbfile.lab_meta_data:
        raise ValidationError(f"The NWB file already has lab metadata named {payload.name!r}.")
    reuse: Reuse = {}
    indicators = {each.name: to_ndx(each, reuse) for each in payload.fiber_photometry_indicators}
    injections = _unique(each.viral_vector_injection for each in indicators.values())
    vectors = _unique(each.viral_vector for each in injections)
    table = _table(payload.fiber_photometry_table, indicators, nwbfile)
    container = ndx_fiber_photometry.FiberPhotometry(
        name=payload.name,
        fiber_photometry_table=table,
        fiber_photometry_indicators=ndx_fiber_photometry.FiberPhotometryIndicators(
            indicators=list(indicators.values())
        ),
        fiber_photometry_viruses=(
            ndx_fiber_photometry.FiberPhotometryViruses(viral_vectors=vectors) if vectors else None
        ),
        fiber_photometry_virus_injections=(
            ndx_fiber_photometry.FiberPhotometryVirusInjections(viral_vector_injections=injections)
            if injections
            else None
        ),
    )
    nwbfile.add_lab_meta_data(container)
    return container


def _table(
    payload: FiberPhotometryTable, indicators: dict[str, Any], nwbfile: pynwb.NWBFile
) -> Any:
    rows = payload.rows or []
    for column in _OPTIONAL_COLUMNS:
        given = [getattr(row, column) is not None for row in rows]
        if any(given) and not all(given):
            raise ValidationError(
                f"NWB needs {column} in every row of the fiber photometry table or in none, "
                f"but only rows {[i for i, set_ in enumerate(given) if set_]} have it."
            )
    table = ndx_fiber_photometry.FiberPhotometryTable(
        name=payload.name, description=payload.description
    )
    for index, row in enumerate(rows):
        table.add_row(**_row(index, row, indicators, nwbfile))
    return table


def _row(
    index: int, row: FiberPhotometryTableRow, indicators: dict[str, Any], nwbfile: pynwb.NWBFile
) -> dict[str, Any]:
    if row.indicator not in indicators:
        raise ValidationError(
            f"Row {index} of the fiber photometry table names indicator {row.indicator!r}, "
            "which is not one of the record's fiber_photometry_indicators."
        )
    values: dict[str, Any] = {
        "location": row.location,
        "excitation_wavelength_in_nm": row.excitation_wavelength_in_nm,
        "emission_wavelength_in_nm": row.emission_wavelength_in_nm,
        "indicator": indicators[row.indicator],
    }
    if row.coordinates is not None:
        values["coordinates"] = list(row.coordinates)
    if row.notes is not None:
        values["notes"] = row.notes
    for column, model in _DEVICE_COLUMNS.items():
        name = getattr(row, column)
        if name is not None:
            values[column] = _device(index, column, name, model, nwbfile)
    return values


def _device(index: int, column: str, name: str, model: type, nwbfile: pynwb.NWBFile) -> Any:
    device = nwbfile.devices.get(name)
    if device is None:
        raise ValidationError(
            f"Row {index} of the fiber photometry table names {column} {name!r}, which is "
            "not in the NWB file's devices. Add its device record first."
        )
    expected = getattr(ndx_ophys_devices, model.ndx_type)
    if not isinstance(device, expected):
        raise ValidationError(
            f"Row {index} of the fiber photometry table names {column} {name!r}, which is "
            f"of type {type(device).__name__}, not {model.ndx_type}."
        )
    return device


def _unique(objects: Any) -> list[Any]:
    """The objects that are not None, each once, in order."""
    found: list[Any] = []
    for each in objects:
        if each is not None and not any(each is seen for seen in found):
            found.append(each)
    return found
