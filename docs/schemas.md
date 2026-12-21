# Schemas

Every record's payload follows a registered schema. This page covers how a
schema is versioned, how old records are upgraded, how a schema is exported
as JSON Schema, and how it builds NWB. The same tools serve MetaRelay's own
schemas and your application's.

## Which schemas live in MetaRelay

MetaRelay owns the record envelope (`Record`) and the models that map onto
NWB and NDX types, with their `to_nwb` builders. An application's workflow
models stay in the application. Chronoxiv's projects, equipment profiles,
cohorts, session composition, and workspace document stay in Chronoxiv,
which builds them from MetaRelay's models and registers its own record
schemas. Backends move any registered record, wherever its schema lives.
This is decision D6 in the
[implementation plan](https://github.com/nimh-dsst/MetaRelay/blob/main/docs/IMPLEMENTATION_PLAN.md#5-open-decisions--risks).

MetaRelay ships these schemas:

| Schema ID | Payload model | NWB |
| --- | --- | --- |
| `devices.excitation_source`, `devices.pulsed_excitation_source`, `devices.photodetector`, `devices.dichroic_mirror`, `devices.optical_filter`, `devices.band_optical_filter`, `devices.edge_optical_filter`, `devices.optical_fiber`, `devices.optical_lens` | the device models in `metarelay.schemas.devices` | `ndx-ophys-devices` 0.3.1, in `NWBFile.devices` |
| `fiber_photometry.fiber_photometry` | `FiberPhotometry` | `ndx-fiber-photometry` 0.2.4, in `NWBFile.lab_meta_data` |
| `microscopy.microscope`, `microscopy.microscopy_experiment_metadata`, `microscopy.planar_microscopy_static_image` | `Microscope`, `MicroscopyExperimentMetadata`, `PlanarMicroscopyStaticImage` | `ndx-microscopy` 0.4.0. No `to_nwb` builder yet |
| `nwb.subject` | `Subject` | NWB core, as `NWBFile.subject` |

A record is something a lab keeps on its own that NWB also stores on its
own. Everything else (device models, a fiber's insertion, indicators,
vectors, injections, table rows) is a nested model inside a record.
Microscopy builds on the same device and subject models. Register your own
schemas for the rest.

### The shared device models

Each model maps onto one `ndx-ophys-devices` type, named in its `ndx_type`,
and its fields are that type's attributes under the same names. A device's
`name` is its object name in the NWB file.

- **Records**: each device instance has a schema, `devices.<type>`:
  `excitation_source`, `pulsed_excitation_source`, `photodetector`,
  `dichroic_mirror`, `optical_filter`, `band_optical_filter`,
  `edge_optical_filter`, `optical_fiber`, and `optical_lens`. A record holds
  one physical device with its model (`model`) inside it.
- **Nested models**: the device models (`ExcitationSourceModel`, ...),
  `FiberInsertion`, `LensPositioning`, and the biology (`ViralVector`,
  `ViralVectorInjection`, `Indicator`, `Effector`). They have no schema ID
  of their own. A modality's records hold them.

Every field is optional, so a record that is only partly filled in still
validates. The fields the extension requires are marked
`"x-ndx-required": true` in the JSON Schema. `missing_ndx_fields(payload)`
lists the ones a payload still lacks, as dotted paths such as
`model.manufacturer`. The NWB builders refuse a payload until that list is
empty, with a `ValidationError` naming the fields. Its `details` has one
entry per field, of type `"ndx_required"`, with the field's `loc`, such as
`("model", "manufacturer")`. Each model's JSON Schema names its NWB type
as `"x-ndx-type"`. A table row, which is not an NWB object of its own, has
`"x-ndx-row-of"` naming its table's type instead.

Where the models are stricter than the extension: `hemisphere` is only
`"left"` or `"right"` (describe a bilateral injection as two), lengths,
wavelengths, volumes, and titers must be positive, a wavelength range must
be in order, a name can't contain `/`, `:`, or a NUL character or be `.` or
`..`, a device can't be named `models` (NWB keeps the device models under
that name), and `injection_date` is a date, written to NWB as ISO 8601 text.

