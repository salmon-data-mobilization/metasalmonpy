"""When an IRI names a method (hub item B-463).

The port of metasalmon's ``test-procedure-reachability.R`` (B-48), for the
reading of ``methods_are_sosa_procedures`` and
``row_varying_procedures_use_codes``: a method IRI reaches a resource typed
``sosa:Procedure`` by a ``skos:broader`` path of zero or more steps, an edge to
an OWL class is refused, and the three ways to fall short (absent, unreachable,
unresolved) are told apart.
"""

from __future__ import annotations

import io
import os
import warnings
from pathlib import Path

import pytest
import requests

from metasalmonpy import (
    find_terms,
    migrate_sdp_methods,
    nuseds_enumeration_method_crosswalk,
    nuseds_estimate_method_crosswalk,
    ontology_fetch,
    review_metadata,
    set_sdp_column,
    set_sdp_dataset,
    vocabulary_graph,
)
from sdp_rule_packages import (
    conforming_package,
    gcdfo,
    refusal,
    set_cell,
    smn,
    warned,
)
from vocabulary_answers import (
    NOT_THE_VOCABULARY,
    RESTATED,
    declares_no_term,
    extract,
    is_another_ontology,
)

PROCEDURE = "http://www.w3.org/ns/sosa/Procedure"


@pytest.fixture
def graph(tmp_path):
    """A vocabulary read from RDF/XML in the publisher's shape."""

    def read(*subjects):
        path = tmp_path / "vocabulary.owl"
        path.write_text(
            '<?xml version="1.0"?>\n'
            '<rdf:RDF xmlns:owl="http://www.w3.org/2002/07/owl#"\n'
            ' xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"\n'
            ' xmlns:skos="http://www.w3.org/2004/02/skos/core#">\n'
            + "\n".join(subjects)
            + "\n</rdf:RDF>\n",
            encoding="utf-8",
        )
        return vocabulary_graph._read_vocabulary_graph(path)

    return read


def concept(iri, broader=(), types=(), more=""):
    return (
        f'<owl:NamedIndividual rdf:about="{iri}">'
        '<rdf:type rdf:resource="http://www.w3.org/2004/02/skos/core#Concept"/>'
        + "".join(f'<rdf:type rdf:resource="{one}"/>' for one in types)
        + "".join(f'<skos:broader rdf:resource="{one}"/>' for one in broader)
        + more
        + "</owl:NamedIndividual>"
    )


@pytest.fixture
def reach(monkeypatch):
    """The outcome for one IRI. A vocabulary missing from ``graphs`` is unread."""

    def ask(iri, **graphs):
        def read(vocabulary):
            if vocabulary not in graphs:
                raise RuntimeError("no route to host {really}")
            return graphs[vocabulary]

        monkeypatch.setattr(vocabulary_graph, "_vocabulary_graph", read)
        return vocabulary_graph._vocabulary_reach(
            iri, PROCEDURE, vocabulary_graph._VocabularyReader()
        )

    return ask


def unreadable(monkeypatch, message="no route to {host}"):
    def fail(vocabulary):
        raise RuntimeError(message)

    monkeypatch.setattr(vocabulary_graph, "_vocabulary_graph", fail)


# --- the question -------------------------------------------------------------


def test_a_path_of_zero_or_more_broader_steps_reaches_a_typed_procedure(graph, reach):
    vocabulary = graph(
        concept(smn("Typed"), types=[PROCEDURE]),
        concept(smn("One"), broader=[smn("Typed")]),
        concept(smn("Two"), broader=[smn("One")]),
        concept(smn("Forked"), broader=[smn("DeadEnd"), smn("Two")]),
        concept(smn("DeadEnd")),
    )
    for name in ("Typed", "One", "Two", "Forked"):
        assert reach(smn(name), smn=vocabulary) == ("reached", ""), name


