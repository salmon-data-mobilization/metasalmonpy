"""The reader of the smn Turtle modules returns each quoted text whole.

Until this change it split a term at every semicolon, also at one inside a text, so
``smn:hasLifeHistory`` lost the end of its comment. Mirrors metasalmon's
``test-turtle-quoted-text.R``, with the same excerpt.
"""

from __future__ import annotations

import pytest

from metasalmonpy.term_search_smn import parse_smn_ttl_modules

MODULE = r'''@prefix smn: <https://w3id.org/smn/> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
@prefix iao: <http://purl.obolibrary.org/obo/IAO_> .
@prefix skos: <http://www.w3.org/2004/02/skos/core#> .

# A comment; with "a quote and a semicolon.

smn:OneLine a owl:Class ; # said "so; here
  rdfs:label "One; line"@en ;
  iao:0000115 "A length; a part of it, too. See #4 ; rdfs:label \"no label\"."@en ;
  rdfs:subClassOf smn:Parent .

smn:ThreeQuotes a owl:Class ;
  rdfs:label "Three quotes"@en ;
  iao:0000115 """The first part; the "second" part.

# Not a comment; caf\u00e9.

smn:NotATerm a owl:Class ."""@en ;
  rdfs:subClassOf smn:Parent .

smn:Old a owl:Class ;
  rdfs:label "Old"@en, ""@en ;
  owl:deprecated "true"^^xsd:boolean ;
  rdfs:comment "Retired."@en .
'''


@pytest.fixture(scope="module")
def index():
    return parse_smn_ttl_modules(
        {"https://w3id.org/smn/modules/02-observation-measurement": MODULE}
    ).set_index("iri")


def test_a_text_on_one_line_is_not_cut_at_its_punctuation(index):
    row = index.loc["https://w3id.org/smn/OneLine"]
    assert row["label"] == "One; line"
    assert row["definition"] == (
        'A length; a part of it, too. See #4 ; rdfs:label "no label".'
    )
    assert row["parent_iris"] == "https://w3id.org/smn/Parent"
    assert row["resource_kind"] == "Class"


def test_a_text_in_three_quotes_is_not_cut_at_a_quote_or_a_blank_line(index):
    row = index.loc["https://w3id.org/smn/ThreeQuotes"]
    assert row["definition"] == (
        'The first part; the "second" part. # Not a comment; caf\u00e9. '
        "smn:NotATerm a owl:Class ."
    )
    assert row["parent_iris"] == "https://w3id.org/smn/Parent"


def test_words_inside_a_text_are_not_read_as_terms(index):
    assert list(index.index) == [
        "https://w3id.org/smn/OneLine",
        "https://w3id.org/smn/ThreeQuotes",
        "https://w3id.org/smn/Old",
    ]


def test_a_quoted_boolean_still_retires_a_term(index):
    row = index.loc["https://w3id.org/smn/Old"]
    assert row["definition"].startswith("RETIRED TERM:")
    assert row["label"] == "Old"
