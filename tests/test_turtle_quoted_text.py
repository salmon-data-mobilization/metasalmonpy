"""The reader of the smn Turtle modules returns each quoted text whole.

Until this change it split a term at every semicolon, also at one inside a text, so
``smn:hasLifeHistory`` lost the end of its comment. Mirrors metasalmon's
``test-turtle-quoted-text.R``, and both read the same fixture file.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from metasalmonpy.term_search_smn import (
    _mark_retired_term,
    _smn_set_texts_aside,
    _smn_term_values,
    parse_smn_ttl_modules,
)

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
        "https://w3id.org/smn/RawLetters",
        "https://w3id.org/smn/EscapedNames",
        "https://w3id.org/smn/PrefixInText",
        "https://w3id.org/smn/TypedText",
    ]


def test_a_quoted_boolean_still_retires_a_term(index):
    row = index.loc["https://w3id.org/smn/Old"]
    assert row["definition"].startswith("RETIRED TERM:")
    assert row["label"] == "Old"


def test_letters_outside_ascii_do_not_move_a_text(index):
    row = index.loc["https://w3id.org/smn/RawLetters"]
    assert row["label"] == "\u00e9"
    assert row["alt_labels"] == "\u00e0"
    # The no-break space at the end is part of the text, and U+FFFE is no
    # character, so its escape stays.
    assert row["definition"] == (
        "Ends with a no-break space.\u00a0 | \u00e9 | Not a character: \\uFFFE; \u00e9"
    )
    assert row["parent_iris"] == "https://w3id.org/smn/Parent"


def test_a_backslash_in_a_name_starts_no_comment_and_no_text(index):
    row = index.loc["https://w3id.org/smn/EscapedNames"]
    assert row["label"] == "Escaped names"
    assert row["definition"] == "Both names have a backslash."


def test_a_declaration_inside_a_text_is_not_a_declaration(index):
    row = index.loc["https://w3id.org/smn/PrefixInText"]
    assert row["definition"] == (
        "In another file, write @prefix smn: <https://example.org/smn/> . at the top."
    )


def test_the_datatype_of_a_text_is_not_a_replacement(index):
    row = index.loc["https://w3id.org/smn/TypedText"]
    assert row["definition"] == (
        "RETIRED TERM: no replacement was found in its vocabulary."
    )


def test_a_datatype_goes_with_its_text_in_each_way_to_write_it():
    prefixes = {"smn": "https://w3id.org/smn/", "xsd": "http://www.w3.org/2001/XMLSchema#"}
    assert _smn_term_values(
        '"0"^^<http://www.w3.org/2001/XMLSchema#string>', prefixes
    ) == []
    # White space on each side of ``^^``, and an address with a comma.
    assert _smn_term_values(
        '"0" ^^ xsd:string , smn:Other , "1"^^<https://example.org/a,smn:b> , '
        "<https://example.org/c>",
        prefixes,
    ) == ["https://w3id.org/smn/Other", "https://example.org/c"]


def test_a_no_break_space_at_the_end_of_a_retired_definition_stays():
    assert _mark_retired_term("D.\u00a0", ["true"]) == (
        "RETIRED TERM: no replacement was found in its vocabulary. D.\u00a0"
    )
    assert _mark_retired_term("D. \t\r\n", ["true"]).endswith("vocabulary. D.")


def test_quotes_between_angle_brackets_are_a_text_and_not_an_address():
    assert _smn_set_texts_aside('smn:A rdfs:label <"3"> .') == (
        'smn:A rdfs:label <"0"> .',
        ["3"],
    )
