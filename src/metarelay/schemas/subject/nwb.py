"""Build the NWB ``Subject`` from a ``subject`` record.

Imports ``pynwb``, so it is imported only when the builder is loaded
(``SchemaDefinition.load_to_nwb``) or imported on purpose. Install it with
``pip install 'metarelay[nwb]'``.
"""

from __future__ import annotations

from datetime import datetime, time
from typing import Any

import pynwb

from metarelay.core.errors import ValidationError
from metarelay.schemas.subject import Subject

__all__ = ["add_subject"]


def add_subject(payload: Subject, nwbfile: pynwb.NWBFile) -> pynwb.file.Subject:
    """Set ``nwbfile.subject`` from ``payload``, and return it.

    ``date_of_birth`` becomes midnight in the time zone of the file's
    ``session_start_time``. A file that already has a subject raises
    ``ValidationError``.
    """
    if nwbfile.subject is not None:
        raise ValidationError("The NWB file already has a subject.")
    kwargs: dict[str, Any] = {
        field: getattr(payload, field)
        for field in type(payload).model_fields
        if getattr(payload, field) is not None
    }
    if payload.date_of_birth is not None:
        zone = nwbfile.session_start_time.tzinfo
        kwargs["date_of_birth"] = datetime.combine(payload.date_of_birth, time.min, tzinfo=zone)
    subject = pynwb.file.Subject(**kwargs)
    nwbfile.subject = subject
    return subject
