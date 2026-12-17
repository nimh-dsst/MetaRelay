"""The fiber-photometry record: what it accepts, Chronoxiv's values, and the NWB it builds.

The checks every schema module passes (examples, JSON Schema, golden files)
run in test_modules.py.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import pytest
from pydantic import ConfigDict

from metarelay import SchemaRegistry, ValidationError
from metarelay.schemas import builtin_definitions, register_definition
from metarelay.schemas.devices import FiberInsertion, ViralVectorInjection
from metarelay.schemas.fiber_photometry import (
    FIBER_PHOTOMETRY,
    FiberPhotometry,
    FiberPhotometryTable,
    FiberPhotometryTableRow,
)
from metarelay.schemas.ndx import missing_ndx_fields, require_ndx_fields
from metarelay.schemas.subject import SUBJECT, Subject
from tests.schemas import chronoxiv_values
from tests.schemas.nwb_checks import assert_matches, assert_valid_nwb, new_nwbfile, write_and_read

DEFINITIONS = {definition.schema_id: definition for definition in builtin_definitions()}
EXAMPLE = FIBER_PHOTOMETRY.examples[1][0]
COMPLETE = {name: values for name, values in chronoxiv_values.ALL.items() if name != "legacy-v3"}
"""The Chronoxiv values with every field NWB needs. ``tejeda`` is devices only."""
BUILDABLE = {name: values for name, values in COMPLETE.items() if "fiber_photometry" in values}


def payload(**changes: Any) -> dict[str, Any]:
    """The schema's example, with top-level fields changed."""
    return {**EXAMPLE, **changes}


def with_rows(*rows: dict[str, Any]) -> dict[str, Any]:
    """The example with these table rows, each merged over the example's row."""
    table = EXAMPLE["fiber_photometry_table"]
    first = table["rows"][0]
    return payload(fiber_photometry_table={**table, "rows": [{**first, **row} for row in rows]})


def device_payloads(values: dict[str, Any]) -> list[Any]:
    return [
        DEFINITIONS[schema_id].model.model_validate(device)
        for schema_id, device in values["devices"]
    ]


# -- Models ---------------------------------------------------------------------


