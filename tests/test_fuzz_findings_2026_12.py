"""What a fuzz of both packages found on 2026-12-30, one section per hub item.

The fuzz drove ``create_sdp()``, ``infer_dictionary()``,
``apply_salmon_dictionary()``, ``suggest_semantics()`` and ``find_terms()``
with random tables and queries, and ran 1,300 of the tables through metasalmon
as well. Every frame here is small and synthetic; none is a user's data. The
twins of these tests are in metasalmon's
``tests/testthat/test-fuzz-findings-2026-12.R``, in the same order, where the
defect had an R half.

* B-606: temporal coverage read numbers and times of day as dates, and a
  negative number stopped ``create_sdp()`` (metasalmon: B-607).
* B-622: a column of year numbers sets the start and the end date of a table
  that has no date, by Brett's ruling of 2026-12-30 (metasalmon: B-615).
* B-608: a nullable ``Float64`` column holding ``pd.NA`` stopped
  ``create_sdp()``.
* B-609: ``apply_salmon_dictionary()`` asked Python whether a value is truthy
  where it meant to read a boolean (metasalmon: B-610).
* B-611: a ``search_fn`` that leaves out a candidate column raised
  ``KeyError`` (metasalmon: B-612).
* B-613: ``find_terms()`` with a query that is not one value (metasalmon:
  B-614).
"""

from __future__ import annotations

import datetime as dt
import warnings

import numpy as np
import pandas as pd
import pytest

from metasalmonpy import (
    apply_salmon_dictionary,
    create_sdp,
    find_terms,
    infer_dictionary,
    suggest_semantics,
    validate_salmon_datapackage,
)
from metasalmonpy.metadata import (
    _parse_dates,
    _text_date,
    infer_dataset_metadata_from_resources,
)
from metasalmonpy.resource_types import format_number_token


def _coverage(frame: pd.DataFrame) -> tuple:
    meta = infer_dataset_metadata_from_resources({"t": frame}, "d")
    start, end = meta["temporal_start"].iloc[0], meta["temporal_end"].iloc[0]
    return (None if pd.isna(start) else start, None if pd.isna(end) else end)


# ---------------------------------------------------------------------------
# B-606. Temporal coverage reads dates, not numbers
# ---------------------------------------------------------------------------


def test_a_negative_number_in_a_column_named_like_a_date_does_not_stop_create_sdp(tmp_path):
    # ``survey_depth`` matches the name test for a date column. Its -110.3 was
    # read as the text "-110.3", then as the year -110, and ``create_sdp()``
    # stopped with "year -110 is out of range".
    frame = pd.DataFrame({"site": ["a", "b"], "survey_depth": [-110.3, 5.0]})
    assert _coverage(frame) == (None, None)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        package = create_sdp(
            frame, path=str(tmp_path / "pkg"), seed_semantics=False, check_updates=False
        )
        validate_salmon_datapackage(str(package))


@pytest.mark.parametrize(
    "name, values",
    [
        # 1200 fish was the year 1200, and 1200.5 was May of that year.
        ("survey_count", [1200, 1500]),
        ("survey_area_m2", [1200.5, 1500.25]),
        ("yearly_catch", [1500, 2100]),
        ("survey", [True, False]),
    ],
)
def test_a_number_column_gives_no_date(name, values):
    assert _coverage(pd.DataFrame({name: values})) == (None, None)


def test_a_time_of_day_is_not_the_day_of_the_run():
    # pandas reads "12:30" as 12:30 today, so the coverage of a package was
    # the day it was built, and a different day on each build.
    assert _coverage(pd.DataFrame({"sample_time": ["12:30", "08:15"]})) == (None, None)


def test_text_with_two_utc_offsets_does_not_stop_inference():
    # pandas refuses to parse two offsets into one column: "Mixed timezones
    # detected". Winter and summer samples of one site are exactly that.
    frame = pd.DataFrame(
        {"sample_time": ["2020-03-01T10:00:00-08:00", "2020-03-20T10:00:00-07:00"]}
    )
    assert _coverage(frame) == ("2020-03-01", "2020-03-20")


