"""A measurement column is searched for its definition and for its name (hub item B-602)."""

import pandas as pd
import pytest

from metasalmonpy import suggest_semantics, write_semantic_review_packet
from metasalmonpy.semantics import _shares_a_word

TERMS = {"spawner abundance": "SpawnerAbundance", "exploitation rate": "ExploitationRate"}


def _search(calls):
    def search(query, role=None, sources=None):
        if role != "variable":
            return pd.DataFrame()
        calls.append(query)
        if query == "Nothing here":
            return pd.DataFrame()
        if query == "er":
            hit = "SpawnerAbundance"
        else:
            hit = next((term for words, term in TERMS.items() if words in query.lower()), None)
        return pd.DataFrame(
            {
                "label": [hit or "Unrelated"],
                "iri": [f"https://example.org/{hit or 'Unrelated'}"],
                "source": ["smn"],
                "ontology": ["smn"],
                "role": [role],
                "match_type": ["label"],
                "definition": [""],
                "score": [9.0 if query == "er" else 2.0 if hit else 0.5],
            }
        )

    return search


def _suggest(name, description, label=None, role="measurement", **kwargs):
    calls = []
    dictionary = pd.DataFrame(
        [
            {
                "dataset_id": "d1",
                "table_id": "t1",
                "column_name": name,
                "column_label": label or name,
                "column_description": description,
                "column_role": role,
                "value_type": "number",
                "term_iri": pd.NA,
            }
        ]
    )
    result = suggest_semantics(None, dictionary, search_fn=_search(calls), **kwargs)
    return result, result.attrs["semantic_suggestions"], calls


def test_a_name_finds_what_a_definition_does_not():
    definition = "Proportion of the run that was caught"
    _, suggestions, calls = _suggest("exploitation_rate", definition)

    assert calls == [definition, "exploitation rate"]
    assert suggestions["label"].tolist() == ["ExploitationRate", "Unrelated"]
    # The target has one query, and each candidate says which search found it.
    assert set(suggestions["search_query"]) == {definition}
    assert suggestions["retrieval_query"].tolist() == ["exploitation rate", definition]
    assert set(suggestions["retrieval_pass"]) == {1}


def test_a_short_name_inside_another_word_is_not_a_match():
    # "er" is in "SpawnerAbundance", with a better score than the right term.
    _, suggestions, calls = _suggest("er", "Exploitation rate in all fisheries")

    assert calls == ["Exploitation rate in all fisheries", "er"]
    assert suggestions["label"].tolist() == ["ExploitationRate"]


def test_a_wrong_match_for_a_short_name_does_not_fill_an_empty_shortlist():
    _, suggestions, calls = _suggest("er", "Nothing here")

    assert calls == ["Nothing here", "er"]
    assert suggestions.empty


@pytest.mark.parametrize(
    "query, label, shared",
    [
        ("m", "Abundance", False),
        ("esc", "Escapement", False),
        ("spawners", "Spawner abundance", True),
        ("recruit abundance", "RecruitAbundance", True),
        ("fork length", pd.NA, False),
    ],
)
def test_a_match_shares_a_whole_word(query, label, shared):
    assert _shares_a_word(query, label) is shared


def test_the_label_is_used_before_the_name_and_the_cap_covers_both_searches():
    _, suggestions, calls = _suggest("x1", "Share caught", label="Exploitation rate", max_per_role=1)
    assert calls == ["Share caught", "exploitation rate"]
    assert suggestions["label"].tolist() == ["ExploitationRate"]


@pytest.mark.parametrize(
    "name, description, role",
    [
        ("exploitation_rate", pd.NA, "measurement"),
        ("exploitation_rate", "MISSING DESCRIPTION: define what 'exploitation_rate' means.", "measurement"),
        ("exploitation_rate", "Exploitation rate", "measurement"),
        ("sex", "Sex of the fish", "categorical"),
    ],
)
def test_one_search_where_there_is_nothing_else_to_search_for(name, description, role):
    _, _, calls = _suggest(name, description, role=role)
    assert len(calls) == 1


def test_the_review_packet_searches_for_both_again(tmp_path):
    from metasalmonpy import create_sdp

    data = pd.DataFrame({"exploitation_rate": [0.25, 0.5, 0.75]})
    path = create_sdp(data, path=str(tmp_path / "sdp"), dataset_id="d1", table_id="t1", seed_semantics=False)
    from metasalmonpy import set_sdp_column

    set_sdp_column(path, "exploitation_rate", column_description="Proportion caught", column_role="measurement")
    calls = []
    write_semantic_review_packet(path, search_fn=_search(calls))
    assert calls == ["Proportion caught", "exploitation rate"]
