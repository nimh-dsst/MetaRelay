"""The fiber_photometry_nwb example, run as its docstring shows."""

from pathlib import Path

import pytest

pytest.importorskip("pynwb")
pytest.importorskip("ndx_ophys_devices")
pytest.importorskip("ndx_fiber_photometry")


def test_builds_a_valid_nwb_file(run_module) -> None:
    result = run_module("examples.fiber_photometry_nwb")
    assert result.returncode == 0, result.stderr
    assert result.stdout == (
        "Wrote 9 devices and fiber_photometry to fiber_photometry.nwb\npynwb found no problems.\n"
    )


def test_the_file_holds_every_record(tmp_path: Path) -> None:
    import pynwb

    from examples.fiber_photometry_nwb import example_records, write_example_file

    path = tmp_path / "out.nwb"
    assert write_example_file(path) == []
    devices, fiber_photometry, subject = example_records()
    with pynwb.NWBHDF5IO(path, "r") as io:
        read = io.read()
        assert sorted(read.devices) == sorted(device.name for device in devices)
        assert fiber_photometry.name in read.lab_meta_data
        assert read.subject.subject_id == subject.subject_id