def test_absent_unreachable_and_unresolved_are_three_outcomes_with_three_messages(graph, reach):
    vocabulary = graph(
        concept(smn("Typed"), types=[PROCEDURE]),
        concept(smn("Untyped"), broader=[smn("Top")]),
        concept(smn("Top")),
    )
    absent = reach(smn("NotThere"), smn=vocabulary)
    unreachable = reach(smn("Untyped"), smn=vocabulary)
    unread = reach(smn("Typed"))
    elsewhere = reach("https://example.org/methods/weir", smn=vocabulary)

    assert [one[0] for one in (absent, unreachable, unread, elsewhere)] == [
        "absent", "unreachable", "unresolved", "unresolved",
    ]
    assert "does not declare it" in absent[1]
    assert "no skos:broader path" in unreachable[1]
    assert "could not be read" in unread[1]
    assert "no route to host" in unread[1]
    assert "not checked" in elsewhere[1]


def test_an_asserted_edge_to_an_owl_class_is_refused_by_name(graph, reach):
    vocabulary = graph(
        f'<owl:Class rdf:about="{PROCEDURE}"/>',
        # A class that also carries the type: following the edge would pass.
        f'<owl:Class rdf:about="{smn("TypedClass")}">'
        f'<rdf:type rdf:resource="{PROCEDURE}"/></owl:Class>',
        concept(smn("ToProcedure"), broader=[PROCEDURE]),
        concept(smn("ToClass"), broader=[smn("TypedClass")]),
        concept(smn("Matched"), more=f'<skos:broadMatch rdf:resource="{PROCEDURE}"/>'),
        concept(smn("Typed"), types=[PROCEDURE]),
        concept(smn("Both"), broader=[PROCEDURE, smn("Typed")]),
    )
    for name, relation in (
        ("ToProcedure", "skos:broader"),
        ("ToClass", "skos:broader"),
        ("Matched", "skos:broadMatch"),
    ):
        outcome, detail = reach(smn(name), smn=vocabulary)
        assert outcome == "unreachable", name
        assert "OWL class" in detail
        assert relation in detail
    # The edge is no way to satisfy the rule, and no way to fail it either.
    assert reach(smn("Both"), smn=vocabulary)[0] == "reached"

    # sosa:Procedure is a class whether or not the vocabulary restates it.
    bare = graph(concept(smn("ToProcedure"), broader=[PROCEDURE]))
    assert "OWL class" in reach(smn("ToProcedure"), smn=bare)[1]


def test_a_path_crosses_vocabularies_and_a_hop_that_cannot_be_read_is_unresolved(graph, reach):
    # The shape gcdfo 0.0.9 has: the qualifying ancestor is an smn term.
    dfo = graph(concept(gcdfo("WeirCount"), broader=[smn("EnumerationMethod")]))
    domain = graph(concept(smn("EnumerationMethod"), types=[PROCEDURE]))
    assert reach(gcdfo("WeirCount"), gcdfo=dfo, smn=domain)[0] == "reached"
    outcome, detail = reach(gcdfo("WeirCount"), gcdfo=dfo)
    assert outcome == "unresolved"
    assert smn("EnumerationMethod") in detail

    # Restated in the vocabulary already read, the type needs no second read.
    restated = graph(
        concept(gcdfo("WeirCount"), broader=[smn("EnumerationMethod")]),
        f'<rdf:Description rdf:about="{smn("EnumerationMethod")}">'
        f'<rdf:type rdf:resource="{PROCEDURE}"/></rdf:Description>',
    )
    assert reach(gcdfo("WeirCount"), gcdfo=restated)[0] == "reached"
    # Restating a term is not declaring it.
    other = graph(concept(smn("Other")))
    assert reach(smn("EnumerationMethod"), gcdfo=restated, smn=other)[0] == "absent"


def test_a_hyatt_estimate_type_is_not_a_method_at_any_path_length(graph, reach):
    # The published types reach nothing typed. This one would, and still fails.
    vocabulary = graph(
        concept(gcdfo("EstimateType"), broader=[gcdfo("EstimateMethod")]),
        concept(gcdfo("EstimateMethod"), types=[PROCEDURE]),
        concept(gcdfo("Type1"), broader=[gcdfo("EstimateType")]),
        concept(gcdfo("Type2"), broader=[gcdfo("EstimateType")], types=[PROCEDURE]),
    )
    for name in ("EstimateType", "Type1", "Type2"):
        outcome, detail = reach(gcdfo(name), gcdfo=vocabulary)
        assert outcome == "unreachable", name
        assert "estimate type" in detail


def test_a_broader_cycle_ends(graph, reach):
    vocabulary = graph(
        concept(smn("A"), broader=[smn("B")]), concept(smn("B"), broader=[smn("A")])
    )
    assert reach(smn("A"), smn=vocabulary)[0] == "unreachable"


