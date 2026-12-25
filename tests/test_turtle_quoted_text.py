"""The reader of the smn Turtle modules returns each quoted text whole.

Until this change it split a term at every semicolon, also at one inside a text, so
``smn:hasLifeHistory`` lost the end of its comment. Mirrors metasalmon's
``test-turtle-quoted-text.R``, and both read the same fixture file.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from metasalmonpy.term_search_smn import parse_smn_ttl_modules

MODULE = Path(__file__).parent / "data" / "turtle" / "quoted-text.ttl"


@pytest.fixture(scope="module")
def index():
    return parse_smn_ttl_modules(
        {
            "https://w3id.org/smn/modules/02-observation-measurement": MODULE.read_text(
                encoding="utf-8"
            )
        }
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


def test_a_text_in_single_quotes_is_a_text(index):
    row = index.loc["https://w3id.org/smn/SingleQuotes"]
    assert row["label"] == "Single; quotes"
    assert row["definition"] == (
        "See item #4; the 'second' part, and \"this\". | See item #5; it's here."
    )
    assert row["parent_iris"] == "https://w3id.org/smn/Parent"


def test_an_escape_that_names_no_character_stays_as_it_is_written(index):
    row = index.loc["https://w3id.org/smn/NoCharacter"]
    assert row["definition"] == (
        r"Half \uD83D, high \U00110000, last \uFFFF, none \u0000, <"
    )
    assert row["parent_iris"] == "https://w3id.org/smn/Parent#a"


def test_words_inside_a_text_are_not_read_as_terms(index):
    assert list(index.index) == [
        "https://w3id.org/smn/OneLine",
        "https://w3id.org/smn/ThreeQuotes",
        "https://w3id.org/smn/SingleQuotes",
        "https://w3id.org/smn/NoCharacter",
        "https://w3id.org/smn/Old",
    ]


def test_a_quoted_boolean_still_retires_a_term(index):
    row = index.loc["https://w3id.org/smn/Old"]
    assert row["definition"].startswith("RETIRED TERM:")
    assert row["label"] == "Old"
