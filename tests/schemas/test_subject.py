"""The subject record: what it accepts and the NWB ``Subject`` it builds."""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from metarelay import ValidationError
from metarelay.schemas.subject import ISO_8601_AGE_PATTERN, SUBJECT, Subject
from tests.schemas.nwb_checks import assert_valid_nwb, new_nwbfile, write_and_read

EXAMPLE = SUBJECT.examples[1][0]


class TestModel:
    def test_every_field_is_optional(self) -> None:
        assert Subject.model_validate({}).subject_id is None

    @pytest.mark.parametrize(
        "age",
        # Durations Chronoxiv accepts, and the ranges NWB allows.
        ["P92D", "P3M", "P1Y2M", "P1.5W", "PT12H", "P1DT2H30M", "P2Y", "P90D/P100D", "P90D/"],
    )
    def test_an_iso_8601_age(self, age: str) -> None:
        assert Subject(age=age).age == age

    @pytest.mark.parametrize(
        "age", ["92 days", "P", "PT", "P1DT", "p92d", "P92", "/P90D", "P90D/P", " P92D"]
    )
    def test_anything_else_is_not_an_age(self, age: str) -> None:
        with pytest.raises(ValidationError, match="age"):
            Subject(age=age)

    def test_the_age_pattern_has_no_lookarounds(self) -> None:
        # JSON Schema validators in other languages must be able to run it.
        assert "(?=" not in ISO_8601_AGE_PATTERN and "(?!" not in ISO_8601_AGE_PATTERN
        assert re.fullmatch(ISO_8601_AGE_PATTERN, "P92D")

    @pytest.mark.parametrize("sex", ["male", "m", ""])
    def test_sex_is_one_dandi_accepts(self, sex: str) -> None:
        with pytest.raises(ValidationError, match="sex"):
            Subject(sex=sex)

    def test_age_reference_is_birth_or_gestational(self) -> None:
        assert Subject(age__reference="gestational").age__reference == "gestational"
        with pytest.raises(ValidationError, match="age__reference"):
            Subject(age__reference="weaning")

    def test_weight_is_positive(self) -> None:
        with pytest.raises(ValidationError, match="weight"):
            Subject(weight=0)


@pytest.fixture
def nwbfile() -> Any:
    return new_nwbfile()


def test_builds_a_valid_subject_that_reads_back_the_same(nwbfile: Any, tmp_path: Path) -> None:
    payload = Subject.model_validate(EXAMPLE)
    SUBJECT.load_to_nwb()(payload, nwbfile)
    path = tmp_path / "subject.nwb"
    io, read = write_and_read(nwbfile, path)
    try:
        subject = read.subject
        for field in ("subject_id", "species", "strain", "genotype", "sex", "age", "description"):
            assert getattr(subject, field) == getattr(payload, field), field
        assert subject.weight == "0.025 kg"
        assert subject.date_of_birth.date() == date(2024, 10, 1)
    finally:
        io.close()
    assert_valid_nwb(path)


class TestAddSubject:
    def test_date_of_birth_is_midnight_in_the_session_time_zone(self, nwbfile: Any) -> None:
        import pynwb

        from metarelay.schemas.subject.nwb import add_subject

        eastern = timezone(timedelta(hours=-5))
        nwbfile = pynwb.NWBFile(
            session_description="eastern session",
            identifier="eastern",
            session_start_time=datetime(2026, 1, 1, 9, tzinfo=eastern),
        )
        subject = add_subject(Subject(date_of_birth=date(2024, 10, 1)), nwbfile)
        assert subject.date_of_birth == datetime(2024, 10, 1, tzinfo=eastern)

    def test_unset_fields_are_left_to_nwb(self, nwbfile: Any) -> None:
        from metarelay.schemas.subject.nwb import add_subject

        subject = add_subject(Subject(subject_id="M1"), nwbfile)
        assert subject.species is None
        assert subject.age__reference == "birth"  # NWB's own default

    def test_a_file_that_has_a_subject_is_refused(self, nwbfile: Any) -> None:
        from metarelay.schemas.subject.nwb import add_subject

        add_subject(Subject(subject_id="M1"), nwbfile)
        with pytest.raises(ValidationError, match="already has a subject"):
            add_subject(Subject(subject_id="M2"), nwbfile)
        assert nwbfile.subject.subject_id == "M1"