@pytest.mark.parametrize(
    "text, expected",
    [
        ("2001-05-06", dt.date(2001, 5, 6)),
        ("2001-5-6", dt.date(2001, 5, 6)),
        ("2001-05-06 12:00:00", dt.date(2001, 5, 6)),
        ("2001-05-06T12:00:00Z", dt.date(2001, 5, 6)),
        ("  2001-05-06", dt.date(2001, 5, 6)),
        ("05/06/2001", dt.date(2001, 5, 6)),
        ("2001/05/06", dt.date(2001, 5, 6)),
        ("06-May-2001", dt.date(2001, 5, 6)),
        ("6-MAY-2001", dt.date(2001, 5, 6)),
        ("06-may-01", dt.date(2001, 5, 6)),
        ("06-May-69", dt.date(1969, 5, 6)),
        ("06-May-68", dt.date(2068, 5, 6)),
        ("0001-01-01", dt.date(1, 1, 1)),
        # Day first: 25 was read as the year 25 by metasalmon, and as
        # 25 December by pandas. ``03/04/2001`` could not be told apart.
        ("25/12/2001", None),
        # No real calendar day.
        ("2020-02-30", None),
        ("2020-13-01", None),
        ("0000-01-01", None),
        ("06-Xyz-2001", None),
        # Not a date at all.
        ("12:30", None),
        ("1999", None),
        ("20010-05-06", None),
        ("2001-05-061", None),
        ("-110.3", None),
        ("", None),
    ],
)
def test_the_spellings_of_a_date_in_text(text, expected):
    assert _text_date(text) == expected


def test_a_text_date_column_gives_the_coverage_of_its_valid_dates():
    frame = pd.DataFrame({"obs_date": ["2003-01-02", "not a date", None, "2001-05-06"]})
    assert _coverage(frame) == ("2001-05-06", "2003-01-02")


def test_typed_date_columns_give_coverage_as_before():
    frame = pd.DataFrame(
        {
            "obs_date": [dt.date(2001, 5, 6), None, dt.date(2003, 1, 2)],
            "sample_time": pd.to_datetime(["2000-12-31 23:00:00", "2002-01-01 00:00:00", None]),
            "year": [1990, 1991, 1992],
        }
    )
    assert _coverage(frame) == ("2000-12-31", "2003-01-02")


def test_other_text_dtypes_and_mixed_objects_are_read_value_by_value():
    assert _parse_dates(pd.Series(pd.Categorical(["2001-05-06", "2001-05-07"]))) == [
        dt.date(2001, 5, 6),
        dt.date(2001, 5, 7),
    ]
    assert _parse_dates(pd.Series(["2001-05-06", pd.NA], dtype="string")) == [
        dt.date(2001, 5, 6)
    ]
    # Bytes are not text: ``str()`` of them raised ``UnicodeDecodeError`` for
    # some byte strings under pandas' string conversion.
    mixed = pd.Series([1, "2001-05-06", 2.5, None, b"\xff\xfe"], dtype=object)
    assert _parse_dates(mixed) == [dt.date(2001, 5, 6)]


def test_a_datetime_outside_the_calendar_is_left_out():
    column = pd.Series(
        np.array(["-0110-01-01T00:00:00", "2001-01-02T00:00:00"], dtype="datetime64[s]")
    )
    assert _parse_dates(column) == [dt.date(2001, 1, 2)]


# ---------------------------------------------------------------------------
# B-622. A column of year numbers can set the start and the end date
# ---------------------------------------------------------------------------


def _year_coverage(name, values=(1990, 2010)) -> tuple:
    return _coverage(pd.DataFrame({name: list(values)}))


@pytest.mark.parametrize(
    "name",
    ["year", "Year", "BROOD_YEAR", "brood_yr", "broodYear", "broodyear", "RETURN_YR", "years"],
)
def test_a_year_column_gives_the_first_day_of_its_first_year_and_the_last_of_its_last(name):
    # Brett, 2026-12-30: "a column of year numbers can set start and end date."
    assert _year_coverage(name) == ("1990-01-01", "2010-12-31")


def test_year_numbers_held_as_floats_text_or_nullable_integers_count():
    assert _year_coverage("year", [1999.0, None, 2001.0]) == ("1999-01-01", "2001-12-31")
    assert _year_coverage("year", ["1999", "2001"]) == ("1999-01-01", "2001-12-31")
    nullable = pd.DataFrame({"brood_year": pd.array([1999, None, 2003], dtype="Int64")})
    assert _coverage(nullable) == ("1999-01-01", "2003-12-31")


