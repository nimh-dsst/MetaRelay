"""Helpers the schema tests share to build, write, read back, and compare NWB."""

from __future__ import annotations

import math
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest

from metarelay.schemas.ndx import NdxModel, is_metarelay_extension


def new_nwbfile(*extensions: str) -> Any:
    """An empty NWB file, skipping the test when pynwb or one of ``extensions`` is missing.

    Name only the extension packages the test needs, such as
    ``"ndx_ophys_devices"``, so it still runs without the others.
    """
    pynwb = pytest.importorskip("pynwb")
    for extension in extensions:
        pytest.importorskip(extension)
    return pynwb.NWBFile(
        session_description="schema test",
        identifier="schema-test",
        session_start_time=datetime(2026, 1, 1, tzinfo=UTC),
    )


def write_and_read(nwbfile: Any, path: Path) -> Any:
    """Write ``nwbfile`` and return ``(io, file)``: the file read back, still open."""
    import pynwb

    with pynwb.NWBHDF5IO(path, "w") as io:
        io.write(nwbfile)
    io = pynwb.NWBHDF5IO(path, "r")
    return io, io.read()


def assert_valid_nwb(path: Path) -> None:
    """pynwb's validator finds nothing wrong with the file at ``path``."""
    import pynwb

    assert pynwb.validate(path=str(path)) == []


def assert_matches(built: Any, payload: NdxModel) -> None:
    """Every NDX field ``payload`` sets has the same value on the NWB object.

    A value the payload gives through ``ndx_values`` (an unknown titer's NaN,
    say) is compared in place of the field's own, and MetaRelay's own
    fields, which NWB doesn't have, are skipped.
    """
    replaced = payload.ndx_values()
    for field in payload.model_fields_set:
        if is_metarelay_extension(type(payload).model_fields[field]):
            continue
        expected = replaced.get(field, getattr(payload, field))
        actual = getattr(built, field)
        if isinstance(expected, NdxModel):
            assert type(actual).__name__ == expected.ndx_type, field
            assert_matches(actual, expected)
        elif isinstance(expected, tuple):
            assert list(actual) == list(expected), field
        elif isinstance(expected, date):
            assert actual == expected.isoformat(), field
        elif isinstance(expected, float) and math.isnan(expected):
            assert math.isnan(actual), field
        else:
            assert actual == expected, field
