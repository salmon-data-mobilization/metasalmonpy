"""The dictionary-driven typed reader, measured against metasalmon 0.2.1.

Every expectation in this file comes from **running** the R implementation,
not from reading it. ``tests/data/resource_types/r-token-verdicts.json`` is the
output of driving ``.ms_convert_declared_tokens()``,
``.ms_canonical_value_tokens()``, ``.ms_numeric_tokens_lossy()``,
``.ms_numeric_token_precision()``, ``.ms_numeric_token_exponent()`` and
``.ms_datetime_token_precision()`` over ``token-corpus.json`` under R 4.5.2,
with metasalmon loaded from a read-only extraction of the commit that made
0.2.1 current (``f675d91``; the 0.2.x releases are deliberately untagged).

``r-package/`` is a Salmon Data Package written by that same tree. Because R
adopted C collation at **0.2.0**, byte-equality claims measured against it need
no locale caveat — unlike the 0.1.7/0.1.8 rungs, which did.
"""

from __future__ import annotations

import csv
import datetime as _dt
import json
import math
from pathlib import Path

import pandas as pd
import pytest

from metasalmonpy import resource_types as rt
from metasalmonpy.dictionary import infer_column_role, infer_dictionary, infer_value_type

DATA = Path(__file__).resolve().parent / "data" / "resource_types"
R_VERDICTS = json.loads((DATA / "r-token-verdicts.json").read_text(encoding="utf-8"))
NUMBER_TEXTS = Path(__file__).resolve().parent / "data" / "number_texts" / "expected.csv"


@pytest.mark.parametrize(
    "values,value_type",
    [
        ([_dt.date(2001, 11, 6), None, _dt.date(2001, 11, 13)], "date"),
        ([_dt.datetime(2001, 11, 6), None, _dt.datetime(2001, 11, 13, 10)], "datetime"),
        ([_dt.date(2001, 11, 6), None, _dt.datetime(2001, 11, 13, 10)], "datetime"),
        (["2001-11-06", None, "2001/11/13", " \t"], "date"),
        (["2001-11-06T10:00:00Z", None, "2001-11-13 11:00:00"], "datetime"),
        (["2001-11-06", None, "2001-11-13T10:00:00Z"], "datetime"),
    ],
)
def test_ordinary_named_dates_are_temporal_in_public_dictionary(values, value_type):
    # B-349 ports the class/date-guess behavior of R's documented readr path.
    # Force object dtype so Python datetime objects do not get a free dtype fix.
    series = pd.Series(values, dtype=object)
    assert infer_column_role("SURVEY_WAVE", series) == "temporal"
    assert infer_value_type(series) == value_type
    dictionary = infer_dictionary(
        pd.DataFrame({"SURVEY_WAVE": series}), dataset_id="d", table_id="surveys",
        seed_semantics=False, seed_verbose=False,
    ).set_index("column_name")
    assert dictionary.loc["SURVEY_WAVE", "column_role"] == "temporal"
    assert dictionary.loc["SURVEY_WAVE", "value_type"] == value_type


def test_bundled_csv_date_columns_get_date_value_type():
    # pandas does not parse these date columns; readr's Date guess is shared
    # with the B-188 code-row seeder rather than depending on the DTT name.
    frame = pd.read_csv(Path(__file__).resolve().parents[1] / "data/nuseds-fraser-coho-sample.csv")
    dictionary = infer_dictionary(
        frame, dataset_id="nuseds", table_id="surveys",
        seed_semantics=False, seed_verbose=False,
    ).set_index("column_name")
    for name in ("START_DTT", "END_DTT"):
        assert dictionary.loc[name, "column_role"] == "temporal"
        assert dictionary.loc[name, "value_type"] == "date"


@pytest.mark.parametrize(
    "values,role,value_type",
    [
        ([None, pd.NA], "attribute", "string"),
        # Blank text is a missing cell and not a code (hub item B-463).
        (["", " \t", None], "attribute", "string"),
        (["2001-11-06", "unknown", None], "categorical", "string"),
        ([_dt.date(2001, 11, 6), "unknown", None], "categorical", "string"),
        ([_dt.date(2001, 11, 6), 1, None], "attribute", "string"),
        (["early", "late", None], "categorical", "string"),
        (["10:00", "11:00", None], "categorical", "string"),
    ],
)
def test_empty_mixed_and_ordinary_codes_do_not_become_dates(values, role, value_type):
    series = pd.Series(values, dtype=object)
    assert infer_column_role("SURVEY_WAVE", series) == role
    assert infer_value_type(series) == value_type


