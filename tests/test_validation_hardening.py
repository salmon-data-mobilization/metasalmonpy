"""S10 chunk D — validation hardening, differentially verified against R.

Every expected message, issue row, and filled placeholder in this file was
measured by running metasalmon (pristine ``git archive`` of ``main`` @
``9d8f12596157dbf1c0b49f55d6e07cbece8abd70``, 2026-08-22) over the same
fixture packages this file builds, then transcribed verbatim. The five-column
issue frames are compared field-for-field, so a wording drift on either side
fails here rather than dissolving into "roughly the same report".

This is the differential fixture PARITY.md row 41's retirement condition asks
for: both implementations now report the same typed issue set for the same
deliberately broken package, which also lifts the standing prohibition on
cross-implementation issue-count verification.
"""

from __future__ import annotations

import warnings
from pathlib import Path

import pandas as pd
import pytest

import metasalmonpy
from metasalmonpy import (
    validate_dictionary,
    validate_salmon_datapackage,
    write_salmon_datapackage,
)
from metasalmonpy.metadata import (
    fill_review_placeholders_dataset_meta,
    fill_review_placeholders_dictionary,
    fill_review_placeholders_table_meta,
    normalize_dataset_meta,
    normalize_dictionary,
    normalize_table_meta,
    read_sdp_csv,
    titleize_identifier,
)
from metasalmonpy.package_io import (
    _collect_package_validation_issues,
    _detect_wide_columns,
    read_salmon_datapackage,
)
from sdp_rule_packages import write_back

DATA = Path(metasalmonpy.__file__).parent / "data"
TABLE = "nuseds_fraser_coho"