One field is MetaRelay's own, not the extension's: `ViralVector.titer_unknown_reason`,
marked `"x-metarelay-extension": true` in the JSON Schema. Labs sometimes
use a vector whose titer is not known, and NDX requires one. Record that as
a null `titer_in_vg_per_ml` with a reason. `missing_ndx_fields` then counts
the titer as given, and the builder writes NaN for it and adds "Viral titer
is unknown (NaN vg/mL): <reason>" after the description. A reason together
with a titer is refused, and a null titer without a reason is missing.

The builders are in `metarelay.schemas.devices.nwb`, which needs
`metarelay[nwb]`. `add_device(payload, nwbfile)` is every device record's
`to_nwb`: it adds the device to `nwbfile.devices` and its model to
`nwbfile.device_models`, reusing a model already there under the same name
if it is the same. `to_ndx(payload, reuse)` builds a nested model, such as
an `Indicator` with its injection and vector, for a modality builder to
place in its own container. Pass the same `reuse` dictionary to every call
for one file, and an object several others link to (one injection behind
two indicators) is built once and shared, as long as each copy is the
same. A different object under the same type and name raises
`ValidationError`.

### Fiber photometry

`metarelay.schemas.fiber_photometry` maps onto `ndx-fiber-photometry`
0.2.4. That extension takes its devices and biology from
`ndx-ophys-devices`, so a fiber-photometry setup is several records:

- one `devices.*` record per device: the optical fiber (with its
  `fiber_insertion`), excitation sources, photodetectors, filters, and the
  dichroic mirror.
- one `fiber_photometry.fiber_photometry` record: the `FiberPhotometry`
  container, with its `fiber_photometry_table` and its
  `fiber_photometry_indicators`. Each indicator holds the injection that
  delivered it, and the injection holds its vector.
- one `nwb.subject` record.

Each row of `fiber_photometry_table.rows` is one fiber and one light path.
Its fields are the table's columns, and it names its devices and its
indicator by their NWB names. Filters are named the same way, so the
filter's own record (`devices.band_optical_filter`,
`devices.edge_optical_filter`, or `devices.optical_filter`) says which kind
it is, and the row needs no field for that.

Build NWB by adding the device records first, then the fiber-photometry
record, whose builder finds the devices in `nwbfile.devices`. From the
[`fiber_photometry_nwb` example](../examples/fiber_photometry_nwb.py):

<!-- example: fiber_photometry_nwb.py#build -->
```python
from metarelay.schemas.devices.nwb import add_device
from metarelay.schemas.fiber_photometry.nwb import add_fiber_photometry
from metarelay.schemas.subject.nwb import add_subject

for device in devices:  # payloads of devices.* records
    add_device(device, nwbfile)
# The fiber-photometry builder finds the devices its rows name in nwbfile.devices.
add_fiber_photometry(fiber_photometry, nwbfile)
add_subject(subject, nwbfile)
```

`add_fiber_photometry` checks that each device a row names is there and of
the column's type (a pulsed source, or a band or edge filter, fits too).
It fills NWB's
`fiber_photometry_virus_injections` and `fiber_photometry_viruses` with the
injections and vectors the indicators link to, each built once however
many indicators share it.

Where these models differ from the extension:

- `fiber_photometry_indicators` holds the indicators directly. NWB wraps
  them in a `FiberPhotometryIndicators` container, which the builder makes.
- NWB's `fiber_photometry_viruses` and `fiber_photometry_virus_injections`
  are not fields. They come from the indicators' links, so an injection or
  vector no indicator links to isn't written.
- There is no `FiberPhotometryResponseSeries` or `CommandedVoltageSeries`
  model: those are recorded data, not metadata. A row's
  `commanded_voltage_series` names the series instead. The builder finds it
  in `NWBFile.acquisition`, so add the series before the record, and it
  refuses a name that isn't there or isn't a `CommandedVoltageSeries`.