@pytest.mark.parametrize("values", [
    [_dt.date(2001, 11, 6), None],
    [_dt.datetime(2001, 11, 6), None],
    ["2001-11-06", None],
])
def test_date_role_keeps_r_identifier_and_qualifier_precedence(values):
    series = pd.Series(values, dtype=object)
    assert infer_column_role("sample_id", series) == "identifier"
    assert infer_column_role("stock_ID_quality", series) == "attribute"
    factor = pd.Series(["2001-11-06", "2001-11-13"], dtype="category")
    assert infer_column_role("stock_ID_quality", factor) == "categorical"
    assert infer_column_role("SURVEY_WAVE", factor) == "categorical"
    assert infer_value_type(factor) == "string"

# Two tokens are outside the double range and are reported as beyond exact
# numeric precision by BOTH implementations; only the canonical *display* key
# differs, because readr clamps a runaway exponent to +-307 where Python's
# ``float()`` saturates to inf/0. A value that reaches a canonical key has
# already passed the fidelity check, so this can never change a verdict.
_CANONICAL_OUT_OF_BAND = {
    "1e309",
    "-1e309",
    "1e-400",
    "1e308",
    "1e-310",
    "1.7976931348623157e308",
    "2.2250738585072014e-308",
    "5e-324",
}


# One measured datetime boundary. ``readr::parse_datetime()`` builds its
# POSIXct from a computation that loses precision on a sub-second instant
# *before* the epoch, so R's epoch double for 1969-12-31T23:59:59.999999Z is
# -9.999930625781417e-07 where Python's ``timedelta.total_seconds()`` is
# exactly -1e-06. R therefore appends its disambiguating ``@`` suffix and this
# package does not. It changes no verdict -- both sides accept the token -- and
# only the canonical comparison key differs, for a sub-microsecond timestamp
# used as a code value.
_CANONICAL_PRE_EPOCH = {"1969-12-31T23:59:59.999999Z"}


def _cases(value_type):
    return [(case["token"], case) for case in R_VERDICTS[value_type]]


@pytest.mark.parametrize(
    "value_type", ["integer", "number", "boolean", "date", "datetime", "string"]
)
def test_conversion_verdicts_match_era_r_token_for_token(value_type):
    """The reason a declared type is not satisfied, for every probed token."""
    for token, expected in _cases(value_type):
        outcome = rt.convert_declared_tokens([token], value_type)
        assert outcome.reason == expected["reason"], (value_type, token)


@pytest.mark.parametrize(
    "value_type", ["integer", "number", "boolean", "date", "datetime", "string"]
)
def test_canonical_keys_match_era_r(value_type):
    for token, expected in _cases(value_type):
        if token in _CANONICAL_OUT_OF_BAND or token in _CANONICAL_PRE_EPOCH:
            continue
        assert rt.canonical_value_tokens([token], value_type)[0] == expected["canonical"], (
            value_type,
            token,
        )


@pytest.mark.parametrize("value_type", ["integer", "number"])
def test_numeric_fidelity_helpers_match_era_r(value_type):
    for token, expected in _cases(value_type):
        assert rt.numeric_token_precision(token) == expected["precision"], token
        r_exponent = expected["exponent"]
        py_exponent = rt.numeric_token_exponent(token)
        if r_exponent in (None, "NA"):
            assert py_exponent is None, token
        else:
            assert py_exponent == float(r_exponent), token
        assert rt.numeric_token_lossy(token) is bool(expected["lossy"]), token


def test_the_pre_epoch_datetime_key_is_a_measured_boundary():
    """R appends its exact-epoch suffix here and this package does not."""
    parsed = rt.parse_datetime_token("1969-12-31T23:59:59.999999Z")
    assert rt.format_datetime_token(parsed) == "1969-12-31T23:59:59.999999Z"
    era_r = R_VERDICTS["datetime"]
    recorded = next(
        case for case in era_r if case["token"] == "1969-12-31T23:59:59.999999Z"
    )
    assert recorded["canonical"].startswith("1969-12-31T23:59:59.999999Z@")
    assert recorded["reason"] is None


