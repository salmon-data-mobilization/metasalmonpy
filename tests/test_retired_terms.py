"""A term that smn or gcdfo has deprecated is found last and says that it is retired.

Until this change ``find_terms("Integrated Status Three Category")`` gave the retired
``gcdfo:IntegratedStatusThreeCategory`` with nothing to say so. Mirrors metasalmon's
``test-retired-terms.R``, with the same texts.
"""

from __future__ import annotations

import pandas as pd
import pytest

import metasalmonpy.term_search as ts
from metasalmonpy import apply_semantic_suggestions, find_terms, suggest_semantics
from metasalmonpy.term_search_smn import (
    _is_retired_term,
    _mark_retired_term,
    _unmark_retired_term,
    _smn_release_index,
    parse_smn_ttl_modules,
)

GCDFO = "https://w3id.org/gcdfo/salmon#"
TRUE = 'rdf:datatype="http://www.w3.org/2001/XMLSchema#boolean">true'

GCDFO_XML = f"""<?xml version="1.0"?>
<rdf:RDF xmlns="{GCDFO}"
  xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
  xmlns:rdfs="http://www.w3.org/2000/01/rdf-schema#"
  xmlns:owl="http://www.w3.org/2002/07/owl#"
  xmlns:dcterms="http://purl.org/dc/terms/"
  xmlns:skos="http://www.w3.org/2004/02/skos/core#">
  <owl:NamedIndividual rdf:about="{GCDFO}OldStatus">
    <owl:deprecated {TRUE}</owl:deprecated>
    <dcterms:isReplacedBy rdf:resource="{GCDFO}Outlook"/>
    <skos:prefLabel xml:lang="en">Integrated status</skos:prefLabel>
    <skos:definition xml:lang="en">The status of a unit.</skos:definition>
  </owl:NamedIndividual>
  <owl:NamedIndividual rdf:about="{GCDFO}OlderStatus">
    <owl:deprecated {TRUE}</owl:deprecated>
    <skos:prefLabel xml:lang="en">Integrated status code</skos:prefLabel>
    <skos:definition xml:lang="en">A code.</skos:definition>
  </owl:NamedIndividual>
  <owl:NamedIndividual rdf:about="{GCDFO}Outlook">
    <owl:deprecated rdf:datatype="http://www.w3.org/2001/XMLSchema#boolean">false</owl:deprecated>
    <skos:prefLabel xml:lang="en">Outlook</skos:prefLabel>
    <skos:definition xml:lang="en">What is expected, by integrated status.</skos:definition>
  </owl:NamedIndividual>
  <owl:ObjectProperty rdf:about="{GCDFO}hasTarget">
    <owl:deprecated {TRUE}</owl:deprecated>
    <rdfs:seeAlso rdf:resource="http://www.w3.org/ns/sosa/hasFeatureOfInterest"/>
    <rdfs:label xml:lang="en">has target</rdfs:label>
    <skos:definition xml:lang="en">Relates an event to its target.</skos:definition>
  </owl:ObjectProperty>
  <owl:NamedIndividual rdf:about="{GCDFO}Alias">
    <owl:deprecated {TRUE}</owl:deprecated>
    <skos:exactMatch rdf:resource="{GCDFO}Outlook"/>
    <skos:prefLabel xml:lang="en">Alias</skos:prefLabel>
    <skos:definition xml:lang="en">Another name.</skos:definition>
  </owl:NamedIndividual>
</rdf:RDF>"""

SMN_MODULE = """@prefix smn: <https://w3id.org/smn/> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix dcterms: <http://purl.org/dc/terms/> .
@prefix iao: <http://purl.obolibrary.org/obo/IAO_> .
@prefix skos: <http://www.w3.org/2004/02/skos/core#> .
@prefix sosa: <http://www.w3.org/ns/sosa/> .

smn:Replaced a owl:Class ;
  rdfs:label "Replaced"@en ;
  rdfs:comment "Deprecated. Use Stock."@en ;
  owl:deprecated true ;
  dcterms:isReplacedBy smn:Stock .

smn:Split a owl:Class ;
  rdfs:label "Split"@en ;
  iao:0000115 "One of two."@en ;
  rdfs:seeAlso <https://example.org/page> , smn:Stock , smn:SalmonGroup ;
  owl:deprecated "true"^^<http://www.w3.org/2001/XMLSchema#boolean> .

smn:Twin a owl:Class ;
  rdfs:label "Twin"@en ;
  iao:0000115 "The same."@en ;
  skos:exactMatch smn:Stock ;
  owl:deprecated true .

smn:Narrow a owl:Class ;
  rdfs:label "Narrow"@en ;
  iao:0000115 "A narrower form."@en ;
  rdfs:seeAlso sosa:Procedure ;
  owl:deprecated true .

smn:Current a owl:Class ;
  rdfs:label "Current"@en ;
  rdfs:seeAlso smn:Stock ;
  owl:deprecated false ;
  iao:0000115 "Not retired."@en .
"""