def test_a_document_with_no_terms_in_it_is_unread(tmp_path):
    # An empty parse would otherwise report every method as absent.
    path = tmp_path / "page.html"
    path.write_text("<html><body>Not RDF</body></html>", encoding="utf-8")
    with pytest.raises(ValueError, match="no terms"):
        vocabulary_graph._read_vocabulary_graph(path)


def test_an_unreadable_vocabulary_is_asked_once_and_does_not_stop_the_other(graph, monkeypatch):
    dfo = graph(
        concept(gcdfo("Reaches"), broader=[gcdfo("Method")]),
        concept(gcdfo("Method"), types=[PROCEDURE]),
        concept(gcdfo("Ends")),
    )
    asked = []

    def read(vocabulary):
        asked.append(vocabulary)
        if vocabulary != "gcdfo":
            raise RuntimeError("offline")
        return dfo

    monkeypatch.setattr(vocabulary_graph, "_vocabulary_graph", read)
    # One reader serves a whole validation, and the unreadable one comes first.
    reader = vocabulary_graph._VocabularyReader()
    outcomes = [
        vocabulary_graph._vocabulary_reach(iri, PROCEDURE, reader)[0]
        for iri in (smn("First"), gcdfo("Reaches"), gcdfo("Ends"), smn("Last"))
    ]
    assert outcomes == ["unresolved", "reached", "unreachable", "unresolved"]
    assert asked == ["smn", "gcdfo"]


# --- the same outcomes through the validator ----------------------------------


@pytest.fixture
def method_package(tmp_path):
    def build(method_iri=None, structures=False, **keywords):
        directory = tmp_path / str(len(list(tmp_path.iterdir())))
        return conforming_package(
            directory, structures=structures, method_iri=method_iri, **keywords
        )

    return build


def passes_silently(root):
    assert warned(root, require_iris=True) == ""


@pytest.mark.parametrize("method", [smn("NoSuchMethod"), smn("Stock"), gcdfo("Type1")])
def test_an_absent_or_unreachable_method_is_an_error_in_both_modes(method, method_package):
    root = method_package(method_iri=method)
    for require_iris in (False, True):
        assert method in str(refusal(root, require_iris))


def test_an_unresolved_method_is_a_warning_and_an_error_under_require_iris(
    method_package, monkeypatch
):
    root = method_package(method_iri="https://example.org/methods/weir")
    assert "not checked" in warned(root)
    assert "not checked" in str(refusal(root))

    # A vocabulary that cannot be read decides nothing about its own terms.
    root = method_package(method_iri=gcdfo("MarkRecaptureFieldProgram"))
    passes_silently(root)
    unreadable(monkeypatch)
    assert "could not be read (no route to {host})" in warned(root)
    assert "could not be read" in str(refusal(root))


def test_a_network_that_never_answers_does_not_hold_up_validation(method_package, monkeypatch):
    # Some proxies accept a connection and then send nothing, so every address
    # costs its whole timeout, on every validation.
    waited = []

    def fetch(url, fallback_urls, timeout_seconds, **_):
        waited.append(timeout_seconds * len([url, *fallback_urls]))
        raise RuntimeError("Timeout was reached")

    monkeypatch.setattr(vocabulary_graph, "_vocabulary_graph_caches", {"smn": {}, "gcdfo": {}})
    monkeypatch.setattr(vocabulary_graph, "fetch_salmon_ontology", fetch)
    root = method_package(method_iri=gcdfo("MarkRecaptureFieldProgram"))
    assert "Timeout was reached" in warned(root)
    assert len(waited) == 1
    assert waited[0] <= 30


def test_a_published_vocabulary_is_fetched_once_per_session(method_package, monkeypatch):
    fetched = []

    def fetch(url, **_):
        fetched.append(url)
        return os.path.join(os.path.dirname(__file__), "data", "shared-vocabularies", "gcdfo.owl")

    monkeypatch.setattr(vocabulary_graph, "_vocabulary_graph_caches", {"smn": {}, "gcdfo": {}})
    monkeypatch.setattr(vocabulary_graph, "fetch_salmon_ontology", fetch)
    root = method_package(method_iri=gcdfo("EstimateMethod"))
    first = refusal(root, require_iris=False)
    second = refusal(root, require_iris=False)
    assert str(first) == str(second)
    assert fetched == ["https://w3id.org/gcdfo/salmon"]


