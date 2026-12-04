"""Chronoxiv's current building-block values, as MetaRelay payloads.

Transcribed by hand, as data, from Chronoxiv (read for its values only):

- ``TEJEDA``: ``nwb_presets.tejeda_equipment_profile()``, both light paths.
- ``EXPANDED``: ``tests/test_nwb_pipeline.py``
  ``test_expanded_equipment_and_implant_fields_reach_extension_objects``,
  the Tejeda profile with every extra field that test sets, its implant,
  and the subject from that file's ``_ready_document``.
- ``UNKNOWN_TITER``: ``test_documented_unknown_titer_reaches_validated_nwb_as_nan``.
- ``BILATERAL``: ``test_bilateral_rich_components_require_separate_hemispheres``.
- ``LEGACY_V3``: ``tests/data/legacy/local/local_v3/`` (``Equipment/equipment.json``,
  ``Implants/M1.json``, and subject M1 of ``nwb_metadata.json``). M2 and M3
  hold the same values.

Each is ``{"devices": [(schema_id, payload), ...], "fiber_photometry": ...,
"subject": ...}``. The renames chronoxiv#68 must make are listed in
``test_fiber_photometry.TestChronoxivValues``.
"""

from __future__ import annotations

from typing import Any

CUBE = "FMC7_E1(400-410)_F1(420-450)_E2(460-490)_F2(500-540)_E3(555-570)_F3(580-680)_S"
EXCITATION_FILTER = "Doric fluorescence mini-cube excitation filter."
DORIC_DETECTOR = {
    "manufacturer": "Doric Lenses",
    "model_number": "DFD_FOA_FC",
    "description": "Doric fluorescence detector amplifier",
    "detector_type": "Silicon photodiode",
    "gain": 1.0,
}
CUBE_PART = {"manufacturer": "Doric Lenses", "model_number": CUBE}
FIBER_MODEL = {
    "name": "fiber-cable",
    "description": "Doric fiber cable",
    "manufacturer": "Doric Lenses",
    "model_number": "B280-4604-4.1",
    "numerical_aperture": 0.66,
    "core_diameter_in_um": 400.0,
}


def _path_devices(path: str, led: dict[str, Any], detector: str, excitation: dict[str, Any]):
    """The Tejeda devices of one light path, named ``<path>-<Chronoxiv name>``."""
    return [
        (
            "devices.excitation_source",
            {
                "name": f"{path}-{led['name']}",
                "model": {
                    "name": f"{path}-{led['name']}-model",
                    "manufacturer": "Thorlabs",
                    "source_type": "LED",
                    "excitation_mode": "one-photon",
                    **{key: value for key, value in led.items() if key != "name"},
                },
            },
        ),
        (
            "devices.photodetector",
            {
                "name": f"{path}-{detector}",
                "model": {"name": f"{path}-{detector}-model", **DORIC_DETECTOR},
            },
        ),
        (
            "devices.band_optical_filter",
            {
                "name": f"{path}-{excitation['name']}",
                "model": {
                    "name": f"{path}-{excitation['name']}-model",
                    **CUBE_PART,
                    "filter_type": "Bandpass",
                    "description": EXCITATION_FILTER,
                    **{key: value for key, value in excitation.items() if key != "name"},
                },
            },
        ),
        (
            "devices.band_optical_filter",
            {
                "name": f"{path}-emission-filter-520",
                "model": {
                    "name": f"{path}-emission-filter-520-model",
                    **CUBE_PART,
                    "filter_type": "Bandpass",
                    "center_wavelength_in_nm": 520.0,
                    "bandwidth_in_nm": 40.0,
                    "description": "Doric fluorescence mini-cube emission filter.",
                },
            },
        ),
        (
            "devices.dichroic_mirror",
            {
                "name": f"{path}-dichroic-mirror",
                "model": {
                    "name": f"{path}-dichroic-mirror-model",
                    **CUBE_PART,
                    "description": "Doric seven-port fluorescence mini-cube dichroic mirror.",
                },
            },
        ),
    ]


