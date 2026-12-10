"""The base for payload models that map onto one NWB extension type.

Every field of these models is optional, so a record that is only partly
filled in still validates and can be saved. The fields the NWB extension
requires are marked with ``ndx_required()``. Only building NWB needs them:
``missing_ndx_fields`` lists the ones a payload still lacks, and the
``to_nwb`` builders refuse a payload until the list is empty.

The mark is also in the JSON Schema export, as ``"x-ndx-required": true`` on
the field, and each model's NDX type as ``"x-ndx-type"``, so tools that don't
run Python can tell what NWB will need. A model that is one row of an NDX
table type has ``"x-ndx-row-of"`` naming the table type instead.
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from datetime import date
from typing import Any, ClassVar

import pydantic
from pydantic import GetJsonSchemaHandler
from pydantic.json_schema import JsonSchemaValue
from pydantic_core import CoreSchema

from metarelay.core.errors import ErrorDetail, ValidationError
from metarelay.core.model import SchemaModel

__all__ = [
    "METARELAY_EXTENSION_KEY",
    "NDX_REQUIRED_KEY",
    "NDX_ROW_OF_KEY",
    "NDX_TYPE_KEY",
    "NWB_NAME_PATTERN",
    "NdxModel",
    "is_metarelay_extension",
    "metarelay_extension",
    "missing_ndx_fields",
    "ndx_kwargs",
    "ndx_name",
    "ndx_required",
    "require_ndx_fields",
]

NDX_REQUIRED_KEY = "x-ndx-required"
"""JSON Schema keyword on a field the NWB extension requires."""

METARELAY_EXTENSION_KEY = "x-metarelay-extension"
"""JSON Schema keyword on a field MetaRelay adds that the NWB extension doesn't have."""

NDX_TYPE_KEY = "x-ndx-type"
"""JSON Schema keyword naming the NWB extension type a model maps onto."""

NDX_ROW_OF_KEY = "x-ndx-row-of"
"""JSON Schema keyword on a model that is one row of an NWB extension table
type, naming the table type. Such a model has no ``x-ndx-type``."""

NWB_NAME_PATTERN = r"^(?:[^/:\x00.][^/:\x00]*|\.[^/:\x00.][^/:\x00]*|\.\.[^/:\x00]+)$"
"""What NWB accepts as an object name: not empty, with no ``/``, ``:``, or NUL
character, and not ``.`` or ``..``. Other names with dots, such as
``.hidden`` or ``led.470``, are fine. Written without lookarounds, so every
JSON Schema validator can run it."""


class NdxModel(SchemaModel):
    """A ``SchemaModel`` that maps onto one NWB extension type.

    Subclasses set ``ndx_type`` to the type's name, such as
    ``"ExcitationSource"``, and name their fields as the type's attributes.
    """

    ndx_type: ClassVar[str]
    """The NWB extension type this model maps onto, such as ``"OpticalFiber"``."""

    ndx_row_of: ClassVar[str | None] = None
    """Set instead of ``ndx_type`` on a model that is one row of an NWB
    table type, such as ``"FiberPhotometryTable"``. A row is not an NWB
    object of its own: the table's builder adds it."""

    @classmethod
    def __get_pydantic_json_schema__(
        cls, core_schema: CoreSchema, handler: GetJsonSchemaHandler
    ) -> JsonSchemaValue:
        # Added here, not through model_config's json_schema_extra, so a
        # subclass that sets its own json_schema_extra can't drop them.
        schema = super().__get_pydantic_json_schema__(core_schema, handler)
        schema = handler.resolve_ref_schema(schema)
        ndx_type = getattr(cls, "ndx_type", None)
        if ndx_type is not None:
            schema[NDX_TYPE_KEY] = ndx_type
        row_of = getattr(cls, "ndx_row_of", None)
        if row_of is not None:
            schema[NDX_ROW_OF_KEY] = row_of
        return schema

    def ndx_fields_given_otherwise(self) -> frozenset[str]:
        """NDX-required fields left empty that this payload supplies another way.

        ``missing_ndx_fields`` doesn't count them. A model with a
        ``metarelay_extension`` field overrides this, together with
        ``ndx_values``.
        """
        return frozenset()

    def ndx_values(self) -> dict[str, Any]:
        """Values to build the NWB object with in place of the fields' own.

        The NWB builders apply these last. A model whose extension field
        stands in for an NDX value (an unknown titer, say) returns it here.
        """
        return {}


def ndx_required(**constraints: Any) -> Any:
    """A field the NWB extension requires, but a record may leave out.

    Use as the default of an optional field, with any pydantic constraints::

        numerical_aperture: float | None = ndx_required(gt=0)
    """
    return pydantic.Field(default=None, json_schema_extra={NDX_REQUIRED_KEY: True}, **constraints)


