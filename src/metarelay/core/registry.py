"""The schema registry: which payload model validates which kind of record.

A schema is a Pydantic model plus an ID and an integer version. MetaRelay's
own schemas (fiber photometry, microscopy) register themselves here, and so can
applications. Chronoxiv, for example, registers its workflow record schemas
without changing MetaRelay::

    from metarelay import register_schema

    register_schema("chronoxiv.implant", 3, ImplantPayload)

A schema can have several versions. Each stays registered, so records written
at an old version stay readable. A migration turns a version N payload into a
version N+1 payload, and ``upgrade_payload`` runs the chain from any version
to the latest. Nothing upgrades a record on its own: reading returns it at
the version it was written at, and ``metarelay.upgrade_record`` upgrades it
when the caller asks. ``metarelay.schemas.SchemaDefinition`` bundles a
schema's versions, migrations, and examples, and registers them in one call.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, get_args

import pydantic
from pydantic_core import PydanticSerializationError

from metarelay.core.errors import ConfigurationError, ValidationError
from metarelay.core.model import describe_errors, error_details

__all__ = ["Migration", "SchemaRegistry", "SchemaSpec", "default_registry", "register_schema"]

Migration = Callable[[dict[str, Any]], dict[str, Any]]
"""Turns a payload in normal form at version N into a payload for version N+1.