SIGNAL = _path_devices(
    "signal",
    {
        "name": "calcium-excitation-source",
        "description": "Thorlabs M470F3 LED for calcium excitation",
        "model_number": "M470F3",
        "wavelength_range_in_nm": [465.0, 485.0],
    },
    "photodetector-470",
    {"name": "excitation-filter-470", "center_wavelength_in_nm": 475.0, "bandwidth_in_nm": 30.0},
)
REFERENCE = _path_devices(
    "reference",
    {
        "name": "isobestic-excitation-source",
        "description": "Thorlabs M405FP1 LED for isobestic excitation",
        "model_number": "M405FP1",
        "wavelength_range_in_nm": [400.0, 410.0],
    },
    "photodetector-405",
    {"name": "excitation-filter-405", "center_wavelength_in_nm": 405.0, "bandwidth_in_nm": 10.0},
)
WAVELENGTHS = {"signal": (470.0, 520.0), "reference": (405.0, 520.0)}


def _row(path: str, fiber: str, indicator: str, location: str, **extra: Any) -> dict[str, Any]:
    """The table row of one fiber and one Tejeda light path."""
    excitation_filter = "excitation-filter-470" if path == "signal" else "excitation-filter-405"
    source = "calcium-excitation-source" if path == "signal" else "isobestic-excitation-source"
    detector = "photodetector-470" if path == "signal" else "photodetector-405"
    return {
        "location": location,
        "excitation_wavelength_in_nm": WAVELENGTHS[path][0],
        "emission_wavelength_in_nm": WAVELENGTHS[path][1],
        "indicator": indicator,
        "optical_fiber": fiber,
        "excitation_source": f"{path}-{source}",
        "photodetector": f"{path}-{detector}",
        "dichroic_mirror": f"{path}-dichroic-mirror",
        "excitation_filter": f"{path}-{excitation_filter}",
        "emission_filter": f"{path}-emission-filter-520",
        **extra,
    }


def _fiber(name: str, model: dict[str, Any], insertion: dict[str, Any]) -> tuple[str, dict]:
    return ("devices.optical_fiber", {"name": name, "model": model, "fiber_insertion": insertion})


def _fiber_photometry(rows: list[dict], indicators: list[dict]) -> dict[str, Any]:
    return {
        "name": "fiber_photometry",
        "fiber_photometry_table": {
            "name": "fiber_photometry_table",
            "description": "Fiber photometry metadata for M1.",
            "rows": rows,
        },
        "fiber_photometry_indicators": indicators,
    }


READY_SUBJECT = {
    "subject_id": "M1",
    "species": "Mus musculus",
    "sex": "M",
    "date_of_birth": "2024-10-01",
    "age": "P92D",
}
GCAMP_ROWS_FIBER = "primary-optical-fiber"
READY_INSERTION = {
    "insertion_position_ap_in_mm": -3.0,
    "insertion_position_ml_in_mm": -0.5,
    "insertion_position_dv_in_mm": 0.0,
    "depth_in_mm": 4.0,
    "position_reference": "Bregma",
    "hemisphere": "left",
}


def _with(devices: list[tuple[str, dict]], name: str, **changes: Any) -> list[tuple[str, dict]]:
    """``devices`` with the one named ``name`` changed: ``model`` merges, the rest replace."""
    changed = []
    for schema_id, payload in devices:
        if payload["name"] == name:
            payload = {
                **payload,
                **changes,
                "model": {**payload["model"], **changes.get("model", {})},
            }
        changed.append((schema_id, payload))
    return changed


TEJEDA: dict[str, Any] = {"devices": [*SIGNAL, *REFERENCE]}