def _build_example(path) -> Path:
    """The R round-trip helper's build: shipped example data + metadata."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        write_salmon_datapackage(
            resources={TABLE: read_sdp_csv(DATA / "nuseds-fraser-coho-sample.csv")},
            dataset_meta=read_sdp_csv(DATA / "dataset.csv"),
            table_meta=read_sdp_csv(DATA / "tables.csv"),
            dict_df=read_sdp_csv(DATA / "column_dictionary.csv"),
            codes=read_sdp_csv(DATA / "codes.csv"),
            path=str(path),
            overwrite=True,
        )
    return Path(path)


def _edit_csv(path: Path, editor) -> None:
    frame = editor(read_sdp_csv(path))
    frame.to_csv(path, index=False, na_rep="")


def test_spaced_ascii_method_marker_has_only_the_marker_issue(tmp_path):
    root = _build_example(tmp_path / "sdp")
    _edit_csv(root / "metadata/tables.csv", lambda frame: frame.assign(method_iri="review :urn:example:m"))
    with pytest.raises(ValueError, match="REVIEW-prefixed") as caught:
        validate_salmon_datapackage(root, require_iris=True)
    assert "absolute IRI" not in str(caught.value)


def test_package_excluded_marker_spelling_has_a_shape_issue(tmp_path):
    root = _build_example(tmp_path / "sdp")
    _edit_csv(root / "metadata/tables.csv", lambda frame: frame.assign(observation_unit_iri="REVIEW\n:urn:example:x"))
    with pytest.raises(ValueError, match="absolute IRI") as caught:
        validate_salmon_datapackage(root, require_iris=True)
    assert "still contains a REVIEW-prefixed" not in str(caught.value)


def _collect(path: Path) -> pd.DataFrame:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        package = read_salmon_datapackage(str(path))
        return _collect_package_validation_issues(package, path=path)


def _row(issue_type, message, table_id=None, column_name=None, value=None):
    return {
        "issue_type": issue_type,
        "table_id": table_id,
        "column_name": column_name,
        "value": value,
        "message": message,
    }


def _assert_rows(frame: pd.DataFrame, expected: list[dict]) -> None:
    assert list(frame.columns) == [
        "issue_type",
        "table_id",
        "column_name",
        "value",
        "message",
    ]
    got = [
        {key: (None if pd.isna(val) else val) for key, val in row.items()}
        for _, row in frame.iterrows()
    ]
    assert got == expected


# --- the eight typed categories, message-for-message --------------------------

# Each entry: fixture name -> (corruption, expected R-measured issue rows).
# The corruption takes the built package root.


def _corrupt_dataset_two_rows(root):
    _edit_csv(root / "metadata" / "dataset.csv", lambda df: df.iloc[[0, 0]])


def _corrupt_tables_empty(root):
    _edit_csv(root / "metadata" / "tables.csv", lambda df: df.iloc[0:0])


def _corrupt_dict_empty(root):
    _edit_csv(root / "metadata" / "column_dictionary.csv", lambda df: df.iloc[0:0])


def _corrupt_dup_table_id(root):
    _edit_csv(root / "metadata" / "tables.csv", lambda df: df.iloc[[0, 0]])


def _corrupt_dict_ghost_table(root):
    def editor(df):
        extra = df.iloc[[0]].copy()
        extra["table_id"] = "ghost"
        extra["column_name"] = "GHOST_COL"
        return pd.concat([df, extra], ignore_index=True)

    _edit_csv(root / "metadata" / "column_dictionary.csv", editor)


def _corrupt_codes_ghost_table(root):
    def editor(df):
        extra = df.iloc[[0]].copy()
        extra["table_id"] = "ghost"
        return pd.concat([df, extra], ignore_index=True)

    _edit_csv(root / "metadata" / "codes.csv", editor)


def _corrupt_missing_resource(root):
    (root / "data" / "nuseds-fraser-coho-sample.csv").unlink()


def _corrupt_pk_ghost_col(root):
    def editor(df):
        df["primary_key"] = "POP_ID,GHOST"
        return df

    _edit_csv(root / "metadata" / "tables.csv", editor)


def _corrupt_pk_duplicates(root):
    _edit_csv(
        root / "data" / "nuseds-fraser-coho-sample.csv",
        lambda df: pd.concat([df.iloc[[0]], df], ignore_index=True),
    )


def _corrupt_pk_missing_values(root):
    def editor(df):
        df.loc[1, "POP_ID"] = ""
        return df

    _edit_csv(root / "data" / "nuseds-fraser-coho-sample.csv", editor)


def _corrupt_required_column_blank(root):
    # ``SPECIES`` is declared ``required`` in the shipped dictionary and is not
    # part of the primary key, so this isolates metasalmon #49's required-column
    # nullability check from the primary-key checks that share its shape.
    def editor(df):
        df.loc[0, "SPECIES"] = ""
        return df

    _edit_csv(root / "data" / "nuseds-fraser-coho-sample.csv", editor)


def _corrupt_value_type_date(root):
    def editor(df):
        # Backlog #98's Oracle DD-MON-YY bytes under a declared value_type of
        # ``date``; readr::parse_date and parse_date_token both reject them.
        df.loc[0, "START_DTT"] = "06-NOV-01"
        df.loc[1, "START_DTT"] = "03-NOV-18"
        return df

    _edit_csv(root / "data" / "nuseds-fraser-coho-sample.csv", editor)


def _corrupt_dict_col_missing_in_data(root):
    def editor(df):
        extra = df.iloc[[0]].copy()
        extra["column_name"] = "GHOST_COL"
        extra["value_type"] = "string"
        return pd.concat([df, extra], ignore_index=True)

    _edit_csv(root / "metadata" / "column_dictionary.csv", editor)


def _corrupt_extra_data_col(root):
    _edit_csv(
        root / "metadata" / "column_dictionary.csv",
        lambda df: df[df["column_name"] != "WATERSHED_CDE"],
    )


def _corrupt_codes_col_not_in_dict(root):
    def editor(df):
        extra = df.iloc[[0]].copy()
        extra["column_name"] = "GHOST_COL"
        extra["code_value"] = "X"
        return pd.concat([df, extra], ignore_index=True)

    _edit_csv(root / "metadata" / "codes.csv", editor)


def _corrupt_codes_missing_value(root):
    def editor(df):
        mask = (df["column_name"] == "RUN_TYPE") & (df["code_value"] == "FALL")
        df.loc[mask, "code_value"] = "SPRING"
        return df

    _edit_csv(root / "metadata" / "codes.csv", editor)


def _corrupt_codes_value_type(root):
    def editor(df):
        extra = df.iloc[[0]].copy()
        extra["column_name"] = "ANALYSIS_YR"
        extra["code_value"] = "1.5"
        extra["code_label"] = "bad year"
        return pd.concat([df, extra], ignore_index=True)

    _edit_csv(root / "metadata" / "codes.csv", editor)


def _corrupt_composite_intent(root):
    def editor(df):
        df["route"] = "composite"
        return df

    _edit_csv(root / "metadata" / "dataset.csv", editor)


_ANALYSIS_YEARS = (
    "2001, 2018, 2016, 2024, 2003, 1997, 1996, 2007, 2000, 2004, 2011, "
    "1998, 1999, 2008"
)

CATEGORY_CASES = {
    "dataset-two-rows": (
        _corrupt_dataset_two_rows,
        [_row("dataset", "dataset.csv should contain exactly one row; found 2.")],
    ),
    "tables-empty": (
        _corrupt_tables_empty,
        [
            _row("tables", "No rows found in tables.csv."),
            _row(
                "dictionary",
                "column_dictionary.csv references table_id values not present "
                f"in tables.csv: {TABLE}.",
            ),
            _row(
                "codes",
                "codes.csv references table_id values not present in "
                f"tables.csv: {TABLE}.",
            ),
        ],
    ),
    "dict-empty": (
        _corrupt_dict_empty,
        [
            _row("dictionary", "No rows found in column_dictionary.csv."),
            _row(
                "dictionary",
                f"No dictionary rows found for table '{TABLE}'.",
                table_id=TABLE,
            ),
        ],
    ),
    "dup-table-id": (
        _corrupt_dup_table_id,
        [_row("tables", f"Duplicate table_id values in tables.csv: {TABLE}.")],
    ),
    "dict-ghost-table": (
        _corrupt_dict_ghost_table,
        [
            _row(
                "dictionary",
                "column_dictionary.csv references table_id values not present "
                "in tables.csv: ghost.",
            )
        ],
    ),
    "codes-ghost-table": (
        _corrupt_codes_ghost_table,
        [
            _row(
                "codes",
                "codes.csv references table_id values not present in "
                "tables.csv: ghost.",
            )
        ],
    ),
    "missing-resource": (
        _corrupt_missing_resource,
        [
            _row(
                "resource",
                f"Table '{TABLE}' points to resource "
                "'data/nuseds-fraser-coho-sample.csv', but that file could "
                "not be loaded.",
                table_id=TABLE,
            )
        ],
    ),
    "pk-ghost-col": (
        _corrupt_pk_ghost_col,
        [
            _row(
                "primary_key",
                f"Table '{TABLE}' primary_key references columns not present "
                "in data: GHOST.",
                table_id=TABLE,
                column_name="GHOST",
            )
        ],
    ),
    "pk-duplicates": (
        _corrupt_pk_duplicates,
        [
            _row(
                "tables",
                f"Table '{TABLE}' declares primary key 'POP_ID' but 1 row "
                "repeats it.",
                table_id=TABLE,
            )
        ],
    ),
    "pk-missing-values": (
        _corrupt_pk_missing_values,
        [
            _row(
                "tables",
                f"Table '{TABLE}' declares primary key 'POP_ID' but column "
                "POP_ID contains missing values.",
                table_id=TABLE,
            ),
            # The second row arrived with metasalmon #49 (hub B-124): the
            # example's dictionary declares ``POP_ID`` required, so blanking it
            # is now two findings rather than one. This is not the fixture
            # being relaxed to fit the new code — R reports the identical pair,
            # measured 2026-09-16 by running metasalmon 0.5.0's
            # ``.ms_collect_package_validation_issues()`` over this very
            # package directory after this same corruption.
            _row(
                "columns",
                f"Table '{TABLE}' column 'POP_ID' is declared required in "
                "column_dictionary.csv but 1 row is missing a value.",
                table_id=TABLE,
                column_name="POP_ID",
            ),
        ],
    ),
    "required-column-blank": (
        _corrupt_required_column_blank,
        [
            _row(
                "columns",
                f"Table '{TABLE}' column 'SPECIES' is declared required in "
                "column_dictionary.csv but 1 row is missing a value.",
                table_id=TABLE,
                column_name="SPECIES",
            )
        ],
    ),
    "value-type-date": (
        _corrupt_value_type_date,
        [
            _row(
                "columns",
                f"Table '{TABLE}' column 'START_DTT' declares value_type "
                "'date' but 2 values did not satisfy it (unparseable as that "
                "type): 06-NOV-01, 03-NOV-18.",
                table_id=TABLE,
                column_name="START_DTT",
                value="06-NOV-01, 03-NOV-18",
            )
        ],
    ),
    "dict-col-missing-in-data": (
        _corrupt_dict_col_missing_in_data,
        [
            _row(
                "columns",
                f"Table '{TABLE}' is missing dictionary columns in data: "
                "GHOST_COL.",
                table_id=TABLE,
                column_name="GHOST_COL",
            )
        ],
    ),
    "extra-data-col": (
        _corrupt_extra_data_col,
        [
            _row(
                "columns",
                f"Table '{TABLE}' has data columns not listed in "
                "column_dictionary.csv: WATERSHED_CDE.",
                table_id=TABLE,
                column_name="WATERSHED_CDE",
            )
        ],
    ),
    "codes-col-not-in-dict": (
        _corrupt_codes_col_not_in_dict,
        [
            _row(
                "codes",
                f"codes.csv references table '{TABLE}' column 'GHOST_COL', "
                "but that column is not in column_dictionary.csv.",
                table_id=TABLE,
                column_name="GHOST_COL",
            ),
            _row(
                "codes",
                f"codes.csv references table '{TABLE}' column 'GHOST_COL', "
                "but that column is not present in data.",
                table_id=TABLE,
                column_name="GHOST_COL",
            ),
        ],
    ),
    "codes-missing-value": (
        _corrupt_codes_missing_value,
        [
            _row(
                "codes",
                f"Table '{TABLE}' column 'RUN_TYPE' has data values not "
                "listed in codes.csv: FALL.",
                table_id=TABLE,
                column_name="RUN_TYPE",
                value="FALL",
            )
        ],
    ),
    "codes-value-type": (
        _corrupt_codes_value_type,
        [
            _row(
                "codes",
                f"Table '{TABLE}' column 'ANALYSIS_YR' declares value_type "
                "'integer' but 1 codes.csv value did not satisfy it (not a "
                "whole number): 1.5.",
                table_id=TABLE,
                column_name="ANALYSIS_YR",
            ),
            _row(
                "codes",
                f"Table '{TABLE}' column 'ANALYSIS_YR' has data values not "
                f"listed in codes.csv: {_ANALYSIS_YEARS}.",
                table_id=TABLE,
                column_name="ANALYSIS_YR",
                value=_ANALYSIS_YEARS,
            ),
        ],
    ),
    "composite-intent": (
        _corrupt_composite_intent,
        [
            _row(
                "composite_intent",
                "Explicit composite route intent detected in route "
                "(composite), but no populated WSP composite signal columns "
                "were found in cu_timeseries. Populate at least one of: "
                "SPN_ABD_WILD, SPN_TREND_WILD, RAPID_STATUS.",
                table_id="cu_timeseries",
                column_name="SPN_ABD_WILD, SPN_TREND_WILD, RAPID_STATUS",
                value="composite",
            )
        ],
    ),
}


@pytest.mark.parametrize("name", sorted(CATEGORY_CASES))
def test_every_issue_category_matches_r_field_for_field(name, tmp_path):
    corrupt, expected = CATEGORY_CASES[name]
    root = _build_example(tmp_path / name)
    corrupt(root)
    _assert_rows(_collect(root), expected)
    # And the validator enforces them: one abort, the frame on the error.
    with pytest.raises(ValueError) as excinfo, warnings.catch_warnings():
        warnings.simplefilter("ignore")
        validate_salmon_datapackage(str(root))
    total = len(expected)
    assert str(excinfo.value).startswith(
        f"Salmon Data Package validation failed with {total} structural "
        f"issue{'' if total == 1 else 's'}."
    )
    _assert_rows(excinfo.value.issues, expected)


def test_the_collector_accumulates_before_the_single_abort(tmp_path):
    """R's stacked fixture: five issues from four categories, one abort."""
    root = _build_example(tmp_path / "stacked")
    _corrupt_dataset_two_rows(root)
    _corrupt_pk_ghost_col(root)

    def dict_editor(df):
        extra = df.iloc[[0]].copy()
        extra["column_name"] = "GHOST_COL"
        extra["value_type"] = "string"
        return pd.concat(
            [df[df["column_name"] != "WATERSHED_CDE"], extra], ignore_index=True
        )

    _edit_csv(root / "metadata" / "column_dictionary.csv", dict_editor)

    def data_editor(df):
        df.loc[0, "START_DTT"] = "06-NOV-01"
        return df

    _edit_csv(root / "data" / "nuseds-fraser-coho-sample.csv", data_editor)

    expected = [
        _row("dataset", "dataset.csv should contain exactly one row; found 2."),
        # The rules sdp.rules.yaml declares come first (hub item B-463).
        _row(
            "columns",
            f"Table '{TABLE}' is missing dictionary columns in data: GHOST_COL.",
            table_id=TABLE,
            column_name="GHOST_COL",
        ),
        _row(
            "columns",
            f"Table '{TABLE}' has data columns not listed in "
            "column_dictionary.csv: WATERSHED_CDE.",
            table_id=TABLE,
            column_name="WATERSHED_CDE",
        ),
        _row(
            "columns",
            f"Table '{TABLE}' column 'START_DTT' declares value_type 'date' "
            "but 1 value did not satisfy it (unparseable as that type): "
            "06-NOV-01.",
            table_id=TABLE,
            column_name="START_DTT",
            value="06-NOV-01",
        ),
        _row(
            "primary_key",
            f"Table '{TABLE}' primary_key references columns not present in "
            "data: GHOST.",
            table_id=TABLE,
            column_name="GHOST",
        ),
    ]
    _assert_rows(_collect(root), expected)

    with pytest.raises(ValueError) as excinfo, warnings.catch_warnings():
        warnings.simplefilter("ignore")
        validate_salmon_datapackage(str(root))
    message = str(excinfo.value)
    assert message.startswith(
        "Salmon Data Package validation failed with 5 structural issues."
    )
    # Accumulate-then-report: every message is in the one abort.
    for row in expected:
        assert row["message"] in message


