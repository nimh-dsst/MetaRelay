"""Build the ``ndx-fiber-photometry`` container from a ``fiber_photometry`` record.

Imports ``pynwb`` and ``ndx-fiber-photometry``, so it is imported only when
the builder is loaded (``SchemaDefinition.load_to_nwb``) or imported on
purpose. Install them with ``pip install 'metarelay[nwb]'``.
"""

from __future__ import annotations

from typing import Any, NoReturn

import ndx_fiber_photometry
import ndx_ophys_devices
import pynwb

from metarelay.core.errors import ErrorDetail, ValidationError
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


def add_fiber_photometry(payload: FiberPhotometry, nwbfile: pynwb.NWBFile) -> Any:
    """Add the ``FiberPhotometry`` container to ``nwbfile.lab_meta_data``, and return it.

    The devices the table names must already be in ``nwbfile.devices``: add
    the ``devices.*`` records first. A commanded voltage series a row names
    must already be in ``nwbfile.acquisition``: add it first, since it is
    recorded data, not a record. The indicators' injections and vectors
    go in ``fiber_photometry_virus_injections`` and
    ``fiber_photometry_viruses``. An injection or vector that several
    indicators share is built once, as long as every copy of it is the
    same; a different one under the same name raises ``ValidationError``.

    A payload that lacks a field NWB requires, a row that names a device or
    a commanded voltage series that isn't in the file or is of the wrong
    type, or a name already in
    ``lab_meta_data`` raises ``ValidationError``, and leaves the file as it
    was. The model itself refuses a row that names an indicator the record
    doesn't have, or optional columns set in some rows but not others.
    """
    require_ndx_fields(payload)
    if payload.name in nwbfile.lab_meta_data:
        message = f"The NWB file already has lab metadata named {payload.name!r}."
        raise ValidationError(
            message, details=[ErrorDetail(loc=("name",), msg=message, type="nwb_name_taken")]
        )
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
    # The model has checked that each row's indicator is in ``indicators``
    # and that the optional columns are in every row or none.
    table = ndx_fiber_photometry.FiberPhotometryTable(
        name=payload.name, description=payload.description
    )
    for index, row in enumerate(payload.rows or []):
        table.add_row(**_row(index, row, indicators, nwbfile))
    return table


def _row(
    index: int, row: FiberPhotometryTableRow, indicators: dict[str, Any], nwbfile: pynwb.NWBFile
) -> dict[str, Any]:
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
    if row.commanded_voltage_series is not None:
        values["commanded_voltage_series"] = _commanded_voltage_series(
            index, row.commanded_voltage_series, nwbfile
        )
    return values


def _device(index: int, column: str, name: str, model: type, nwbfile: pynwb.NWBFile) -> Any:
    device = nwbfile.devices.get(name)
    if device is None:
        _refuse_row(
            index,
            column,
            f"names {column} {name!r}, which is not in the NWB file's devices. "
            "Add its device record first.",
            "nwb_device_missing",
        )
    expected = getattr(ndx_ophys_devices, model.ndx_type)
    if not isinstance(device, expected):
        _refuse_row(
            index,
            column,
            f"names {column} {name!r}, which is of type {type(device).__name__}, "
            f"not {model.ndx_type}.",
            "nwb_device_type",
        )
    return device


def _commanded_voltage_series(index: int, name: str, nwbfile: pynwb.NWBFile) -> Any:
    column = "commanded_voltage_series"
    series = nwbfile.acquisition.get(name)
    if series is None:
        _refuse_row(
            index,
            column,
            f"names {column} {name!r}, which is not in the NWB file's acquisition. "
            "Add the series first.",
            "nwb_series_missing",
        )
    if not isinstance(series, ndx_fiber_photometry.CommandedVoltageSeries):
        _refuse_row(
            index,
            column,
            f"names {column} {name!r}, which is of type {type(series).__name__}, "
            "not CommandedVoltageSeries.",
            "nwb_series_type",
        )
    return series


def _refuse_row(index: int, column: str, problem: str, kind: str) -> NoReturn:
    """Raise ``ValidationError`` for one cell of the table, with its loc."""
    message = f"Row {index} of the fiber photometry table {problem}"
    loc = ("fiber_photometry_table", "rows", index, column)
    raise ValidationError(message, details=[ErrorDetail(loc=loc, msg=message, type=kind)])


def _unique(objects: Any) -> list[Any]:
    """The objects that are not None, each once, in order."""
    found: list[Any] = []
    for each in objects:
        if each is not None and not any(each is seen for seen in found):
            found.append(each)
    return found