The payload is a new dict, made for this call, so a migration may change it
and return it.
"""

SCHEMA_ID_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$")


@dataclass(frozen=True)
class SchemaSpec:
    """One registered schema version."""

    schema_id: str
    version: int
    model: type[pydantic.BaseModel]


class SchemaRegistry:
    """Maps ``(schema_id, version)`` to the model that validates the payload."""

    def __init__(self) -> None:
        self._specs: dict[tuple[str, int], SchemaSpec] = {}
        self._migrations: dict[tuple[str, int], Migration] = {}

    def register(self, schema_id: str, version: int, model: type[pydantic.BaseModel]) -> SchemaSpec:
        """Register ``model`` as the payload model for ``schema_id`` at ``version``.

        Registering the same model twice is a no-op. Registering it again
        after its module was re-imported (Streamlit and notebooks do that)
        replaces the spec with the new class, when it has the same module,
        name, and JSON Schema, so the app's current classes and validators
        are the ones used. Registering a different model under an existing ID
        and version raises ``ConfigurationError``.

        The model, and every model nested in it, must:

        - set ``extra`` to ``"forbid"`` or ``"allow"``. Pydantic's default,
          ``"ignore"``, would accept unknown keys and then drop them from the
          stored payload without telling anyone.
        - read each field under the name it saves it under. Use
          ``Field(alias=...)``, which sets both; a ``validation_alias`` or
          ``serialization_alias`` on its own would save a record that can't
          be read back.
        """
        check_schema_id(schema_id)
        if version < 1:
            raise ConfigurationError(f"Schema version must be 1 or higher, not {version}.")
        _check_schema_model(model)
        key = (schema_id, version)
        existing = self._specs.get(key)
        if existing is not None:
            if existing.model is model:
                return existing
            if not _same_name(existing.model, model):
                raise ConfigurationError(
                    f"Schema {schema_id} v{version} is already registered with "
                    f"{existing.model.__qualname__}."
                )
            if not _same_json_schema(existing.model, model):
                raise ConfigurationError(
                    f"Schema {schema_id} v{version} is already registered, and "
                    f"{model.__qualname__} changed since it was registered. Restart to "
                    "use the changed model, or register it as a new version."
                )
        spec = SchemaSpec(schema_id, version, model)
        self._specs[key] = spec
        return spec

    def get(self, schema_id: str, version: int) -> SchemaSpec:
        """Return the spec, or raise ``ValidationError`` if it is not registered."""
        spec = self._specs.get((schema_id, version))
        if spec is None:
            raise ValidationError(f"Schema {schema_id} v{version} is not registered.")
        return spec

    def register_versions(
        self,
        schema_id: str,
        models: Mapping[int, type[pydantic.BaseModel]],
        migrations: Mapping[int, Migration],
    ) -> None:
        """Register several versions of a schema and their migrations, all or nothing.

        Each is checked as ``register`` and ``register_migration`` check it.
        If any fails, the registry is left as it was.
        """
        staged = SchemaRegistry()
        staged._specs = dict(self._specs)
        staged._migrations = dict(self._migrations)
        for version, model in sorted(models.items()):
            staged.register(schema_id, version, model)
        for version, migrate in sorted(migrations.items()):
            staged.register_migration(schema_id, version, migrate)
        self._specs, self._migrations = staged._specs, staged._migrations

    def versions(self, schema_id: str) -> list[int]:
        """The registered versions of ``schema_id``, oldest first.

        Raises ``ValidationError`` if no version is registered.
        """
        found = sorted(version for each, version in self._specs if each == schema_id)
        if not found:
            raise ValidationError(f"Schema {schema_id} is not registered.")
        return found

    def latest_version(self, schema_id: str) -> int:
        """The highest registered version of ``schema_id``."""
        return self.versions(schema_id)[-1]

    def register_migration(self, schema_id: str, from_version: int, migrate: Migration) -> None:
        """Register ``migrate`` to turn ``from_version`` payloads into ``from_version + 1``.

        Both versions must be registered first. Registering the same function
        twice is a no-op. Registering it again after its module was
        re-imported replaces it with the new function, when it has the same
        module and name. A different one for the same step raises
        ``ConfigurationError``; so does a lambda or a function defined inside
        another, since its name doesn't tell two of them apart.
        """
        to_version = from_version + 1
        for version in (from_version, to_version):
            if (schema_id, version) not in self._specs:
                raise ConfigurationError(
                    f"Can't register a migration from {schema_id} v{from_version} to "
                    f"v{to_version}: v{version} is not registered."
                )
        key = (schema_id, from_version)
        existing = self._migrations.get(key)
        if (
            existing is not None
            and existing is not migrate
            and not _same_function(existing, migrate)
        ):
            raise ConfigurationError(
                f"A different migration from {schema_id} v{from_version} to v{to_version} "
                "is already registered."
            )
        self._migrations[key] = migrate

    def upgrade_payload(
        self,
        schema_id: str,
        version: int,
        payload: Mapping[str, Any],
        to_version: int | None = None,
    ) -> dict[str, Any]:
        """Migrate ``payload`` from ``version`` to ``to_version`` (default: the latest).

        Validates the payload at ``version``, then runs one migration per
        step and validates the result of each, so a bad migration is caught
        at the step that broke it. Returns the payload in normal form.

        Raises ``ConfigurationError`` if a step has no migration, and
        ``ValidationError`` if the payload is invalid, a migration fails, or
        ``to_version`` is older than ``version``.
        """
        current = self.validate_payload(schema_id, version, payload)
        target = self.latest_version(schema_id) if to_version is None else to_version
        if target < version:
            raise ValidationError(
                f"Can't migrate {schema_id} from v{version} back to v{target}: "
                "migrations only go forward."
            )
        self.get(schema_id, target)
        for step in range(version, target):
            migrate = self._migrations.get((schema_id, step))
            if migrate is None:
                raise ConfigurationError(
                    f"No migration is registered from {schema_id} v{step} to v{step + 1}."
                )
            try:
                migrated = migrate(current)
            except Exception as error:  # a migration can fail in any way
                raise ValidationError(
                    f"Migrating {schema_id} from v{step} to v{step + 1} failed: "
                    f"{type(error).__name__}: {error}"
                ) from error
            try:
                current = self.validate_payload(schema_id, step + 1, migrated)
            except ValidationError as error:
                raise ValidationError(
                    f"Migrating {schema_id} from v{step} to v{step + 1} gave an invalid "
                    f"payload: {error}",
                    details=error.details,
                ) from None
        return current

    def json_schema(self, schema_id: str, version: int) -> dict[str, Any]:
        """The JSON Schema of the payload, for consumers that don't run Python.

        Describes the payload as the model reads it, by the names it saves.
        A validator written in Python can be stricter than the JSON Schema
        says. The extra ``x-metarelay`` keyword names the schema ID and
        version; the model can't override it or ``$schema``.

        Raises ``ConfigurationError`` if the model has a field JSON Schema
        can't describe (a ``Callable``, say).
        """
        model = self.get(schema_id, version).model
        try:
            exported = model.model_json_schema(by_alias=True, mode="validation")
        except pydantic.PydanticUserError as error:
            raise ConfigurationError(
                f"Can't export the JSON Schema of {schema_id} v{version}: {error.message}"
            ) from error
        ours = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "x-metarelay": {"schema_id": schema_id, "schema_version": version},
        }
        # Ours first, as readers expect, and the model's own copies dropped.
        return {**ours, **{key: value for key, value in exported.items() if key not in ours}}

    def __contains__(self, key: object) -> bool:
        return key in self._specs

    def schemas(self) -> list[SchemaSpec]:
        """Every registered spec, sorted by ID and version."""
        return [self._specs[key] for key in sorted(self._specs)]

    def validate_payload(
        self, schema_id: str, version: int, payload: Mapping[str, Any]
    ) -> dict[str, Any]:
        """Validate ``payload`` and return it in normal form.

        Raises ``ValidationError`` unless ``payload`` is valid for the schema.

        The normal form is what the model understood, as JSON-ready data:

        - Values the model coerced keep the coerced type (``"3"`` becomes
          ``3`` for an ``int`` field), so ``{"count": "3"}`` and
          ``{"count": 3}`` get the same checksum.
        - Dates, enums and the like become their JSON form, so the checksum
          can always be computed.
        - Defaults are **not** added: a field the caller left out stays out,
          so adding an optional field to a schema doesn't change the checksum
          of existing records.
        - Keys are spelled the way the schema saves them (its aliases).

        The normal form is exactly what a backend saves as JSON, and reading
        it back gives the same normal form. A payload that can't make that
        round trip raises ``ValidationError`` here, at write time, instead of
        becoming a record nobody can read:

        - NaN or infinity anywhere in it (JSON can't store them, and pydantic
          would save them as ``null``);
        - a value the model saves in a form it can't read, or reads back as
          something different (a custom serializer, say).
        """
        model = self.get(schema_id, version).model
        try:
            validated = model.model_validate(payload)
        except pydantic.ValidationError as error:
            # Built here, not from str(error), which holds the input values.
            raise ValidationError(
                f"Payload is not valid for {schema_id} v{version}: "
                f"{describe_errors(error, 'payload')}",
                details=error_details(error),
            ) from None
        except ValidationError as error:  # a SchemaModel translates its own errors
            raise ValidationError(
                f"Payload is not valid for {schema_id} v{version}: {error}",
                details=error.details,
            ) from None
        what = f"Payload for {schema_id} v{version}"
        normal = _json_form(validated, what)
        if normal == payload:
            return normal  # already normal (a record read back): the round trip holds
        try:
            again = _json_form(model.model_validate(normal), what)
        except pydantic.ValidationError as error:
            raise ValidationError(
                f"{what} would not read back after saving: {describe_errors(error, 'payload')}"
            ) from None
        except ValidationError as error:
            raise ValidationError(f"{what} would not read back after saving: {error}") from None
        if again != normal:
            raise ValidationError(
                f"{what} reads back as something different after saving, so its checksum "
                "would change on every sync. Check the schema's custom serializers."
            )
        return normal


def check_schema_id(schema_id: str) -> None:
    """Raise ``ConfigurationError`` unless ``schema_id`` is lowercase dotted names."""
    if not SCHEMA_ID_PATTERN.fullmatch(schema_id):
        raise ConfigurationError(
            f"Schema ID {schema_id!r} must be lowercase dotted names, "
            "for example 'fiber_photometry.implant'."
        )


def _same_name(first: type[pydantic.BaseModel], second: type[pydantic.BaseModel]) -> bool:
    """Whether the two classes have the same module and name, as a re-import makes."""
    return (first.__module__, first.__qualname__) == (second.__module__, second.__qualname__)


def _same_function(first: Migration, second: Migration) -> bool:
    """Whether the two functions have the same module and name, as a re-import makes.

    A lambda or a function defined inside another has a name that doesn't
    tell two of them apart, so it never counts as the same.
    """
    names = [
        (getattr(each, "__module__", None), getattr(each, "__qualname__", None))
        for each in (first, second)
    ]
    qualname = names[0][1]
    return names[0] == names[1] and isinstance(qualname, str) and "<" not in qualname


def _same_json_schema(first: type[pydantic.BaseModel], second: type[pydantic.BaseModel]) -> bool:
    """Whether the two models have the same JSON Schema.

    A model whose JSON Schema can't be made counts as different, whatever
    the reason, so ``register`` raises its own error.
    """
    try:
        return first.model_json_schema() == second.model_json_schema()
    except Exception:  # any failure means we can't tell, so refuse
        return False


def _check_schema_model(model: type[pydantic.BaseModel]) -> None:
    """Refuse models whose payloads could not be saved and read back intact."""
    for each in _models_in(model, set()):
        name = each.__qualname__
        if each.model_config.get("extra") not in ("forbid", "allow"):
            raise ConfigurationError(
                f"Schema model {name} must set "
                'model_config = ConfigDict(extra="forbid") (or "allow"). '
                "With pydantic's default, unknown keys would be silently dropped."
            )
        by_alias = each.model_config.get("validate_by_alias", True) is not False
        for field_name, field in each.model_fields.items():
            saved_as = field.serialization_alias or field.alias or field_name
            if not by_alias:  # validate_by_alias=False ignores every alias
                read_as = field_name
            elif field.validation_alias is not None:
                read_as = field.validation_alias
            else:
                read_as = field.alias or field_name
            if read_as != saved_as:
                raise ConfigurationError(
                    f"Field {name}.{field_name} is read as {read_as!r} but saved as "
                    f"{saved_as!r}, so a saved record could not be read back. "
                    "Use Field(alias=...) to set both."
                )


def _json_form(validated: pydantic.BaseModel, what: str) -> dict[str, Any]:
    """The payload as a backend saves it: JSON data, without NaN or infinity."""
    try:
        # Check the Python values: the JSON dump already turns NaN into null.
        if _has_non_finite(validated.model_dump(by_alias=True, exclude_unset=True)):
            raise ValidationError(
                f"{what} contains NaN or infinity, which JSON can't store. "
                "Leave the field out, or use null, to mark a missing value."
            )
        return json.loads(validated.model_dump_json(by_alias=True, exclude_unset=True))
    except PydanticSerializationError as error:
        raise ValidationError(f"{what} can't be saved as JSON: {error}") from error


def _has_non_finite(value: Any) -> bool:
    if isinstance(value, Decimal):
        return not value.is_finite()
    if isinstance(value, float):
        return not math.isfinite(value)
    if isinstance(value, Mapping):
        return any(_has_non_finite(item) for item in value.values())
    if isinstance(value, list | tuple | set | frozenset):
        return any(_has_non_finite(item) for item in value)
    return False


def _models_in(
    model: type[pydantic.BaseModel], seen: set[type]
) -> Iterator[type[pydantic.BaseModel]]:
    """``model`` and every model reachable through its field types."""
    if model in seen:
        return
    seen.add(model)
    yield model
    for field in model.model_fields.values():
        yield from _models_in_annotation(field.annotation, seen)


def _models_in_annotation(annotation: Any, seen: set[type]) -> Iterator[type[pydantic.BaseModel]]:
    if isinstance(annotation, type) and issubclass(annotation, pydantic.BaseModel):
        yield from _models_in(annotation, seen)
    for arg in get_args(annotation):
        yield from _models_in_annotation(arg, seen)


default_registry = SchemaRegistry()
"""The process-wide registry ``Record`` uses unless told otherwise."""


def register_schema(schema_id: str, version: int, model: type[pydantic.BaseModel]) -> SchemaSpec:
    """Register a schema in the default registry."""
    return default_registry.register(schema_id, version, model)
