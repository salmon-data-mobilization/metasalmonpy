"""A measurement column's variable and property are two terms (hub item B-464).

The variable is the whole quantity, such as gcdfo:SpawnerAbundance, and the
property is only the characteristic measured, such as smn:Abundance, so one IRI
never fills both slots (hub question Q9). This is the mirror of metasalmon's
``tests/testthat/test-variable-property-roles.R`` (hub item B-119), on the same
excerpt of the published gcdfo and smn: ``tests/data/variable_property_roles/``
is what that file's ``gcdfo_excerpt()`` and ``smn_index()`` build, written to
disk. No test here uses the network.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from metasalmonpy import find_terms, term_search
from metasalmonpy.llm_review import _role_type_message
from metasalmonpy.term_search_smn import parse_smn_ttl_modules

EXCERPT = Path(__file__).resolve().parent / "data" / "variable_property_roles"
GCDFO = "https://w3id.org/gcdfo/salmon#"
SMN = "https://w3id.org/smn/"
BOTH = ("smn", "gcdfo")

# The four classes that gcdfo's status metrics keep as their properties.
STATUS_METRIC_PROPERTIES = {
    "spawner abundance trend": "gcdfo:SpawnerAbundanceTrend",
    "spawner abundance change": "gcdfo:SpawnerAbundanceChange",
    "spawner abundance percentile": "gcdfo:SpawnerAbundancePercentile",
    "relative spawner abundance": "gcdfo:RelativeSpawnerAbundance",
}


@pytest.fixture
def gcdfo_index():
    return term_search._parse_salmon_rdfxml(
        (EXCERPT / "gcdfo.owl").read_text(encoding="utf-8"),
        iri_pattern=term_search._GCDFO_IRI_PATTERN,
    )


@pytest.fixture
def search(gcdfo_index, monkeypatch):
    """``find_terms()`` on the excerpt, giving the IRIs in order as CURIEs."""
    smn_index = parse_smn_ttl_modules(
        {
            "https://w3id.org/smn/modules/03-assessment-benchmarks": (
                EXCERPT / "smn.ttl"
            ).read_text(encoding="utf-8")
        }
    )
    monkeypatch.setattr(term_search, "_gcdfo_term_index", lambda refresh=False: gcdfo_index)
    monkeypatch.setattr(term_search, "_smn_term_index", lambda refresh=False: smn_index)

    def iris(query, role, sources=BOTH):
        found = find_terms(query, role=role, sources=sources)
        return [
            iri.replace(GCDFO, "gcdfo:").replace(SMN, "smn:") for iri in found["iri"]
        ]

    return iris


def _term(index, curie):
    rows = index[index["iri"] == curie.replace("gcdfo:", GCDFO)]
    assert len(rows) == 1, curie
    return rows.iloc[0].to_dict()


@pytest.mark.parametrize("query", ["spawner abundance", "spawner count"])
def test_a_spawner_count_takes_one_term_in_each_slot(search, query):
    assert search(query, "variable")[0] == "gcdfo:SpawnerAbundance"
    assert search(query, "property")[0] == "smn:Abundance"
    for sources in (BOTH, ("gcdfo",)):
        assert "gcdfo:SpawnerAbundance" not in search(query, "property", sources)


def test_a_definition_that_mentions_spawner_abundance_does_not_outrank_the_property(
    search, gcdfo_index
):
    # The published zone's definition says this, and the excerpt leaves it out.
    zone = gcdfo_index["iri"] == f"{GCDFO}WSPBiologicalStatusZone"
    gcdfo_index.loc[zone, "search_text"] += (
        " as spawner abundance decreases, a cu moves towards the lower status zone"
    )
    assert search("spawner abundance", "property")[:2] == [
        "smn:Abundance",
        "gcdfo:WSPBiologicalStatusZone",
    ]


def test_an_unrelated_count_does_not_outrank_the_spawner_terms(search, monkeypatch):
    # ZOOMA answers "spawner count" with this term. metasalmon leads the
    # property search with it (PARITY.md row 32).
    unrelated = pd.DataFrame(
        {
            "label": ["foam row count"],
            "iri": ["http://purl.allotrope.org/ontologies/result#AFR_0002671"],
            "source": ["zooma"],
            "ontology": ["afo"],
        }
    )
    monkeypatch.setattr(term_search, "_search_zooma", lambda query, role: unrelated.copy())
    sources = ("smn", "gcdfo", "zooma")
    assert search("spawner count", "variable", sources)[0] == "gcdfo:SpawnerAbundance"
    assert search("spawner count", "property", sources)[0] == "smn:Abundance"


def test_a_whole_measured_quantity_is_found_as_the_variable_and_not_the_property(search):
    # However many steps below the datum it sits: the trend's parent is another
    # gcdfo class, whose own parent is an smn class that the IRI filter drops.
    variable = search("spawner abundance", "variable", ("gcdfo",))
    assert {
        "gcdfo:RelativeSpawnerAbundanceTrend",
        *STATUS_METRIC_PROPERTIES.values(),
    } <= set(variable)
    assert "gcdfo:RelativeSpawnerAbundanceTrend" not in search(
        "spawner abundance", "property", ("gcdfo",)
    )


def test_the_role_hints_name_a_whole_measured_quantity_a_variable(gcdfo_index):
    def hints(curie):
        return _term(gcdfo_index, curie)["role_hints"]

    assert hints("gcdfo:SpawnerAbundance") == "variable"
    assert hints("gcdfo:RelativeSpawnerAbundanceTrend") == "variable"
    for curie in STATUS_METRIC_PROPERTIES.values():
        assert hints(curie) == "variable|property"
    # A term that is not a datum keeps the role gcdfo gives it, or none.
    assert hints("gcdfo:WSPBiologicalStatusZone") == "property"
    assert hints("gcdfo:LongTermTrendMetric") == "variable"
    assert hints("gcdfo:ConfidenceCategory") == ""


def test_the_role_type_check_accepts_each_term_in_the_slot_it_fills(gcdfo_index):
    # The review reads those hints. It refused gcdfo:SpawnerAbundance as a
    # column's term and accepted it as the property.
    spawners = _term(gcdfo_index, "gcdfo:SpawnerAbundance")
    assert _role_type_message("variable", spawners) is None
    assert "incompatible with the property slot" in _role_type_message("property", spawners)
    for curie in STATUS_METRIC_PROPERTIES.values():
        for role in ("variable", "property"):
            assert _role_type_message(role, _term(gcdfo_index, curie)) is None


@pytest.mark.parametrize("query, curie", STATUS_METRIC_PROPERTIES.items())
def test_a_status_metric_property_does_not_lead_both_slots_for_its_own_name(search, query, curie):
    assert search(query, "variable")[0] == curie
    # Second place matters too: a shortlist of three is what a reviewer sees.
    assert search(query, "property")[:2] == ["smn:Abundance", curie]


def test_any_word_of_a_count_query_finds_its_property_and_every_word_its_variable(search):
    # smn:Abundance says "counts" and nothing about spawners or a trend.
    assert search("mean spawner count trend", "property")[0] == "smn:Abundance"
    # The variable has to match every word: gcdfo:SpawnerAbundance is not the
    # term for a count of vessels.
    assert search("vessel count", "variable") == []


@pytest.mark.parametrize(
    "query, variable, prop",
    [
        ("trend", "gcdfo:LongTermTrendMetric", "gcdfo:SpawnerAbundanceTrend"),
        ("percent change", "gcdfo:PercentChangeMetric", "gcdfo:SpawnerAbundanceChange"),
        ("percent change metric", "gcdfo:PercentChangeMetric", "gcdfo:SpawnerAbundanceChange"),
        ("percentile", "gcdfo:AbundancePercentileMetric", "gcdfo:SpawnerAbundancePercentile"),
    ],
)
def test_a_status_metrics_own_words_lead_with_the_property_it_keeps(search, query, variable, prop):
    # These words do not ask for a count of fish, so smn:Abundance is not the
    # answer: the class that the metric uses as its property leads.
    assert search(query, "variable")[0] == variable
    assert search(query, "property")[0] == prop


def test_smns_whole_quantities_are_not_properties_either(search):
    assert search("catch abundance", "variable", ("smn",))[0] == "smn:CatchAbundance"
    assert search("catch abundance", "property", ("smn",)) == ["smn:Abundance"]


def test_a_property_search_returns_no_ontology_relation(search):
    # smn's reader reads the type owl:DatatypeProperty as the word "property".
    assert "smn:catchYear" not in search("catch", "property")
    assert "gcdfo:hasTargetOrLimitExploitationRate" not in search("exploitation rate", "property")


def test_a_property_search_keeps_the_characteristics(search):
    assert search("biological status", "property", ("gcdfo",)) == ["gcdfo:WSPBiologicalStatusZone"]
    assert search("abundance", "property", ("smn",)) == ["smn:Abundance"]
    assert search("fork length", "property", ("smn",)) == ["smn:forkLength"]