@pytest.mark.parametrize(
    "name",
    # The name does not say year, says more than year, or is administrative.
    ["BY", "yearly_catch", "catch", "survey_count", "year_id", "process_year", "elevation_m"],
)
def test_a_column_that_only_looks_like_years_gives_no_temporal_coverage(name):
    assert _year_coverage(name) == (None, None)


def test_a_year_column_whose_values_are_not_all_years_gives_no_coverage():
    assert _year_coverage("year", [1700, 2001]) == (None, None)
    assert _year_coverage("year", [1999.5, 2001]) == (None, None)
    assert _year_coverage("year", [None, None]) == (None, None)


def test_a_table_with_a_date_keeps_the_coverage_of_its_dates():
    # A year column beside dates can be a brood year that reaches outside them.
    frame = pd.DataFrame({"year": [1990, 2010], "obs_date": ["2001-05-06", "2003-01-02"]})
    assert _coverage(frame) == ("2001-05-06", "2003-01-02")
    # The fall-back is for each table: a second table with only years counts.
    meta = infer_dataset_metadata_from_resources(
        {"a": pd.DataFrame({"year": [1990, 2010]}), "b": frame[["obs_date"]]}, "d"
    )
    assert (meta["temporal_start"].iloc[0], meta["temporal_end"].iloc[0]) == (
        "1990-01-01",
        "2010-12-31",
    )


# ---------------------------------------------------------------------------
# B-608. A nullable float column with a missing value
# ---------------------------------------------------------------------------


def test_the_number_token_of_pd_na_is_missing():
    assert format_number_token(pd.NA) is None
    assert format_number_token(None) is None
    assert format_number_token(float("nan")) is None
    assert format_number_token(100000.0) == "100000"


@pytest.mark.parametrize("dtype", ["Float64", "Float32"])
def test_create_sdp_writes_a_nullable_float_column_with_a_missing_value(tmp_path, dtype):
    # ``DataFrame.convert_dtypes()`` and ``read_csv(dtype_backend=
    # "numpy_nullable")`` make this dtype. ``create_sdp()`` stopped with
    # "boolean value of NA is ambiguous".
    frame = pd.DataFrame(
        {"id": [1, 2, 3], "weight_g": pd.array([1.5, None, 100000.0], dtype=dtype)}
    )
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        package = create_sdp(
            frame, path=str(tmp_path / "pkg"), seed_semantics=False, check_updates=False
        )
        validate_salmon_datapackage(str(package))
    written = next((package / "data").glob("*.csv")).read_text(encoding="utf-8")
    assert written == "id,weight_g\n1,1.5\n2,\n3,100000\n"


def test_create_sdp_writes_a_frame_from_convert_dtypes(tmp_path):
    frame = pd.DataFrame(
        {
            "weight_g": [1.5, None, 2.5],
            "n": [1, None, 3],
            "is_wild": [True, None, False],
            "site": ["a", None, "b"],
        }
    ).convert_dtypes()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        package = create_sdp(
            frame, path=str(tmp_path / "pkg"), seed_semantics=False, check_updates=False
        )
        validate_salmon_datapackage(str(package))
    written = next((package / "data").glob("*.csv")).read_text(encoding="utf-8")
    assert written == "weight_g,n,is_wild,site\n1.5,1,TRUE,a\n,,,\n2.5,3,FALSE,b\n"


# ---------------------------------------------------------------------------
# B-609. apply_salmon_dictionary() reads a boolean, it does not test truth
# ---------------------------------------------------------------------------


def _boolean_dictionary() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "dataset_id": ["d"],
            "table_id": ["t"],
            "column_name": ["is_wild"],
            "column_label": ["is_wild"],
            "column_description": ["Whether the fish is wild."],
            "column_role": ["attribute"],
            "value_type": ["boolean"],
            "required": [False],
        }
    )


def _applied(values, strict=True) -> pd.Series:
    frame = pd.DataFrame({"is_wild": values})
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return apply_salmon_dictionary(frame, _boolean_dictionary(), strict=strict)["is_wild"]


