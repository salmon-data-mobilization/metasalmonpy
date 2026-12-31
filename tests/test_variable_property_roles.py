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

from metasalmonpy import find_terms, suggest_semantics, term_search
from metasalmonpy.llm_review import _role_type_message
from metasalmonpy.term_search_smn import _smn_release_index, parse_smn_ttl_modules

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
def smn_index():
    return parse_smn_ttl_modules(
        {
            "https://w3id.org/smn/modules/03-assessment-benchmarks": (
                EXCERPT / "smn.ttl"
            ).read_text(encoding="utf-8")
        }
    )


@pytest.fixture
def search(gcdfo_index, smn_index, monkeypatch):
    """``find_terms()`` on the excerpt, giving the IRIs in order as CURIEs."""
    monkeypatch.setattr(term_search, "_gcdfo_term_index", lambda refresh=False: gcdfo_index)
    monkeypatch.setattr(term_search, "_smn_term_index", lambda refresh=False: smn_index)

    def iris(query, role, sources=BOTH):
        found = find_terms(query, role=role, sources=sources)
        return [
            iri.replace(GCDFO, "gcdfo:").replace(SMN, "smn:") for iri in found["iri"]
        ]

    return iris


def _replace_term(index, old_iri, iri, label, definition):
    """Give a term of the excerpt the name and words of one that it leaves out."""
    index.loc[index["iri"] == old_iri, ["iri", "label", "search_text"]] = [
        iri,
        label,
        f"{label} {definition}".lower(),
    ]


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


def test_a_count_property_does_not_match_a_word_that_carries_no_meaning(
    search, smn_index, monkeypatch
):
    # The published phase is a property, and "of" is in its "often".
    _replace_term(
        smn_index,
        f"{SMN}forkLength",
        f"{SMN}MainstemPhase",
        "Mainstem phase",
        "Freshwater mainstem migration phase in a river system (often corresponding to "
        "mainstem in-river fisheries or monitoring segments).",
    )
    for query in ("count of adult spawners", "number of units"):
        assert search(query, "property")[0] == "smn:Abundance"
        assert "smn:MainstemPhase" not in search(query, "property")
    # Neither ontology has the property, so another source leads.
    assert search("number of eggs", "property") == []
    egg_quantity = pd.DataFrame(
        {
            "label": ["egg quantity"],
            "iri": ["http://purl.obolibrary.org/obo/OBA_VT1000294"],
            "source": ["ols"],
            "ontology": ["oba"],
        }
    )
    monkeypatch.setattr(term_search, "_search_ols", lambda query, role: egg_quantity.copy())
    assert search("number of eggs", "property", ("smn", "gcdfo", "ols")) == [
        "http://purl.obolibrary.org/obo/OBA_VT1000294"
    ]


def test_a_mortality_is_the_variable_only_of_a_query_that_names_one(search, gcdfo_index):
    # These words are all in the published definition, "count" in "accounting".
    _replace_term(
        gcdfo_index,
        f"{GCDFO}ObservedExploitationRate",
        f"{GCDFO}TotalMortalityRate",
        "Total mortality rate",
        "The overall proportion of fish in a defined cohort that die over the full assessment "
        "interval across all included phases and mortality sources, consistent with the "
        "workflow's accounting (e.g., catch vs escapement vs migration losses where relevant).",
    )
    for query in ("total catch", "catch count", "fish count", "total escapement", "mortality count"):
        assert search(query, "variable") == []
    for query in ("total mortality rate", "mortality rate", "total mortality"):
        assert search(query, "variable") == ["gcdfo:TotalMortalityRate"]
    # The published definition says "a marine survival proportion".
    _replace_term(
        gcdfo_index,
        f"{GCDFO}RelativeSpawnerAbundanceTrend",
        f"{GCDFO}OceanMortalityRate",
        "Ocean mortality rate",
        "The proportion of fish that die during the ocean (marine) life-history phase for a "
        "defined population/cohort and interval; when a marine survival proportion is available, "
        "ocean mortality may be represented as its complement under the assessment's accounting "
        "conventions.",
    )
    assert search("ocean mortality", "variable") == ["gcdfo:OceanMortalityRate"]
    assert search("ocean survival", "variable") == []
    # smn's own rates are found as they were before.
    assert "smn:ObservedRateOrAbundance" in search("observed abundance", "variable")


def test_a_label_that_is_the_query_leads_one_that_holds_a_word_of_it(search, gcdfo_index, smn_index):
    # Hub item B-605. The published labels and the start of the definitions.
    _replace_term(
        gcdfo_index,
        f"{GCDFO}RelativeSpawnerAbundanceTrend",
        f"{GCDFO}OceanMortalityRate",
        "Ocean mortality rate",
        "The proportion of fish that die during the ocean (marine) life-history phase.",
    )
    _replace_term(
        smn_index,
        f"{SMN}ObservedRateOrAbundance",
        f"{SMN}ExploitationRate",
        "Exploitation rate",
        "Proportion of a population removed by fishing, beside the ocean mortality rate.",
    )
    for query in ("Ocean mortality rate", " ocean mortality rate "):
        assert search(query, "variable") == ["gcdfo:OceanMortalityRate", "smn:ExploitationRate"]
    # The label of an smn term counts the same.
    assert search("exploitation rate", "variable")[0] == "smn:ExploitationRate"
    found = find_terms("Ocean mortality rate", role="variable", sources=BOTH)
    assert found["match_type"].tolist() == ["label_exact", "label"]

    dictionary = pd.DataFrame(
        [
            {
                "dataset_id": "d1",
                "table_id": "t1",
                "column_name": "rate",
                "column_label": "rate",
                "column_description": "Ocean mortality rate",
                "column_role": "measurement",
                "value_type": "number",
                "term_iri": pd.NA,
            }
        ]
    )
    suggestions = suggest_semantics(None, dictionary, sources=BOTH).attrs["semantic_suggestions"]
    variables = suggestions[suggestions["dictionary_role"] == "variable"]
    # The name alone finds the exploitation rate, and the definition is exact.
    assert variables["iri"].tolist() == [f"{GCDFO}OceanMortalityRate", f"{SMN}ExploitationRate"]