def test_the_out_of_band_canonical_keys_are_a_measured_boundary():
    """The two implementations disagree only where no faithful value exists.

    ``readr::parse_double()`` clamps a runaway exponent to +-307 while
    ``float()`` saturates, so the canonical *key* for a token past the double
    range differs. Pinned rather than papered over: both sides still report the
    token as beyond exact numeric precision, which is the verdict that decides
    whether a package is valid.
    """
    for token in ("1e309", "1e-400"):
        assert (
            rt.convert_declared_tokens([token], "number").reason
            == "beyond exact numeric precision"
        )
    assert rt.canonical_value_tokens(["1e309"], "number")[0] == "Inf"


def test_readr_number_grammar_boundaries():
    """Two acceptances that look like bugs and are readr's actual behaviour."""
    assert rt.parse_double_token("1e") is None
    assert rt.parse_double_token("1e+") == 1.0
    assert rt.parse_double_token("Inf") is None
    assert rt.parse_double_token("1,000") is None
    assert rt.parse_double_token(" 42 ") == 42.0
    assert rt.parse_double_token("+.5") == 0.5


def test_readr_date_grammar_requires_two_digit_month_and_day():
    assert rt.parse_date_token("2024-01-31") == _dt.date(2024, 1, 31)
    assert rt.parse_date_token("2024/01/31") == _dt.date(2024, 1, 31)
    assert rt.parse_date_token("2024-1-3") is None
    assert rt.parse_date_token("2024-01-3") is None
    assert rt.parse_date_token("2024-02-30") is None


def test_a_shortest_round_trip_is_r_format_not_python_repr():
    """The one place ``repr()`` would have silently accepted a bad token.

    ``repr(9.00719925474099e16)`` is the shortest form that round-trips, so a
    ``repr``-based comparison calls ``"90071992547409900"`` faithful. R prints
    every integer digit and therefore reports it as beyond exact numeric
    precision, because the double it parses to is really ...904.
    """
    assert rt.shortest_round_trip(9.00719925474099e16) == "90071992547409904"
    assert rt.numeric_token_lossy("90071992547409900") is True
    assert rt.numeric_token_lossy("1234567890123456") is False


# Hub B-584. ``readr::write_csv()`` writes 1.4748 as 1.4748000000000001, and only
# the text that ``repr()`` gives was accepted. The three lists are those of
# metasalmon's test for B-583.


@pytest.mark.parametrize(
    "token",
    [
        # What a writer of 17 or of 16 significant digits makes of 1.4748,
        # 427.7988, 0.1, 9.95 and the others.
        "1.4748000000000001", "427.79880000000003", "0.10000000000000001",
        "9.949999999999999", "1.2345678901234568e+20",
        "2.5147923949627514e17", "-1.4748000000000001", "+1.4748000000000001",
        " 1.4748000000000001 ", "1.47480000000000010", "14748000000000001e-16",
        "9.9999999999999992e22", "9.999999999999999e22",
        # With an exponent, the 15 digits of a number from 2^53 too.
        "9.00719925474099e16", "1.00000000000000e+23", "1e23", "1e290",
        # The 15 digits again, where the 16 digits do not end in a zero.
        "9.54706277649985e+18",
        # 14 digits: a writer of 15 or 16 digits ends them with zeros.
        "1.9262930388012e+18",
    ],
)
def test_a_number_written_with_15_16_or_17_digits_is_that_number(token):
    assert rt.numeric_token_lossy(token) is False
    outcome = rt.convert_declared_tokens([token], "number")
    assert outcome.reason is None
    assert outcome.values == [float(token)]


@pytest.mark.parametrize(
    "token",
    [
        "0.12345678901234568", "0.30000000000000004", "36.595167000000004",
        "1234567890123456", "9007199254740992", "90071992547409904", "1e-290",
    ],
)
def test_the_shortest_text_of_a_number_is_still_accepted(token):
    assert rt.numeric_token_lossy(token) is False


@pytest.mark.parametrize(
    "token",
    [
        # Not a text of the double that it is read as.
        "9007199254740993", "0.12345678901234567", "1234567890123456.7",
        "1.4748000000000002", "1.00000000000000022",
        # A whole number from 2^53 without an exponent can be a tag number, so
        # it has every digit of the double or it is refused. The second is the
        # 17 digits of the double 251479239496275136.
        "90071992547409900", "251479239496275140", "251479239496275140.0",
        "123456789012345680000",
        # Overflow, underflow and the band of exponents.
        "1e400", "1e-400", "9e308", "1e308", "1.5e-295", "1e-300",
        # readr reads this as 1234567890123456, and it is no plain number.
        "1234567890123456e+",
    ],
)
def test_a_text_that_is_not_the_number_is_still_refused(token):
    assert rt.numeric_token_lossy(token) is True


