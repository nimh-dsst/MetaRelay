"""``SchemaDefinition``: everything about one schema, registered in one call.

A schema module describes each of its schemas once::

    IMPLANT = SchemaDefinition(
        schema_id="fiber_photometry.implant",
        models={1: ImplantV1, 2: Implant},
        migrations={1: implant_v1_to_v2},
        examples={1: [{...}], 2: [{...}]},
        ndx=NdxTarget("ndx-fiber-photometry", "0.2.4"),
        to_nwb="metarelay.schemas.fiber_photometry.nwb:add_implant",
    )
    SCHEMAS = (IMPLANT,)

and ``register_definition`` registers every version and migration. MetaRelay's
own modules and applications' modules use the same descriptor and call.
"""

from __future__ import annotations

import copy
import importlib
import importlib.metadata
import importlib.util
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

import pydantic

from metarelay.core import registry as registry_module
from metarelay.core.errors import ConfigurationError
from metarelay.core.registry import Migration, SchemaRegistry, check_schema_id

__all__ = ["NWB_EXTRA_MESSAGE", "NdxTarget", "SchemaDefinition", "register_definition"]

NWB_EXTRA_MESSAGE = "Install it with: pip install 'metarelay[nwb]'"

_IMPORT_PATH = re.compile(r"^[A-Za-z_][\w.]*:[A-Za-z_]\w*$")

_NWB_EXTRA_REQUIREMENT = re.compile(
    r"^(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)[^;]*;.*\bextra\s*==\s*['\"]nwb['\"]"
)


def _nwb_extra_modules() -> frozenset[str] | None:
    """The top-level modules the ``nwb`` extra installs.

    Read from MetaRelay's own package metadata, so the list in
    ``pyproject.toml`` is the only one. ``hdmf`` comes with ``pynwb``.
    None if the metadata can't be read, so callers can't tell.
    """
    try:
        requirements = importlib.metadata.requires("metarelay")
    except importlib.metadata.PackageNotFoundError:
        return None
    modules = {"hdmf"}
    for requirement in requirements or []:
        match = _NWB_EXTRA_REQUIREMENT.match(requirement)
        if match:
            modules.add(re.sub(r"[-.]+", "_", match["name"]).lower())
    return frozenset(modules)


def _from_nwb_extra(module: str | None) -> bool:
    """Whether ``module`` may come from the ``nwb`` extra.

    True when the package metadata can't be read, so the install hint is
    shown rather than dropped.
    """
    modules = _nwb_extra_modules()
    return modules is None or (module or "").partition(".")[0] in modules


def _check_versions(name: str, what: str, versions: Mapping[Any, Any]) -> None:
    bad = [v for v in versions if isinstance(v, bool) or not isinstance(v, int) or v < 1]
    if bad:
        raise ConfigurationError(
            f"Schema {name} {what} keys must be versions, whole numbers 1 or higher, "
            f"not {', '.join(repr(v) for v in bad)}."
        )


@dataclass(frozen=True)
class NdxTarget:
    """The NWB extension a schema maps onto, such as ``ndx-fiber-photometry`` 0.2.4."""

    extension: str
    version: str