class TestModel:
    def test_a_partly_filled_record_validates(self) -> None:
        assert FiberPhotometry.model_validate({}).fiber_photometry_table is None
        partial = FiberPhotometry.model_validate(
            {"fiber_photometry_table": {"rows": [{"location": "VTA"}]}}
        )
        assert partial.fiber_photometry_table.rows[0].indicator is None

    def test_the_example_is_complete(self) -> None:
        assert missing_ndx_fields(FiberPhotometry.model_validate(EXAMPLE)) == []

    def test_a_record_without_commanded_voltage_keeps_its_normal_form(self) -> None:
        # The column was added to version 1: a record stored before it has
        # the same normal form, and so the same checksum, as before.
        registry = SchemaRegistry()
        register_definition(FIBER_PHOTOMETRY, registry)
        normal = registry.validate_payload(FIBER_PHOTOMETRY.schema_id, 1, EXAMPLE)
        assert "commanded_voltage_series" not in normal["fiber_photometry_table"]["rows"][0]
        assert normal == EXAMPLE

    def test_lists_missing_fields_inside_rows_and_indicators_by_index(self) -> None:
        record = FiberPhotometry.model_validate(
            payload(
                fiber_photometry_table={
                    "name": "fiber_photometry_table",
                    "description": "d",
                    "rows": [EXAMPLE["fiber_photometry_table"]["rows"][0], {"location": "VTA"}],
                },
                fiber_photometry_indicators=[{"name": "gcamp"}],
            )
        )
        assert missing_ndx_fields(record) == [
            "fiber_photometry_table.rows[1].excitation_wavelength_in_nm",
            "fiber_photometry_table.rows[1].emission_wavelength_in_nm",
            "fiber_photometry_table.rows[1].indicator",
            "fiber_photometry_table.rows[1].optical_fiber",
            "fiber_photometry_table.rows[1].excitation_source",
            "fiber_photometry_table.rows[1].photodetector",
            "fiber_photometry_indicators[0].label",
        ]

    @pytest.mark.parametrize("rows", [[], None], ids=["empty", "none"])
    def test_no_rows_is_missing(self, rows: list[Any] | None) -> None:
        # NWB needs at least one row: a table without any doesn't validate.
        table = {**EXAMPLE["fiber_photometry_table"], "rows": rows}
        record = FiberPhotometry.model_validate(payload(fiber_photometry_table=table))
        assert missing_ndx_fields(record) == ["fiber_photometry_table.rows"]

    def test_a_row_is_marked_as_a_row_of_the_table_not_as_the_table(self) -> None:
        registry = SchemaRegistry()
        register_definition(FIBER_PHOTOMETRY, registry)
        defs = registry.json_schema(FIBER_PHOTOMETRY.schema_id, 1)["$defs"]
        row = defs["FiberPhotometryTableRow"]
        assert row["x-ndx-row-of"] == "FiberPhotometryTable"
        assert "x-ndx-type" not in row
        assert defs["FiberPhotometryTable"]["x-ndx-type"] == "FiberPhotometryTable"

    def test_a_row_subclass_with_its_own_json_schema_extra_stays_a_row(self) -> None:
        class Documented(FiberPhotometryTableRow):
            model_config = ConfigDict(json_schema_extra={"examples": [{}]})

        schema = Documented.model_json_schema()
        assert schema["examples"] == [{}]
        assert schema["x-ndx-row-of"] == "FiberPhotometryTable"
        assert "x-ndx-type" not in schema

    def test_an_incomplete_row_is_named_as_a_row(self) -> None:
        with pytest.raises(ValidationError, match="Can't build NWB FiberPhotometryTable row "):
            require_ndx_fields(FiberPhotometryTableRow(location="VTA"))

    def test_no_indicators_is_missing(self) -> None:
        record = FiberPhotometry.model_validate(payload(fiber_photometry_indicators=[]))
        assert missing_ndx_fields(record) == ["fiber_photometry_indicators"]

    def test_indicator_names_are_unique(self) -> None:
        indicator = EXAMPLE["fiber_photometry_indicators"][0]
        with pytest.raises(ValidationError, match=r"indicator names must be unique.*'gcamp'"):
            FiberPhotometry.model_validate(
                payload(fiber_photometry_indicators=[indicator, {"name": "gcamp"}])
            )

    @pytest.mark.parametrize("name", ["rig/fiber", "."])
    @pytest.mark.parametrize("column", ["optical_fiber", "excitation_filter", "indicator"])
    def test_a_row_names_objects_by_a_name_nwb_accepts(self, column: str, name: str) -> None:
        with pytest.raises(ValidationError, match=column):
            FiberPhotometry.model_validate(with_rows({column: name}))

    @pytest.mark.parametrize("name", ["rig/fp", ".", "..", "a\x00b"])
    def test_the_container_and_table_names_are_ones_nwb_accepts(self, name: str) -> None:
        with pytest.raises(ValidationError) as caught:
            FiberPhotometry.model_validate(payload(name=name))
        assert [detail["loc"] for detail in caught.value.details] == [("name",)]
        table = {**EXAMPLE["fiber_photometry_table"], "name": name}
        with pytest.raises(ValidationError) as caught:
            FiberPhotometry.model_validate(payload(fiber_photometry_table=table))
        assert [detail["loc"] for detail in caught.value.details] == [
            ("fiber_photometry_table", "name")
        ]

    @pytest.mark.parametrize(
        "name",
        [
            "fiber_photometry_indicators",
            "fiber_photometry_viruses",
            "fiber_photometry_virus_injections",
        ],
    )
    def test_the_table_cant_take_a_name_the_container_keeps_for_itself(self, name: str) -> None:
        # The FiberPhotometry container has fixed groups by these names, so a
        # table named the same makes a file that can't be read back.
        table = {**EXAMPLE["fiber_photometry_table"], "name": name}
        with pytest.raises(ValidationError, match="FiberPhotometry container") as caught:
            FiberPhotometry.model_validate(payload(fiber_photometry_table=table))
        assert [detail["loc"] for detail in caught.value.details] == [
            ("fiber_photometry_table", "name")
        ]

    @pytest.mark.parametrize(
        ("column", "value"),
        [
            ("notes", "Left VTA."),
            ("coordinates", [0.0, 0.0, 0.0]),
            ("dichroic_mirror", "dichroic-1"),
            ("excitation_filter", "excitation-filter-470"),
            ("emission_filter", "emission-filter-500"),
            ("commanded_voltage_series", "commanded-voltage-470"),
        ],
    )
    def test_an_optional_column_is_in_every_row_or_none(self, column: str, value: Any) -> None:
        record = with_rows(
            {column: value},
            {column: None, "excitation_wavelength_in_nm": 405.0},
            {column: None, "excitation_wavelength_in_nm": 560.0},
        )
        with pytest.raises(
            ValidationError, match=f"{column} in every row .* or in none, but only rows \\[0\\]"
        ) as caught:
            FiberPhotometry.model_validate(record)
        assert [detail["loc"] for detail in caught.value.details] == [
            ("fiber_photometry_table", "rows", 1, column),
            ("fiber_photometry_table", "rows", 2, column),
        ]

    def test_a_row_still_being_filled_in_may_lack_an_optional_column(self) -> None:
        # Only rows with every field NWB requires are compared, so a lab can
        # save a second row before it has filled it in.
        record = FiberPhotometry.model_validate(
            with_rows({}, {"location": "NAc", "indicator": None})
        )
        assert missing_ndx_fields(record) == ["fiber_photometry_table.rows[1].indicator"]
        mixed = with_rows({"notes": "Left VTA."}, {"indicator": None})
        FiberPhotometry.model_validate(mixed)

    def test_a_row_names_one_of_the_record_s_indicators(self) -> None:
        with pytest.raises(
            ValidationError, match="names indicator 'tdtomato', which is not one"
        ) as caught:
            FiberPhotometry.model_validate(with_rows({}, {"indicator": "tdtomato"}))
        assert [detail["loc"] for detail in caught.value.details] == [
            ("fiber_photometry_table", "rows", 1, "indicator")
        ]

    def test_an_indicator_is_checked_only_once_both_sides_are_given(self) -> None:
        FiberPhotometry.model_validate(
            with_rows({"indicator": "tdtomato"}) | {"fiber_photometry_indicators": None}
        )
        FiberPhotometry.model_validate(with_rows({"indicator": None}))
        unnamed = {"label": "tdTomato"}
        FiberPhotometry.model_validate(
            with_rows({"indicator": "tdtomato"})
            | {"fiber_photometry_indicators": [*EXAMPLE["fiber_photometry_indicators"], unnamed]}
        )

    @pytest.mark.parametrize("wavelength", [0.0, -470.0])
    def test_wavelengths_are_positive(self, wavelength: float) -> None:
        with pytest.raises(ValidationError, match="excitation_wavelength_in_nm"):
            FiberPhotometry.model_validate(with_rows({"excitation_wavelength_in_nm": wavelength}))

    def test_coordinates_are_three_numbers(self) -> None:
        with pytest.raises(ValidationError, match="coordinates"):
            FiberPhotometry.model_validate(with_rows({"coordinates": [0.0, 0.0]}))


