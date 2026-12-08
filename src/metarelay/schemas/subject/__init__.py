"""The NWB subject: the animal a session recorded from.

Every modality describes its subject the same way, so the model lives here
rather than in a modality's module. It mirrors ``pynwb.file.Subject`` (NWB
core), field for field. NWB requires none of these fields, so the builder
accepts any payload, but archives such as DANDI expect ``subject_id``,
``species``, ``sex``, and ``age`` or ``date_of_birth``.

The subject is a **record**, schema ID ``nwb.subject``: a lab keeps it on its
own, and NWB stores it on its own, as ``NWBFile.subject``. Its ``to_nwb``
builder is ``metarelay.schemas.subject.nwb.add_subject``.
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import Field

from metarelay.schemas.definition import SchemaDefinition
from metarelay.schemas.ndx import NdxModel

__all__ = ["ISO_8601_AGE_PATTERN", "SCHEMAS", "SUBJECT", "Subject"]


def _one_or_more(*parts: str) -> str:
    """A pattern for one or more of ``parts``, in order, without lookarounds.

    JSON Schema validators and pydantic's regex engine both accept it.
    """
    starts = (
        "".join([parts[i], *(f"(?:{later})?" for later in parts[i + 1 :])])
        for i in range(len(parts))
    )
    return "(?:" + "|".join(starts) + ")"


_NUMBER = r"\d+(?:\.\d+)?"
_DATE_PART = _one_or_more(*(f"{_NUMBER}{unit}" for unit in "YMWD"))
_TIME_PART = "T" + _one_or_more(*(f"{_NUMBER}{unit}" for unit in "HMS"))
_DURATION = f"P(?:{_DATE_PART}(?:{_TIME_PART})?|{_TIME_PART})"

ISO_8601_AGE_PATTERN = f"^{_DURATION}(?:/(?:{_DURATION})?)?$"
"""What ``Subject.age`` accepts: an ISO 8601 duration such as ``P90D`` or
``P1Y2M``, or a range of them as NWB allows, such as ``P90D/P100D``, or
``P90D/`` for "at least 90 days". A duration needs at least one number, and
a ``T`` needs a time after it."""


class Subject(NdxModel):
    """The subject of a session, as NWB core's ``Subject``.

    NWB stores it under the fixed name ``subject``, so it has no ``name``.
    """

    ndx_type = "Subject"

    subject_id: str | None = None
    """The lab's ID for the subject, such as "M1"."""
    species: str | None = None
    """Species, as a Latin binomial such as "Mus musculus", or an NCBI
    Taxonomy link."""
    strain: str | None = None
    """Strain of the subject, such as "C57BL/6J"."""
    genotype: str | None = None
    """Genetic strain. With a transgene, include it, such as "Sst-IRES-Cre"."""
    sex: Literal["M", "F", "U", "O"] | None = None
    """Sex: "M" (male), "F" (female), "U" (unknown), or "O" (other). NWB
    allows any text; these are the values DANDI accepts."""
    age: str | None = Field(default=None, pattern=ISO_8601_AGE_PATTERN)
    """Age at the session, as an ISO 8601 duration such as "P90D", or a
    range such as "P90D/P100D"."""
    age__reference: Literal["birth", "gestational"] | None = None
    """What ``age`` counts from. NWB assumes "birth" when it is left out."""
    date_of_birth: date | None = None
    """Date of birth. NWB stores a date and time, so the builder writes
    midnight in the session's time zone."""
    weight: float | None = Field(default=None, gt=0)
    """Weight at the session, in kilograms. NWB stores it as text, "<weight> kg"."""
    description: str | None = None
    """Free-text description of the subject, such as where it came from."""


SUBJECT = SchemaDefinition(
    schema_id="nwb.subject",
    models={1: Subject},
    examples={
        1: [
            {
                "subject_id": "M1",
                "species": "Mus musculus",
                "strain": "C57BL/6J",
                "genotype": "DAT-IRES-Cre",
                "sex": "M",
                "age": "P92D",
                "date_of_birth": "2024-10-01",
                "weight": 0.025,
                "description": "Single-housed after surgery.",
            }
        ]
    },
    to_nwb="metarelay.schemas.subject.nwb:add_subject",
)
"""The subject record."""

SCHEMAS = (SUBJECT,)