def _as_list(series: pd.Series) -> list:
    return [None if pd.isna(value) else bool(value) for value in series]


def test_the_text_false_is_false():
    # Every text value that is not empty is truthy, so "FALSE" was True.
    applied = _applied(["TRUE", "FALSE", "false", "T", "f", "1", "0", " True "])
    assert _as_list(applied) == [True, False, False, True, False, True, False, True]
    assert applied.dtype == bool


def test_a_missing_boolean_stays_missing():
    # A missing value was False in a column of objects and True in a column
    # of floats.
    assert _as_list(_applied(pd.Series([True, None, False], dtype=object))) == [True, None, False]
    assert _as_list(_applied([1.0, np.nan, 0.0])) == [True, None, False]
    assert _as_list(_applied(["TRUE", None, "", "FALSE"])) == [True, None, None, False]
    assert _applied(["TRUE", None]).dtype == "boolean"


def test_a_nullable_boolean_column_is_kept():
    # "cannot convert float NaN to bool"
    applied = _applied(pd.array([True, None, False], dtype="boolean"))
    assert _as_list(applied) == [True, None, False]
    assert applied.dtype == "boolean"


def test_a_plain_boolean_and_a_number_column_convert_as_before():
    assert _as_list(_applied([True, False])) == [True, False]
    assert _applied([True, False]).dtype == bool
    assert _as_list(_applied([1, 0, 2])) == [True, False, True]
    assert _as_list(_applied(pd.array([1, None, 0], dtype="Int64"))) == [True, None, False]


def test_text_that_is_no_boolean_is_named_and_not_guessed():
    with pytest.raises(ValueError, match="2 values cannot be read as boolean: 'yes' and 'no'"):
        _applied(["yes", "no", "yes", "TRUE"])
    # Without ``strict`` the column is kept as text, as for any other type.
    kept = _applied(["yes", "no", "yes", "TRUE"], strict=False)
    assert list(kept) == ["yes", "no", "yes", "TRUE"]


# ---------------------------------------------------------------------------
# B-611. A search_fn that leaves out a candidate column
# ---------------------------------------------------------------------------


def _candidates(role):
    return pd.DataFrame(
        {
            "label": ["Spawner count", "Other"],
            "iri": ["https://w3id.org/smn/A", "https://w3id.org/smn/B"],
            "source": "smn",
            "ontology": "smn",
            "role": role,
            "match_type": "label_exact",
            "definition": "A definition.",
            "score": [5.0, 3.0],
        }
    )


def _suggest(search_fn):
    frame = pd.DataFrame({"year": [2001, 2002], "spawner_count": [10.0, 20.0]})
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        dictionary = infer_dictionary(frame, dataset_id="d", table_id="t")
        return suggest_semantics(frame, dictionary, search_fn=search_fn)


@pytest.mark.parametrize("absent", ["source", "ontology", "label", "iri"])
def test_a_search_fn_without_a_candidate_column_is_told_which(absent):
    def search_fn(query, role=None, sources=None):
        return _candidates(role).drop(columns=[absent])

    with pytest.raises(ValueError, match=f"without the column `{absent}`"):
        _suggest(search_fn)


def test_a_search_fn_without_a_score_still_works():
    def search_fn(query, role=None, sources=None):
        return _candidates(role).drop(columns=["score"])

    suggestions = _suggest(search_fn).attrs["semantic_suggestions"]
    assert len(suggestions) > 0


# ---------------------------------------------------------------------------
# B-613. find_terms() with a query that is not one text value
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("query", [None, float("nan"), pd.NA, ""])
def test_a_missing_query_is_no_search(query):
    assert len(find_terms(query, sources=["smn"])) == 0


@pytest.mark.parametrize("query", [["spawner", "catch"], ("spawner",), b"spawner", {"q": 1}])
def test_a_query_that_is_not_one_value_is_refused_by_name(query):
    with pytest.raises(ValueError, match="`query` must be one text value"):
        find_terms(query, sources=["smn"])


def test_a_number_is_searched_as_its_text(monkeypatch):
    from metasalmonpy import term_search

    assert term_search._query_text(5) == "5"
    assert term_search._query_text(True) == "True"
    assert term_search._query_text("spawner") == "spawner"