# -- Chronoxiv's values -----------------------------------------------------------


class TestChronoxivValues:
    """Chronoxiv's current values validate, once chronoxiv#68 renames them.

    The values are in ``chronoxiv_values.py``. To get there from Chronoxiv's
    records, chronoxiv#68 must:

    1. Split each flat device (``ExcitationSourceMetadata``,
       ``PhotodetectorMetadata``, ``OpticalFilterMetadata``,
       ``DichroicMetadata``) into a device and its ``model``. On the device:
       ``name``, ``serial_number``, ``power_in_W``, ``intensity_in_W_per_m2``,
       ``exposure_time_in_s``, and ``instance_description`` as
       ``description``. Everything else goes under ``model``, which needs
       a ``name`` Chronoxiv doesn't have: these use ``<device name>-model``.
    2. Name each device as it is in the NWB file, unique across the file.
       Chronoxiv's preset gives both light paths an "emission-filter-520",
       so these prefix the path: ``<path_id>-<name>``.
    3. Pick the filter record by ``filter_model``: "band" is
       ``devices.band_optical_filter``, "edge" is ``devices.edge_optical_filter``.
       Drop ``filter_model``, and the other kind's fields.
    4. Build the fiber from the profile's ``optical_fiber`` (its ``model``)
       and the insertion's ``optical_fiber`` (``name``, ``description``,
       ``serial_number``). These name it ``<insertion_id>-<name or
       "optical-fiber">``, as Chronoxiv's export does.
    5. Rename ``fiber_insertion`` fields: ``ap_in_mm``, ``ml_in_mm``,
       ``dv_in_mm`` to ``insertion_position_{ap,ml,dv}_in_mm``, and
       ``pitch_in_deg``, ``yaw_in_deg``, ``roll_in_deg`` to
       ``insertion_angle_{pitch,yaw,roll}_in_deg``.
    6. Nest each indicator's injection: ``injection_id`` becomes
       ``viral_vector_injection``, holding ``injections[id].injection`` with
       ``injections[id].viral_vector`` as its ``viral_vector``.
    7. Write an unknown titer (``"NaN"``) as null, keeping
       ``titer_unknown_reason``.
    8. Split a ``"both"`` hemisphere: one injection per hemisphere
       (``<name>-left``, ``<name>-right``), one fiber per hemisphere, and
       one indicator per injection, since NDX links an indicator to one
       injection.
    9. Make one table row per channel binding: the insertion's ``location``,
       ``notes``, and ``coordinates_in_mm`` (as ``coordinates``), the path's
       two wavelengths, and the names of the indicator, the fiber, and the
       path's devices. ``dichroic`` becomes ``dichroic_mirror``.
    10. Build the subject from the subject (its key as ``subject_id``,
        ``species``, ``sex``, ``date_of_birth``, ``description``,
        ``genotype``, ``strain``) and the session's ``age`` and
        ``weight_kg`` (as ``weight``).
    """

    @pytest.mark.parametrize("values", chronoxiv_values.ALL.values(), ids=chronoxiv_values.ALL)
    def test_validates(self, values: dict[str, Any]) -> None:
        device_payloads(values)
        if "fiber_photometry" in values:
            FiberPhotometry.model_validate(values["fiber_photometry"])
            Subject.model_validate(values["subject"])

    @pytest.mark.parametrize("values", COMPLETE.values(), ids=COMPLETE)
    def test_complete_values_have_everything_nwb_needs(self, values: dict[str, Any]) -> None:
        for device in device_payloads(values):
            assert missing_ndx_fields(device) == [], device.name
        if "fiber_photometry" in values:
            record = FiberPhotometry.model_validate(values["fiber_photometry"])
            assert missing_ndx_fields(record) == []

    def test_sparse_legacy_values_validate_but_name_what_nwb_needs(self) -> None:
        values = chronoxiv_values.LEGACY_V3
        record = FiberPhotometry.model_validate(values["fiber_photometry"])
        assert missing_ndx_fields(record) == [
            "fiber_photometry_table.description",
            "fiber_photometry_table.rows[0].excitation_wavelength_in_nm",
            "fiber_photometry_table.rows[0].emission_wavelength_in_nm",
            "fiber_photometry_table.rows[0].excitation_source",
            "fiber_photometry_table.rows[0].photodetector",
        ]
        fiber = device_payloads(values)[0]
        assert missing_ndx_fields(fiber) == [
            "model.name",
            "model.manufacturer",
            "model.numerical_aperture",
        ]

    @pytest.mark.parametrize(
        ("model", "key"),
        [(ViralVectorInjection, "injection"), (FiberInsertion, "fiber_insertion")],
    )
    def test_both_hemispheres_before_the_split_is_refused(self, model: type, key: str) -> None:
        with pytest.raises(ValidationError, match="hemisphere"):
            model.model_validate(chronoxiv_values.BILATERAL_AS_CHRONOXIV_HAS_IT[key])

    def test_an_unknown_titer_as_chronoxiv_writes_it_is_refused(self) -> None:
        vector = {
            **chronoxiv_values.UNKNOWN_TITER["fiber_photometry"]["fiber_photometry_indicators"][0][
                "viral_vector_injection"
            ]["viral_vector"],
            "titer_in_vg_per_ml": "NaN",
        }
        with pytest.raises(ValidationError, match="titer_in_vg_per_ml"):
            ViralVectorInjection.model_validate({"viral_vector": vector})