def test_a_sample_of_number_texts_has_r_s_verdicts():
    """The verdicts of metasalmon with B-583, by ``expected-from-r.R``.

    A sample of the 317,840 texts that both packages were run on: numbers as
    readr writes them, texts of 15 to 19 digits, whole numbers around 2^53,
    powers of ten and of two, signs, exponents and leading zeros. It leaves out
    the kinds of text of the next test.
    """
    with NUMBER_TEXTS.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) > 500
    assert {row["reason"] for row in rows} == {
        "", "beyond exact numeric precision", "unparseable as that type"
    }
    different = [
        row["text"]
        for row in rows
        if (rt.convert_declared_tokens([row["text"]], "number").reason or "") != row["reason"]
    ]
    assert different == []


def test_the_texts_on_which_r_decides_otherwise():
    """Not repaired by B-584. The parity register has them.

    For a whole number from 10^16 without an exponent each package accepts one
    text: every digit here, and the shortest digits and then zeros where R
    writes an exponent. For 1e23 this package has no such text, because
    99999999999999991611392 is just below a power of ten (hub B-593). ``d`` as
    the exponent mark is hub B-592. For a few powers of two ``repr()`` ends in
    another digit than the correctly rounded text.
    """
    # R accepts the first two and refuses the third, which is 2^72.
    assert rt.numeric_token_lossy("100000000000000000000000") is True
    assert rt.numeric_token_lossy("4722366482869645000000") is True
    assert rt.numeric_token_lossy("4722366482869645213696") is False
    assert rt.numeric_token_lossy("99999999999999991611392") is True
    assert rt.convert_declared_tokens(["1d5"], "number").reason == "unparseable as that type"
    assert rt.numeric_token_lossy("8.209073602596753e-289") is False


def test_the_integer_storage_decision_keeps_r_s_mismatch_verdicts():
    """``integer`` is a float column — the logged decision, made observable.

    A nullable ``Int64`` column would represent ``9007199254740993`` exactly
    and so would have to accept a token metasalmon rejects. Storing a double
    keeps the two implementations agreeing about which packages are valid.
    """
    assert (
        rt.convert_declared_tokens(["9007199254740993"], "integer").reason
        == "beyond exact numeric precision"
    )
    typed = rt.typed_series([1.0, 2.0, None], "integer")
    assert str(typed.dtype) == "float64"
    assert math.isnan(typed.iloc[2])


def test_a_datetime_finer_than_the_representation_keeps_its_token():
    outcome = rt.convert_declared_tokens(["2024-01-31T10:00:00.1234567Z"], "datetime")
    assert outcome.reason == "finer than the datetime representation can hold"
    assert outcome.offenders == ["2024-01-31T10:00:00.1234567Z"]


def test_the_datetime_key_truncates_from_the_epoch_double_like_r():
    """``.099999``, not ``.100000`` — the point of keying off epoch seconds."""
    parsed = rt.parse_datetime_token("2024-01-31T10:00:00.100000000Z")
    assert rt.format_datetime_token(parsed) == "2024-01-31T10:00:00.099999Z"


def test_the_typed_dtypes_mirror_r_s_classes():
    """character/numeric/logical/Date/POSIXct, in pandas terms."""
    assert str(rt.typed_series([1.0], "number").dtype) == "float64"
    assert str(rt.typed_series([True, None], "boolean").dtype) == "boolean"
    assert rt.typed_series([_dt.date(2024, 1, 31)], "date").dtype == object
    assert pd.api.types.is_datetime64_any_dtype(
        rt.typed_series([_dt.datetime(2024, 1, 31)], "datetime").dtype
    )


def test_render_resource_frame_reproduces_the_tokens_the_reader_consumed():
    frame = pd.DataFrame(
        {
            "n": rt.typed_series([100000.0, 0.1, 1234567890123456.0], "number"),
            "b": rt.typed_series([True, False, None], "boolean"),
            "d": rt.typed_series(
                [_dt.date(2024, 1, 31), _dt.date(2024, 2, 29), _dt.date(2023, 12, 31)],
                "date",
            ),
        }
    )
    rendered = rt.render_resource_frame(frame)
    assert list(rendered["n"]) == ["100000", "0.1", "1234567890123456"]
    assert list(rendered["b"]) == ["TRUE", "FALSE", None]
    assert list(rendered["d"]) == [
        _dt.date(2024, 1, 31),
        _dt.date(2024, 2, 29),
        _dt.date(2023, 12, 31),
    ]