# --- 0.2.6 tidy checks ---------------------------------------------------------


def test_wide_column_detection_matches_r():
    """20 probes, each pinned to ``.ms_detect_wide_columns()``'s output."""
    battery = {
        # bare year-like names, three or more
        ("1998", "1999", "2000"): ["1998", "1999", "2000"],
        ("X1998", "x1999", "2000"): ["2000", "X1998", "x1999"],
        ("1998", "1999"): [],
        # a shared stem with numeric tails
        ("count_1998", "count_1999", "count_2000", "site"): [
            "count_1998",
            "count_1999",
            "count_2000",
        ],
        ("count_1998", "count_1999", "site", "x"): [],
        ("count1", "count2", "count3"): ["count1", "count2", "count3"],
        ("area.1", "area.2", "area.3"): ["area.1", "area.2", "area.3"],
        ("a-1", "a-2", "a-3"): ["a-1", "a-2", "a-3"],
        ("x2", "x3", "site"): [],
        ("total_10", "total_20", "total_30", "mean_1", "mean_2"): [
            "total_10",
            "total_20",
            "total_30",
        ],
        # year-like takes priority over stems, sorted C-collation
        ("2000", "1999", "1998", "count_1", "count_2", "count_3"): [
            "1998",
            "1999",
            "2000",
        ],
        (" 1998 ", " 1999 ", "2000"): ["1998", "1999", "2000"],
        ("2100", "2099", "1899"): ["1899", "2099", "2100"],
        ("y1998", "y1999", "y2000"): ["y1998", "y1999", "y2000"],
        ("POP_ID", "ANALYSIS_YR", "SPECIES"): [],
        ("v_1", "v_2", "v_3", "v_4"): ["v_1", "v_2", "v_3", "v_4"],
        ("s-01", "s-02", "s-03"): ["s-01", "s-02", "s-03"],
        ("m2", "m3", "m4"): ["m2", "m3", "m4"],
        (): [],
    }
    for names, expected in battery.items():
        assert _detect_wide_columns(list(names)) == expected, names
    # NA and blank names drop out before the three-column threshold.
    assert _detect_wide_columns(["a_1", float("nan"), "a_2", "", "a_3"]) == [
        "a_1",
        "a_2",
        "a_3",
    ]


def test_wide_columns_warn_and_point_at_melt(tmp_path):
    root = _build_example(tmp_path / "wide")
    renames = {
        "WATERSHED_CDE": "count_1998",
        "FULL_CU_IN": "count_1999",
        "WATERBODY": "count_2000",
    }
    _edit_csv(
        root / "data" / "nuseds-fraser-coho-sample.csv",
        lambda df: df.rename(columns=renames),
    )

    def dict_editor(df):
        df["column_name"] = df["column_name"].replace(renames)
        return df

    _edit_csv(root / "metadata" / "column_dictionary.csv", dict_editor)
    write_back(root)

    # A warning, never an error: validation passes in BOTH modes. R points at
    # tidyr::pivot_longer(); the pandas counterpart is melt() (PARITY.md
    # row 49 records the deliberate difference).
    with pytest.warns(UserWarning, match=r"may not be tidy.*pandas\.melt\(\)"):
        result = validate_salmon_datapackage(str(root), require_iris=False)
    assert len(result["issues"]) == 0
    with pytest.warns(UserWarning, match="count_1998, count_1999, count_2000"):
        validate_salmon_datapackage(str(root), require_iris=True)