- The model refuses a record NWB could never be built from, though it is
  only partly filled in: a row whose `indicator` isn't one of the record's
  indicators (checked once both are given and every indicator has a name),
  and optional columns (`coordinates`, `notes`, a filter, the dichroic
  mirror, or the commanded voltage series) set in some rows but not others, since NWB needs each in every
  row or in none. Rows still missing a field NWB requires are left out of
  that comparison, so a row can be saved while it is filled in. Each
  problem is in `ValidationError.details` at its row and column.
- The table can't be named `fiber_photometry_indicators`,
  `fiber_photometry_viruses`, or `fiber_photometry_virus_injections`: the
  `FiberPhotometry` container keeps those names for its own groups.

### Microscopy

`metarelay.schemas.microscopy` covers the MVP DSST chose, simple planar
immunostaining: still 2D images of stained tissue slices. It maps onto
`ndx-microscopy` 0.4.0 and leaves out its time series, volumetric, and
segmentation types. An image is several records:

- one `microscopy.microscope` record, and one `devices.*` record per other
  device: excitation sources, filters, the dichroic mirror, photodetectors.
- one `microscopy.microscopy_experiment_metadata` record: the rigs, which
  name their devices, and the indicators. For immunostaining, each
  indicator is a stain, and its `label` names the antibody or dye.
- one `microscopy.planar_microscopy_static_image` record per image and
  channel: its rig, its channel (wavelengths and indicator), and its
  imaging space (region, illumination pattern, field-of-view position,
  pixel size, dimensions). The pixels are recorded data, so the record
  doesn't hold them.
- one `nwb.subject` record.

Records name each other by NWB name, as fiber-photometry rows name their
devices. Each record is saved on its own, so those names are checked only
when NWB is built.

There is no `to_nwb` builder yet, for two reasons that
[ADR 0005](adr/0005-microscopy-target-format.md) covers:

- `ndx-microscopy` 0.4.0 needs `ndx-ophys-devices` 0.4, and
  `ndx-fiber-photometry` 0.2.4 can't be installed with it.
- DANDI recommends BIDS for immunostaining. DSST has asked whether NWB
  works too.

Where these models differ from the extension:

- `MicroscopyExperimentMetadata` has no `viral_vectors` or
  `viral_vector_injections`, and its indicators can't have a
  `viral_vector_injection` yet. The shared `ViralVectorInjection` has the
  `ndx-ophys-devices` 0.3.1 shape, which `ndx-microscopy` 0.4.0 can't take,
  and immunostaining doesn't use one.
- The illumination pattern is always the general `IlluminationPattern`.
  The specific patterns (`PlaneAcquisition`, `LineScan`,
  `RandomAccessScan`) are for live imaging.
- `StereotacticPosition` is new in `ndx-ophys-devices` 0.4. It lives in the
  microscopy module until the shared devices move to 0.4.
- A rig's `optical_path_scheme` (an image of the light path) is left out.
- The models refuse names NWB couldn't write. Rigs and indicators share
  one group, so no rig and indicator can share a name. An image's channel
  and imaging space need different names, and neither can be `data` or
  `microscopy_rig`, which the image uses itself. An illumination pattern
  can't be named `fov_center_coordinates`, `pixel_size_in_um`, or
  `dimensions_in_pixels`, which the imaging space uses itself.
- The field list is a draft until DSST agrees on it with the lab (D4).

### The subject

`metarelay.schemas.subject` mirrors NWB core's `Subject`, field for field.
NWB requires none of them. `age` is an ISO 8601 duration, such as `P90D`,
or a range NWB allows, such as `P90D/P100D`. `sex` is one of `M`, `F`, `U`,
or `O`, the values DANDI accepts. `weight` is in kilograms (NWB stores
"0.025 kg"), and `date_of_birth` is a date, which the builder writes as
midnight in the time zone of the session's start time.

## Defining a schema

Describe each schema once with a `SchemaDefinition`: its ID, a payload
model for every version, a migration from each version to the next, and
example payloads. `register_definition` registers all of it. From the
[`schema_versions` example](../examples/schema_versions.py):

<!-- example: schema_versions.py#definition -->
```python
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
```

- **`SchemaModel`** is the base for payload models. It refuses unknown keys
  (`extra="forbid"`), NaN and infinity, and raises `metarelay.ValidationError`.
  A docstring under a field becomes its description in the JSON Schema and
  in these docs. A plain pydantic model works too, as long as it sets
  `extra`.