SMN_RELEASE = f"""<?xml version="1.0"?>
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
  xmlns:rdfs="http://www.w3.org/2000/01/rdf-schema#"
  xmlns:owl="http://www.w3.org/2002/07/owl#"
  xmlns:obo="http://purl.obolibrary.org/obo/"
  xmlns:skos="http://www.w3.org/2004/02/skos/core#"
  xmlns:dcterms="http://purl.org/dc/terms/">
  <owl:Class rdf:about="https://w3id.org/smn/Replaced">
    <rdfs:label>Replaced</rdfs:label>
    <rdfs:comment>Deprecated. Use Stock.</rdfs:comment>
    <owl:deprecated {TRUE}</owl:deprecated>
    <dcterms:isReplacedBy rdf:resource="https://w3id.org/smn/Stock"/>
  </owl:Class>
  <owl:Class rdf:about="https://w3id.org/smn/Split">
    <rdfs:label>Split</rdfs:label>
    <obo:IAO_0000115>One of two.</obo:IAO_0000115>
    <rdfs:seeAlso rdf:resource="https://example.org/page"/>
    <rdfs:seeAlso rdf:resource="https://w3id.org/smn/Stock"/>
    <rdfs:seeAlso rdf:resource="https://w3id.org/smn/SalmonGroup"/>
    <owl:deprecated {TRUE}</owl:deprecated>
  </owl:Class>
  <owl:Class rdf:about="https://w3id.org/smn/Twin">
    <rdfs:label>Twin</rdfs:label>
    <obo:IAO_0000115>The same.</obo:IAO_0000115>
    <skos:exactMatch rdf:resource="https://w3id.org/smn/Stock"/>
    <owl:deprecated {TRUE}</owl:deprecated>
  </owl:Class>
  <owl:Class rdf:about="https://w3id.org/smn/Narrow">
    <rdfs:label>Narrow</rdfs:label>
    <obo:IAO_0000115>A narrower form.</obo:IAO_0000115>
    <rdfs:seeAlso rdf:resource="http://www.w3.org/ns/sosa/Procedure"/>
    <owl:deprecated {TRUE}</owl:deprecated>
  </owl:Class>
  <owl:Class rdf:about="https://w3id.org/smn/Current">
    <rdfs:label>Current</rdfs:label>
    <obo:IAO_0000115>Not retired.</obo:IAO_0000115>
    <owl:deprecated rdf:datatype="http://www.w3.org/2001/XMLSchema#boolean">false</owl:deprecated>
  </owl:Class>
</rdf:RDF>"""

SMN_NOTICES = [
    "RETIRED TERM: use https://w3id.org/smn/Stock instead. Deprecated. Use Stock.",
    "RETIRED TERM: its vocabulary names no term with the same meaning; see "
    "https://example.org/page and https://w3id.org/smn/Stock and https://w3id.org/smn/SalmonGroup. "
    "One of two.",
    "RETIRED TERM: see https://w3id.org/smn/Stock (exact match). The same.",
    "RETIRED TERM: its vocabulary names no term with the same meaning; see "
    "http://www.w3.org/ns/sosa/Procedure. A narrower form.",
    "Not retired.",
]


@pytest.fixture
def gcdfo_index():
    return ts._parse_salmon_rdfxml(GCDFO_XML, iri_pattern=ts._GCDFO_IRI_PATTERN)


def test_the_rdfxml_reader_puts_the_notice_and_the_replacement_in_the_definition_only(gcdfo_index):
    assert gcdfo_index["definition"].tolist() == [
        f"RETIRED TERM: use {GCDFO}Outlook instead. The status of a unit.",
        "RETIRED TERM: no replacement was found in its vocabulary. A code.",
        # ``owl:deprecated false`` is a current term.
        "What is expected, by integrated status.",
        "RETIRED TERM: its vocabulary names no term with the same meaning; see "
        "http://www.w3.org/ns/sosa/hasFeatureOfInterest. Relates an event to its target.",
        f"RETIRED TERM: see {GCDFO}Outlook (exact match). Another name.",
    ]
    assert not gcdfo_index["search_text"].str.contains("retired|replacement").any()