def test_unresolved_placeholders_warn_in_default_mode(tmp_path):
    root = _build_example(tmp_path / "placeholders")

    def dataset_editor(df):
        df["creator"] = (
            "MISSING METADATA: add creator, team, or originating program."
        )
        return df

    _edit_csv(root / "metadata" / "dataset.csv", dataset_editor)

    def tables_editor(df):
        df["description"] = (
            "MISSING DESCRIPTION: describe what each row in table "
            f"'{TABLE}' represents."
        )
        return df

    _edit_csv(root / "metadata" / "tables.csv", tables_editor)

    def codes_editor(df):
        df.loc[0, "code_description"] = "REVIEW REQUIRED: confirm this code."
        return df

    _edit_csv(root / "metadata" / "codes.csv", codes_editor)
    write_back(root)

    # Default mode: a warning naming file$column, C-collation sorted, and the
    # validation still passes — R warns and returns.
    with pytest.warns(
        UserWarning,
        match=(
            r"3 metadata fields still hold a placeholder: "
            r"codes\.csv\$code_description, dataset\.csv\$creator, "
            r"tables\.csv\$description"
        ),
    ):
        result = validate_salmon_datapackage(str(root), require_iris=False)
    assert len(result["issues"]) == 0

    # Strict mode: the same three placeholders are errors, R's message texts.
    with pytest.raises(ValueError) as excinfo:
        validate_salmon_datapackage(str(root), require_iris=True)
    message = str(excinfo.value)
    assert message.startswith(
        "Final validation failed with 3 unresolved review issues."
    )
    assert (
        "metadata/dataset.csv row 1 (dataset_id=nuseds_fraser_coho_sample) "
        "field creator still contains an unresolved review placeholder "
        "(MISSING METADATA: add creator, team, or originating program.). "
        "Replace it before final validation." in message
    )
    assert "Resolve placeholder metadata" in message


# --- strict-path parity ----------------------------------------------------------


IRI_FIELDS = (
    "term_iri", "property_iri", "entity_iri", "unit_iri", "constraint_iri",
    "statistical_modifier_iri",
)
MALFORMED_IRIS = ("foo bar", "\u00a0https://example.org/term", "REV\u0131EW:https://example.org/term")


@pytest.mark.parametrize("field", IRI_FIELDS)
@pytest.mark.parametrize("value", MALFORMED_IRIS)
def test_dictionary_strictly_refuses_malformed_semantic_iris(field, value):
    dictionary = read_sdp_csv(DATA / "column_dictionary.csv")
    dictionary.loc[0, field] = value
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        validate_dictionary(dictionary, require_iris=False)
    with pytest.raises(ValueError) as excinfo:
        validate_dictionary(dictionary, require_iris=True)
    assert field in str(excinfo.value)
    # Q-63 excludes dotless-i from the ASCII marker. The existing strict
    # shape gate now owns it, alongside the other malformed spellings.
    assert "absolute IRI" in str(excinfo.value)


@pytest.mark.parametrize("file_name,field", [
    ("tables.csv", "observation_unit_iri"),
    ("tables.csv", "custom_iri"),
])
@pytest.mark.parametrize("value", MALFORMED_IRIS)
def test_package_strictly_refuses_malformed_metadata_iris(tmp_path, file_name, field, value):
    root = _build_example(tmp_path / "malformed-iri")
    def editor(frame):
        frame.loc[0, field] = value
        return frame
    _edit_csv(root / "metadata" / file_name, editor)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        validate_salmon_datapackage(root, require_iris=False)
    with pytest.raises(ValueError) as excinfo:
        validate_salmon_datapackage(root, require_iris=True)
    message = str(excinfo.value)
    assert file_name in message
    assert field in message
    assert "absolute IRI" in message


@pytest.mark.parametrize("value", [
    "https://example.org/term", "urn:example:term", "mailto:review@example.org",
    "doi:10.1/term", "x+.-:value", "https:term", "https://example.org/\u00a0term",
])
def test_existing_absolute_iri_shape_accepts_ordinary_schemes(value):
    dictionary = read_sdp_csv(DATA / "column_dictionary.csv")
    dictionary.loc[0, "constraint_iri"] = value
    validate_dictionary(dictionary, require_iris=True)


@pytest.mark.parametrize("value", [None, ""])
def test_blank_optional_iris_keep_existing_checks(value):
    dictionary = read_sdp_csv(DATA / "column_dictionary.csv")
    dictionary.loc[0, "constraint_iri"] = value
    validate_dictionary(dictionary, require_iris=True)


@pytest.mark.parametrize("field", IRI_FIELDS)
def test_direct_dictionary_whitespace_is_present_and_malformed(field):
    dictionary = read_sdp_csv(DATA / "column_dictionary.csv")
    dictionary.loc[0, field] = " "
    validate_dictionary(dictionary, require_iris=False)
    with pytest.raises(ValueError, match="absolute IRI"):
        validate_dictionary(dictionary, require_iris=True)


def test_recognized_metadata_marker_is_reported_once(tmp_path):
    root = _build_example(tmp_path / "metadata-marker")
    def editor(frame):
        frame.loc[0, "observation_unit_iri"] = "ReViEw :\thttps://example.org/unit"
        return frame
    _edit_csv(root / "metadata/tables.csv", editor)
    with pytest.raises(ValueError) as excinfo:
        validate_salmon_datapackage(root, require_iris=True)
    message = str(excinfo.value)
    assert "1 unresolved review issue" in message
    assert "still contains a REVIEW-prefixed IRI" in message
    assert "not an absolute IRI" not in message


def test_review_dictionary_iris_warn_default_and_block_strict(tmp_path):
    root = _build_example(tmp_path / "review-dict")

    def editor(df):
        mask = df["column_name"] == "NATURAL_SPAWNERS_TOTAL"
        df.loc[mask, "term_iri"] = (
            "REVIEW:https://w3id.org/gcdfo/salmon#SpawnerAbundance"
        )
        return df

    _edit_csv(root / "metadata" / "column_dictionary.csv", editor)

    with pytest.warns(UserWarning, match="REVIEW-prefixed IRI values were found"):
        validate_salmon_datapackage(str(root), require_iris=False)

    with pytest.raises(ValueError) as excinfo:
        validate_salmon_datapackage(str(root), require_iris=True)
    assert str(excinfo.value) == (
        "Validation cannot pass while REVIEW-prefixed IRI values remain. "
        "Resolve these fields before final validation: "
        "term_iri: NATURAL_SPAWNERS_TOTAL (rows 8)"
    )


def test_strict_missing_measurement_term_iri_uses_r_message(tmp_path):
    root = _build_example(tmp_path / "missing-term")

    def editor(df):
        mask = df["column_name"] == "NATURAL_SPAWNERS_TOTAL"
        df.loc[mask, "term_iri"] = ""
        return df

    _edit_csv(root / "metadata" / "column_dictionary.csv", editor)

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        validate_salmon_datapackage(str(root), require_iris=False)
        with pytest.raises(ValueError) as excinfo:
            validate_salmon_datapackage(str(root), require_iris=True)
    # R: "Measurement columns require term_iri; missing in rows 8."
    assert str(excinfo.value) == (
        "Measurement columns require term_iri; missing in rows 8."
    )