- **Versions** are consecutive. The highest is the one new records use.
  Keep every older model: records written at an old version stay readable.
- **Migrations** take a version N payload in normal form (a copy, so
  changing it is fine) and return the version N+1 payload. One is needed
  from each version but the latest.
- **Examples** are needed for the latest version. Examples of older versions
  are upgraded in the schema checks, so they test the migrations.
- **`ndx`** names the NWB extension and version the models map onto, such
  as `NdxTarget("ndx-fiber-photometry", "0.2.4")`.

A definition that doesn't hold together (a gap between versions, a missing
migration, no example) raises `ConfigurationError` when it is created.
`register_schema(schema_id, version, model)` still registers a single
version without a definition.

## Upgrading old records

MetaRelay never upgrades a record on its own. A record read from a
destination keeps the version it was written at, so its checksum still
matches its receipt and nothing reports a false conflict. Every registered
version stays readable. Upgrade a record when you choose to:

<!-- example: schema_versions.py#upgrade -->
```python
old = Record(
    schema_id="lab.versioned_implant",
    schema_version=1,
    record_id="implant-M1",
    payload={"diameter": 400, "target_region": "VTA"},
)
new = upgrade_record(old)  # a new record at v2; old is unchanged
```

`upgrade_record` runs each migration in turn and validates the result of
each step. It keeps the record ID, context, and `updated_at`. Pass
`to_version=` to stop at an earlier version. A missing migration raises
`ConfigurationError`; a migration that fails, or returns an invalid payload,
raises `ValidationError` naming the step.

The upgraded record has a new checksum. Writing it with the old record's
receipt is an ordinary update, not a conflict.

## Versioning policy

A stored record keeps the version it was written at, and its checksum comes
from its normal form. So for any change to a schema, ask: does a record
already stored still validate, mean the same thing, and keep its normal
form?

**Add a version, with a migration,** when the answer is no:

- renaming, removing, or moving a field
- changing a field's type, unit, or meaning
- a stricter rule that a stored record could fail, such as a narrower set
  of values, a tighter range, or a new rule between fields

**Change the current version in place** when the answer is yes:

- adding an optional field. Unset fields aren't stored, so stored records
  keep their normal form and checksum. Add a test that the example's normal
  form is unchanged, as `commanded_voltage_series` did in
  [#76](https://github.com/nimh-dsst/MetaRelay/pull/76).
- a looser rule, which every stored record still passes
- descriptions and docstrings

A schema no release has shipped has no stored records yet, so it can
change in place freely.

Either way, an older MetaRelay can't read what is new. MetaRelay's models
refuse unknown keys, and a registry refuses a version it doesn't have. A lab that
mixes MetaRelay versions needs the newest one to read every record.

How a new version ships:

- The new model, the migration from the version before it, and an example
  ship together in the module's `SchemaDefinition`, in one release.
- Every older model stays. A release reads every version it ever shipped.
- Keep the older version's examples. The schema checks upgrade them, which
  tests the migration, and the backend checks write them at their own
  version.
- Records are never upgraded on their own. An app calls `upgrade_record`
  when it chooses.
- The golden JSON Schema files change with every schema change, so review
  each one as a versioning decision. A PR that changes a version in place
  says why it fits.
- The release notes name every new schema version.

## JSON Schema

Tools that don't run Python, such as AI skills that write metadata, can
validate payloads against the same contract. Ask the registry for one
version:

<!-- example: schema_versions.py#json-schema -->
```python
from metarelay.core.registry import default_registry

schema = default_registry.json_schema("lab.versioned_implant", IMPLANT.latest_version)
```

or write every registered version to a folder, one
`<schema_id>.v<N>.schema.json` file each:

```sh
metarelay --import lab_schemas schema export schemas/
```

Each file is JSON Schema draft 2020-12 of the payload, with an
`x-metarelay` keyword naming the schema ID and version.

## NWB builders

A definition can name a `to_nwb` builder as `"package.module:function"`.
The module is imported only when the builder is loaded, so `import metarelay`
never needs `pynwb`:

<!-- example: schema_versions.py#to-nwb -->
```python
build = definition.load_to_nwb()  # imports the builder's module now
build(payload, nwbfile)  # payload: the latest model; nwbfile: a pynwb.NWBFile
```

Without `pynwb`, or another package the `nwb` extra installs, `load_to_nwb`
raises `ConfigurationError` that says to install `metarelay[nwb]`. Any other
missing module is named, without that advice. If the
builder's module fails to import for another reason, such as NWB packages at
versions that don't work together, it raises `ConfigurationError` naming
the module.

## Testing a schema

`metarelay.testing.check_schema_definition` runs the checks every MetaRelay
schema passes: the definition registers, each example is valid at its
version, each older example upgrades to the latest version, every version
exports a JSON Schema, and the `to_nwb` builder imports when `pynwb` is
installed. Call it in your own tests:

<!-- example: schema_versions.py#check -->
```python
def test_implant_schema() -> None:
    from metarelay.testing import check_schema_definition

    check_schema_definition(IMPLANT)
```

## Adding a schema module to MetaRelay

1. Write the module under `src/metarelay/schemas/`, exporting `SCHEMAS`, a
   tuple of its `SchemaDefinition`s. Put `to_nwb` builders in a separate
   module that imports `pynwb`.
2. Add the module's name to `MODULES` in `src/metarelay/schemas/__init__.py`.
   Importing `metarelay` then registers it, and `tests/schemas/` runs
   `check_schema_definition` on it and checks its examples against its
   exported JSON Schema.
3. Regenerate the golden JSON Schema files, which a test compares with the
   export, and commit them:

   ```sh
   rm -f tests/schemas/golden/*.schema.json
   uv run metarelay schema export tests/schemas/golden
   ```

4. List the module in the reference below, under "MetaRelay's schemas",
   with `.. automodule:: metarelay.schemas.<module>` in an `eval-rst`
   block. A test fails until every module in `MODULES` is listed.

## Reference

Generated from the code. Autodoc only works in reStructuredText, so these
directives sit in `eval-rst` blocks.

```{eval-rst}
.. autoclass:: metarelay.schemas.SchemaDefinition
   :members: latest_version, model, load_to_nwb

.. autoclass:: metarelay.schemas.NdxTarget

.. autofunction:: metarelay.schemas.register_definition

.. autopydantic_model:: metarelay.SchemaModel

.. autofunction:: metarelay.upgrade_record

.. autoclass:: metarelay.SchemaRegistry
   :members: register, register_migration, versions, latest_version, upgrade_payload,
      json_schema, validate_payload

.. autofunction:: metarelay.testing.check_schema_definition
```

### MetaRelay's schemas

```{eval-rst}
.. automodule:: metarelay.schemas.devices
   :members:
   :exclude-members: SCHEMAS, NDX_OPHYS_DEVICES, WavelengthRange

.. automodule:: metarelay.schemas.fiber_photometry
   :members:
   :exclude-members: SCHEMAS, FIBER_PHOTOMETRY, NDX_FIBER_PHOTOMETRY

.. automodule:: metarelay.schemas.microscopy
   :members:
   :exclude-members: SCHEMAS, MICROSCOPE, MICROSCOPY_EXPERIMENT_METADATA,
      PLANAR_MICROSCOPY_STATIC_IMAGE, NDX_MICROSCOPY

.. automodule:: metarelay.schemas.subject
   :members:
   :exclude-members: SCHEMAS, SUBJECT, ISO_8601_AGE_PATTERN

.. automodule:: metarelay.schemas.ndx
   :members: NdxModel, ndx_required, metarelay_extension, is_metarelay_extension,
      missing_ndx_fields, require_ndx_fields, ndx_kwargs, ndx_name

.. autofunction:: metarelay.schemas.devices.nwb.add_device

.. autofunction:: metarelay.schemas.devices.nwb.to_ndx

.. autofunction:: metarelay.schemas.fiber_photometry.nwb.add_fiber_photometry

.. autofunction:: metarelay.schemas.subject.nwb.add_subject
```