def test_a_vocabulary_a_search_downloaded_serves_when_the_network_is_lost(
    method_package, monkeypatch
):
    online = True

    def get(url, **_):
        if not online:
            raise requests.ConnectionError("no route to host")
        response = requests.Response()
        response.status_code = 200
        response.headers["ETag"] = '"one"'
        response.raw = io.BytesIO(
            (Path(__file__).parent / "data" / "shared-vocabularies" / "gcdfo.owl").read_bytes()
        )
        return response

    monkeypatch.setattr(requests, "get", get)
    monkeypatch.setattr(vocabulary_graph, "_vocabulary_graph_caches", {"smn": {}, "gcdfo": {}})
    monkeypatch.setattr(
        vocabulary_graph, "fetch_salmon_ontology", ontology_fetch.fetch_salmon_ontology
    )
    assert not find_terms("aerial survey count", sources=["gcdfo"]).empty
    online = False
    root = method_package(method_iri=gcdfo("AerialSurveyCount"))
    assert "using cached copy" in warned(root, require_iris=True)
    refused = method_package(method_iri=gcdfo("NoSuchMethod"))
    assert "is absent" in str(refusal(refused, require_iris=False))


@pytest.mark.parametrize("vocabulary", ["smn", "gcdfo"])
@pytest.mark.parametrize("answer", NOT_THE_VOCABULARY)
def test_an_answer_that_is_not_the_vocabulary_is_unread_and_not_kept(
    vocabulary, answer, method_package, monkeypatch
):
    # Hub item B-525. The reader counted every subject, and the ontology header
    # is one. So the header alone was read as the vocabulary, a valid method was
    # refused as absent in both modes, and the empty graph stayed for the
    # session. The file of the other vocabulary was read the same way.
    served = {"body": NOT_THE_VOCABULARY[answer](vocabulary), "etag": '"wrong"'}
    asked = []

    def get(url, headers, **_):
        assert url == vocabulary_graph._SHARED_VOCABULARIES[vocabulary][0]
        asked.append(url)
        response = requests.Response()
        known = headers.get("If-None-Match") == served["etag"]
        response.status_code = 304 if known else 200
        response.headers["ETag"] = served["etag"]
        response.raw = io.BytesIO(b"" if known else served["body"].encode("utf-8"))
        return response

    monkeypatch.setattr(requests, "get", get)
    monkeypatch.setattr(vocabulary_graph, "_vocabulary_graph_caches", {"smn": {}, "gcdfo": {}})
    monkeypatch.setattr(
        vocabulary_graph, "fetch_salmon_ontology", ontology_fetch.fetch_salmon_ontology
    )
    root = method_package(method_iri=RESTATED[vocabulary])
    said = {
        "only the ontology header": declares_no_term(vocabulary),
        "a web page": "the document has no terms in it",
        "the other vocabulary": is_another_ontology(vocabulary),
    }[answer]

    for text in (warned(root), str(refusal(root))):
        assert f"was not checked: the {vocabulary} vocabulary" in text
        assert f"could not be read ({said})" in text
        assert "is absent" not in text
    # Nothing was kept, so each validation asked the address.
    assert len(asked) == 2
    assert vocabulary_graph._vocabulary_graph_caches[vocabulary] == {}

    # The same address with the vocabulary. The method is accepted, and the
    # graph is kept, so the second validation does not ask.
    served.update(body=extract(vocabulary), etag='"right"')
    passes_silently(root)
    passes_silently(root)
    assert len(asked) == 3


RELEASES = {
    "smn": Path(__file__).parent / "data" / "ontology_release" / "smn-0.0.3" / "smn.owl",
    "gcdfo": Path(__file__).parent / "data" / "ontology_release" / "gcdfo-0.0.9" / "gcdfo.owl",
}


def test_a_release_is_read_as_its_own_vocabulary_and_not_as_the_other():
    for vocabulary, path in RELEASES.items():
        graph = vocabulary_graph._read_vocabulary_graph(path, vocabulary)
        assert graph == vocabulary_graph._read_vocabulary_graph(path)
        other = "gcdfo" if vocabulary == "smn" else "smn"
        with pytest.raises(RuntimeError, match=f"of the {other} vocabulary"):
            vocabulary_graph._read_vocabulary_graph(path, other)