EDGE_EMISSION_FILTER = (
    "devices.edge_optical_filter",
    {
        "name": "signal-emission-filter-520",
        "model": {
            "name": "signal-emission-filter-520-model",
            **CUBE_PART,
            "filter_type": "Longpass",
            "cut_wavelength_in_nm": 500.0,
            "description": "Doric fluorescence mini-cube emission filter.",
        },
    },
)
"""The signal emission filter, made an edge filter (Chronoxiv's ``filter_model: "edge"``)."""
EXPANDED_SIGNAL = [
    EDGE_EMISSION_FILTER
    if payload["name"] == "signal-emission-filter-520"
    else (schema_id, payload)
    for schema_id, payload in _with(
        _with(
            SIGNAL,
            "signal-calcium-excitation-source",
            serial_number="LED-001",
            power_in_W=0.7,
        ),
        "signal-dichroic-mirror",
        model={
            "cut_off_wavelength_in_nm": 550.0,
            "reflection_band_in_nm": [490.0, 520.0],
            "transmission_band_in_nm": [450.0, 480.0],
            "angle_of_incidence_in_degrees": 45.0,
        },
    )
]
EXPANDED: dict[str, Any] = {
    "devices": [
        _fiber(
            GCAMP_ROWS_FIBER,
            {
                **FIBER_MODEL,
                "active_length_in_mm": 2.0,
                "ferrule_name": "Ceramic ferrule",
                "ferrule_model": "CF-1",
                "ferrule_diameter_in_mm": 1.25,
            },
            {
                "insertion_position_ap_in_mm": -3.1,
                "insertion_position_ml_in_mm": -0.5,
                "insertion_position_dv_in_mm": 0.0,
                "depth_in_mm": 4.5,
                "position_reference": "Bregma at cortical surface",
                "hemisphere": "left",
                "insertion_angle_pitch_in_deg": 0.0,
            },
        ),
        *EXPANDED_SIGNAL,
        *REFERENCE,
    ],
    "fiber_photometry": _fiber_photometry(
        [
            _row(
                path,
                GCAMP_ROWS_FIBER,
                "gcamp",
                "ventral tegmental area",
                notes="Implanted after viral expression.",
                coordinates=[0.0, 0.0, 0.0],
            )
            for path in ("signal", "reference")
        ],
        [
            {
                "name": "gcamp",
                "label": "GCaMP7s",
                "viral_vector_injection": {
                    "name": "gcamp-injection",
                    "location": "VTA",
                    "hemisphere": "left",
                    "reference": "Bregma",
                    "ap_in_mm": -3.1,
                    "ml_in_mm": -0.5,
                    "dv_in_mm": -4.5,
                    "volume_in_uL": 0.5,
                    "pitch_in_deg": 0.0,
                    "injection_date": "2024-10-01",
                    "viral_vector": {
                        "name": "aav-gcamp",
                        "construct_name": "AAV-GCaMP7s",
                        "manufacturer": "Vector Core",
                        "titer_in_vg_per_ml": 1e12,
                    },
                },
            }
        ],
    ),
    "subject": READY_SUBJECT,
}

UNKNOWN_TITER_REASON = "The collaborator did not record the viral titer for WTKLight."
UNKNOWN_TITER: dict[str, Any] = {
    "devices": [_fiber(GCAMP_ROWS_FIBER, FIBER_MODEL, READY_INSERTION), *SIGNAL, *REFERENCE],
    "fiber_photometry": _fiber_photometry(
        [_row(path, GCAMP_ROWS_FIBER, "gcamp", "VTA") for path in ("signal", "reference")],
        [
            {
                "name": "gcamp",
                "label": "GCaMP",
                "viral_vector_injection": {
                    "name": "injection",
                    "location": "mPFC",
                    "hemisphere": "left",
                    "reference": "bregma",
                    "ap_in_mm": 1.7,
                    "ml_in_mm": -0.3,
                    "dv_in_mm": -2.6,
                    "volume_in_uL": 0.2,
                    "injection_date": "2024-10-01",
                    "viral_vector": {
                        "name": "aav-klight",
                        "construct_name": "kLight1.3",
                        "manufacturer": "Vector Core",
                        "titer_in_vg_per_ml": None,
                        "titer_unknown_reason": UNKNOWN_TITER_REASON,
                        "description": "Source vector notes.",
                    },
                },
            }
        ],
    ),
    "subject": READY_SUBJECT,
}

BILATERAL_VECTOR = {
    "name": "aav-gcamp",
    "construct_name": "AAV-GCaMP",
    "manufacturer": "Vector Core",
    "titer_in_vg_per_ml": 1e12,
}


def _bilateral_injection(side: str) -> dict[str, Any]:
    return {
        "name": f"bilateral-injection-{side}",
        "location": "VTA",
        "hemisphere": side,
        "reference": "Bregma",
        "ap_in_mm": -3.1,
        "ml_in_mm": 0.0,
        "dv_in_mm": -4.5,
        "volume_in_uL": 0.5,
        "injection_date": "2024-10-01",
        "viral_vector": BILATERAL_VECTOR,
    }


def _bilateral_insertion(side: str) -> dict[str, Any]:
    return {
        "insertion_position_ap_in_mm": -3.1,
        "insertion_position_ml_in_mm": 0.0,
        "insertion_position_dv_in_mm": 0.0,
        "depth_in_mm": 4.5,
        "position_reference": "Bregma",
        "hemisphere": side,
    }


