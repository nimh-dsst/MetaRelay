"""The MetaRelay error hierarchy.

Every backend translates its native exceptions (``labapi`` errors, HTTP
errors, ``OSError``) into one of these classes, so callers handle failures the
same way for every destination::

    try:
        session.write_record(path, record)
    except ConflictError:
        ...  # ask the user whether to keep the remote copy or overwrite it
    except MetaRelayError:
        ...  # anything else MetaRelay raised

Messages are shown to users. Never put a request URL, token, or other
credential in a message: ``labapi`` signs requests in the query string, so
``str()`` of a native HTTP error can leak secrets. Chain the native error
(``raise ... from error``) only when it can't hold secrets: a chained
``__cause__`` is printed in tracebacks and logs. Otherwise use ``from None``.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, TypedDict

if TYPE_CHECKING:
    from metarelay.core.preview import PreviewDiff

__all__ = [
    "AuthenticationError",
    "BackendUnavailableError",
    "ConfigurationError",
    "ConflictError",
    "DuplicateNameWarning",
    "ErrorDetail",
    "MetaRelayError",
    "NotFoundError",
    "PermissionDeniedError",
    "ValidationError",
]


class MetaRelayError(Exception):
    """Base class for every error MetaRelay raises on purpose."""


class ConfigurationError(MetaRelayError):
    """The destination, config object, or installed extras are wrong.

    Examples: an unknown URI scheme, a missing required setting, or a backend
    whose extra is not installed.
    """


class AuthenticationError(MetaRelayError):
    """The destination rejected the credentials, or the login did not finish."""


class BackendUnavailableError(MetaRelayError):
    """The destination could not be reached or returned a server error.

    Usually temporary: a network failure, a timeout, or a 5xx response. Also
    raised for an error the destination reports that MetaRelay can't classify
    more precisely.
    """


class NotFoundError(MetaRelayError):
    """A container, record, or file does not exist at the destination."""


class ConflictError(MetaRelayError):
    """A write would overwrite changes MetaRelay did not make.

    Raised when the remote record changed since the last receipt, when a
    different record already uses the same ID, or when ``create`` mode finds an
    existing record.

    Also raised, by reads as well as writes, when a name at the destination is
    ambiguous (two LabArchives folders with the same name, for example), since
    MetaRelay can't tell which one is meant. The message says how to name the
    one you mean, such as LabArchives' ``<name> (id <ID>)``.

    When the conflict is a direct edit to the readable preview (D7),
    ``preview_diff`` lists what changed, so the caller can show it and let a
    person copy the edit into the record. It is ``None`` for other conflicts,
    and when MetaRelay couldn't work out what changed.

    ``preview_edited`` is ``True`` when someone edited the preview by hand
    since MetaRelay last wrote it, even when the conflict is about the record
    itself (its JSON changed too) or ``preview_diff`` is ``None``. Loading the
    stored record then drops that edit, since the record doesn't hold it.
    It is ``False`` when the preview wasn't edited, or the backend can't tell.
    """

    def __init__(
        self,
        message: str,
        *,
        preview_diff: PreviewDiff | None = None,
        preview_edited: bool = False,
    ) -> None:
        super().__init__(message)
        self.preview_diff = preview_diff
        self.preview_edited = preview_edited or preview_diff is not None


class ErrorDetail(TypedDict):
    """One problem a model found, as ``ValidationError.details`` lists it."""

    loc: tuple[str | int, ...]
    """Where the bad value is: field names and list positions, from the top of
    the model that was validated. For a ``Record``, a payload problem starts
    with ``"payload"``."""
    msg: str
    """What is wrong with it, as the error message says it. Passed through
    from the model, so a validator's own text (or a bad union tag) appears
    here as written."""
    type: str
    """Pydantic's code for the problem, such as ``int_parsing`` or ``missing``."""


class ValidationError(MetaRelayError, ValueError):
    """A record, payload, or path failed validation.

    Also a ``ValueError``, so code that already catches ``ValueError`` keeps
    working.

    ``details`` lists each problem when the error comes from a model, so an
    app can show each one next to its field. It is empty for an error
    MetaRelay raised by hand.

    Neither the message nor ``details`` includes pydantic's ``input`` or
    ``ctx`` fields. Problem text is passed through as the model gives it, so
    a validator that puts a value in its own message (or a discriminated
    union naming a bad tag) shows that value.
    """

    details: tuple[ErrorDetail, ...]

    def __init__(self, message: str = "", *, details: Iterable[ErrorDetail] = ()) -> None:
        super().__init__(message)
        self.details = tuple(details)


class PermissionDeniedError(MetaRelayError):
    """The credentials are valid but not allowed to do this."""


class DuplicateNameWarning(UserWarning):
    """A listing found siblings with the same name and told them apart.

    LabArchives, for one, lets two notebooks share a name. Its listing then
    shows each as ``<name> (nbid <ID>)``, a name MetaRelay also accepts in paths,
    and warns with this class. Nothing is renamed at the destination. Catch it
    with ``warnings.catch_warnings(record=True)`` to show it to a user, and
    ``warnings.simplefilter("always", DuplicateNameWarning)`` to see it on
    every call: Python's default filter shows a warning once per place.
    """