def test_the_header_of_a_vocabulary_is_read_as_it_is_written(graph, tmp_path):
    # No header is no evidence that the document is another ontology.
    path = tmp_path / "vocabulary.owl"
    graph(concept(smn("Term")))
    assert smn("Term") in vocabulary_graph._read_vocabulary_graph(path, "smn")["types"]

    # A header can be any element with the type owl:Ontology.
    header = (
        '<rdf:Description rdf:about="{}">'
        '<rdf:type rdf:resource="http://www.w3.org/2002/07/owl#Ontology"/></rdf:Description>'
    )
    graph(header.format("https://w3id.org/smn"))
    with pytest.raises(RuntimeError, match="declares no term of the smn vocabulary"):
        vocabulary_graph._read_vocabulary_graph(path, "smn")
    graph(header.format("https://example.org/other"), concept(smn("Term")))
    with pytest.raises(RuntimeError, match=r"another ontology \(https://example.org/other\)"):
        vocabulary_graph._read_vocabulary_graph(path, "smn")


def test_a_protocol_is_held_to_the_rule_where_a_vocabulary_declares_it(method_package):
    # A published protocol is a DOI or a stable URL, which no vocabulary
    # declares: reported as unchecked, and not refused for being a citation.
    root = method_package(protocol_iri="https://doi.org/10.1000/protocol")
    for require_iris in (False, True):
        message = warned(root, require_iris)
        assert "protocol_iri" in message
        assert "not checked" in message

    # An IRI in a shared vocabulary's own namespace is a claim it can settle.
    assert "protocol_iri" in str(refusal(method_package(protocol_iri=smn("Stock")), False))
    passes_silently(method_package(protocol_iri=smn("EnumerationMethod")))


def test_a_dataset_protocol_is_checked_as_a_table_protocol_is(method_package):
    def with_protocol(iri):
        root = method_package()
        set_sdp_dataset(root, protocol_iri=iri, quiet=True)
        return root

    passes_silently(with_protocol(smn("EnumerationMethod")))
    error = refusal(with_protocol(smn("Stock")), require_iris=False)
    assert error.sdp_rule_ids == ["methods_are_sosa_procedures"]
    assert "metadata/dataset.csv" in str(error)

    # Text that is no IRI is unfinished: a warning, and an error in strict mode.
    root = set_cell(method_package(), "metadata/dataset.csv", "protocol_iri", "the field manual")
    assert "protocol_iri" in warned(root)
    error = refusal(root)
    assert error.sdp_rule_ids == ["methods_are_sosa_procedures"]
    assert "protocol_iri" in str(error)


def test_a_package_that_names_no_method_reads_no_vocabulary(method_package, monkeypatch):
    unreadable(monkeypatch, "the vocabulary was read")
    passes_silently(method_package())

    # A marker and a malformed IRI have reports of their own.
    message = str(refusal(method_package(method_iri="REVIEW: " + smn("Stock"))))
    assert "REVIEW" in message
    assert "the vocabulary was read" not in message


def test_a_method_in_the_column_dictionary_is_refused_and_not_ignored(method_package):
    # Where sdp-0.2.0 put it. The rule: column_dictionary carries no method field.
    dictionary = "metadata/column_dictionary.csv"
    root = method_package()
    set_cell(root, dictionary, "method_iri", "")
    # An empty column records no method.
    passes_silently(root)

    set_cell(
        root, dictionary, "method_iri", gcdfo("MarkRecaptureFieldProgram"),
        column_role="measurement",
    )
    for require_iris in (False, True):
        error = refusal(root, require_iris)
        assert error.sdp_rule_ids == ["methods_are_sosa_procedures"]
        assert "migrate_sdp_methods()" in str(error)
    # The remedy works.
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        migrate_sdp_methods(root)
    passes_silently(root)


def test_only_the_codes_of_a_used_procedure_column_are_methods(method_package):
    # NuSEDS estimate classifications carry Hyatt IRIs in codes.csv, on columns
    # nothing binds as a procedure.
    root = set_cell(method_package(), "metadata/codes.csv", "term_iri", gcdfo("Type1"))
    passes_silently(root)
    root = set_cell(
        method_package(structures=True), "metadata/codes.csv", "term_iri", gcdfo("Type1")
    )
    assert "estimate type" in str(refusal(root, require_iris=False))


