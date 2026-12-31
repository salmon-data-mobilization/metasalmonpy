"""A measurement method is not offered where a search asks for a property (hub B-511).

``_smn_role_flags()`` gives the property role to a term whose text has a word such
as "length", and "Fork-length field method" has it. The type of the term says that
it is a procedure. The excerpt has the text of the smn modules at commit 38a58ad.
Mirrors metasalmon's hub item B-510. No test here uses the network.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from metasalmonpy import find_terms, term_search
from metasalmonpy.llm_review import _role_type_message
from metasalmonpy.term_search_smn import (
    _smn_release_index,
    _smn_role_flags,
    parse_smn_ttl_modules,
)

GCDFO_EXCERPT = Path(__file__).resolve().parent / "data" / "variable_property_roles" / "gcdfo.owl"
SMN = "https://w3id.org/smn/"
PROCEDURE = "http://www.w3.org/ns/sosa/Procedure"
PROPERTY = "http://www.w3.org/ns/sosa/Property"
OBSERVABLE_PROPERTY = "http://www.w3.org/ns/sosa/ObservableProperty"
OBJECT_PROPERTY = "http://www.w3.org/2002/07/owl#ObjectProperty"
CONCEPT = "http://www.w3.org/2004/02/skos/core#Concept"

PREFIXES = """@prefix smn: <https://w3id.org/smn/> .
@prefix iao: <http://purl.obolibrary.org/obo/IAO_> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix skos: <http://www.w3.org/2004/02/skos/core#> .
@prefix sosa: <http://www.w3.org/ns/sosa/> .

"""

MODULES = {
    f"{SMN}modules/02-observation-measurement": PREFIXES
    + """smn:forkLength a owl:Class ;
  rdfs:label "Fork length"@en ;
  rdfs:subClassOf smn:FishLength ;
  rdfs:isDefinedBy <https://w3id.org/smn> .
""",
    f"{SMN}modules/alignment-research": PREFIXES
    + """smn:usesObservationProcedure a owl:ObjectProperty ;
  rdfs:label "uses observation procedure"@en ;
  iao:0000115 "Relates a survey event to the procedure/protocol used to execute it."@en ;
  rdfs:subPropertyOf <http://www.w3.org/ns/sosa/usedProcedure> ;
  rdfs:domain smn:SurveyEvent ;
  rdfs:range iao:0000104 ;
  rdfs:isDefinedBy <https://w3id.org/smn> .
""",
    f"{SMN}modules/07-controlled-vocabularies": PREFIXES
    + """smn:EnumerationMethod a skos:Concept, sosa:Procedure ;
  skos:prefLabel "Enumeration method"@en ;
  skos:inScheme smn:MethodScheme ;
  skos:topConceptOf smn:MethodScheme ;
  skos:definition "A method used to enumerate or count salmon in the field."@en ;
  rdfs:isDefinedBy <https://w3id.org/smn> .

smn:FishLengthMeasurementMethod a skos:Concept, sosa:Procedure ;
  skos:prefLabel "Fish length measurement method"@en ;
  skos:inScheme smn:MethodScheme ;
  skos:topConceptOf smn:MethodScheme ;
  rdfs:isDefinedBy <https://w3id.org/smn> .

smn:FishForkLengthMeasurementMethod a skos:Concept, sosa:Procedure ;
  skos:prefLabel "Fish fork-length measurement method"@en ;
  skos:inScheme smn:MethodScheme ;
  skos:broader smn:FishLengthMeasurementMethod ;
  rdfs:isDefinedBy <https://w3id.org/smn> .

smn:ForkLengthMeasurementMethod a skos:Concept, sosa:Procedure ;
  skos:prefLabel "Fork-length measurement method"@en ;
  skos:inScheme smn:MethodScheme ;
  skos:broader smn:FishForkLengthMeasurementMethod ;
  rdfs:isDefinedBy <https://w3id.org/smn> .

smn:ForkLengthMeasurementFieldMethod a skos:Concept, sosa:Procedure ;
  skos:prefLabel "Fork-length field method"@en ;
  skos:inScheme smn:MethodScheme ;
  skos:broader smn:ForkLengthMeasurementMethod ;
  rdfs:isDefinedBy <https://w3id.org/smn> .

