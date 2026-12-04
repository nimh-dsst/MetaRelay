"""A schema module for testing the framework, shaped like a real one.

It has two versions and a migration, which MetaRelay's own modules don't
have yet, so the framework's checks run on this one too.
"""

from typing import Any

from metarelay import SchemaModel
from metarelay.schemas import NdxTarget, SchemaDefinition


class LightSourceV1(SchemaModel):
    name: str
    wavelength: float


class LightSource(SchemaModel):
    name: str
    excitation_wavelength_nm: float
    """Peak excitation wavelength, in nanometers."""
    power_mw: float | None = None


def light_source_v1_to_v2(payload: dict[str, Any]) -> dict[str, Any]:
    payload["excitation_wavelength_nm"] = payload.pop("wavelength")
    return payload


LIGHT_SOURCE = SchemaDefinition(
    schema_id="sample.light_source",
    models={1: LightSourceV1, 2: LightSource},
    migrations={1: light_source_v1_to_v2},
    examples={
        1: [{"name": "LED 470", "wavelength": 470}],
        2: [{"name": "LED 470", "excitation_wavelength_nm": 470.0, "power_mw": 0.5}],
    },
    ndx=NdxTarget("ndx-ophys-devices", "0.3.1"),
    to_nwb="tests.schemas.sample_schema_nwb:add_light_source",
)

SCHEMAS = (LIGHT_SOURCE,)
