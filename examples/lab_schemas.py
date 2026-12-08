"""The schema every example uses. Importing this module registers it.

MetaRelay ships device, fiber-photometry, and subject schemas, and
microscopy schemas are planned. The examples register a small one of their
own, the way an application would for its other records.
"""

# [docs:schema]
import pydantic

from metarelay import register_schema


class Implant(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(extra="forbid")  # required: see Concepts

    fiber_diameter_um: float
    target_region: str


register_schema("lab.implant", 1, Implant)
# [/docs:schema]