def test_the_notice_gives_what_the_vocabulary_points_to_and_never_denies_it():
    # In gcdfo, ``hasFeatureOfInterest`` has only ``rdfs:seeAlso`` to a W3C term, and
    # ``IntegratedStatusFiveCategoryAlias`` only ``skos:exactMatch``. The notice said
    # of both that the vocabulary names no replacement.
    def retired(**pointers):
        return _mark_retired_term("D.", ["true"], **pointers)

    sosa = "http://www.w3.org/ns/sosa/hasFeatureOfInterest"
    raw = f"{GCDFO}IntegratedStatusRaw"
    assert retired(see_also=[sosa]) == (
        f"RETIRED TERM: its vocabulary names no term with the same meaning; see {sosa}. D."
    )
    assert retired(exact_match=[raw], see_also=[sosa]) == f"RETIRED TERM: see {raw} (exact match). D."
    assert retired(replaced_by=[raw, raw], exact_match=[sosa], see_also=[sosa]) == (
        f"RETIRED TERM: use {raw} instead. D."
    )
    # Text is not an address, so there is nothing to give.
    assert retired(see_also=["a web page", 'https://example.org/page"@en']) == (
        "RETIRED TERM: no replacement was found in its vocabulary. D."
    )
    assert _mark_retired_term("D.", ["false"], see_also=[sosa]) == "D."


def test_the_smn_module_reader_and_the_release_reader_write_the_same_notice():
    module = parse_smn_ttl_modules({"https://w3id.org/smn/modules/02-observation-measurement": SMN_MODULE})
    release = _smn_release_index(SMN_RELEASE)
    assert module["definition"].tolist() == SMN_NOTICES
    assert release["definition"].tolist() == SMN_NOTICES
    assert release["role_hints"].tolist() == module["role_hints"].tolist()


def test_find_terms_ranks_a_retired_term_below_every_current_one(gcdfo_index, monkeypatch):
    monkeypatch.setattr(ts, "_gcdfo_term_index", lambda *args, **kwargs: gcdfo_index)
    found = find_terms("Integrated status", sources=["gcdfo"], expand_query=False)

    # The exact label is the retired term's, and the current term has the words
    # only in its definition.
    assert found["iri"].iloc[0] == f"{GCDFO}Outlook"
    assert set(found["iri"].iloc[1:]) == {f"{GCDFO}OldStatus", f"{GCDFO}OlderStatus"}
    assert found["score"].iloc[0] > 0
    assert (found["score"].iloc[1:] < 0).all()
    assert found["definition"].map(_is_retired_term).tolist() == [False, True, True]
    assert not [name for name in found.columns if "retired" in name or "deprecated" in name]


def test_the_note_of_a_retired_smn_term_does_not_bring_it_to_the_top(monkeypatch):
    # smn's note for ``NCBITaxon_8018`` has the words "chum salmon", so a search for
    # them finds the retired term (hub item B-507). The current term here has both
    # words too, because a term is found only when it has every word of the query.
    module = """@prefix smn: <https://w3id.org/smn/> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix dcterms: <http://purl.org/dc/terms/> .
@prefix iao: <http://purl.obolibrary.org/obo/IAO_> .

smn:NCBITaxon_8018 a owl:Class ;
  rdfs:label "Oncorhynchus keta proxy class"@en ;
  rdfs:comment "Deprecated. Use obo:NCBITaxon_8018 (Oncorhynchus keta, chum salmon)."@en ;
  owl:deprecated true ;
  dcterms:isReplacedBy <http://purl.obolibrary.org/obo/NCBITaxon_8018> .

smn:SpawningGroup a owl:Class ;
  rdfs:label "Spawning group"@en ;
  iao:0000115 "A group of fish, such as the chum salmon of one river."@en .
"""
    index = parse_smn_ttl_modules({"https://w3id.org/smn/modules/01-entity-systematics": module})
    monkeypatch.setattr(ts, "_smn_term_index", lambda *args, **kwargs: index)
    found = find_terms("chum salmon", role="entity", sources=["smn"], expand_query=False)
    assert found["iri"].tolist() == [
        "https://w3id.org/smn/SpawningGroup",
        "https://w3id.org/smn/NCBITaxon_8018",
    ]
    assert found["definition"].iloc[1].startswith(
        "RETIRED TERM: use http://purl.obolibrary.org/obo/NCBITaxon_8018 instead."
    )