@dataclass(frozen=True, eq=False)
class SchemaDefinition:
    """One schema: its versions, the migrations between them, and examples.

    Checked when it is created; a mistake raises ``ConfigurationError``.
    Its mappings are read-only, and it keeps its own deep copy of the
    examples, so changing what was passed in doesn't change it. The example
    payloads it gives back are plain dicts, which JSON Schema validators
    need: copy one before changing it.
    """

    schema_id: str
    models: Mapping[int, type[pydantic.BaseModel]]
    """The payload model of every version. Versions are consecutive; the
    highest is the current one. Keep old versions, so old records stay
    readable."""
    migrations: Mapping[int, Migration] = field(default_factory=dict)
    """``{N: migrate}`` turns a version N payload into version N+1. One for
    every version but the latest."""
    examples: Mapping[int, Sequence[Mapping[str, Any]]] = field(default_factory=dict)
    """Example payloads by version. The latest version needs at least one.
    Examples of older versions are upgraded in the schema tests, so they test
    the migrations too."""
    ndx: NdxTarget | None = None
    """The NWB extension the models map onto, if any."""
    to_nwb: str | None = None
    """Where the NWB builder is, as ``"package.module:function"``. The builder
    is called as ``builder(payload, nwbfile)``, with the payload as an
    instance of the latest model and a ``pynwb.NWBFile`` to add to. Its
    module is imported only by ``load_to_nwb``, so ``pynwb`` is needed only
    then."""

    def __post_init__(self) -> None:
        name = self.schema_id
        check_schema_id(name)
        _check_versions(name, "models", self.models)
        _check_versions(name, "migrations", self.migrations)
        _check_versions(name, "examples", self.examples)
        versions = sorted(self.models)
        if not versions:
            raise ConfigurationError(f"Schema {name} has no versions.")
        if versions != list(range(versions[0], versions[-1] + 1)):
            raise ConfigurationError(f"Schema {name} versions must be consecutive, not {versions}.")
        needed = set(versions[:-1])
        if set(self.migrations) != needed:
            missing = sorted(needed - set(self.migrations))
            extra = sorted(set(self.migrations) - needed)
            raise ConfigurationError(
                f"Schema {name} needs one migration from each version but the latest: "
                f"missing from {missing}, unexpected from {extra}."
            )
        unknown = sorted(set(self.examples) - set(versions))
        if unknown:
            raise ConfigurationError(f"Schema {name} has examples for unknown versions {unknown}.")
        if not self.examples.get(versions[-1]):
            raise ConfigurationError(
                f"Schema {name} needs at least one example of its latest version, v{versions[-1]}."
            )
        if self.to_nwb is not None and not _IMPORT_PATH.fullmatch(self.to_nwb):
            raise ConfigurationError(
                f"Schema {name} to_nwb must be 'package.module:function', not {self.to_nwb!r}."
            )
        # Read-only, so a definition can't change after it was checked.
        object.__setattr__(self, "models", MappingProxyType(dict(self.models)))
        object.__setattr__(self, "migrations", MappingProxyType(dict(self.migrations)))
        object.__setattr__(
            self,
            "examples",
            MappingProxyType(
                {v: tuple(copy.deepcopy(list(each))) for v, each in self.examples.items()}
            ),
        )

    @property
    def latest_version(self) -> int:
        """The current version: the one new records are written at."""
        return max(self.models)

    @property
    def model(self) -> type[pydantic.BaseModel]:
        """The payload model of the latest version."""
        return self.models[self.latest_version]

    def load_to_nwb(self) -> Callable[..., Any]:
        """Import and return the NWB builder.

        Raises ``ConfigurationError`` if the schema has none, if ``pynwb``
        or an NWB extension it needs is not installed, or if the builder's
        module fails to import for another reason. In that last case the
        original exception is the cause, so its traceback is kept.
        """
        if self.to_nwb is None:
            raise ConfigurationError(f"Schema {self.schema_id} has no to_nwb builder.")
        if importlib.util.find_spec("pynwb") is None:
            raise ConfigurationError(
                f"Building NWB from {self.schema_id} needs pynwb. {NWB_EXTRA_MESSAGE}"
            )
        module_name, _, function = self.to_nwb.partition(":")
        failed = f"Could not import {module_name}, the to_nwb builder of {self.schema_id}"
        try:
            module = importlib.import_module(module_name)
        except ModuleNotFoundError as error:
            if error.name and (module_name + ".").startswith(error.name + "."):
                # The builder's own module, or a package it is in, is missing:
                # a wrong to_nwb path, not a missing extra.
                raise ConfigurationError(
                    f"Schema {self.schema_id} to_nwb names {module_name}, which does not exist."
                ) from None
            if error.name is None:
                raise ConfigurationError(f"{failed}: {error}") from error
            hint = f" {NWB_EXTRA_MESSAGE}" if _from_nwb_extra(error.name) else ""
            raise ConfigurationError(
                f"Building NWB from {self.schema_id} needs {error.name}, which is not "
                f"installed.{hint}"
            ) from None
        except ImportError as error:
            # Such as "cannot import name X from pynwb": pynwb, hdmf, and the
            # ndx packages installed at versions that don't match. From any
            # other module it is a bug in that module, so only name it.
            hint = (
                ". The NWB packages may be at incompatible versions; reinstall them "
                "with: pip install --upgrade 'metarelay[nwb]'"
                if error.name and _from_nwb_extra(error.name)
                else ""
            )
            raise ConfigurationError(f"{failed}: {error}{hint}") from error
        except Exception as error:
            # A bug in the builder's module, or in a package it imports. Keep
            # the original exception as the cause so its traceback shows where.
            raise ConfigurationError(f"{failed}: {type(error).__name__}: {error}") from error
        builder = getattr(module, function, None)
        if not callable(builder):
            raise ConfigurationError(f"{self.to_nwb} is not a function.")
        return builder


def register_definition(
    definition: SchemaDefinition, registry: SchemaRegistry | None = None
) -> None:
    """Register every version and migration of ``definition``, all or nothing.

    Uses the default registry unless given another. Registering the same
    definition twice is a no-op. If any version clashes with one already
    registered, nothing is registered and ``ConfigurationError`` says why.
    """
    registry = registry_module.default_registry if registry is None else registry
    registry.register_versions(definition.schema_id, definition.models, definition.migrations)