smn:ForkLengthMeasurementLabMethod a skos:Concept, sosa:Procedure ;
  skos:prefLabel "Fork-length lab method"@en ;
  skos:inScheme smn:MethodScheme ;
  skos:broader smn:ForkLengthMeasurementMethod ;
  rdfs:isDefinedBy <https://w3id.org/smn> .
""",
}

# A method of the published gcdfo, whose label has a word of the property rule. The
# excerpt of gcdfo has no method, and tests/test_variable_property_roles.py shares it.
GCDFO_METHOD = """
  <owl:NamedIndividual rdf:about="https://w3id.org/gcdfo/salmon#WSPRapidStatusAssessmentMethod">
    <rdf:type rdf:resource="http://www.w3.org/2004/02/skos/core#Concept"/>
    <skos:inScheme rdf:resource="https://w3id.org/gcdfo/salmon#EstimateMethodScheme"/>
    <skos:prefLabel>WSP rapid-status assessment method</skos:prefLabel>
  </owl:NamedIndividual>
</rdf:RDF>"""

# The four methods whose label has "fork" and "length".
FORK_LENGTH_METHODS = {
    "FishForkLengthMeasurementMethod",
    "ForkLengthMeasurementMethod",
    "ForkLengthMeasurementFieldMethod",
    "ForkLengthMeasurementLabMethod",
}

# The same two kinds of term, as a release writes them.
RELEASE = f"""<?xml version="1.0"?>
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
  xmlns:rdfs="http://www.w3.org/2000/01/rdf-schema#"
  xmlns:owl="http://www.w3.org/2002/07/owl#"
  xmlns:skos="http://www.w3.org/2004/02/skos/core#">
  <owl:Class rdf:about="{SMN}forkLength">
    <rdfs:label xml:lang="en">Fork length</rdfs:label>
  </owl:Class>
  <owl:NamedIndividual rdf:about="{SMN}ForkLengthMeasurementMethod">
    <rdf:type rdf:resource="{PROCEDURE}"/>
    <rdf:type rdf:resource="{CONCEPT}"/>
    <skos:inScheme rdf:resource="{SMN}MethodScheme"/>
    <skos:prefLabel xml:lang="en">Fork-length measurement method</skos:prefLabel>
  </owl:NamedIndividual>
</rdf:RDF>"""


@pytest.fixture
def search(monkeypatch):
    """``find_terms()`` on the excerpts: the local name and the hints of each row."""
    smn = parse_smn_ttl_modules(MODULES)
    excerpt = GCDFO_EXCERPT.read_text(encoding="utf-8")
    gcdfo = term_search._parse_salmon_rdfxml(
        excerpt.replace("</rdf:RDF>", GCDFO_METHOD), iri_pattern=term_search._GCDFO_IRI_PATTERN
    )
    monkeypatch.setattr(term_search, "_smn_term_index", lambda refresh=False: smn)
    monkeypatch.setattr(term_search, "_gcdfo_term_index", lambda refresh=False: gcdfo)

    def rows(query, role):
        found = find_terms(query, role=role, sources=("smn", "gcdfo"))
        return [(iri.rsplit("/", 1)[-1], hints) for iri, hints in zip(found["iri"], found["role_hints"])]

    return rows


def _hints(index):
    return dict(zip(index["iri"].str.replace(SMN, "", regex=False), index["role_hints"]))


def _flags(types, parent_iris):
    """The roles of a method whose words, and not only its types, name a procedure."""
    return _smn_role_flags(
        label="Fork-length method",
        definition=f"See {PROCEDURE}",
        resource_kind="Concept",
        module_name="07-controlled-vocabularies",
        in_scheme=PROCEDURE,
        parent_iris=parent_iris,
        type_iris=" | ".join(types),
        iri=f"{SMN}Procedure",
    )


def test_a_property_search_for_fork_length_gives_the_length_and_no_method(search):
    assert search("fork length", "property") == [("forkLength", "property")]


def test_a_property_search_gives_the_gcdfo_property_and_not_the_gcdfo_method(search):
    # Both labels have "WSP" and "status".
    assert search("wsp status", "property") == [("salmon#WSPBiologicalStatusZone", "property")]
    # A method search asks twice, so it gives the row twice.
    assert set(search("wsp status", "method")) == {("salmon#WSPRapidStatusAssessmentMethod", "method")}


@pytest.mark.parametrize("role", ["constraint", "method"])
def test_the_methods_are_still_found_as_methods_and_constraints(search, role):
    found = search("fork length", role)
    assert {name for name, _ in found} == FORK_LENGTH_METHODS
    assert {hints for _, hints in found} == {"constraint|method"}


def test_a_property_whose_name_has_procedure_keeps_its_role():
    # smn:usesObservationProcedure is an owl:ObjectProperty, so its types and not
    # its words have to decide.
    assert _hints(parse_smn_ttl_modules(MODULES)) == {
        "forkLength": "property",
        "usesObservationProcedure": "property|method",
        "EnumerationMethod": "constraint|method",
        "FishLengthMeasurementMethod": "constraint|method",
        **{name: "constraint|method" for name in FORK_LENGTH_METHODS},
    }


def test_a_pinned_release_gives_the_same_hints():
    assert _hints(_smn_release_index(RELEASE)) == {
        "forkLength": "property",
        "ForkLengthMeasurementMethod": "constraint|method",
    }


def test_both_readers_keep_a_no_break_space_in_an_address():
    # It is part of the address, so this is not sosa:Procedure. metasalmon reads
    # the same two texts the same way.
    module = f"{SMN}modules/07-controlled-vocabularies"
    turtle = PREFIXES + f"""smn:ForkLengthMeasurementMethod a skos:Concept, <{PROCEDURE}\u00a0> ;
  skos:prefLabel "Fork-length measurement method"@en .
