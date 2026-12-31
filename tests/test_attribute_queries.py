"""Which controlled columns are searched, and for what, as metasalmon does it (hub item B-598)."""

import functools
from pathlib import Path

import pandas as pd
import pytest

from metasalmonpy import create_sdp, semantics, suggest_semantics
from metasalmonpy.semantics import _semantic_discover_targets

FIXTURES = Path(__file__).parent / "data" / "attribute_queries"


def _read(name):
    return pd.read_csv(FIXTURES / name, dtype=str)


def _dictionary(columns):
    return columns.drop(columns="codes", errors="ignore").assign(
        dataset_id="d1", value_type="string", term_iri=pd.NA
    )


def _targets(columns):
    coded = columns.dropna(subset=["codes"])
    codes = pd.DataFrame(
        {
            "dataset_id": "d1",
            "table_id": coded["table_id"],
            "column_name": coded["column_name"],
            "code_value": coded["codes"],
            "code_label": pd.NA,
            "code_description": pd.NA,
            "term_iri": pd.NA,
        }
    )
    searched = set()

    def search(query, role, sources):
        searched.add((role, query))
        return pd.DataFrame()

    result = suggest_semantics(None, _dictionary(columns), codes=codes, search_fn=search)
    targets = result.attrs["semantic_targets"]
    return targets[targets["target_scope"] == "column"], searched


def test_the_queries_are_the_ones_metasalmon_sends():
    # expected.csv comes from running R: expected-from-r.R, beside it.
    targets, searched = _targets(_read("columns.csv"))
    fields = ["table_id", "column_name", "search_role", "search_query"]
    expected = _read("expected.csv")[fields].to_dict("records")

    assert targets[fields].to_dict("records") == expected
    assert {(row["search_role"], row["search_query"]) for row in expected} <= searched
    assert set(targets["target_sdp_field"]) == {"term_iri"}
    assert set(targets["dictionary_role"]) == {"variable"}


@pytest.mark.parametrize("prefix", ["MISSING DESCRIPTION", "MISSING METADATA", "REVIEW REQUIRED"])
def test_a_placeholder_description_is_never_searched(prefix):
    columns = pd.DataFrame(
        [
            {
                "table_id": "t1",
                "column_name": "sex",
                "column_label": "sex",
                "column_role": "categorical",
                "column_description": f"{prefix}: define what 'sex' means in table 't1'.",
                "codes": "F",
            }
        ]
    )
    targets, _ = _targets(columns)
    assert targets["search_query"].tolist() == ["sex"]


def test_a_new_package_is_not_searched_for_its_placeholder_text(tmp_path, monkeypatch):
    # The route of metasalmonpy #143: create_sdp() before anyone has written a
    # description, so every column still has its MISSING DESCRIPTION note.
    searched = []

    def search(query, role=None, sources=None, **kwargs):
        searched.append((role, query))
        return pd.DataFrame()

    # create_sdp() imports suggest_semantics when it runs, so this is what it calls.
    monkeypatch.setattr(
        semantics,
        "suggest_semantics",
        functools.partial(semantics.suggest_semantics, search_fn=search),
    )
    data = pd.DataFrame({"species": ["CO", "CN"] * 20, "sex": ["M", "F"] * 20})
    create_sdp(data, path=str(tmp_path / "sdp"), dataset_id="d1", table_id="t1")

    assert ("entity", "species") in searched
    assert ("variable", "sex") in searched
    assert not [query for _, query in searched if "missing" in query.lower()]


def test_a_categorical_column_without_codes_is_still_searched():
    # metasalmon does not search one (hub item B-600).
    dictionary = _dictionary(
        pd.DataFrame(
            [
                {
                    "table_id": "t1",
                    "column_name": "life_stage",
                    "column_label": "life_stage",
                    "column_role": "categorical",
                    "column_description": "Salmon life stage.",
                }
            ]
        )
    )
    empty = pd.DataFrame()
    targets = _semantic_discover_targets(dictionary, None, empty, empty)
    assert [(t["search_role"], t["search_query"]) for t in targets] == [("constraint", "salmon life stage")]