SIDES = ("left", "right")
BILATERAL: dict[str, Any] = {
    "devices": [
        *(
            _fiber(f"primary-{side}-optical-fiber", FIBER_MODEL, _bilateral_insertion(side))
            for side in SIDES
        ),
        *SIGNAL,
        *REFERENCE,
    ],
    "fiber_photometry": _fiber_photometry(
        [
            _row(path, f"primary-{side}-optical-fiber", f"gcamp-{side}", "VTA")
            for side in SIDES
            for path in ("signal", "reference")
        ],
        [
            {
                "name": f"gcamp-{side}",
                "label": "GCaMP",
                "viral_vector_injection": _bilateral_injection(side),
            }
            for side in SIDES
        ],
    ),
    "subject": READY_SUBJECT,
}
"""Chronoxiv's one ``"both"`` injection and insertion, as one per hemisphere.
NDX links an indicator to one injection, so the indicator is split too. Both
injections share the vector."""

BILATERAL_AS_CHRONOXIV_HAS_IT = {
    "injection": {**_bilateral_injection("both"), "name": "bilateral-injection"},
    "fiber_insertion": _bilateral_insertion("both"),
}
"""The ``"both"`` values before the split, which the models refuse."""

_NULL_MODEL = {"name": None, "manufacturer": None, "model_number": None, "description": None}
LEGACY_V3: dict[str, Any] = {
    "devices": [
        (
            "devices.optical_fiber",
            {
                "name": "left-vta-optical-fiber",
                "description": None,
                "serial_number": None,
                "model": {
                    **_NULL_MODEL,
                    "numerical_aperture": None,
                    "core_diameter_in_um": None,
                    "active_length_in_mm": None,
                    "ferrule_name": None,
                    "ferrule_model": None,
                    "ferrule_diameter_in_mm": None,
                },
                "fiber_insertion": {
                    "depth_in_mm": 4.0,
                    "insertion_position_ap_in_mm": -3.0,
                    "insertion_position_ml_in_mm": -0.5,
                    "insertion_position_dv_in_mm": 0.0,
                    "position_reference": None,
                    "hemisphere": "left",
                    "insertion_angle_pitch_in_deg": None,
                    "insertion_angle_yaw_in_deg": None,
                    "insertion_angle_roll_in_deg": None,
                },
            },
        ),
        (
            "devices.excitation_source",
            {
                "name": None,
                "description": None,
                "serial_number": None,
                "power_in_W": None,
                "intensity_in_W_per_m2": None,
                "exposure_time_in_s": None,
                "model": {
                    **_NULL_MODEL,
                    "source_type": None,
                    "excitation_mode": None,
                    "wavelength_range_in_nm": None,
                },
            },
        ),
        (
            "devices.photodetector",
            {
                "name": None,
                "description": None,
                "serial_number": None,
                "model": {
                    **_NULL_MODEL,
                    "detector_type": None,
                    "wavelength_range_in_nm": None,
                    "gain": None,
                    "gain_unit": None,
                },
            },
        ),
    ],
    "fiber_photometry": {
        "name": "fiber_photometry",
        "fiber_photometry_table": {
            "name": "fiber_photometry_table",
            "description": None,
            "rows": [
                {
                    "location": "VTA",
                    "coordinates": None,
                    "notes": None,
                    "excitation_wavelength_in_nm": None,
                    "emission_wavelength_in_nm": None,
                    "indicator": "gcamp",
                    "optical_fiber": "left-vta-optical-fiber",
                    "excitation_source": None,
                    "photodetector": None,
                    "excitation_filter": None,
                    "emission_filter": None,
                    "dichroic_mirror": None,
                }
            ],
        },
        "fiber_photometry_indicators": [
            {
                "name": "gcamp",
                "label": "GCaMP",
                "manufacturer": None,
                "description": None,
                "viral_vector_injection": None,
            }
        ],
    },
    "subject": {
        "subject_id": "M1",
        "species": None,
        "sex": None,
        "date_of_birth": None,
        "description": None,
        "genotype": None,
        "strain": None,
    },
}
"""Sparse: Chronoxiv saved these before the devices were filled in."""

ALL = {
    "tejeda": TEJEDA,
    "expanded": EXPANDED,
    "unknown-titer": UNKNOWN_TITER,
    "bilateral": BILATERAL,
    "legacy-v3": LEGACY_V3,
}