def test_the_docstring_of_review_metadata_names_what_it_cannot_list(method_package):
    # Hub item B-528. Strict validation refuses each of these, and
    # review_metadata() does not list it, which its docstring said of neither.
    outside = "https://example.org/methods/weir"
    refused_code = set_cell(
        method_package(structures=True), "metadata/codes.csv", "term_iri", gcdfo("Type1")
    )
    outside_code = set_cell(
        method_package(structures=True), "metadata/codes.csv", "term_iri", outside
    )
    outside_method = method_package(method_iri=outside)
    for root, said in (
        (refused_code, "estimate type"),
        (outside_code, "was not checked"),
        (outside_method, "was not checked"),
    ):
        assert said in str(refusal(root))
        assert review_metadata(root).empty

    text = " ".join(review_metadata.__doc__.split())
    unlisted = text.split("What strict validation refuses and this does not list:")[1]
    assert "the ``term_iri`` of a code in a ``sosa:usedProcedure`` column" in unlisted
    assert (
        "a ``method_iri``, or the ``term_iri`` of such a code, in a vocabulary that is "
        "neither ``smn`` nor ``gcdfo``"
    ) in unlisted


def test_a_statistical_modifier_the_vocabulary_declares_must_be_one(method_package, monkeypatch):
    def with_modifier(iri):
        root = method_package()
        set_sdp_column(
            root, "recruits", table="stock_recruit", statistical_modifier_iri=iri, quiet=True
        )
        return root

    passes_silently(with_modifier(smn("MeanStatisticalModifier")))
    message = str(refusal(with_modifier(smn("EnumerationMethod")), require_iris=False))
    assert "StatisticalModifier" in message
    # smn is the recommended vocabulary, not the required one.
    other = with_modifier("https://example.org/statistics/mean")
    for require_iris in (False, True):
        assert "not checked" in warned(other, require_iris)

    # That leniency is for another vocabulary's term. One in smn's own namespace
    # that smn could not be asked about is not one that passed.
    invented = with_modifier(smn("NoSuchModifier"))
    assert "is absent" in str(refusal(invented))
    unreadable(monkeypatch)
    assert "could not be read" in warned(invented)
    assert "could not be read" in str(refusal(invented))
    assert "not checked" in warned(other, require_iris=True)


# --- the published vocabularies -----------------------------------------------


def test_the_nuseds_method_crosswalks_point_at_published_procedures(monkeypatch):
    """Opt-in, as this suite's other network tests are.

    Set ``METASALMONPY_RUN_VOCABULARY_TEST=1`` to run it. *The gate and the skip
    retire when* a pinned snapshot of smn and gcdfo with each term's types and its
    ``skos:broader`` ships: this then reads that. The term list of hub item B-462 has
    neither, so it does not retire them.
    """
    if not os.getenv("METASALMONPY_RUN_VOCABULARY_TEST", ""):
        pytest.skip(
            "Vocabulary network test disabled. Set METASALMONPY_RUN_VOCABULARY_TEST=1 to enable."
        )
    monkeypatch.setattr(vocabulary_graph, "_vocabulary_graph_caches", {"smn": {}, "gcdfo": {}})
    monkeypatch.setattr(
        vocabulary_graph, "fetch_salmon_ontology", ontology_fetch.fetch_salmon_ontology
    )
    reader = vocabulary_graph._VocabularyReader()
    for vocabulary in ("gcdfo", "smn"):
        error = reader.read(vocabulary).get("error")
        if error is not None:
            pytest.skip(f"w3id.org did not serve {vocabulary}: {error}")
    targets = [
        gcdfo(str(term).removeprefix("gcdfo:"))
        for crosswalk in (
            nuseds_enumeration_method_crosswalk(), nuseds_estimate_method_crosswalk(),
        )
        for term in crosswalk["ontology_term"].dropna()
    ]
    assert len(targets) == 46
    assert {vocabulary_graph._vocabulary_reach(iri, PROCEDURE, reader)[0] for iri in targets} == {
        "reached"
    }