# -- NWB ------------------------------------------------------------------------


@pytest.fixture
def nwbfile() -> Any:
    return new_nwbfile("ndx_ophys_devices", "ndx_fiber_photometry")


def build(values: dict[str, Any], nwbfile: Any) -> FiberPhotometry:
    """Add every record in ``values`` to ``nwbfile`` with its ``to_nwb``, devices first."""
    for schema_id, device in values["devices"]:
        definition = DEFINITIONS[schema_id]
        definition.load_to_nwb()(definition.model.model_validate(device), nwbfile)
    record = FiberPhotometry.model_validate(values["fiber_photometry"])
    FIBER_PHOTOMETRY.load_to_nwb()(record, nwbfile)
    if "subject" in values:
        SUBJECT.load_to_nwb()(Subject.model_validate(values["subject"]), nwbfile)
    return record


def example_values() -> dict[str, Any]:
    """The schema's example with the device examples it names."""
    devices = [
        (definition.schema_id, definition.examples[1][0])
        for definition in builtin_definitions(("metarelay.schemas.devices",))
    ]
    return {"devices": devices, "fiber_photometry": EXAMPLE}


def add_commanded_voltage(nwbfile: Any, *names: str) -> None:
    """Add a ``CommandedVoltageSeries`` per name to acquisition, as a recording app would."""
    import ndx_fiber_photometry

    for name in names:
        nwbfile.add_acquisition(
            ndx_fiber_photometry.CommandedVoltageSeries(
                name=name, data=[0.0, 1.0, 0.0], unit="volts", rate=1000.0, frequency=211.0
            )
        )


