"""The base class for every public MetaRelay model.

Pydantic raises its own ``pydantic.ValidationError``. MetaRelay promises that
callers only ever have to catch ``metarelay`` errors, so every public model
converts pydantic's error into ``metarelay.ValidationError`` here, in one
place, for construction, ``model_validate`` and ``model_validate_json``.

Because the parent model translates, a bad nested value (a bad path inside a
``Receipt`` loaded from JSON, say) is covered too.
"""

from __future__ import annotations

from typing import Any, Self

import pydantic
from pydantic import ConfigDict

from metarelay.core.errors import ErrorDetail, ValidationError

__all__ = [
    "MetaRelayModel",
    "SchemaModel",
    "TranslatesValidationErrors",
    "describe_errors",
    "error_details",
    "translate",
]


def error_details(error: pydantic.ValidationError) -> tuple[ErrorDetail, ...]:
    """Each problem in pydantic's error: where, what, and pydantic's code.

    Without the input values, for the reason ``describe_errors`` gives.
    """
    return tuple(
        ErrorDetail(loc=tuple(detail["loc"]), msg=detail["msg"], type=detail["type"])
        for detail in error.errors(include_input=False, include_url=False, include_context=False)
    )


def describe_errors(error: pydantic.ValidationError, what: str) -> str:
    """Pydantic's error as ``"field: problem; ..."``, without the input values.

    Pydantic's own message includes each bad input, which may be a token or a
    URI with a password in it. ``errors.py`` promises messages never contain
    credentials, so every MetaRelay message about a pydantic error is built
    here.
    """
    return "; ".join(
        f"{'.'.join(str(part) for part in detail['loc']) or what}: {detail['msg']}"
        for detail in error_details(error)
    )


def translate(error: pydantic.ValidationError, what: str) -> ValidationError:
    """Convert pydantic's error into ours.

    A validator that raised our own ``ValidationError`` (a payload that does
    not fit its schema, say) arrives wrapped in pydantic's. Its details are
    kept with their paths prefixed by the field it was raised for, so a bad
    ``Record.payload["record_id"]`` is at ``("payload", "record_id")`` and the
    record's own ``record_id`` at ``("record_id",)``. When it is the only
    problem, its message is surfaced as it is.

    Raise the result ``from None``: the pydantic error would carry the input
    values into tracebacks and logs.
    """
    problems: list[str] = []
    details: list[ErrorDetail] = []
    wrapped: list[ValidationError] = []
    for detail in error.errors(include_input=False, include_url=False):
        loc = tuple(detail["loc"])
        where = ".".join(str(part) for part in loc) or what
        cause = (detail.get("ctx") or {}).get("error")
        if isinstance(cause, ValidationError):
            wrapped.append(cause)
            problems.append(f"{where}: {cause}")
            details.extend(
                ErrorDetail(loc=(*loc, *inner["loc"]), msg=inner["msg"], type=inner["type"])
                for inner in cause.details
            )
            if not cause.details:  # raised by hand: one problem, at the field
                details.append(ErrorDetail(loc=loc, msg=str(cause), type="value_error"))
        else:
            problems.append(f"{where}: {detail['msg']}")
            details.append(ErrorDetail(loc=loc, msg=detail["msg"], type=detail["type"]))
    if len(problems) == 1 and wrapped:
        return ValidationError(str(wrapped[0]), details=details)
    return ValidationError(f"Invalid {what}: {'; '.join(problems)}", details=details)


class TranslatesValidationErrors:
    """Mixin for pydantic models: raise ``metarelay.ValidationError`` instead."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        try:
            super().__init__(*args, **kwargs)
        except pydantic.ValidationError as error:
            raise translate(error, _what(type(self))) from None

    # Tell pydantic this __init__ only wraps errors. Without the marker,
    # pydantic treats it as a custom __init__ and routes model_validate through
    # it, which drops the validation context (and so Record's registry).
    # Pinned by test_a_custom_registry_can_be_passed_in_context.
    __init__.__pydantic_base_init__ = True  # type: ignore[attr-defined]

    @classmethod
    def model_validate(cls, obj: Any, **kwargs: Any) -> Self:
        try:
            return super().model_validate(obj, **kwargs)  # type: ignore[misc]
        except pydantic.ValidationError as error:
            raise translate(error, _what(cls)) from None

    @classmethod
    def model_validate_json(cls, json_data: str | bytes | bytearray, **kwargs: Any) -> Self:
        try:
            return super().model_validate_json(json_data, **kwargs)  # type: ignore[misc]
        except pydantic.ValidationError as error:
            raise translate(error, _what(cls)) from None


def _what(cls: type) -> str:
    return cls.__name__


class MetaRelayModel(TranslatesValidationErrors, pydantic.BaseModel):
    """A frozen model that rejects unknown fields and raises only our errors."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class SchemaModel(MetaRelayModel):
    """The base for payload models: what ``register_schema`` requires, and more.

    Subclass it for a schema's models and the nested models inside them:

    - ``extra="forbid"``: an unknown key is an error, never dropped.
    - frozen, like every MetaRelay model.
    - ``allow_inf_nan=False``: NaN and infinity are refused when the model is
      built, since JSON can't store them.
    - ``use_attribute_docstrings=True``: a docstring under a field becomes its
      description, in the JSON Schema export and the docs.
    - errors are ``metarelay.ValidationError``.

    Plain pydantic models that set ``extra`` work too.
    """

    model_config = ConfigDict(
        extra="forbid", frozen=True, allow_inf_nan=False, use_attribute_docstrings=True
    )
