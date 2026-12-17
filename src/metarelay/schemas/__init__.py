"""MetaRelay's own schemas, and the tools every schema module uses.

MetaRelay owns the record envelope and models that map onto NWB and NDX
types. Application workflow models stay in the application, which registers
its own schemas the same way (plan decision D6).

Each module listed in ``MODULES`` exports ``SCHEMAS``, a tuple of
``SchemaDefinition``. Importing ``metarelay`` registers all of them in the
default registry, and the schema tests check every one: its examples, its
migrations, and its JSON Schema against the golden files in
``tests/schemas/golden/``. A new module only has to be added to ``MODULES``.
"""

from __future__ import annotations

import importlib
import json
from collections.abc import Iterable

from metarelay.core import registry as registry_module
from metarelay.core.errors import ConfigurationError
from metarelay.core.registry import SchemaRegistry
from metarelay.schemas.definition import (
    NWB_EXTRA_MESSAGE,
    NdxTarget,
    SchemaDefinition,
    register_definition,
)

__all__ = [
    "MODULES",
    "NWB_EXTRA_MESSAGE",
    "NdxTarget",
    "SchemaDefinition",
    "builtin_definitions",
    "export_json_schemas",
    "json_schema_filename",
    "register_builtin_schemas",
    "register_definition",
]

MODULES: tuple[str, ...] = (
    "metarelay.schemas.devices",
    "metarelay.schemas.fiber_photometry",
    "metarelay.schemas.microscopy",
    "metarelay.schemas.subject",
)
"""MetaRelay's schema modules, each exporting ``SCHEMAS``."""


def builtin_definitions(modules: Iterable[str] | None = None) -> tuple[SchemaDefinition, ...]:
    """Every ``SchemaDefinition`` the given modules export (default: ``MODULES``)."""
    found: list[SchemaDefinition] = []
    for name in MODULES if modules is None else modules:
        schemas = getattr(importlib.import_module(name), "SCHEMAS", None)
        if not isinstance(schemas, tuple) or not all(
            isinstance(each, SchemaDefinition) for each in schemas
        ):
            raise ConfigurationError(
                f"Schema module {name} must export SCHEMAS, a tuple of SchemaDefinition."
            )
        found.extend(schemas)
    return tuple(found)


def json_schema_filename(schema_id: str, version: int) -> str:
    """The file a schema's JSON Schema is saved as: ``<schema_id>.v<N>.schema.json``."""
    return f"{schema_id}.v{version}.schema.json"


def export_json_schemas(registry: SchemaRegistry | None = None) -> dict[str, str]:
    """The JSON Schema of every version in ``registry`` (default: the default one).

    Returns ``{filename: text}``, the text formatted the same way every time
    so it can be compared with the golden files.
    """
    registry = registry_module.default_registry if registry is None else registry
    return {
        json_schema_filename(spec.schema_id, spec.version): json.dumps(
            registry.json_schema(spec.schema_id, spec.version), indent=2, ensure_ascii=False
        )
        + "\n"
        for spec in registry.schemas()
    }


def register_builtin_schemas(registry: SchemaRegistry | None = None) -> None:
    """Register every schema in ``MODULES`` (default: in the default registry).

    Importing ``metarelay`` already did this for the default registry.
    """
    for definition in builtin_definitions():
        register_definition(definition, registry)


register_builtin_schemas()
