"""``check_schema_definition``: the checks every schema module must pass.

MetaRelay runs it on each of its own schema modules. An application can run
it on its own definitions::

    from metarelay.testing import check_schema_definition

    def test_implant_schema():
        check_schema_definition(IMPLANT)
"""

from __future__ import annotations

import importlib.util
import json

from metarelay.core.registry import SchemaRegistry
from metarelay.schemas.definition import SchemaDefinition, register_definition

__all__ = ["check_schema_definition"]


def check_schema_definition(definition: SchemaDefinition) -> None:
    """Raise a ``metarelay`` error unless ``definition`` holds together.

    In a fresh registry, checks that it registers, that every example is
    valid at its version, that every older example upgrades to the latest
    version, that every version exports a JSON Schema, and, when ``pynwb``
    is installed, that its ``to_nwb`` builder imports.
    """
    registry = SchemaRegistry()
    register_definition(definition, registry)
    schema_id = definition.schema_id
    for version, examples in sorted(definition.examples.items()):
        for example in examples:
            registry.validate_payload(schema_id, version, example)
            registry.upgrade_payload(schema_id, version, example)
    for version in definition.models:
        json.dumps(registry.json_schema(schema_id, version))
    if definition.to_nwb is not None and importlib.util.find_spec("pynwb") is not None:
        definition.load_to_nwb()
