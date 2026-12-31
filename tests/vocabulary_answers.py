"""Documents that an address of smn or gcdfo can answer, and that are not it.

Shared by the tests of validation and of the search (hub item B-525). The twin
of ``answers_that_are_not()`` in metasalmon's
``tests/testthat/helper-shared-vocabularies.R`` (hub item B-524).
"""

from __future__ import annotations

from pathlib import Path

EXTRACTS = Path(__file__).resolve().parent / "data" / "shared-vocabularies"

HEADER = {"smn": "https://w3id.org/smn", "gcdfo": "https://w3id.org/gcdfo/salmon"}
OTHER = {"smn": "gcdfo", "gcdfo": "smn"}

#: The term of each vocabulary that the file of the other one restates below, as
#: the published smn restates one gcdfo term.
RESTATED = {
    "smn": "https://w3id.org/smn/EnumerationMethod",
    "gcdfo": "https://w3id.org/gcdfo/salmon#AerialSurveyCount",
}


def extract(vocabulary: str) -> str:
    return (EXTRACTS / f"{vocabulary}.owl").read_text(encoding="utf-8")


def _header_only(vocabulary: str) -> str:
    # As smn published its release 0.0.0. The header is spread over two
    # elements, as a serializer may write one.
    header = HEADER[vocabulary]
    return (
        '<?xml version="1.0"?>\n'
        '<rdf:RDF xmlns:owl="http://www.w3.org/2002/07/owl#"'
        ' xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"'
        ' xmlns:rdfs="http://www.w3.org/2000/01/rdf-schema#">\n'
        f'<owl:Ontology rdf:about="{header}">'
        f'<owl:versionIRI rdf:resource="{header}/0.0.0"/></owl:Ontology>\n'
        f'<rdf:Description rdf:about="{header}">'
        "<rdfs:label>Modular build</rdfs:label></rdf:Description>\n"
        "</rdf:RDF>\n"
    )


def _web_page(vocabulary: str) -> str:
    # Well-formed XML, as a sign-in page can be.
    return (
        '<?xml version="1.0"?>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Sign in</title></head>'
        "<body><p>Sign in to use this network.</p></body></html>\n"
    )


def _other_vocabulary(vocabulary: str) -> str:
    restated = (
        f'<rdf:Description rdf:about="{RESTATED[vocabulary]}">'
        '<rdf:type rdf:resource="http://www.w3.org/2004/02/skos/core#Concept"/>'
        "</rdf:Description>\n</rdf:RDF>"
    )
    text = extract(OTHER[vocabulary])
    assert text.count("</rdf:RDF>") == 1
    return text.replace("</rdf:RDF>", restated)


NOT_THE_VOCABULARY = {
    "only the ontology header": _header_only,
    "a web page": _web_page,
    "the other vocabulary": _other_vocabulary,
}


def is_another_ontology(vocabulary: str) -> str:
    """What both callers say of the file of the other vocabulary."""
    return (
        f"the document that answered is another ontology ({HEADER[OTHER[vocabulary]]}), "
        f"and not the {vocabulary} vocabulary"
    )


def declares_no_term(vocabulary: str) -> str:
    return f"the document that answered declares no term of the {vocabulary} vocabulary"