def test_bad_placement_iri_warns_default_and_blocks_strict(tmp_path):
    root = _build_example(tmp_path / "bad-placement")

    def editor(df):
        df["method_iri"] = "methods/weir-count"
        return df

    _edit_csv(root / "metadata" / "tables.csv", editor)

    with pytest.warns(
        UserWarning,
        match=r"validate_semantics\(\) reported 1 semantic issue",
    ):
        result = validate_salmon_datapackage(str(root), require_iris=False)
    semantic_issues = result["semantic_validation"]["issues"]
    assert len(semantic_issues) == 1
    assert "method_iri is not an absolute IRI" in semantic_issues["message"].iloc[0]

    with pytest.raises(ValueError, match="is not an absolute IRI") as excinfo:
        validate_salmon_datapackage(str(root), require_iris=True)
    assert "Final validation failed with 1 unresolved review issue." in str(excinfo.value)


def test_blank_observation_unit_iri_blocks_strict_only(tmp_path):
    root = _build_example(tmp_path / "blank-obs")

    def editor(df):
        df["observation_unit_iri"] = ""
        return df

    _edit_csv(root / "metadata" / "tables.csv", editor)

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        validate_salmon_datapackage(str(root), require_iris=False)

    with pytest.raises(ValueError) as excinfo:
        validate_salmon_datapackage(str(root), require_iris=True)
    message = str(excinfo.value)
    assert message.startswith(
        "Final validation failed with 1 unresolved review issue."
    )
    assert (
        f"metadata/tables.csv row 1 (table_id={TABLE}, "
        "file_name=data/nuseds-fraser-coho-sample.csv) field "
        "observation_unit_iri is blank. Final validation requires a resolved "
        "table observation-unit IRI." in message
    )


# --- placeholder fill (PARITY.md row 48, retired) --------------------------------


def test_placeholder_fill_matches_r_prose_exactly():
    """Byte differential over identical blank input, all frames.

    The written package this input produces came out byte-identical to
    metasalmon's — every metadata CSV, the data resource, and
    ``datapackage.json`` — in the chunk D differential.
    """
    dataset = fill_review_placeholders_dataset_meta(
        normalize_dataset_meta(pd.DataFrame({"dataset_id": ["demo-fill"]}))
    )
    row = dataset.iloc[0]
    assert row["title"] == "Demo Fill"
    assert row["description"] == (
        "MISSING DESCRIPTION: describe the contents and purpose of dataset "
        "'demo-fill'."
    )
    assert row["creator"] == (
        "MISSING METADATA: add creator, team, or originating program."
    )
    assert row["contact_name"] == (
        "MISSING METADATA: add primary contact name or team."
    )
    assert row["contact_email"] == "MISSING METADATA: add primary contact email."
    # No licence was supplied, and none is invented: the licence is
    # recommended rather than required, so it stays blank instead of taking a
    # prompt, as in metasalmon.
    assert pd.isna(row["license"])
    assert row["spec_version"] == "sdp-0.3.3"

    tables = fill_review_placeholders_table_meta(
        normalize_table_meta(
            pd.DataFrame({"table_id": ["counts"], "file_name": ["counts.csv"]})
        )
    )
    table_row = tables.iloc[0]
    assert table_row["table_label"] == "Counts"
    assert table_row["description"] == (
        "MISSING DESCRIPTION: describe what each row in table 'counts' "
        "represents."
    )
    assert table_row["observation_unit"] == (
        "MISSING METADATA: describe the observation unit for table 'counts'."
    )

    dictionary = fill_review_placeholders_dictionary(
        normalize_dictionary(
            pd.DataFrame(
                {
                    "dataset_id": ["demo-fill"],
                    "table_id": ["counts"],
                    "column_name": ["year"],
                    "value_type": ["string"],
                }
            )
        )
    )
    assert dictionary["column_description"].iloc[0] == (
        "MISSING DESCRIPTION: define what 'year' means in table 'counts'."
    )


def test_titleize_identifier_matches_tools_toTitleCase():
    """Pinned to ``.ms_titleize_identifier()`` over 23 probes.

    The oddities are R's, on purpose: ``tools::toTitleCase`` keeps its
    ``either`` words exactly as supplied (``under_over``), never lowers the
    first word but also never uppercases a single character (``a-tale-...``,
    ``x``), and leaves words already carrying capitals alone.
    """
    expected = {
        "demo-1": "Demo 1",
        "fraser_coho-2023": "Fraser Coho 2023",
        "nuseds_fraser_coho_sample": "Nuseds Fraser Coho Sample",
        "counts-of-fish": "Counts of Fish",
        "with": "With",
        "via-route": "Via Route",
        "3d-model": "3d Model",
        "et-al": "et Al",
        "under_over": "under over",
        "x-1998": "x 1998",
        "a-tale-of-two-rivers": "a Tale of Two Rivers",
        "cu_timeseries": "Cu Timeseries",
        "the-counts": "The Counts",
        "UPPER-case": "UPPER Case",
        "mixedCase_id": "mixedCase Id",
        "counts--of__fish": "Counts of Fish",
        " padded-id ": "Padded Id",
        "salmon.data": "Salmon.data",
        "run/timing": "Run/Timing",
        "x": "x",
        "1998": "1998",
        "escapement estimates": "Escapement Estimates",
        "all-of-them": "all of Them",
    }
    for raw, want in expected.items():
        assert titleize_identifier(raw) == want, raw


def test_infer_metadata_returns_placeholder_filled_frames():
    from metasalmonpy.metadata import (
        infer_dataset_metadata_from_resources,
        infer_table_metadata_from_resources,
    )

    resources = {"fish_counts": pd.DataFrame({"count": [1, 2]})}
    tables = infer_table_metadata_from_resources(resources, "demo-1")
    table_row = tables.iloc[0]
    assert table_row["file_name"] == "data/fish_counts.csv"
    assert table_row["table_label"] == "Fish Counts"
    assert table_row["description"] == (
        "MISSING DESCRIPTION: describe what each row in table 'fish_counts' "
        "represents."
    )
    assert table_row["observation_unit"] == (
        "MISSING METADATA: describe the observation unit for table "
        "'fish_counts'."
    )

    dataset = infer_dataset_metadata_from_resources(resources, "demo-1")
    row = dataset.iloc[0]
    assert row["title"] == "Demo 1"
    assert row["creator"] == (
        "MISSING METADATA: add creator, team, or originating program."
    )
    assert pd.isna(row["license"])
    assert row["spec_version"] == "sdp-0.3.3"


# --- descriptor fixes found by the byte differential -----------------------------


def test_descriptor_blank_required_and_blank_label_match_r(tmp_path):
    """A blank ``required`` must NOT claim the column is required.

    ``iterrows()`` hands a boolean-dtype NA back as a truthy float ``nan``,
    so every blank ``required`` wrote ``constraints: {"required": true}`` —
    the inverted claim — until the chunk D descriptor byte differential
    caught it on the shipped example's RUN_TYPE row. R emits the block only
    for a genuine TRUE, and renders a blank ``column_label`` as an explicit
    ``"title": null`` rather than omitting the key.
    """
    import json

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        write_salmon_datapackage(
            resources={"counts": pd.DataFrame({"year": ["1998"]})},
            dataset_meta=pd.DataFrame({"dataset_id": ["demo-fill"]}),
            table_meta=pd.DataFrame(
                {"table_id": ["counts"], "file_name": ["counts.csv"]}
            ),
            dict_df=pd.DataFrame(
                {
                    "dataset_id": ["demo-fill"],
                    "table_id": ["counts"],
                    "column_name": ["year"],
                    "column_label": [pd.NA],
                    "column_description": [pd.NA],
                    "column_role": ["temporal"],
                    "value_type": ["string"],
                    "required": [pd.NA],
                }
            ),
            path=str(tmp_path / "blank-required"),
            overwrite=True,
        )
    descriptor = json.loads(
        (tmp_path / "blank-required" / "datapackage.json").read_text("utf-8")
    )
    field = descriptor["resources"][-1]["schema"]["fields"][0]
    assert "constraints" not in field
    assert "title" in field and field["title"] is None


