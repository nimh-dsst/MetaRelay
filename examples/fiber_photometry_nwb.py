"""Build a fiber-photometry NWB file from MetaRelay's device, fiber-photometry, and subject records.

Uses the example payloads of MetaRelay's own schemas: every ``devices.*``
record, the ``fiber_photometry.fiber_photometry`` record, and the
``nwb.subject`` record. Writes the file to a temporary folder, or to the path
given, and checks it with pynwb's validator. Needs ``metarelay[nwb]``. From
the repository root::

    python -m examples.fiber_photometry_nwb [output.nwb]
"""

from __future__ import annotations

import sys
import tempfile
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from metarelay.schemas import builtin_definitions
from metarelay.schemas.devices import Device
from metarelay.schemas.fiber_photometry import FIBER_PHOTOMETRY, FiberPhotometry
from metarelay.schemas.subject import SUBJECT, Subject


def build_nwb(
    devices: Sequence[Device], fiber_photometry: FiberPhotometry, subject: Subject, nwbfile: Any
) -> None:
    """Add the records to ``nwbfile``, a ``pynwb.NWBFile``: devices first."""
    # [docs:build]
    from metarelay.schemas.devices.nwb import add_device
    from metarelay.schemas.fiber_photometry.nwb import add_fiber_photometry
    from metarelay.schemas.subject.nwb import add_subject

    for device in devices:  # payloads of devices.* records
        add_device(device, nwbfile)
    # The fiber-photometry builder finds the devices its rows name in nwbfile.devices.
    add_fiber_photometry(fiber_photometry, nwbfile)
    add_subject(subject, nwbfile)
    # [/docs:build]


def example_records() -> tuple[list[Device], FiberPhotometry, Subject]:
    """The example payload of every device schema, the fiber-photometry record, and the subject."""
    devices = [
        definition.model.model_validate(definition.examples[1][0])
        for definition in builtin_definitions(("metarelay.schemas.devices",))
    ]
    fiber_photometry = FiberPhotometry.model_validate(FIBER_PHOTOMETRY.examples[1][0])
    subject = Subject.model_validate(SUBJECT.examples[1][0])
    return devices, fiber_photometry, subject


def write_example_file(path: Path) -> list[Any]:
    """Build the file from the example records, write it to ``path``, and validate it.

    Returns what pynwb's validator found: an empty list for a valid file.
    """
    import pynwb

    nwbfile = pynwb.NWBFile(
        session_description="MetaRelay fiber photometry example",
        identifier="metarelay-fiber-photometry-example",
        session_start_time=datetime(2026, 3, 16, 9, 0, tzinfo=UTC),
    )
    build_nwb(*example_records(), nwbfile)
    with pynwb.NWBHDF5IO(path, "w") as io:
        io.write(nwbfile)
    return list(pynwb.validate(path=str(path)))


def main(argv: Sequence[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else list(argv)
    with tempfile.TemporaryDirectory() as folder:
        path = Path(args[0]) if args else Path(folder) / "fiber_photometry.nwb"
        problems = write_example_file(path)
        devices, fiber_photometry, _ = example_records()
        print(f"Wrote {len(devices)} devices and {fiber_photometry.name} to {path.name}")
        if problems:
            print(f"pynwb found {len(problems)} problems:", *problems, sep="\n")
            return 1
        print("pynwb found no problems.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