def test_the_first_word_of_an_entity_query_is_not_the_query(search, smn_index):
    # Hub item B-605. An entity search for "Stock Management Unit" looks for "Stock"
    # too, and create_sdp() writes the first term as the unit of a table.
    names = {
        "Stock": "A group of fish that is managed together.",
        "Reporting or management stratum": "A stratum such as a Stock Management Unit.",
    }
    for old_iri, (label, definition) in zip(smn_index["iri"].tolist(), names.items()):
        iri = SMN + label.title().replace(" ", "")
        _replace_term(smn_index, old_iri, iri, label, definition)
        smn_index.loc[smn_index["iri"] == iri, "is_entity"] = True
    assert search("Stock Management Unit", "entity")[0] == "smn:ReportingOrManagementStratum"
    found = find_terms("Stock Management Unit", role="entity", sources=BOTH)
    assert f"{SMN}Stock" in found["iri"].tolist() and set(found["match_type"]) == {"label"}
    # The word alone is the label of the term.
    assert search("Stock", "entity")[0] == "smn:Stock"


def test_a_spawner_rate_is_not_a_count(search):
    # Neither ontology has the property of a rate.
    for query in (
        "spawner mortality rate",
        "spawner exploitation rate",
        "spawner survival",
        "recruits per spawner",
    ):
        assert search(query, "property") == []
    # A count of deaths is a count, and a density is of an abundance.
    for query in ("mortality count", "abundance per km"):
        assert search(query, "property")[0] == "smn:Abundance"


@pytest.mark.parametrize("role", ["Property", "PROPERTY", " property "])
def test_the_role_is_read_without_regard_to_case_or_spaces(search, role):
    assert search("spawner count", role) == search("spawner count", "property")
    assert set(find_terms("spawner count", role=role, sources=BOTH)["role"]) == {"property"}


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


def test_smn_read_from_the_file_at_its_root_has_the_roles_that_its_modules_give(monkeypatch):
    # Hub item B-528, the twin of metasalmon's test for B-527. When the Turtle
    # modules cannot be read, smn is read from the RDF/XML at its root.
    # `_parse_salmon_rdfxml()` read it, which takes a role from the class tree
    # and from gcdfo's I-ADOPT statements, and smn's file has few of either: a
    # length measurement had no role, so no search with a role found it. The
    # statements are those of smn 0.0.5.
    def owl_class(name, label, parent):
        return (
            f'<owl:Class rdf:about="{SMN}{name}"><rdfs:subClassOf rdf:resource="{parent}"/>'
            f'<rdfs:label xml:lang="en">{label}</rdfs:label></owl:Class>'
        )

    root = "\n".join(
        (
            '<?xml version="1.0"?>',
            '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"',
            ' xmlns:rdfs="http://www.w3.org/2000/01/rdf-schema#"',
            ' xmlns:owl="http://www.w3.org/2002/07/owl#">',
            '<owl:Ontology rdf:about="https://w3id.org/smn"/>',
            owl_class("Abundance", "Abundance", SMN + "Characteristic"),
            owl_class(
                "ObservedRateOrAbundance", "Observed rate or abundance",
                "http://purl.obolibrary.org/obo/IAO_0000109",
            ),
            owl_class("CatchAbundance", "Catch abundance", SMN + "ObservedRateOrAbundance"),
            owl_class("FishLength", "Fish length", SMN + "MorphologicalCharacteristic"),
            owl_class(
                "FishLengthMeasurementType", "Fish length measurement type", SMN + "Measurement"
            ),
            owl_class(
                "TotalLengthMeasurement", "Total length measurement",
                SMN + "FishLengthMeasurementType",
            ),
            "</rdf:RDF>",
        )
    )
    # Every address answers with the root file. It is no Turtle, so the modules
    # cannot be read.
    monkeypatch.setattr(term_search, "_fetch_ontology_text", lambda *_, **__: root)

    index = term_search._smn_term_index()
    pd.testing.assert_frame_equal(index, _smn_release_index(root))
    hints = dict(zip(index["iri"].str.replace(SMN, ""), index["role_hints"]))
    assert hints["TotalLengthMeasurement"] == "variable|property"
    assert hints["CatchAbundance"] == "variable"
    assert hints["FishLength"] == "property"

    def found(query, role):
        terms = find_terms(query, role=role, sources=["smn"], expand_query=False)
        return [iri.replace(SMN, "smn:") for iri in terms["iri"]]

    for role in ("variable", "property"):
        assert found("total length measurement", role)[0] == "smn:TotalLengthMeasurement", role
    assert found("catch abundance", "variable")[0] == "smn:CatchAbundance"
    assert "smn:CatchAbundance" not in found("catch abundance", "property")

    # The release reader reads the `smn/` form of an IRI, the only form that a
    # published smn file has. A file with terms in the `smn#` form only is no
    # index, and nothing is kept.
    term_search._smn_index_cache.clear()
    root = root.replace(SMN, "https://w3id.org/smn#")
    with pytest.raises(RuntimeError, match="empty term index"):
        term_search._smn_term_index()
    assert term_search._smn_index_cache == {}
