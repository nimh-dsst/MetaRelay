"""MetaRelay: write NWB metadata records to lab notebooks, GitHub, and local disk."""

from importlib.metadata import version

from metarelay.core import *  # noqa: F403
from metarelay.core import __all__ as _core_all
from metarelay.schemas import NdxTarget, SchemaDefinition, register_definition

__version__ = version("metarelay")

__all__ = [
    "NdxTarget",
    "SchemaDefinition",
    "__version__",
    "register_definition",
    *_core_all,
]
