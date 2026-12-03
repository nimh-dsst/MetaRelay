"""Build ``ndx-ophys-devices`` objects from the device models.

Imports ``pynwb`` and ``ndx-ophys-devices``, so it is imported only when a
builder is loaded (``SchemaDefinition.load_to_nwb``) or imported on purpose.
Install them with ``pip install 'metarelay[nwb]'``.

- ``add_device(payload, nwbfile)`` is the ``to_nwb`` builder of every
  ``devices.*`` record. It adds the device to ``nwbfile.devices`` and its
  model to ``nwbfile.device_models``, and returns the device.
- ``to_ndx(payload, reuse)`` builds any other model here (an
  ``Indicator``, a ``ViralVectorInjection``, ...) without adding it to a
  file, for a modality's builder to place in its own container. Pass the
  same ``reuse`` dictionary to every call, and an object that several
  others link to (one injection behind two indicators, one vector behind
  two injections) is built once and shared.

Both refuse a payload that lacks a field the extension requires, with a
``metarelay.ValidationError`` that names every such field.
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from datetime import date
from typing import Any

import ndx_ophys_devices
import pynwb

from metarelay.core.errors import ValidationError
from metarelay.schemas.devices import Device, DeviceModel
from metarelay.schemas.ndx import (
    NdxModel,
    is_metarelay_extension,
    ndx_name,
    require_ndx_fields,
)

__all__ = ["Reuse", "add_device", "to_ndx"]

Reuse = dict[tuple[str, str], tuple[NdxModel, Any]]
"""Objects ``to_ndx`` built, by NDX type and name, with the payload each was built from."""


def add_device(payload: Device, nwbfile: pynwb.NWBFile) -> pynwb.device.Device:
    """Add the device and its model to ``nwbfile``, and return the device.

    Devices that share a model can each be added: the model is added once
    and reused, as long as every copy of it is the same. A different model
    under a name already in the file, or a second device with the same
    name, raises ``ValidationError``.
    """
    require_ndx_fields(payload)
    if payload.name in nwbfile.devices:
        raise ValidationError(f"The NWB file already has a device named {payload.name!r}.")
    kwargs = _ndx_kwargs(payload, exclude={"model"})
    new_model = None
    if payload.model is not None:
        kwargs["model"], is_new = _device_model(payload.model, nwbfile)
        new_model = kwargs["model"] if is_new else None
    device = _build(payload, kwargs)
    # Change the file only once everything is built, so a failure leaves it as it was.
    if new_model is not None:
        nwbfile.add_device_model(new_model)
    nwbfile.add_device(device)
    return device


def to_ndx(payload: NdxModel, reuse: Reuse | None = None) -> Any:
    """Build the ``ndx-ophys-devices`` object for a model that is not a device.

    Linked objects (an injection's ``viral_vector``, say) are built too and
    linked. Use ``add_device`` for devices and device models, which live
    in the file's own device lists.

    ``reuse`` collects every named object built, by NDX type and name. An
    object already in it is reused instead of built again, as long as its
    payload is the same; a different payload under the same type and name
    raises ``ValidationError``. Pass one dictionary to every call that
    builds objects for the same file.
    """
    if isinstance(payload, Device | DeviceModel):
        raise ValidationError(
            f"Add a {payload.ndx_type} to an NWB file with add_device, not to_ndx."
        )
    if getattr(payload, "ndx_type", None) is None:
        raise ValidationError(
            f"A {ndx_name(payload)} is not an NWB object of its own. Build its table instead."
        )
    _ndx_class(payload)  # refuse a type this module doesn't build before checking fields
    require_ndx_fields(payload)
    return _build_shared(payload, {} if reuse is None else reuse)


def _build_shared(payload: NdxModel, reuse: Reuse) -> Any:
    """Build ``payload`` and what it links to, reusing objects already in ``reuse``."""
    name = getattr(payload, "name", None)
    key = (payload.ndx_type, name) if name is not None else None
    if key is not None and key in reuse:
        earlier, built = reuse[key]
        if earlier != payload:
            raise ValidationError(
                f"Two different {payload.ndx_type} objects are named {name!r}. "
                "Give each its own name, or make them the same."
            )
        return built
    kwargs = _ndx_kwargs(payload, nested=lambda value: _build_shared(value, reuse))
    built = _build(payload, kwargs)
    if key is not None:
        reuse[key] = (payload, built)
    return built


def _device_model(
    payload: DeviceModel, nwbfile: pynwb.NWBFile
) -> tuple[pynwb.device.DeviceModel, bool]:
    """The device model to link to, and whether it is new to ``nwbfile``."""
    kwargs = _ndx_kwargs(payload)
    existing = nwbfile.device_models.get(payload.name)
    if existing is None:
        return _build(payload, kwargs), True
    same = type(existing) is _ndx_class(payload) and all(
        _plain(getattr(existing, field)) == _plain(kwargs.get(field))
        for field in type(payload).model_fields
    )
    if not same:
        raise ValidationError(
            f"The NWB file already has a different device model named {payload.name!r}. "
            "Give each different model its own name."
        )
    return existing, False


def _ndx_kwargs(
    payload: NdxModel,
    exclude: Collection[str] = (),
    nested: Callable[[NdxModel], Any] | None = None,
) -> dict[str, Any]:
    """The constructor arguments: every NDX field that is set, in the form NWB takes.

    A nested model, alone or in a list, is built with ``nested``, or built
    anew if none is given.
    """
    kwargs: dict[str, Any] = {}
    for field, info in type(payload).model_fields.items():
        value = getattr(payload, field)
        if field in exclude or value is None or is_metarelay_extension(info):
            continue
        kwargs[field] = _ndx_value(value, nested)
    kwargs.update(payload.ndx_values())
    return kwargs


def _ndx_value(value: Any, nested: Callable[[NdxModel], Any] | None = None) -> Any:
    """A field value in the form NWB takes. Nested models are built, in lists too."""
    if isinstance(value, NdxModel):
        return nested(value) if nested else _build(value, _ndx_kwargs(value))
    if isinstance(value, date):
        return value.isoformat()  # NDX stores dates as text
    if isinstance(value, list | tuple):
        return [_ndx_value(item, nested) for item in value]
    return value


def _build(payload: NdxModel, kwargs: dict[str, Any]) -> Any:
    """The NDX object for ``payload``, built from ``kwargs``.

    The one place NDX constructors are called, so a value NDX refuses (its
    own check, beyond what the models check) is a ``ValidationError`` too.
    """
    ndx_class = _ndx_class(payload)
    try:
        return ndx_class(**kwargs)
    except (TypeError, ValueError) as error:
        # Not the native message: it can quote the values (AGENTS.md).
        raise ValidationError(
            f"NWB refused to build {payload.ndx_type} {getattr(payload, 'name', None)!r} "
            f"from this payload ({type(error).__name__} from {ndx_class.__module__})."
        ) from None


def _ndx_class(payload: NdxModel) -> type:
    # The Device and DeviceModel bases are NWB core types, in pynwb itself.
    found = getattr(ndx_ophys_devices, payload.ndx_type, None) or getattr(
        pynwb.device, payload.ndx_type, None
    )
    if found is None:
        raise ValidationError(
            f"to_ndx builds ndx-ophys-devices objects, not a {payload.ndx_type}. "
            "Use the builder of the schema it belongs to."
        )
    return found


def _plain(value: Any) -> Any:
    """A value as plain Python, so a range read back from a file as an array compares equal."""
    return value.tolist() if hasattr(value, "tolist") else value