def metarelay_extension(**constraints: Any) -> Any:
    """A field MetaRelay adds that the NWB extension doesn't have.

    It is optional, marked ``"x-metarelay-extension": true`` in the JSON
    Schema, and never passed to the NWB extension's constructor. The model
    says how it reaches NWB through ``ndx_values``.
    """
    return pydantic.Field(
        default=None, json_schema_extra={METARELAY_EXTENSION_KEY: True}, **constraints
    )


def is_metarelay_extension(field: pydantic.fields.FieldInfo) -> bool:
    """Whether ``field`` was declared with ``metarelay_extension``."""
    extra = field.json_schema_extra
    return isinstance(extra, dict) and extra.get(METARELAY_EXTENSION_KEY) is True


def ndx_kwargs(
    payload: NdxModel,
    build: Callable[[NdxModel], Any] | None = None,
    exclude: Collection[str] = (),
) -> dict[str, Any]:
    """The arguments to build ``payload``'s NWB object with, in the form NWB takes.

    Every field that is set, except those in ``exclude`` and MetaRelay's own
    (``metarelay_extension``) fields, then ``payload.ndx_values()`` over
    them. A date becomes ISO 8601 text, and a nested model, alone or in a
    list, becomes what ``build`` returns for it. Every NWB builder gets its
    arguments here.
    """

    def value_for_nwb(value: Any) -> Any:
        if isinstance(value, NdxModel):
            if build is None:
                raise TypeError(f"ndx_kwargs needs build= for the nested {ndx_name(value)}")
            return build(value)
        if isinstance(value, date):
            return value.isoformat()  # NDX stores dates as text
        if isinstance(value, list | tuple):
            return [value_for_nwb(item) for item in value]
        return value

    kwargs = {
        field: value_for_nwb(getattr(payload, field))
        for field, info in type(payload).model_fields.items()
        if field not in exclude
        and getattr(payload, field) is not None
        and not is_metarelay_extension(info)
    }
    kwargs.update(payload.ndx_values())
    return kwargs


def _is_ndx_required(field: pydantic.fields.FieldInfo) -> bool:
    extra = field.json_schema_extra
    return isinstance(extra, dict) and extra.get(NDX_REQUIRED_KEY) is True


def missing_ndx_fields(payload: NdxModel) -> list[str]:
    """The NDX-required fields ``payload`` leaves empty, as dotted paths.

    Looks inside nested models that are set, and inside lists of them, so a
    device whose ``model`` has no manufacturer gives
    ``["model.manufacturer"]`` and a table whose second row has no location
    gives ``["rows[1].location"]``. A required list that is empty counts as
    missing, since NWB needs at least one item. ``require_ndx_fields``
    raises with the same fields, one ``ErrorDetail`` each.
    """
    return [_dotted(loc) for loc, _ in _missing(payload)]


def require_ndx_fields(payload: NdxModel) -> None:
    """Raise ``ValidationError`` naming every NDX-required field ``payload`` lacks.

    Its ``details`` has one ``ErrorDetail`` per missing field, of type
    ``"ndx_required"``, with the field's ``loc`` from the top of ``payload``,
    such as ``("model", "manufacturer")`` or ``("vectors", 0, "name")``.
    """
    missing = _missing(payload)
    if missing:
        raise ValidationError(
            f"Can't build NWB {ndx_name(payload)} from this payload: it needs "
            f"{', '.join(_dotted(loc) for loc, _ in missing)}, which the NWB extension requires.",
            details=[
                ErrorDetail(
                    loc=loc,
                    msg=f"NWB {ndx_name(owner)} requires this field",
                    type="ndx_required",
                )
                for loc, owner in missing
            ],
        )


def _missing(payload: NdxModel) -> list[tuple[tuple[str | int, ...], NdxModel]]:
    """Each NDX-required field left empty, as its loc and the model it belongs to."""
    missing: list[tuple[tuple[str | int, ...], NdxModel]] = []
    given_otherwise = payload.ndx_fields_given_otherwise()
    for name, field in type(payload).model_fields.items():
        value = getattr(payload, name)
        if value is None or (isinstance(value, list | tuple) and not value):
            if _is_ndx_required(field) and name not in given_otherwise:
                missing.append(((name,), payload))
        elif isinstance(value, NdxModel):
            missing.extend(((name, *loc), owner) for loc, owner in _missing(value))
        elif isinstance(value, list | tuple):
            for index, item in enumerate(value):
                if isinstance(item, NdxModel):
                    missing.extend(((name, index, *loc), owner) for loc, owner in _missing(item))
    return missing


def ndx_name(payload: NdxModel) -> str:
    """What ``payload`` maps onto, for messages: its NDX type, or a row of one."""
    ndx_type = getattr(payload, "ndx_type", None)
    return ndx_type if ndx_type is not None else f"{payload.ndx_row_of} row"


def _dotted(loc: tuple[str | int, ...]) -> str:
    """A loc as text: ``("rows", 1, "location")`` is ``"rows[1].location"``."""
    text = ""
    for part in loc:
        text += f"[{part}]" if isinstance(part, int) else f".{part}" if text else part
    return text