# --- metasalmon #49 / hub B-124: what the validator claimed and did not check ---
#
# Every expected message below was measured by running metasalmon 0.5.0's
# ``validate_salmon_datapackage()`` over the same package directory this file
# builds, on 2026-09-16, and transcribed verbatim. The R-side originals are
# ``tests/testthat/test-package-helpers.R`` ("a column declared required must
# not ship missing values", "a blank schema-required metadata field ...", "a
# blank metadata key field ...", "an absent schema-required metadata column
# ...", "an absent observation_unit_iri column ...", "a blank dataset_id ...").


def _drop_column(path: Path, column: str) -> None:
    def editor(frame):
        return frame.drop(columns=[column])

    _edit_csv(path, editor)


def test_a_required_column_must_not_ship_missing_values(tmp_path):
    """metasalmon #49 (hub B-124), class 1 of 3.

    ``required`` was inferred, written to ``column_dictionary.csv``, parsed
    back to boolean, exported as Frictionless ``constraints.required`` and read
    by nothing that compared it to the data -- so a package could state a
    column is required and ship blanks in it. The clean build is asserted first
    so the only defect in play is the one injected here.
    """
    root = _build_example(tmp_path / "required-column")
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        validate_salmon_datapackage(str(root))

    _corrupt_required_column_blank(root)
    with pytest.raises(ValueError, match="declared required"):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            validate_salmon_datapackage(str(root))

    # The check reads the declaration, not the data's opinion of itself: the
    # same blank under ``required = FALSE`` passes.
    def clear_flag(frame):
        frame.loc[frame["column_name"] == "SPECIES", "required"] = "FALSE"
        return frame

    _edit_csv(root / "metadata" / "column_dictionary.csv", clear_flag)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        validate_salmon_datapackage(str(root))


def test_a_blank_schema_required_field_warns_by_default_and_fails_strict(tmp_path):
    """metasalmon #49 (hub B-124), class 2 of 3.

    The Frictionless schemas declare ``constraints.required`` on seven
    ``dataset.csv`` fields, five ``tables.csv`` fields and seven dictionary
    fields. ``review_metadata()`` has reported a blank one as blocking strict
    validation since 0.4.0, and strict validation let it through -- the
    placeholder scan only sees a field that *says* it is missing, not one that
    is. Same channel as the placeholders: a warning in the default mode, an
    error under ``require_iris=True``, so a freshly created package stays valid
    until the user asks for the strict answer.
    """
    root = _build_example(tmp_path / "blank-required")

    def blank_contact(frame):
        frame.loc[0, "contact_email"] = ""
        return frame

    _edit_csv(root / "metadata" / "dataset.csv", blank_contact)

    with pytest.warns(UserWarning, match="schema-required"):
        validate_salmon_datapackage(str(root), require_iris=False)
    with pytest.raises(
        ValueError, match="contact_email is required by the SDP schema and blank"
    ):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            validate_salmon_datapackage(str(root), require_iris=True)


def test_a_blank_metadata_key_field_is_structural_in_every_mode(tmp_path):
    """metasalmon #49 (hub B-124), the key half of class 2.

    ``METADATA_KEY_FIELDS`` excludes the keys from what ``review_metadata()``
    reports, on the stated ground that the validator is the channel for a blank
    key. It was not: a ``tables.csv`` row with no ``table_id`` was skipped by
    the per-table loop and never named.
    """
    root = _build_example(tmp_path / "blank-key")

    def blank_table_id(frame):
        frame["table_id"] = ""
        return frame

    _edit_csv(root / "metadata" / "tables.csv", blank_table_id)

    with pytest.raises(
        ValueError, match="table_id is required by the SDP schema and blank"
    ):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            validate_salmon_datapackage(str(root), require_iris=False)


def test_an_absent_schema_required_column_is_reported_like_a_blank_one(tmp_path):
    """Codex review of metasalmon #111, ported with hub B-124.

    The collector used to scan only the columns a file actually has, so a
    required column the file did not carry was skipped rather than reported.
    The canonical reader normalises the dictionary and codes and reads
    ``dataset.csv`` and ``tables.csv`` as written, so the same defect was
    reported in two files and passed in the other two. One rule now, for all
    four: a column the file does not have is blank in every row.
    """
    root = _build_example(tmp_path / "absent-required")
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        validate_salmon_datapackage(str(root), require_iris=True)

    _drop_column(root / "metadata" / "dataset.csv", "contact_email")
    _drop_column(root / "metadata" / "tables.csv", "table_label")

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        validate_salmon_datapackage(str(root))
    blank = [
        " ".join(str(item.message).split())
        for item in caught
        if "schema-required" in str(item.message)
    ]
    assert len(blank) == 1
    assert "dataset.csv$contact_email" in blank[0]
    assert "tables.csv$table_label" in blank[0]

    with pytest.raises(ValueError) as strict:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            validate_salmon_datapackage(str(root), require_iris=True)
    message = " ".join(str(strict.value).split())
    assert (
        "metadata/dataset.csv row 1 (dataset_id=nuseds_fraser_coho_sample) "
        "field contact_email is required by the SDP schema and blank" in message
    )
    assert (
        "metadata/tables.csv row 1 (table_id=nuseds_fraser_coho, "
        "file_name=data/nuseds-fraser-coho-sample.csv) field table_label is "
        "required by the SDP schema and blank" in message
    )

    # An absent key column is structural in every mode, exactly as a blank key
    # is -- and it is the diagnostic the user sees rather than a crash inside
    # the dataset-id alignment that has nothing left to align against.
    _drop_column(root / "metadata" / "dataset.csv", "dataset_id")
    with pytest.raises(ValueError) as blank_key:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            validate_salmon_datapackage(str(root))
    assert (
        "metadata/dataset.csv row 1 field dataset_id is required by the SDP "
        "schema and blank" in " ".join(str(blank_key.value).split())
    )


def test_an_absent_observation_unit_iri_column_is_refused_like_a_blank_one(tmp_path):
    """The same rule one collector up (Codex review of metasalmon #111).

    In R, ``.ms_collect_missing_table_observation_unit_iri_issues()`` returned
    nothing when ``tables.csv`` had no ``observation_unit_iri`` column, so
    strict validation refused a blank IRI and passed a file that never declared
    the field. **This test passed here before the collector was changed**, and
    it is kept rather than dropped because of why it passed:
    ``read_salmon_datapackage()`` aligns ``tables.csv`` to the full column set,
    so the absent column came back as NA and the old collector never met the
    case R met. The collector no longer leans on that -- a column the file does
    not have is blank in every row, whatever the reader did first -- and this
    pins the outcome so a change to the reader's alignment cannot silently
    reopen R's hole here.
    """
    root = _build_example(tmp_path / "absent-ou-iri")
    _drop_column(root / "metadata" / "tables.csv", "observation_unit_iri")

    with pytest.raises(ValueError) as strict:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            validate_salmon_datapackage(str(root), require_iris=True)
    assert "field observation_unit_iri is blank" in " ".join(
        str(strict.value).split()
    )