"""
    release = RELEASE.replace(f'rdf:resource="{PROCEDURE}"', f'rdf:resource="{PROCEDURE}&#xA0;"')
    assert release != RELEASE
    for index in (parse_smn_ttl_modules({module: turtle}), _smn_release_index(release)):
        row = index.set_index("iri").loc[f"{SMN}ForkLengthMeasurementMethod"]
        assert f"{PROCEDURE}\u00a0" in row["type_iris"].split(" | ")
        assert "property" in row["role_hints"].split("|")


@pytest.mark.parametrize(
    "types, is_property",
    [
        ([PROCEDURE], False),
        ([PROCEDURE, CONCEPT], False),
        ([CONCEPT, PROCEDURE.lower()], False),
        # A term that is typed as both keeps the role, under both names that SOSA
        # has for the class of a property.
        ([PROCEDURE, PROPERTY], True),
        ([PROPERTY, PROCEDURE], True),
        ([PROCEDURE, OBSERVABLE_PROPERTY], True),
        ([OBSERVABLE_PROPERTY.lower(), PROCEDURE], True),
        # An owl:ObjectProperty is a relation and not a measured property.
        ([PROCEDURE, OBJECT_PROPERTY], False),
        # Only the whole name counts.
        ([f"{PROCEDURE}Collection"], True),
        (["http://example.org/notsosa/Procedure"], True),
        # A no-break space is part of an address, as in metasalmon.
        ([f"{PROCEDURE}\u00a0"], True),
        ([PROCEDURE, f"{PROPERTY}\u00a0"], False),
        ([PROCEDURE, f"{PROPERTY}Collection"], False),
        ([PROCEDURE, f"{OBSERVABLE_PROPERTY}Collection"], False),
        ([PROCEDURE, "http://example.org/notsosa/Property"], False),
        ([PROCEDURE, "http://example.org/notsosa/ObservableProperty"], False),
        ([CONCEPT], True),
        ([], True),
    ],
)
def test_only_the_types_take_the_property_role_away(types, is_property):
    flags = _flags(types, parent_iris=PROCEDURE)
    assert flags["is_property"] is is_property
    # No other role reads the change.
    assert flags["is_method"] and flags["is_constraint"]


@pytest.mark.parametrize("parent", [PROPERTY, OBSERVABLE_PROPERTY])
def test_a_property_as_the_parent_does_not_bring_the_role_back(parent):
    assert _flags([PROCEDURE], parent_iris=parent)["is_property"] is False


def test_the_role_check_refuses_a_method_for_the_property_slot_only(search):
    # The check reads the hints that find_terms() gives, so it let a method fill
    # the property slot.
    found = dict(search("fork length", "method"))
    method = {"iri": f"{SMN}ForkLengthMeasurementMethod", "role_hints": found["ForkLengthMeasurementMethod"]}
    assert _role_type_message("property", method) == (
        "Candidate role hints are incompatible with the property slot: constraint, method."
    )
    assert _role_type_message("constraint", method) is None
    assert _role_type_message("method", method) is None