def assert_round_trip(record: FiberPhotometry, read: Any) -> None:
    """The container read back holds every value of ``record``."""
    container = read.lab_meta_data[record.name]
    table = container.fiber_photometry_table
    assert table.name == record.fiber_photometry_table.name
    assert table.description == record.fiber_photometry_table.description
    rows = record.fiber_photometry_table.rows
    assert len(table) == len(rows)
    for index, row in enumerate(rows):
        for column in type(row).model_fields:
            expected = getattr(row, column)
            if expected is None:
                assert column not in table.colnames, column
                continue
            actual = table[column][index]
            if column == "coordinates":
                assert list(actual) == list(expected)
            elif isinstance(expected, str) and column not in {"location", "notes"}:
                assert actual.name == expected, column  # a linked object, found by name
            else:
                assert actual == expected, column
    indicators = container.fiber_photometry_indicators.indicators
    assert sorted(indicators) == sorted(each.name for each in record.fiber_photometry_indicators)
    for indicator in record.fiber_photometry_indicators:
        assert_matches(indicators[indicator.name], indicator)


@pytest.mark.parametrize(
    "values", [example_values(), *BUILDABLE.values()], ids=["example", *BUILDABLE]
)
def test_builds_valid_nwb_that_reads_back_the_same(
    values: dict[str, Any], nwbfile: Any, tmp_path: Path
) -> None:
    record = build(values, nwbfile)
    path = tmp_path / "fiber_photometry.nwb"
    io, read = write_and_read(nwbfile, path)
    try:
        assert_round_trip(record, read)
    finally:
        io.close()
    assert_valid_nwb(path)