def test_a_blank_dataset_id_is_a_structural_issue_not_a_crash(tmp_path):
    """Codex review of metasalmon #111, ported with hub B-124.

    In R the id-alignment check ran before the #49 key collector and compared
    every table and dictionary id with a root id the reader had turned into NA,
    which died with "missing value where TRUE/FALSE needed" instead of naming
    the blank key. Python's alignment is a set of non-blank ids and never had
    that failure, so this pins the *reported* outcome rather than the fix: the
    schema-required diagnostic is what the user sees, in both modes.
    """
    root = _build_example(tmp_path / "blank-root-id")

    def blank_id(frame):
        frame.loc[0, "dataset_id"] = ""
        return frame

    _edit_csv(root / "metadata" / "dataset.csv", blank_id)
    # The other files keep the id, which is the state that made R's comparison
    # return NA.
    assert (
        read_sdp_csv(root / "metadata" / "tables.csv")["dataset_id"].iloc[0]
        == "nuseds_fraser_coho_sample"
    )

    for strict in (False, True):
        with pytest.raises(ValueError) as caught:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                validate_salmon_datapackage(str(root), require_iris=strict)
        message = " ".join(str(caught.value).split())
        assert (
            "metadata/dataset.csv row 1 field dataset_id is required by the "
            "SDP schema and blank" in message
        )


# --- class 3: the optional semantic artifacts the validator never reached -------
#
# R keeps these two in ``tests/testthat/test-sssom.R`` and
# ``tests/testthat/test-measurement-decompositions.R``. They live here instead
# because the subject is ``validate_salmon_datapackage()`` reaching the artifact
# validators at all, and this file already owns the one fully valid package
# fixture (``_build_example``) that such a check needs; the artifact test files
# build dictionary-only directories that no end-to-end validation can run over.
# That is a test-layout difference, not a behavioural one.


def _decomposition_rows() -> pd.DataFrame:
    """A decomposition of the example's one measurement column.

    Every matched component has to be the I-ADOPT IRI the dictionary already
    declares for ``NATURAL_SPAWNERS_TOTAL``, which is what the writer checks;
    the trailing gap row is what the byte tamper below edits.
    """
    base = {
        "dataset_id": "nuseds_fraser_coho_sample",
        "table_id": TABLE,
        "column_name": "NATURAL_SPAWNERS_TOTAL",
        "measurement_concept_iri": "https://w3id.org/gcdfo/salmon#SpawnerAbundance",
        "component_relation": "",
        "related_component_order": "",
        "rationale": "",
        "source": "SMN",
        "source_version": "2026-07-31",
        "source_url": "https://w3id.org/smn/",
        "provenance": "Reviewed against the pinned Salmon Domain Ontology source.",
    }

    def row(order, role, status, iri, label, **extra):
        out = dict(base)
        out.update(
            component_order=str(order),
            component_role=role,
            component_status=status,
            component_iri=iri,
            component_label=label,
        )
        out.update(extra)
        return out

    return pd.DataFrame(
        [
            row(1, "property", "matched", "https://w3id.org/smn/Abundance", "Abundance"),
            row(
                2,
                "entity",
                "matched",
                "https://w3id.org/gcdfo/salmon#ConservationUnit",
                "Conservation unit",
            ),
            row(
                3,
                "constraint",
                "matched",
                "https://w3id.org/smn/NaturalOrigin",
                "Natural origin",
            ),
            row(4, "unit", "matched", "https://qudt.org/vocab/unit/INDIV", "Individual"),
            row(
                5,
                "statistical_modifier",
                "gap",
                "",
                "Aggregation modifier",
                rationale=(
                    "The source data do not identify one stable governed "
                    "statistical-modifier term."
                ),
            ),
        ]
    )


def test_validate_salmon_datapackage_refuses_a_corrupt_sssom_artifact(tmp_path):
    """metasalmon #49 (hub B-124), class 3 of 3.

    The end-to-end validator reported success over a mapping-set manifest whose
    SHA-256 no longer matched its bytes; only the KNB publication and archive
    paths ran ``validate_sdp_sssom()``. Presence is detected the way those two
    paths detect it -- by the manifest, never by scanning
    ``metadata/semantic`` -- so an unapproved draft there stays local.
    """
    import json

    from metasalmonpy.sssom import write_sdp_sssom

    # tests/ is not a package (tests/conftest.py says why), so a sibling test
    # module is imported by its top-level name, not relatively.
    from test_sssom import sssom_text, write_raw

    root = _build_example(tmp_path / "sssom")
    source = write_raw(tmp_path / "approved.sssom.tsv", sssom_text())
    manifest_path = Path(write_sdp_sssom(root, mapping_sets=source))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        validate_salmon_datapackage(str(root))

    manifest = json.loads(manifest_path.read_text("utf-8"))
    manifest["mapping_sets"][0]["sha256"] = "0" * 64
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="SHA-256"):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            validate_salmon_datapackage(str(root))


def test_validate_salmon_datapackage_refuses_a_corrupt_decomposition_artifact(
    tmp_path,
):
    """metasalmon #49 (hub B-124), class 3 of 3, the other artifact.

    As with SSSOM: the artifact had a validator and the end-to-end validator
    never called it, so a CSV whose bytes had drifted from its manifest
    validated clean. Either managed file triggers the check, so a CSV whose
    manifest has gone is refused rather than silently unbound.
    """
    from metasalmonpy.measurement_decompositions import (
        SDP_DECOMPOSITION_CSV_PATH,
        SDP_DECOMPOSITION_MANIFEST_PATH,
        write_sdp_measurement_decompositions,
    )

    root = _build_example(tmp_path / "decomposition")
    write_sdp_measurement_decompositions(root, _decomposition_rows())
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        validate_salmon_datapackage(str(root))

    csv_path = root / SDP_DECOMPOSITION_CSV_PATH
    csv_path.write_text(
        csv_path.read_text("utf-8").replace("Aggregation modifier", "Aggregation"),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="SHA-256"):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            validate_salmon_datapackage(str(root))

    (root / SDP_DECOMPOSITION_MANIFEST_PATH).unlink()
    with pytest.raises(FileNotFoundError, match="manifest"):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            validate_salmon_datapackage(str(root))


