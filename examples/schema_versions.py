"""Version an application's schema, and upgrade a record written at an old version.

An application describes its schema once, with a ``SchemaDefinition``, and
registers it the way MetaRelay registers its own. Version 1 stored the fiber
diameter as ``diameter``; version 2 renamed it to ``fiber_diameter_um``.
Base install only. From the repository root::

    python -m examples.schema_versions
"""

from __future__ import annotations

import json

# [docs:definition]
from typing import Any

from metarelay import Record, SchemaDefinition, SchemaModel, register_definition, upgrade_record


class ImplantV1(SchemaModel):
    diameter: float
    target_region: str


class Implant(SchemaModel):
    fiber_diameter_um: float
    """Core diameter of the implanted fiber, in micrometers."""
    target_region: str


def implant_v1_to_v2(payload: dict[str, Any]) -> dict[str, Any]:
    payload["fiber_diameter_um"] = payload.pop("diameter")
    return payload


IMPLANT = SchemaDefinition(
    schema_id="lab.versioned_implant",
    models={1: ImplantV1, 2: Implant},
    migrations={1: implant_v1_to_v2},
    examples={
        1: [{"diameter": 400, "target_region": "VTA"}],
        2: [{"fiber_diameter_um": 400, "target_region": "VTA"}],
    },
)
register_definition(IMPLANT)
# [/docs:definition]


def upgrade_old_record() -> Record:
    """A record written at version 1, upgraded to the latest version."""
    # [docs:upgrade]
    old = Record(
        schema_id="lab.versioned_implant",
        schema_version=1,
        record_id="implant-M1",
        payload={"diameter": 400, "target_region": "VTA"},
    )
    new = upgrade_record(old)  # a new record at v2; old is unchanged
    # [/docs:upgrade]
    return new


def payload_json_schema() -> dict[str, Any]:
    """The JSON Schema of the latest version, for tools that don't run Python."""
    # [docs:json-schema]
    from metarelay.core.registry import default_registry

    schema = default_registry.json_schema("lab.versioned_implant", IMPLANT.latest_version)
    # [/docs:json-schema]
    return schema


def add_to_nwb(definition: SchemaDefinition, payload: SchemaModel, nwbfile: Any) -> None:
    """Add ``payload`` to ``nwbfile`` with the schema's builder. Needs ``metarelay[nwb]``."""
    # [docs:to-nwb]
    build = definition.load_to_nwb()  # imports the builder's module now
    build(payload, nwbfile)  # payload: the latest model; nwbfile: a pynwb.NWBFile
    # [/docs:to-nwb]


# [docs:check]
def test_implant_schema() -> None:
    from metarelay.testing import check_schema_definition

    check_schema_definition(IMPLANT)


# [/docs:check]


def main() -> int:
    new = upgrade_old_record()
    print(f"Upgraded to v{new.schema_version}: {new.payload}")
    schema = payload_json_schema()
    print("JSON Schema properties:", json.dumps(sorted(schema["properties"])))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