def test_the_expanded_values_reach_nwb_as_chronoxiv_expects(nwbfile: Any, tmp_path: Path) -> None:
    # The checks Chronoxiv's own test makes on the same values.
    build(chronoxiv_values.EXPANDED, nwbfile)
    io, read = write_and_read(nwbfile, tmp_path / "expanded.nwb")
    try:
        source = read.devices["signal-calcium-excitation-source"]
        assert (source.serial_number, source.power_in_W) == ("LED-001", 0.7)
        assert read.devices["primary-optical-fiber"].model.active_length_in_mm == 2.0
        table = read.lab_meta_data["fiber_photometry"].fiber_photometry_table
        assert table["notes"][0] == "Implanted after viral expression."
        assert list(table["coordinates"][0]) == [0.0, 0.0, 0.0]
        assert type(table["emission_filter"][0]).__name__ == "EdgeOpticalFilter"
        assert type(table["emission_filter"][1]).__name__ == "BandOpticalFilter"
        injections = read.lab_meta_data["fiber_photometry"].fiber_photometry_virus_injections
        injection = injections.viral_vector_injections["gcamp-injection"]
        assert (injection.injection_date, injection.pitch_in_deg) == ("2024-10-01", 0.0)
    finally:
        io.close()


def test_an_unknown_titer_is_written_as_nan_with_the_reason(nwbfile: Any, tmp_path: Path) -> None:
    build(chronoxiv_values.UNKNOWN_TITER, nwbfile)
    path = tmp_path / "unknown-titer.nwb"
    io, read = write_and_read(nwbfile, path)
    try:
        viruses = read.lab_meta_data["fiber_photometry"].fiber_photometry_viruses.viral_vectors
        vector = viruses["aav-klight"]
        assert math.isnan(vector.titer_in_vg_per_ml)
        assert vector.description == (
            "Source vector notes. Viral titer is unknown (NaN vg/mL): "
            + chronoxiv_values.UNKNOWN_TITER_REASON
        )
    finally:
        io.close()
    assert_valid_nwb(path)


def test_bilateral_injections_share_their_vector(nwbfile: Any, tmp_path: Path) -> None:
    build(chronoxiv_values.BILATERAL, nwbfile)
    io, read = write_and_read(nwbfile, tmp_path / "bilateral.nwb")
    try:
        container = read.lab_meta_data["fiber_photometry"]
        injections = container.fiber_photometry_virus_injections.viral_vector_injections
        assert sorted(injections) == ["bilateral-injection-left", "bilateral-injection-right"]
        assert list(container.fiber_photometry_viruses.viral_vectors) == ["aav-gcamp"]
        vector = container.fiber_photometry_viruses.viral_vectors["aav-gcamp"]
        assert all(each.viral_vector is vector for each in injections.values())
    finally:
        io.close()


def shared_injection_values() -> dict[str, Any]:
    """The example with a second indicator delivered by the same injection."""
    values = example_values()
    gcamp = EXAMPLE["fiber_photometry_indicators"][0]
    tdtomato = {**gcamp, "name": "tdtomato", "label": "tdTomato"}
    row = EXAMPLE["fiber_photometry_table"]["rows"][0]
    table = {
        **EXAMPLE["fiber_photometry_table"],
        "rows": [row, {**row, "indicator": "tdtomato", "emission_wavelength_in_nm": 580.0}],
    }
    values["fiber_photometry"] = payload(
        fiber_photometry_table=table, fiber_photometry_indicators=[gcamp, tdtomato]
    )
    return values


def test_an_injection_two_indicators_share_is_built_once(nwbfile: Any, tmp_path: Path) -> None:
    build(shared_injection_values(), nwbfile)
    path = tmp_path / "shared.nwb"
    io, read = write_and_read(nwbfile, path)
    try:
        container = read.lab_meta_data["fiber_photometry"]
        injections = container.fiber_photometry_virus_injections.viral_vector_injections
        assert list(injections) == ["injection-vta-left"]
        indicators = container.fiber_photometry_indicators.indicators
        injection = injections["injection-vta-left"]
        assert indicators["gcamp"].viral_vector_injection is injection
        assert indicators["tdtomato"].viral_vector_injection is injection
    finally:
        io.close()
    assert_valid_nwb(path)