def test_a_blank_required_enum_warns_by_default_like_every_other_blank(tmp_path):
    """Codex review of metasalmonpy #29 (P2), on the B-124 port.

    ``value_type`` and ``column_role`` are ``constraints.required`` non-keys of
    ``column_dictionary.csv``, so the contract the port documents is: warn by
    default, error under ``require_iris=True``. It did not hold for these two.
    ``read_sdp_csv()`` keeps an empty CSV cell as ``""`` where R's
    ``.ms_read_metadata_csv()`` reads it as NA, and R's enum check exempts NA
    explicitly — so a blank never reaches R's check, reached this one, and was
    rejected as an invalid token in **both** modes.

    Measured 2026-09-16 on identical package directories: metasalmon 0.5.0
    returned with the warning, this package raised
    ``Invalid value_type in rows [3]: ['']``. R warning and Python raising makes
    this the port being incomplete, not a design choice, so Python moved.

    A blank is not unchecked — it is the schema-required diagnostic below — and
    a genuinely invalid token is still refused in every mode, which is the half
    of this that must not move.
    """
    for field in ("value_type", "column_role"):
        root = _build_example(tmp_path / f"blank-{field}")

        def blank_it(frame, field=field):
            frame.loc[frame["column_name"] == "WATERBODY", field] = ""
            return frame

        _edit_csv(root / "metadata" / "column_dictionary.csv", blank_it)

        with pytest.warns(UserWarning, match="schema-required"):
            validate_salmon_datapackage(str(root), require_iris=False)
        with pytest.raises(
            ValueError, match=f"{field} is required by the SDP schema and blank"
        ):
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                validate_salmon_datapackage(str(root), require_iris=True)

        # The enum check keeps its real job in both modes.
        def make_bogus(frame, field=field):
            frame.loc[frame["column_name"] == "WATERBODY", field] = "bogus"
            return frame

        _edit_csv(root / "metadata" / "column_dictionary.csv", make_bogus)
        for strict in (False, True):
            with pytest.raises(ValueError, match=f"Invalid {field}"):
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    validate_salmon_datapackage(str(root), require_iris=strict)


def test_a_unicode_whitespace_enum_is_a_token_not_a_blank(tmp_path):
    """Codex review of metasalmonpy #29, second round (P2).

    The blank-is-absent reading above is right; the way it was spelled was not.
    ``_present()`` used a parameterless ``.str.strip()``, which removes Unicode
    whitespace, while ``read_sdp_csv()`` trims only ``READR_TRIM_CHARS`` -- the
    ASCII set ``readr``'s ``trim_ws = TRUE`` trims. So a ``value_type`` or
    ``column_role`` holding only U+00A0 or U+3000 survived the read as a real
    token, ``_collect_blank_required_metadata_fields()`` (which uses
    ``READR_TRIM_CHARS``) correctly saw it as present and therefore did not
    report it as blank, and the enum check saw it as absent and skipped it. It
    fell through both and validated clean in **every** mode.

    Measured 2026-09-16 over the same four package directories on disk:
    metasalmon 0.5.0 raised for all four, in both modes --
    ``Invalid value_type in rows 4: <U+3000>.`` -- because R's check is
    ``!dict$value_type %in% valid & !is.na(dict$value_type)`` and a U+00A0 cell
    is neither NA nor valid. This package accepted all four silently. That is a
    divergence this port introduced: ``origin/main`` (``b939fd9``) raised
    ``Invalid value_type in rows [3]: ['\\xa0']`` on the identical input.

    Two properties, and the test needs both, because fixing either one alone is
    how this defect was written in the first place: a Unicode-whitespace token
    is refused, and a genuinely empty cell is still the warn-by-default blank.
    """
    for field in ("value_type", "column_role"):
        for label, token in (("nbsp", " "), ("ideographic", "　")):
            root = _build_example(tmp_path / f"{field}-{label}")

            def set_token(frame, field=field, token=token):
                frame.loc[frame["column_name"] == "WATERBODY", field] = token
                return frame

            _edit_csv(root / "metadata" / "column_dictionary.csv", set_token)

            for strict in (False, True):
                with pytest.raises(ValueError, match=f"Invalid {field}"):
                    with warnings.catch_warnings():
                        warnings.simplefilter("ignore")
                        validate_salmon_datapackage(str(root), require_iris=strict)

        # The boundary the fix must not cross: an actually empty cell is still
        # absent, so it warns by default and errors under require_iris=True.
        blank_root = _build_example(tmp_path / f"{field}-truly-empty")

        def blank_it(frame, field=field):
            frame.loc[frame["column_name"] == "WATERBODY", field] = ""
            return frame

        _edit_csv(blank_root / "metadata" / "column_dictionary.csv", blank_it)
        with pytest.warns(UserWarning, match="schema-required"):
            validate_salmon_datapackage(str(blank_root), require_iris=False)
        with pytest.raises(
            ValueError, match=f"{field} is required by the SDP schema and blank"
        ):
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                validate_salmon_datapackage(str(blank_root), require_iris=True)


def test_reviewed_multiple_constraints_survive_strict_validation():
    from metasalmonpy import apply_semantic_suggestions
    dictionary = read_sdp_csv(DATA / "column_dictionary.csv")
    position = dictionary.index[dictionary["column_role"] == "measurement"][0]
    dictionary.loc[position, "constraint_iri"] = pd.NA
    row = dictionary.loc[position]
    iris = ["https://example.org/constraint/one", "https://example.org/constraint/two"]
    suggestions = pd.DataFrame({
        "dataset_id": row["dataset_id"], "table_id": row["table_id"],
        "column_name": row["column_name"], "dictionary_role": "constraint",
        "iri": iris, "decision": "accepted",
    })
    applied = apply_semantic_suggestions(dictionary, suggestions=suggestions,
                                         strategy="reviewed", verbose=False)
    assert applied.loc[position, "constraint_iri"] == "; ".join(iris)
    validate_dictionary(applied, require_iris=True)


def test_package_multiple_constraints_survive_strict_validation(tmp_path):
    root = _build_example(tmp_path / "multiple-constraints")
    def editor(frame):
        frame.loc[0, "constraint_iri"] = "https://example.org/one; https://example.org/two"
        return frame
    _edit_csv(root / "metadata/column_dictionary.csv", editor)
    validate_salmon_datapackage(root, require_iris=True)


@pytest.mark.parametrize("value", [
    "https://example.org/one; foo bar", "https://example.org/one; ",
    "; https://example.org/one", "https://example.org/one;",
    "https://example.org/one;; https://example.org/two",
    " https://example.org/one; https://example.org/two",
    "https://example.org/one; https://example.org/two ",
    "https://example.org/one; \u00a0https://example.org/two",
])
def test_malformed_constraint_component_is_not_hidden(value):
    dictionary = read_sdp_csv(DATA / "column_dictionary.csv")
    dictionary.loc[0, "constraint_iri"] = value
    with pytest.raises(ValueError, match="absolute IRI"):
        validate_dictionary(dictionary, require_iris=True)


def test_later_constraint_review_marker_keeps_one_marker_report():
    dictionary = read_sdp_csv(DATA / "column_dictionary.csv")
    dictionary.loc[0, "constraint_iri"] = "https://example.org/one; REVIEW: https://example.org/two"
    with pytest.raises(ValueError, match="REVIEW-prefixed") as caught:
        validate_dictionary(dictionary, require_iris=True)
    assert str(caught.value).count("constraint_iri:") == 1
    assert "absolute IRI" not in str(caught.value)
    with pytest.warns(UserWarning, match="REVIEW-prefixed"):
        validate_dictionary(dictionary, require_iris=False)


def test_review_metadata_reports_later_constraint_marker_once(tmp_path):
    from metasalmonpy import review_metadata
    root = _build_example(tmp_path / "constraint-marker-review")
    def editor(frame):
        frame.loc[0, "constraint_iri"] = "https://example.org/one; REVIEW: https://example.org/two; REVIEW:https://example.org/three"
        return frame
    _edit_csv(root / "metadata/column_dictionary.csv", editor)
    rows = review_metadata(root).rows
    hits = rows[(rows["file"] == "column_dictionary.csv") &
                (rows["field"] == "constraint_iri")]
    assert len(hits) == 1
    assert hits.iloc[0]["reason"] == "iri"
