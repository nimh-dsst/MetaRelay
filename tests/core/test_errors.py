import pydantic
import pytest

import metarelay
from metarelay.core import errors

ALL_ERRORS = [
    errors.ConfigurationError,
    errors.AuthenticationError,
    errors.BackendUnavailableError,
    errors.NotFoundError,
    errors.ConflictError,
    errors.ValidationError,
    errors.PermissionDeniedError,
]


def test_every_error_shares_one_base_and_none_overlap() -> None:
    assert len(set(ALL_ERRORS)) == len(ALL_ERRORS)
    for error_class in ALL_ERRORS:
        assert issubclass(error_class, errors.MetaRelayError), error_class
        others = [other for other in ALL_ERRORS if other is not error_class]
        assert not any(issubclass(error_class, other) for other in others), error_class


def test_every_error_is_exported_from_the_package() -> None:
    for error_class in [*ALL_ERRORS, errors.MetaRelayError]:
        assert getattr(metarelay, error_class.__name__) is error_class, error_class


def test_validation_error_is_also_a_value_error() -> None:
    assert issubclass(errors.ValidationError, ValueError)


SECRET = "hunter2-not-for-logs"


class _Probe(metarelay.SchemaModel):
    count: int
    label: str = pydantic.Field(pattern=r"^[a-z]+$")


class _Rig(metarelay.SchemaModel):
    probe: _Probe
    band: tuple[float, float]


def test_a_model_error_lists_each_problem_without_its_input() -> None:
    with pytest.raises(errors.ValidationError) as caught:
        _Rig.model_validate({"probe": {"count": SECRET, "label": SECRET}, "band": [1, SECRET]})
    details = caught.value.details
    assert [(detail["loc"], detail["type"]) for detail in details] == [
        (("probe", "count"), "int_parsing"),
        (("probe", "label"), "string_pattern_mismatch"),
        (("band", 1), "float_parsing"),
    ]
    assert all(set(detail) == {"loc", "msg", "type"} for detail in details)
    # The message and the details describe the same problems.
    assert all(detail["msg"] in str(caught.value) for detail in details)
    # Neither carries the bad input, which may be a credential.
    assert SECRET not in repr(details)
    assert SECRET not in str(caught.value)


def test_a_validation_error_raised_by_hand_has_no_details() -> None:
    assert errors.ValidationError("Bad name.").details == ()
    assert str(errors.ValidationError("Bad name.")) == "Bad name."