class TestAddFiberPhotometry:
    def add(self, record: dict[str, Any], nwbfile: Any, devices: bool = True) -> Any:
        from metarelay.schemas.fiber_photometry.nwb import add_fiber_photometry

        if devices:
            for schema_id, device in example_values()["devices"]:
                definition = DEFINITIONS[schema_id]
                definition.load_to_nwb()(definition.model.model_validate(device), nwbfile)
        return add_fiber_photometry(FiberPhotometry.model_validate(record), nwbfile)

    def test_an_incomplete_record_names_what_nwb_needs(self, nwbfile: Any) -> None:
        with pytest.raises(
            ValidationError, match=r"FiberPhotometry .* needs fiber_photometry_indicators,"
        ):
            self.add(payload(fiber_photometry_indicators=None), nwbfile)
        assert len(nwbfile.lab_meta_data) == 0

    @pytest.mark.parametrize("rows", [[], None], ids=["empty", "none"])
    def test_a_table_without_rows_is_refused(self, rows: list[Any] | None, nwbfile: Any) -> None:
        table = {**EXAMPLE["fiber_photometry_table"], "rows": rows}
        with pytest.raises(ValidationError, match=r"needs fiber_photometry_table\.rows,"):
            self.add(payload(fiber_photometry_table=table), nwbfile)
        assert len(nwbfile.lab_meta_data) == 0

    def test_to_ndx_does_not_build_a_row_or_a_table(self, nwbfile: Any) -> None:
        from metarelay.schemas.devices.nwb import to_ndx

        row = FiberPhotometryTableRow.model_validate(EXAMPLE["fiber_photometry_table"]["rows"][0])
        with pytest.raises(ValidationError, match="FiberPhotometryTable row is not an NWB object"):
            to_ndx(row)
        table = FiberPhotometryTable.model_validate(EXAMPLE["fiber_photometry_table"])
        with pytest.raises(ValidationError, match="not a FiberPhotometryTable"):
            to_ndx(table)

    def test_a_different_injection_under_a_shared_name_is_refused(self, nwbfile: Any) -> None:
        record = shared_injection_values()["fiber_photometry"]
        tdtomato = record["fiber_photometry_indicators"][1]
        changed = {**tdtomato["viral_vector_injection"], "volume_in_uL": 0.3}
        record["fiber_photometry_indicators"][1] = {**tdtomato, "viral_vector_injection": changed}
        with pytest.raises(
            ValidationError, match=r"different ViralVectorInjection .* 'injection-vta-left'"
        ):
            self.add(record, nwbfile)
        assert len(nwbfile.lab_meta_data) == 0

    def test_a_device_not_in_the_file_is_refused(self, nwbfile: Any) -> None:
        with pytest.raises(
            ValidationError, match=r"Row 0 .* optical_fiber 'fiber-vta-left', which is not in"
        ) as caught:
            self.add(EXAMPLE, nwbfile, devices=False)
        assert [detail["loc"] for detail in caught.value.details] == [
            ("fiber_photometry_table", "rows", 0, "optical_fiber")
        ]
        assert len(nwbfile.lab_meta_data) == 0

    def test_a_device_of_the_wrong_type_is_refused(self, nwbfile: Any) -> None:
        record = with_rows({}, {"photodetector": "led-470", "excitation_wavelength_in_nm": 405.0})
        with pytest.raises(
            ValidationError, match="'led-470', which is of type ExcitationSource, not Photodetector"
        ) as caught:
            self.add(record, nwbfile)
        assert [detail["loc"] for detail in caught.value.details] == [
            ("fiber_photometry_table", "rows", 1, "photodetector")
        ]

    @pytest.mark.parametrize(
        ("column", "device"),
        [
            ("excitation_source", "laser-920"),  # a PulsedExcitationSource
            ("excitation_filter", "neutral-filter"),  # a plain OpticalFilter
            ("emission_filter", "excitation-filter-470"),  # a BandOpticalFilter
        ],
    )
    def test_a_subtype_of_the_column_type_is_accepted(
        self, column: str, device: str, nwbfile: Any
    ) -> None:
        container = self.add(with_rows({column: device}), nwbfile)
        assert container.fiber_photometry_table[column][0].name == device

    def test_an_optional_column_in_no_row_is_left_out(self, nwbfile: Any) -> None:
        record = with_rows(
            {"dichroic_mirror": None, "excitation_filter": None, "emission_filter": None}
        )
        table = self.add(record, nwbfile).fiber_photometry_table
        assert "dichroic_mirror" not in table.colnames
        assert "excitation_filter" not in table.colnames

    def test_no_injections_leaves_out_the_virus_containers(self, nwbfile: Any) -> None:
        indicator = {**EXAMPLE["fiber_photometry_indicators"][0], "viral_vector_injection": None}
        container = self.add(payload(fiber_photometry_indicators=[indicator]), nwbfile)
        assert container.fiber_photometry_viruses is None
        assert container.fiber_photometry_virus_injections is None

    def test_a_commanded_voltage_series_reaches_nwb_and_reads_back(
        self, nwbfile: Any, tmp_path: Path
    ) -> None:
        # Each row may name its own series; NWB needs one in every row.
        record = with_rows(
            {"commanded_voltage_series": "commanded-voltage-470"},
            {
                "commanded_voltage_series": "commanded-voltage-405",
                "excitation_wavelength_in_nm": 405.0,
            },
        )
        add_commanded_voltage(nwbfile, "commanded-voltage-470", "commanded-voltage-405")
        self.add(record, nwbfile)
        path = tmp_path / "commanded_voltage.nwb"
        io, read = write_and_read(nwbfile, path)
        try:
            assert_round_trip(FiberPhotometry.model_validate(record), read)
            table = read.lab_meta_data["fiber_photometry"].fiber_photometry_table
            # A link to the series in acquisition, not a copy of it.
            assert table["commanded_voltage_series"][1] is read.acquisition["commanded-voltage-405"]
        finally:
            io.close()
        assert_valid_nwb(path)

    def test_rows_may_share_one_commanded_voltage_series(
        self, nwbfile: Any, tmp_path: Path
    ) -> None:
        # One series can drive every path (ChronoXIV falls back to one).
        record = with_rows(
            {"commanded_voltage_series": "commanded-voltage"},
            {"commanded_voltage_series": "commanded-voltage", "excitation_wavelength_in_nm": 405.0},
        )
        add_commanded_voltage(nwbfile, "commanded-voltage")
        self.add(record, nwbfile)
        path = tmp_path / "shared_commanded_voltage.nwb"
        io, read = write_and_read(nwbfile, path)
        try:
            column = read.lab_meta_data["fiber_photometry"].fiber_photometry_table[
                "commanded_voltage_series"
            ]
            assert column[0] is column[1] is read.acquisition["commanded-voltage"]
        finally:
            io.close()
        assert_valid_nwb(path)

    def test_a_commanded_voltage_series_not_in_the_file_is_refused(self, nwbfile: Any) -> None:
        record = with_rows({"commanded_voltage_series": "commanded-voltage-470"})
        with pytest.raises(
            ValidationError,
            match=r"Row 0 .* 'commanded-voltage-470', which is not in the NWB file's acquisition",
        ) as caught:
            self.add(record, nwbfile)
        assert [detail["loc"] for detail in caught.value.details] == [
            ("fiber_photometry_table", "rows", 0, "commanded_voltage_series")
        ]
        assert len(nwbfile.lab_meta_data) == 0

    def test_a_series_that_is_not_commanded_voltage_is_refused(self, nwbfile: Any) -> None:
        import pynwb

        nwbfile.add_acquisition(
            pynwb.TimeSeries(name="raw-470", data=[0.1, 0.2], unit="volts", rate=10.0)
        )
        record = with_rows({"commanded_voltage_series": "raw-470"})
        with pytest.raises(
            ValidationError, match="'raw-470', which is of type TimeSeries, not CommandedVoltage"
        ) as caught:
            self.add(record, nwbfile)
        assert [detail["loc"] for detail in caught.value.details] == [
            ("fiber_photometry_table", "rows", 0, "commanded_voltage_series")
        ]
        assert len(nwbfile.lab_meta_data) == 0

    def test_a_second_container_with_the_same_name_is_refused(self, nwbfile: Any) -> None:
        self.add(EXAMPLE, nwbfile)
        with pytest.raises(
            ValidationError, match="already has lab metadata named 'fiber_photometry'"
        ) as caught:
            self.add(EXAMPLE, nwbfile, devices=False)
        assert [detail["loc"] for detail in caught.value.details] == [("name",)]
