# ADR 0005: Target format for the planar immunostaining MVP

- **Status:** Proposed 2026-12-17. The models are built; the builder waits
  on DANDI and on the `ndx-ophys-devices` 0.4 move.
- **Issue:** [#11](https://github.com/nimh-dsst/MetaRelay/issues/11),
  microscopy schemas for the planar immunostaining MVP (plan §3.4, D4).
- **Asked upstream:** [dandi/helpdesk#213](https://github.com/dandi/helpdesk/discussions/213),
  posted by Josh Lawrimore (DSST) 2026-11-03. No reply as of 2026-12-17.
- **Tested against:** a throwaway environment with `ndx-microscopy` 0.4.0,
  `ndx-ophys-devices` 0.4.0, `pynwb` 4.2.0, `hdmf` 6.3.0, and
  `nwbinspector` 0.7.2. Not MetaRelay code. The script is in the appendix.

## Context

Goal 1b names `ndx-microscopy` as the target for microscopy metadata, and
Goal 2 builds Chronoxiv's microscopy forms and NWB export on it. DSST chose
simple planar immunostaining as the MVP: still 2D images of stained tissue
slices.

Issue #11 asks two things before schema work starts:

1. The target format is confirmed with the DANDI developers.
2. The field list is agreed with DSST.

Neither has happened. This ADR lays out the options and what we found, so
DSST can take a concrete proposal to DANDI and to the lab.

The issue asks DANDI which *NWB extension* to use. The question DSST posted
is broader. DANDI's
[data standards page](https://docs.dandiarchive.org/getting-started/data-standards)
says: "For microscopy data from immunostaining, we are using the BIDS
extension for microscopy." So the real choice is NWB or BIDS.

## Options

### A. NWB with `ndx-microscopy`

`ndx-microscopy` 0.4.0 has a type for still images,
`PlanarMicroscopyStaticImage`, as well as the time series types it was built
around. A stained slice maps onto it like this:

```
PlanarMicroscopyStaticImage    the 2D image, data [height, width]
├─ MicroscopyRig               microscope + excitation source, filters, dichroic,
│                              photodetector, objective lens
├─ MicroscopyChannel           excitation and emission wavelength, indicator
└─ PlanarImagingSpace          anatomical target, pixel size, dimensions,
                               field-of-view center (StereotacticPosition)
```

The spike in the appendix builds this, writes it to a file, and reads it
back. `pynwb.validate` reports no errors. `nwbinspector` reports only
best-practice notes (missing descriptions, experimenter, institution, and
keywords).

What doesn't fit:

- **No antibody fields.** The stain has to be an `Indicator`, so primary
  antibody, secondary antibody, and dilution go in `label` and
  `description` as free text.
- **No fixation, embedding, or slice thickness.** These would need
  MetaRelay extension fields (`metarelay_extension`) or a lab metadata
  record of our own.
- **`ndx-microscopy` 0.4.0 can't be installed with fiber photometry today.**
  See [The version conflict](#the-version-conflict).

### B. BIDS microscopy

The [BIDS microscopy spec](https://bids-specification.readthedocs.io/en/stable/modality-specific-files/microscopy.html)
stores each image as a file (PNG, TIFF, OME-TIFF, or OME-Zarr) with a JSON
sidecar, in a folder layout such as
`sub-M1/micr/sub-M1_sample-slice3_stain-GFAP_<suffix>.ome.zarr`.

It has fields made for stained tissue:

| Field | Level |
| --- | --- |
| `SampleStaining` (one per channel allowed) | RECOMMENDED |
| `SamplePrimaryAntibody`, `SampleSecondaryAntibody` (RRID, or name, supplier, and catalog number) | RECOMMENDED |
| `BodyPart`, `BodyPartDetails` | RECOMMENDED |
| `SampleFixation`, `SampleEmbedding`, `SliceThickness` | OPTIONAL |
| `PixelSize`, `PixelSizeUnits` | REQUIRED |
| `Magnification`, `NumericalAperture`, `Immersion` | OPTIONAL |
| `Manufacturer`, `ManufacturersModelName`, `DeviceSerialNumber` | RECOMMENDED |

OME-Zarr is also what vizarr, Goal 2's viewer, displays.

What it costs:

- **A second output format.** MetaRelay's builders write NWB. BIDS needs a
  `to_bids` builder that writes sidecars and file names instead.
- **Less detail about the hardware.** BIDS names the microscope and the
  objective but has no excitation source, filter, or dichroic objects, so
  most of the shared device models (#9) don't carry over.
- **A scope change.** Goal 2 says "Export of NWB files." DSST would need to
  agree to a BIDS export instead, or alongside it.
- **Mixing formats in one dandiset is unconfirmed.** That is DSST's open
  question to DANDI.

### C. NWB core only

NWB core has `Images` and `GrayscaleImage`/`RGBImage`, with no microscope,
channel, or imaging-space types. Everything beyond the pixels would be free
text. Listed for completeness; it describes the least and is not
recommended.

## The version conflict

Option A can't be installed next to MetaRelay's current NWB extra:

| Package | Needs `ndx-ophys-devices` |
| --- | --- |
| MetaRelay's device models (#9) | 0.3.1 |
| `ndx-fiber-photometry` 0.2.4 (latest release) | `>=0.3.1,<0.4` |
| `ndx-microscopy` 0.4.0 (the only release with still images) | `>=0.4,<0.5` |

Older `ndx-microscopy` releases pin `ndx-ophys-devices` 0.2.0 (0.3.0) or
have no still image type (0.2.1).

`ndx-fiber-photometry`'s main branch already requires
`ndx-ophys-devices>=0.4.0,<0.5`, but no release has it yet. Once one does,
MetaRelay can move both modalities to `ndx-ophys-devices` 0.4. That move
changes models #9 already ships:

| `ndx-ophys-devices` 0.4.0 change | MetaRelay change |
| --- | --- |
| `OpticalLens`, `OpticalLensModel` → `ObjectiveLens`, `ObjectiveLensModel` | Rename the model and the `devices.optical_lens` record |
| `FiberInsertion` and `LensPositioning` removed; `StereotacticPosition` added | Rework fiber and lens placement |
| `ViralVectorInjection`: 11 coordinate and angle fields → `viral_injection_coordinates` | Rework the injection model |
| `gain`, `gain_unit` move from `PhotodetectorModel` to `Photodetector` | Move two fields |
| `PulsedExcitationSource` adds `pulse_width_in_s` | Add a field |

These are schema changes to records labs may already hold, so each needs a
new schema version and a migration.

## Draft field list for DSST

A starting point for DSST's field discovery with the lab (D4). Each row is
something a lab would record about one stained slice image. The last two
columns show where it lands in each option.

| What the lab records | `ndx-microscopy` 0.4 | BIDS microscopy | Reuses #9 |
| --- | --- | --- | --- |
| Microscope maker and model | `MicroscopeModel.manufacturer`, `name`, `model_number` | `Manufacturer`, `ManufacturersModelName` | No (new) |
| Imaging technique (confocal, widefield) | `Microscope.technique` | `ImageAcquisitionProtocol` (free text) | No (new) |
| Objective: magnification, NA | `ObjectiveLensModel.magnification`, `numerical_aperture` | `Magnification`, `NumericalAperture` | Yes, renamed |
| Immersion (air, oil, water) | Not modeled | `Immersion` | No |
| Light source and power | `ExcitationSource` | Not modeled | Yes |
| Filters, dichroic, detector | `MicroscopyRig` links | Not modeled | Yes |
| Channel: excitation and emission wavelength | `MicroscopyChannel` | Not modeled (per-channel stain only) | No (new) |
| Stain or fluorophore | `Indicator.label` | `SampleStaining` | Yes |
| Primary and secondary antibody, dilution | `Indicator.description` (free text) | `SamplePrimaryAntibody`, `SampleSecondaryAntibody` | No |
| Fixation, embedding, slice thickness | Not modeled | `SampleFixation`, `SampleEmbedding`, `SliceThickness` | No |
| Brain region | `PlanarImagingSpace.anatomical_target` | `BodyPart`, `BodyPartDetails` | No (new) |
| Field-of-view position | `fov_center_coordinates` (`StereotacticPosition`) | Not modeled | No (new in devices 0.4) |
| Pixel size, image size | `pixel_size_in_um`, `dimensions_in_pixels` | `PixelSize`, `PixelSizeUnits` | No (new) |
| Subject | NWB `Subject` | `participants.tsv` | Yes (`nwb.subject`) |

Questions for DSST and the lab:

- Which of these do they record today, and where (LabArchives page, image
  file metadata, a spreadsheet)?
- Do they need antibody details as separate, searchable fields, or is free
  text enough?
- One image per stain, or several stains as channels in one image?
- Which image formats come off the microscope (CZI, ND2, OME-TIFF)?

## Proposed decision

Most of the work is the same for NWB and BIDS: the models of what a lab
records about each image. Only the last step, writing a file, depends on
the answer. So:

1. **Build the models now, without a builder.** `metarelay.schemas.microscopy`
   maps onto `ndx-microscopy` 0.4.0 names, with examples and JSON Schema,
   and no `to_nwb`. Records name devices by NWB name, as fiber photometry
   does, so the models don't depend on the installed `ndx-ophys-devices`.
   The field list is a draft until DSST agrees on it.
2. **Ask DSST to follow up on dandi/helpdesk#213** with two concrete
   questions: can one dandiset hold NWB fiber photometry and BIDS
   microscopy, and if not, is `PlanarMicroscopyStaticImage` acceptable for
   immunostaining?
3. **Ask CatalystNeuro** whether an `ndx-fiber-photometry` release on
   `ndx-ophys-devices` 0.4 is planned.
4. **Move the shared devices to `ndx-ophys-devices` 0.4 as its own issue
   and PR,** after that release and after Chronoxiv's move onto MetaRelay's
   models (chronoxiv#113) merges, since that PR builds on the device fields
   that change. MetaRelay first, then Chronoxiv.
5. **Then add the last step.** If DANDI accepts NWB: `to_nwb` and a test
   that writes and reads back an NWB file, with MetaRelay extension fields
   for antibodies, fixation, and slice thickness where the lab needs them.
   If DANDI requires BIDS: revise #11's acceptance criteria and chronoxiv#72
   with DSST, rename fields to follow BIDS where they differ, and write a
   `to_bids` builder instead.

If DANDI says NWB before the release, `ndx-fiber-photometry` 0.2.4 works
with `ndx-ophys-devices` 0.4 in practice: a forced install wrote, read back,
and validated a fiber photometry table. A `uv` override
(`override-dependencies = ["ndx-ophys-devices>=0.4,<0.5"]`) could bridge
the gap. It only applies to projects installed with `uv` (MetaRelay's dev
environment, CI, and Chronoxiv), not to `pip install metarelay[nwb]`.

## Consequences

- The models unblock Chronoxiv's microscopy forms (chronoxiv#71) and let
  #12 round-trip microscopy records through every backend. Neither needs a
  builder. Both follow the draft field list, so they change if DSST changes
  it.
- Microscopy NWB export (chronoxiv#72) and #11's `to_nwb` criterion wait on
  DANDI's answer and the `ndx-ophys-devices` 0.4 move.
- The 0.4 move changes released records (`devices.optical_fiber`,
  `devices.photodetector`, `devices.optical_lens`, and
  `fiber_photometry.fiber_photometry`): each needs a new schema version and
  a migration. MetaRelay 0.2.0 and 0.3.0 shipped them, so records outside
  this project may exist.

## Appendix: the spike

Run in a fresh environment, not MetaRelay's:

```sh
uv venv -p 3.12 spike && VIRTUAL_ENV=spike uv pip install ndx-microscopy==0.4.0 nwbinspector
spike/bin/python spike.py && spike/bin/nwbinspector spike.nwb
```

```python
"""Spike: can ndx-microscopy 0.4 hold a planar immunostaining image? Not repo code."""

from datetime import datetime, timezone

import ndx_microscopy as m
import ndx_ophys_devices as dev
import numpy as np
import pynwb
from pynwb import NWBHDF5IO, NWBFile

f = NWBFile("Immunostained coronal slice", "spike-1", datetime(2026, 12, 17, tzinfo=timezone.utc))
f.subject = pynwb.file.Subject(subject_id="M1", species="Mus musculus", sex="M", age="P92D")

scope_model = m.MicroscopeModel(name="LSM 980", manufacturer="Zeiss")
objective_model = dev.ObjectiveLensModel(
    name="Plan-Apochromat 20x 0.8", manufacturer="Zeiss", numerical_aperture=0.8, magnification=20.0
)
laser_model = dev.ExcitationSourceModel(
    name="Diode 488",
    manufacturer="Zeiss",
    source_type="Solid-State Laser",
    excitation_mode="one-photon",
)
for model in (scope_model, objective_model, laser_model):
    f.add_device_model(model)
scope = m.Microscope(name="confocal-1", model=scope_model, technique="confocal")
objective = dev.ObjectiveLens(name="objective-20x", model=objective_model)
laser = dev.ExcitationSource(name="laser-488", model=laser_model, power_in_W=0.002)
for device in (scope, objective, laser):
    f.add_device(device)

rig = m.MicroscopyRig(
    name="confocal-rig",
    description="Confocal for slice imaging",
    microscope=scope,
    excitation_source=laser,
    objective_lens=objective,
)
# No antibody fields exist, so the antibodies and dilutions go in label and description.
stain = dev.Indicator(
    name="gfap-af488",
    label="anti-GFAP + Alexa Fluor 488",
    description="Primary: rabbit anti-GFAP 1:1000; secondary: goat anti-rabbit AF488 1:500",
)
channel = m.MicroscopyChannel(
    name="green",
    excitation_wavelength_in_nm=488.0,
    emission_wavelength_in_nm=520.0,
    indicator=stain,
)
f.add_lab_meta_data(m.MicroscopyExperimentMetadata(microscopy_rigs=[rig], indicators=[stain]))

space = m.PlanarImagingSpace(
    name="slice-3-vta",
    anatomical_target="VTA",
    illumination_pattern=m.PlaneAcquisition(name="plane", description="single optical section"),
    # NWB requires this exact name.
    fov_center_coordinates=dev.StereotacticPosition(
        name="fov_center_coordinates",
        anatomical_target="VTA",
        origin="bregma",
        orientation="RAS",
        x_in_mm=0.5,
        y_in_mm=-3.1,
        z_in_mm=-4.4,
    ),
    pixel_size_in_um=[0.415, 0.415],
    dimensions_in_pixels=[512, 512],
)
image = m.PlanarMicroscopyStaticImage(
    name="slice-3-gfap",
    description="GFAP immunostaining, coronal slice 3",
    microscopy_channel=channel,
    microscopy_rig=rig,
    planar_imaging_space=space,
    data=np.random.default_rng(0).integers(0, 4096, (512, 512), dtype=np.uint16),
)
f.add_acquisition(image)

with NWBHDF5IO("spike.nwb", "w") as io:
    io.write(f)
with NWBHDF5IO("spike.nwb", "r") as io:
    back = io.read().acquisition["slice-3-gfap"]
    assert back.data.shape == (512, 512)
    assert back.microscopy_channel.indicator.label == "anti-GFAP + Alexa Fluor 488"
    assert back.planar_imaging_space.anatomical_target == "VTA"
    assert back.microscopy_rig.objective_lens.model.numerical_aperture == 0.8
print(pynwb.validate(path="spike.nwb"))
```