def test_a_retired_term_is_offered_with_its_notice_and_written_only_by_a_reviewed_decision(capsys):
    dictionary = pd.DataFrame(
        [
            {
                "dataset_id": "d1",
                "table_id": "t1",
                "column_name": "status_index",
                "column_label": "Integrated status",
                "column_description": "Integrated status",
                "column_role": "measurement",
                "value_type": "number",
                "unit_label": None,
                "unit_iri": None,
                "term_iri": None,
                "property_iri": None,
                "entity_iri": None,
                "constraint_iri": None,
                "statistical_modifier_iri": None,
            }
        ]
    )

    def retired_only(query, role=None, sources=None):
        return pd.DataFrame(
            [
                {
                    "label": "Integrated status",
                    "iri": f"{GCDFO}OldStatus",
                    "source": "gcdfo",
                    "ontology": "gcdfo",
                    "role": role,
                    "match_type": "label_exact",
                    "definition": f"RETIRED TERM: use {GCDFO}Outlook instead. The status.",
                    "score": -80.0,
                }
            ]
        )

    suggestions = suggest_semantics(None, dictionary, search_fn=retired_only).attrs["semantic_suggestions"]
    assert len(suggestions)
    assert suggestions["definition"].str.startswith("RETIRED TERM: use ").all()

    capsys.readouterr()
    drafted = apply_semantic_suggestions(dictionary, suggestions, roles=["variable"])
    assert pd.isna(drafted["term_iri"].iloc[0])
    assert "1 suggestion names a retired term and was not applied." in capsys.readouterr().out

    reviewed = apply_semantic_suggestions(
        dictionary, suggestions.assign(decision="accept"), strategy="reviewed", roles=["variable"]
    )
    assert reviewed["term_iri"].iloc[0] == f"{GCDFO}OldStatus"


def test_the_notice_comes_off_and_the_definition_of_the_vocabulary_is_left():
    addresses = ["https://w3id.org/smn/New", "http://www.w3.org/ns/sosa/Sample"]
    for definition in ("", "A status. It has two sentences.", "use this instead. A note."):
        for count in range(3):
            for pointer in ("replaced_by", "exact_match", "see_also"):
                marked = _mark_retired_term(definition, ["true"], **{pointer: addresses[:count]})
                assert _is_retired_term(marked)
                assert _unmark_retired_term(marked) == definition
    # A current term has no notice, and nothing is removed from it.
    assert _unmark_retired_term("A status.") == "A status."
    assert _unmark_retired_term("") == ""


def test_a_term_written_as_more_than_one_node_has_the_notice_on_each_of_its_rows(monkeypatch):
    # gcdfo writes a punned term as a class, an individual and a description, and
    # the annotations are on one of them.
    index = ts._parse_salmon_rdfxml(
        f"""<?xml version="1.0"?>
<rdf:RDF xmlns="{GCDFO}"
  xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
  xmlns:rdfs="http://www.w3.org/2000/01/rdf-schema#"
  xmlns:owl="http://www.w3.org/2002/07/owl#"
  xmlns:dcterms="http://purl.org/dc/terms/"
  xmlns:skos="http://www.w3.org/2004/02/skos/core#">
  <owl:Class rdf:about="{GCDFO}OldZone">
    <rdfs:label xml:lang="en">Old zone</rdfs:label>
    <skos:definition xml:lang="en">A zone.</skos:definition>
  </owl:Class>
  <owl:NamedIndividual rdf:about="{GCDFO}OldZone">
    <owl:deprecated {TRUE}</owl:deprecated>
    <dcterms:isReplacedBy rdf:resource="{GCDFO}Zone"/>
    <rdfs:seeAlso rdf:resource="https://example.org/zones"/>
  </owl:NamedIndividual>
  <owl:Class rdf:about="{GCDFO}Zone">
    <rdfs:label xml:lang="en">Zone</rdfs:label>
    <skos:definition xml:lang="en">An old zone has this name now.</skos:definition>
  </owl:Class>
</rdf:RDF>""",
        iri_pattern=ts._GCDFO_IRI_PATTERN,
    )

    assert index["definition"].tolist() == [
        f"RETIRED TERM: use {GCDFO}Zone instead. A zone.",
        f"RETIRED TERM: use {GCDFO}Zone instead.",
        "An old zone has this name now.",
    ]

    monkeypatch.setattr(ts, "_gcdfo_term_index", lambda *args, **kwargs: index)
    found = find_terms("Old zone", sources=["gcdfo"], expand_query=False)
    assert found["iri"].tolist() == [f"{GCDFO}Zone", f"{GCDFO}OldZone"]
    assert found["definition"].map(_is_retired_term).tolist() == [False, True]
