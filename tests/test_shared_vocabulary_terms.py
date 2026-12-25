"""The smn and gcdfo terms that validation knows without a network (hub item B-462).

The port of metasalmon's ``test-shared-vocabulary-terms.R`` (B-461).

``https://w3id.org/smn/<anything>`` and ``https://w3id.org/gcdfo/salmon#<anything>``
answer HTTP 200, so ``verify_sdp_semantic_iris()`` cannot tell a term from an
invented one, and until this item strict validation accepted both. The package now
ships a list (``data/shared-vocabulary-terms.csv``, with its manifest) and
``validate_salmon_datapackage()`` asks it.

What these tests hold:

1. The list is the one the manifest describes, and a changed copy is refused.
2. Which spellings are judged: an exact term passes, any other spelling of an smn or
   gcdfo term position is refused, and an IRI that is not a term position (an
   ontology document, a version, a path below the namespace) is not judged at all.
3. Validation refuses an invented term and passes the Fraser coho example, with
   every socket blocked.
4. Every file that ``verify_sdp_semantic_iris()`` reads an IRI from is asked about,
   and the message names the file, the row and the field.
5. A cell that a rule of hub item B-463 and the list both refuse is one issue, and it
   says what the list says.

metasalmon builds the list and tests the script that does.
``test_shared_vocabulary_terms_parity.py`` compares the two packages' copies.

*Retires when* the package stops shipping the list. The docstring of
``shared_vocabulary_terms.py`` says when that is.
"""

from __future__ import annotations

import csv
import hashlib
import importlib.util
import io
import json
import re
import shutil
import socket
import sys
import warnings
from pathlib import Path

import pandas as pd
import pytest
import requests

from metasalmonpy import (
    review_metadata,
    semantic_iri_verification,
    set_sdp_column,
    set_sdp_table,
    shared_vocabulary_terms,
    validate_salmon_datapackage,
    vocabulary_graph,
    write_sdp_sssom,
)
from metasalmonpy.semantic_iri_verification import _selected_iris
from metasalmonpy.shared_vocabulary_terms import (
    _read_shared_term_list,
    _shared_term_findings,
    _shared_term_list,
    _shared_term_problem,
)
from sdp_rule_packages import conforming_package, edit_csv, gcdfo, smn
from test_example_round_trip import _build_tiny_example_package

CHECKOUT = Path(__file__).resolve().parent.parent
MANIFEST_PATH = CHECKOUT / "data" / "shared-vocabulary-terms.json"
MANIFEST = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
TERMS_PATH = MANIFEST_PATH.parent / MANIFEST["terms_file"]

TABLE = "nuseds_fraser_coho"
LEDGER = "reviewed_semantic_selections.csv"
EVIDENCE = "metadata/semantic_vocabulary.csv"
INVENTED = smn("SpawnerAbundance")


def listed(vocabulary: str) -> str:
    """The text that names a list in a message: "smn 0.0.5"."""
    return f"{vocabulary} {MANIFEST['vocabularies'][vocabulary]['version']}"


def outcome(iri):
    return _shared_term_problem(iri)[0]


def detail(iri) -> str:
    return _shared_term_problem(iri)[1]


# --- the list -----------------------------------------------------------------


def test_the_shipped_list_is_the_one_its_manifest_describes():
    data = TERMS_PATH.read_bytes()
    assert hashlib.sha256(data).hexdigest() == MANIFEST["terms_sha256"]
    # LF only: a checkout that rewrote the line endings would change the hash.
    assert b"\r" not in data

    terms = list(csv.DictReader(io.StringIO(data.decode("utf-8"), newline="")))
    assert list(terms[0]) == ["iri", "label", "kind", "retired"]
    iris = [term["iri"] for term in terms]
    assert iris == sorted(set(iris), key=lambda iri: iri.encode("utf-8"))
    assert all(term["label"].strip() for term in terms)
    assert {term["retired"] for term in terms} == {"TRUE", "FALSE"}
    assert {term["kind"] for term in terms} <= {
        "class", "object_property", "datatype_property", "annotation_property",
        "concept_scheme", "concept",
    }

    assert list(MANIFEST["vocabularies"]) == ["smn", "gcdfo"]
    claimed = 0
    for vocabulary, described in MANIFEST["vocabularies"].items():
        namespace = described["namespace"]
        own = [term for term in terms if term["iri"].startswith(namespace)]
        names = [term["iri"][len(namespace):] for term in own]
        assert len(own) == described["terms"], vocabulary
        assert sum(term["retired"] == "TRUE" for term in own) == described["retired"]
        claimed += len(own)
        # One name after the namespace, and never one that the reader takes for
        # something else: a path, a version or an ontology document.
        assert all(re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]*", name) for name in names)
        documents = {iri.rsplit("/", 1)[-1] for iri in described["ontology_iris"]}
        assert not documents & set(names), vocabulary
        # Another letter case of a name is reported as a respelling of the term, so
        # two terms must never differ by case alone.
        assert len({name.lower() for name in names}) == len(names), vocabulary
        assert described["sources"][0]["role"] == "current"
    # Every row belongs to one of the two vocabularies.
    assert claimed == len(terms)


def test_the_reader_gives_each_vocabulary_its_version_and_its_terms():
    vocabularies = _shared_term_list()
    assert list(vocabularies) == ["smn", "gcdfo"]
    for name, vocabulary in vocabularies.items():
        described = MANIFEST["vocabularies"][name]
        assert vocabulary.version == described["version"]
        assert len(vocabulary.by_iri) == len(vocabulary.by_name) == described["terms"]
        assert sum(term.retired for term in vocabulary.by_iri.values()) == described["retired"]
    # POSITIVE CONTROLS for the tables below: terms that are known to be real.
    assert smn("Stock") in vocabularies["smn"].by_iri
    assert gcdfo("SpawnerAbundance") in vocabularies["gcdfo"].by_iri
    assert INVENTED not in vocabularies["smn"].by_iri


def test_a_terms_file_that_is_not_the_shipped_one_is_refused(tmp_path):
    manifest = Path(shutil.copy(MANIFEST_PATH, tmp_path))
    terms = Path(shutil.copy(TERMS_PATH, tmp_path))
    # POSITIVE CONTROL: the copy reads before it is changed.
    assert list(_read_shared_term_list(manifest)) == ["smn", "gcdfo"]

    data = terms.read_bytes()
    # One term invented, which is the edit the hash exists to refuse.
    added = data + f"{INVENTED},Spawner abundance,class,FALSE\n".encode()
    terms.write_bytes(added)
    with pytest.raises(RuntimeError, match="is not the one metasalmonpy shipped") as refused:
        _read_shared_term_list(manifest)
    assert MANIFEST["terms_sha256"] in str(refused.value)
    assert hashlib.sha256(added).hexdigest() in str(refused.value)
    assert "Install metasalmonpy again." in str(refused.value)

    # One byte changed and none added, and the line endings of another system.
    for changed in (data[:-3] + b"X" + data[-2:], data.replace(b"\n", b"\r\n")):
        terms.write_bytes(changed)
        with pytest.raises(RuntimeError, match="is not the one metasalmonpy shipped"):
            _read_shared_term_list(manifest)


def test_validation_stops_on_a_list_that_is_not_the_shipped_one(tmp_path, monkeypatch):
    # Not a warning: a package judged against a changed list is not judged.
    shutil.copy(MANIFEST_PATH, tmp_path)
    (tmp_path / TERMS_PATH.name).write_bytes(TERMS_PATH.read_bytes() + b"\n")
    package = example(tmp_path)
    monkeypatch.setattr(shared_vocabulary_terms, "_DATA_DIR", tmp_path)
    _shared_term_list.cache_clear()
    # The list is asked before a file is read: also for a package that selects no IRI,
    # and for one whose only IRIs are in a file that validation may leave unchecked.
    no_iris = metadata_without_iris(tmp_path / "no-iris")
    only_ledger = metadata_without_iris(tmp_path / "only-ledger")
    write_rows(only_ledger, LEDGER, iri=[smn("NoSuchTerm")], decision=["accepted"])
    try:
        with pytest.raises(RuntimeError, match="is not the one metasalmonpy shipped"):
            validate_salmon_datapackage(package)
        for root in (no_iris, only_ledger):
            with pytest.raises(RuntimeError, match="is not the one metasalmonpy shipped"):
                _shared_term_findings(root)
    finally:
        _shared_term_list.cache_clear()


# --- which spellings are judged -------------------------------------------------


def test_a_term_in_the_list_is_accepted_exactly_as_the_list_spells_it():
    for iri in (
        smn("Stock"),
        gcdfo("SpawnerAbundance"),
        gcdfo("ConservationUnit"),
        # Declared only in a module that the served file does not import.
        gcdfo("PacificFisheryManagementSubarea1-1"),
        smn("hasFeatureOfInterest"),
        # Space around a value is not part of it: every collector trims a cell.
        f"  {smn('Stock')} ",
    ):
        assert _shared_term_problem(iri) == (None, None), iri


STOCK, UNIT = smn("Stock"), gcdfo("ConservationUnit")


@pytest.mark.parametrize("spelling, exact", [
    # scheme, host and letter case
    ("http://w3id.org/smn/Stock", STOCK),
    ("https://www.w3id.org/smn/Stock", STOCK),
    ("HTTPS://W3ID.ORG/smn/Stock", STOCK),
    ("https://w3id.org:443/smn/Stock", STOCK),
    # One slash after the scheme, none, or three.
    ("https:/w3id.org/smn/Stock", STOCK),
    ("https:w3id.org/smn/Stock", STOCK),
    ("https:///w3id.org/smn/Stock", STOCK),
    ("http:/w3id.org/gcdfo/salmon#ConservationUnit", UNIT),
    # A user part, and a dot after the host: both are still w3id.org.
    ("https://user@w3id.org/smn/Stock", STOCK),
    ("https://user:secret@w3id.org/smn/Stock", STOCK),
    ("https://w3id.org./smn/Stock", STOCK),
    ("https://w3id.org/smn/stock", STOCK),
    ("https://w3id.org/SMN/Stock", STOCK),
    ("http://w3id.org/gcdfo/salmon#ConservationUnit", UNIT),
    ("https://w3id.org/gcdfo/Salmon#conservationunit", UNIT),
    # a trailing slash, a query, a fragment, a doubled slash
    ("https://w3id.org/smn/Stock/", STOCK),
    ("https://w3id.org/smn/Stock?x=1", STOCK),
    ("https://w3id.org/smn/Stock#a", STOCK),
    ("https://w3id.org/smn/Stock#", STOCK),
    ("https://w3id.org/smn//Stock", STOCK),
    ("https://w3id.org//smn/Stock", STOCK),
    ("https://w3id.org/gcdfo/salmon?v=2#ConservationUnit", UNIT),
    ("https://w3id.org/gcdfo/salmon#ConservationUnit?x=1", UNIT),
    ("https://w3id.org/gcdfo//salmon#ConservationUnit", UNIT),
    # percent-encoding, once and twice
    ("https://w3id.org/smn/St%6Fck", STOCK),
    ("https://w3id.org/smn/St%6fck", STOCK),
    ("https://w3id.org/smn%2FStock", STOCK),
    ("https://w3id.org/gcdfo/salmon%23ConservationUnit", UNIT),
    ("https://w3id.org/gcdfo/salmon%2523ConservationUnit", UNIT),
    # the other vocabulary's separator
    ("https://w3id.org/smn#Stock", STOCK),
    ("https://w3id.org/smn/#Stock", STOCK),
    ("https://w3id.org/gcdfo/salmon/ConservationUnit", UNIT),
    ("https://w3id.org/gcdfo/salmon/#ConservationUnit", UNIT),
    # gcdfo with ``salmon`` left out, which is the prefix expanded by hand.
    # https://w3id.org/gcdfo answers 200, so no request refuses these.
    ("https://w3id.org/gcdfo#ConservationUnit", UNIT),
    ("https://w3id.org/gcdfo/#ConservationUnit", UNIT),
    ("http://W3ID.org/GCDFO#conservationunit", UNIT),
    # a CURIE, which the package takes for an absolute IRI
    ("smn:Stock", STOCK),
    ("gcdfo:ConservationUnit", UNIT),
    ("SMN:stock", STOCK),
])
def test_another_spelling_of_a_real_term_is_refused_and_the_message_gives_the_iri(spelling, exact):
    vocabulary = "smn" if exact == STOCK else "gcdfo"
    assert _shared_term_problem(spelling) == (
        "respelled",
        "is not the exact IRI of a term in the list that metasalmonpy ships "
        f"({listed(vocabulary)}). Write it as {exact}.",
    )


@pytest.mark.parametrize("vocabulary, iri", [
    ("smn", iri) for iri in (
        INVENTED,
        "http://w3id.org/smn/NoSuchTerm",
        "smn:NoSuchTerm",
        # In a CURIE the text after the prefix is one name, so this is not a path below
        # the namespace.
        "smn:modules/07-controlled-vocabularies", "smn:0.0.5/Stock",
        "https://w3id.org/smn/./NoSuchTerm",
        "https://w3id.org/smn/NoSuchTerm/",
        "https://w3id.org/smn#NoSuchTerm",
        "https:/w3id.org/smn/NoSuchTerm",
        "https://user@w3id.org/smn/NoSuchTerm",
        "https://w3id.org./smn/NoSuchTerm",
        # A version with a fragment is not a version IRI.
        "https://w3id.org/smn/0.0.5#NoSuchTerm",
        # Only three numbers are a version. The site sends each of these where it
        # sends a term name, and answers 200.
        "https://w3id.org/smn/2024", "https://w3id.org/smn/v2",
        "https://w3id.org/smn/0.0", "https://w3id.org/smn/v0.0.5",
        # No term is a fragment of an ontology document. The site answers 200 for
        # this as it does for the document.
        "https://w3id.org/smn/research#NoSuchTerm",
        # Two IRIs in a field that holds one are one value, and it names no term.
        f"{smn('Stock')};{smn('NoSuchTerm')}",
        f"{smn('Stock')};{smn('Population')}",
        "https://w3id.org/smn/No Such",
        "https://w3id.org/smn/Stock.",
        "https://w3id.org/smn/%4EoSuchTerm",
    )
] + [
    ("gcdfo", iri) for iri in (
        gcdfo("NaturalSpawnerCount"),
        "gcdfo:NoSuchTerm",
        "https://w3id.org/gcdfo/salmon/0.0.9#NoSuchTerm",
        # A fragment is one name, so a slash in it is not a path below the namespace.
        "https://w3id.org/gcdfo/salmon#a/b",
        "https://w3id.org/gcdfo/salmon/NoSuchTerm",
        "https://w3id.org/gcdfo/salmon/shapes#NoSuchTerm",
        # ``salmon`` left out. A reader takes these for gcdfo terms, and
        # https://w3id.org/gcdfo answers 200 whatever the fragment is.
        "https://w3id.org/gcdfo#NoSuchTerm",
        "https://w3id.org/gcdfo/#NoSuchTerm",
        "https://w3id.org/gcdfo#SpawnerAbundence",
    )
])
def test_a_name_that_the_list_does_not_hold_is_refused_whatever_surrounds_it(vocabulary, iri):
    found, said = _shared_term_problem(iri)
    assert found == "unlisted"
    assert said.startswith(
        f"is not in the list of {vocabulary} terms that metasalmonpy ships "
        f"({listed(vocabulary)}). Correct the spelling, or choose a term with "
        "`find_terms()`. If the term is newer than the list, update metasalmonpy."
    )


def test_the_message_says_where_the_other_vocabulary_has_the_term():
    # A real name in the wrong vocabulary, which the semantic review guide showed.
    assert detail(INVENTED).endswith(
        f" gcdfo has a term of that name: {gcdfo('SpawnerAbundance')}."
    )
    assert "has a term of that name" not in detail(smn("NoSuchTerm"))
    # A name that the other vocabulary has only as a RETIRED term is not offered:
    # the reader would exchange one message for another.
    retired_there = "CensusByManualCountAtFixedSite"
    assert outcome(gcdfo(retired_there)) == "retired"
    assert outcome(smn(retired_there)) == "unlisted"
    assert "has a term of that name" not in detail(smn(retired_there))


@pytest.mark.parametrize("iri", [
    # The ontologies themselves, which ``vocabulary_iri`` may name.
    "https://w3id.org/smn", "https://w3id.org/smn/", "https://w3id.org/smn#",
    "https://w3id.org/gcdfo/salmon", "https://w3id.org/gcdfo/salmon#",
    "https://w3id.org/gcdfo/salmon/",
    # The address above gcdfo's ontology, with no name after it.
    "https://w3id.org/gcdfo", "https://w3id.org/gcdfo/", "https://w3id.org/gcdfo#",
    # Versions: three numbers.
    "https://w3id.org/smn/0.0.5", "https://w3id.org/smn/0.0.5/",
    "https://w3id.org/smn/0.0.5#", "https://w3id.org/gcdfo/salmon/0.0.9",
    # Paths below the namespace: profiles, modules, views, examples. They are not
    # terms of the shared vocabulary and they change on their own schedule.
    "https://w3id.org/smn/profile/hakai/SomeProfileTerm",
    "https://w3id.org/smn/profile/integration-harness/NoSuchTerm",
    "https://w3id.org/smn/modules/07-controlled-vocabularies",
    "https://w3id.org/smn/views/salmon-data-metamodel#Thing",
    "https://w3id.org/smn/example/fraser-stock-recruit",
    "https://w3id.org/gcdfo/salmon/views/wsp-composite-escapement",
    # Ontology documents that sit where a term name would.
    "https://w3id.org/smn/research", "https://w3id.org/smn/rda-case-study",
    "https://w3id.org/smn/research#", "https://w3id.org/gcdfo/salmon/shapes",
    # Other namespaces whose names start the same way.
    "https://w3id.org/smn-data-graph/Thing", "https://w3id.org/smnx/Stock",
    "https://w3id.org/gcdfo/salmonids#Stock", "https://w3id.org/salmon/Stock",
    "https://w3id.org/gcdfox#Stock",
    "urn:smn:intake:x", "https://example.org/smn/NoSuchTerm",
    # Other hosts: ``w3id.org`` here is a user part, or the end of another name.
    "https://w3id.org@example.org/smn/NoSuchTerm", "https://notw3id.org/smn/NoSuchTerm",
    "https://w3id.org.example.org/smn/NoSuchTerm",
    "https://example.org/?see=https://w3id.org/smn/NoSuchTerm",
    "http://rs.tdwg.org/dwc/terms/waterBody",
    # Other checks own these: a marker, free text, a blank.
    "REVIEW: https://w3id.org/smn/NoSuchTerm", "see smn:NoSuchTerm", "", None, float("nan"), pd.NA,
])
def test_an_iri_that_is_not_a_term_position_is_not_judged(iri):
    assert _shared_term_problem(iri) == (None, None)


@pytest.mark.parametrize("iri", [
    # KNOWN LIMITS, pinned so that a change to any of them is a decision. metasalmon
    # requested each address on 2026-12-24.
    #
    # A REQUEST REFUSES THESE. Each answered 404, so verify_sdp_semantic_iris()
    # reports it: a path below a real term, which is taken for a path below the
    # namespace; a path below gcdfo/ that is not gcdfo/salmon, which may be another
    # ontology; and a release that does not exist.
    "https://w3id.org/smn/Stock/extra", "https://w3id.org/gcdfo/NoSuchTerm",
    "https://w3id.org/smn/9.9.9",
    # NOTHING REFUSES THESE. Each answered 200. The paths below the namespace are not
    # the list's to judge, with or without a fragment; and a name that is written as a
    # query is dropped with the query, which leaves the ontology.
    "https://w3id.org/smn/modules/07-controlled-vocabularies#NoSuchTerm",
    "https://w3id.org/smn/?NoSuchTerm",
])
def test_the_known_limits_are_pinned(iri):
    assert _shared_term_problem(iri) == (None, None)


def test_only_the_26_letters_are_folded():
    # The verdicts must be metasalmon's, which lowers the 26 ASCII letters in every
    # locale. str.lower() maps the Kelvin sign to "k", so it would take the first IRI
    # for the term Stock, and it makes two characters of the dotted capital I, so a
    # place found in the lowered text would be another place in the text.
    assert "Stoc\u212a".lower() == "stock" and len("\u0130".lower()) == 2
    assert outcome(smn("Stoc\u212a")) == "unlisted"
    assert outcome("https://\u0130@w3id.org/smn/Stock") == "respelled"
    assert outcome("https://W3\u0130D.ORG/smn/NoSuchTerm") is None


def test_a_name_with_a_line_break_in_it_is_one_name():
    # A quoted CSV cell can hold one. "$" and "." of a regular expression treat it
    # specially, so the exact term must not be found in front of it.
    assert outcome(smn("Stock\nx")) == "unlisted"
    assert outcome(smn("0.0.5\nx")) == "unlisted"
    # At the end of a cell it is space around the value.
    assert outcome(smn("Stock\n")) is None


# --- retired terms --------------------------------------------------------------


def test_a_retired_term_is_reported_as_retired():
    retired = gcdfo("EscapementMeasurement")
    assert _shared_term_problem(retired) == (
        "retired",
        f"is a retired term: {listed('gcdfo')} has deprecated or removed it. "
        "Choose a current term with `find_terms()`.",
    )
    for iri in (
        # Renamed in smn 0.0.3, and one that only a commit between two releases
        # published: both were real, so both are retired and neither is "unlisted".
        smn("EscapementMeasurement"), smn("LowerBiologicalBenchmark"),
        gcdfo("CensusByManualCountAtFixedSite"),
        # Deprecated in the file that is served now.
        gcdfo("IntegratedStatusBinary"),
    ):
        assert outcome(iri) == "retired", iri


@pytest.mark.parametrize("spelling", [
    "gcdfo:Stock", "http://w3id.org/gcdfo/salmon#Stock", "https://w3id.org/gcdfo/salmon#stock",
])
def test_another_spelling_of_a_retired_term_says_that_the_term_is_retired(spelling):
    # "Write it as <the retired IRI>" would only move the reader to the retired
    # warning on the next run. It is still refused: it is not the IRI of any term.
    # Where the term is now is found by the name as the list spells it.
    assert _shared_term_problem(spelling) == (
        "respelled",
        f"is another spelling of {gcdfo('Stock')}, which is a retired term: "
        f"{listed('gcdfo')} has deprecated or removed it. Choose a current term with "
        f"`find_terms()`. smn has a term of that name: {smn('Stock')}.",
    )


def test_nothing_is_offered_where_both_vocabularies_retired_the_name():
    found, said = _shared_term_problem("smn:EscapementMeasurement")
    assert found == "respelled" and "which is a retired term" in said
    assert "has a term of that name" not in said
    assert "has a term of that name" not in detail(smn("EscapementMeasurement"))


# --- validation of a package ----------------------------------------------------


def example(directory: Path) -> Path:
    """The Fraser coho example that ships with this package."""
    return _build_tiny_example_package(directory / "fraser-coho")


@pytest.fixture
def coho(tmp_path):
    return example(tmp_path)


def validated(root, require_iris: bool):
    """The result or ``None``, the refusal's text or ``None``, and the warnings."""
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        try:
            result, error = validate_salmon_datapackage(root, require_iris=require_iris), None
        except ValueError as refused:
            result, error = None, str(refused)
    return result, error, [str(one.message) for one in caught]


class _SocketOpened(BaseException):
    """Not an ``Exception``, so nothing on the way can take it for an outage."""


@pytest.fixture
def no_sockets(monkeypatch):
    def opened(*_args, **_kwargs):
        raise _SocketOpened("validation opened a socket")

    monkeypatch.setattr(socket.socket, "connect", opened)
    monkeypatch.setattr(socket.socket, "connect_ex", opened)
    monkeypatch.setattr(socket, "create_connection", opened)
    monkeypatch.setattr(socket, "getaddrinfo", opened)


def test_validation_refuses_an_invented_term_and_passes_the_coho_example_with_no_request(
    tmp_path, no_sockets
):
    good, bad = example(tmp_path / "good"), example(tmp_path / "bad")
    # With the setter and not a CSV edit, so that datapackage.json stays in step and
    # the term is the only thing wrong with the package.
    set_sdp_column(bad, "WATERBODY", table=TABLE, term_iri=INVENTED, quiet=True)
    _shared_term_list.cache_clear()  # a cold read of the list, as in a new session

    # KNOWN GOOD. Every term of the example is in the list.
    for require_iris in (False, True):
        result, error, warned = validated(good, require_iris)
        assert error is None and warned == []
        assert result["semantic_validation"]["issues"].empty

    # KNOWN BAD, strict: refused, and the message says what, where, against which
    # list, and what to do.
    message = (
        "metadata/column_dictionary.csv row 4 (table_id=nuseds_fraser_coho, "
        f"column_name=WATERBODY) field term_iri: {INVENTED} is not in the list of smn "
        f"terms that metasalmonpy ships ({listed('smn')}). Correct the spelling, or "
        "choose a term with `find_terms()`. If the term is newer than the list, update "
        f"metasalmonpy. gcdfo has a term of that name: {gcdfo('SpawnerAbundance')}."
    )
    _, error, _ = validated(bad, True)
    assert error.splitlines()[:2] == [
        "Final validation failed with 1 unresolved review issue.", message
    ]
    assert "every smn or gcdfo IRI that names no term" in error

    # KNOWN BAD, default mode: one warning and one issue, and no refusal.
    result, error, warned = validated(bad, False)
    assert error is None
    assert len(warned) == 1 and "reported 1 semantic issue" in warned[0]
    assert "SpawnerAbundance is not in the list of smn terms" in warned[0]
    assert list(result["semantic_validation"]["issues"]["message"]) == [message]

    # POSITIVE CONTROL: the instrument hears a request that is made.
    with pytest.raises(_SocketOpened):
        requests.get("http://127.0.0.1:9/", timeout=0.25)


def test_another_spelling_is_refused_by_strict_validation_with_the_iri_to_write(coho):
    spelling = "http://w3id.org/smn/returnYear"
    set_sdp_column(coho, "ANALYSIS_YR", table=TABLE, term_iri=spelling, quiet=True)
    _, error, _ = validated(coho, True)
    assert f"field term_iri: {spelling} is not the exact IRI of a term in the list" in error
    assert "Write it as https://w3id.org/smn/returnYear." in error
    _, error, warned = validated(coho, False)
    assert error is None
    assert "Write it as https://w3id.org/smn/returnYear." in warned[0]


@pytest.mark.parametrize("spelling", [
    # Two spellings that passed strict validation AND answer 200, so that nothing
    # refused them: gcdfo with ``salmon`` left out, and one slash after the scheme.
    "https://w3id.org/gcdfo#SpawnerAbundence", "https:/w3id.org/smn/NoSuchTerm",
])
def test_a_misspelled_address_with_an_invented_name_is_refused(coho, spelling):
    set_sdp_column(coho, "WATERBODY", table=TABLE, term_iri=spelling, quiet=True)
    _, error, _ = validated(coho, True)
    assert f"field term_iri: {spelling} is not in the list of " in error
    assert "failed with 1 unresolved review issue" in error
    # review_metadata() lists what strict validation refuses.
    assert list(review_metadata(coho).rows["reason"]) == ["unlisted"]


def test_a_retired_term_is_a_warning_in_both_modes_and_never_a_refusal(coho):
    retired = gcdfo("EscapementMeasurement")
    set_sdp_table(coho, TABLE, observation_unit_iri=retired, quiet=True)
    for require_iris in (False, True):
        result, error, warned = validated(coho, require_iris)
        assert error is None
        assert len(warned) == 1
        assert re.search(
            r"metadata/tables\.csv row 1 \(table_id=nuseds_fraser_coho, file_name=\S+\) "
            rf"field observation_unit_iri: {re.escape(retired)} is a retired term",
            warned[0],
        )
        assert len(result["semantic_validation"]["issues"]) == 1
    # Strict validation does not refuse it, so review_metadata() does not list it.
    assert review_metadata(coho).empty


def write_rows(root: Path, relative: str, **columns) -> Path:
    target = root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(columns).to_csv(target, index=False, lineterminator="\n")
    return target


def metadata_without_iris(root: Path) -> Path:
    """The three metadata files that the collectors need, with no IRI in them."""
    write_rows(root, "metadata/dataset.csv", dataset_id=["x"])
    write_rows(root, "metadata/tables.csv", table_id=["x"])
    write_rows(root, "metadata/column_dictionary.csv", term_iri=[None])
    return root


def test_every_file_that_holds_a_selected_semantic_iri_is_asked_about_and_named(tmp_path):
    root = tmp_path / "package"

    def no_such(name):
        return smn("NoSuch" + name)

    write_rows(root, "metadata/dataset.csv", dataset_id=["term-test"],
               protocol_iri=[no_such("DatasetProtocol")])
    write_rows(root, "metadata/tables.csv", dataset_id=["term-test"], table_id=["observations"],
               # A real term beside the bad one: only the bad one is reported.
               observation_unit_iri=[smn("Observation")],
               method_iri=[gcdfo("NoSuchTableMethod")])
    write_rows(root, "metadata/column_dictionary.csv", dataset_id=["term-test"],
               table_id=["observations"], column_name=["value"],
               term_iri=[gcdfo("SpawnerAbundance")],
               # A list field: the second item is the bad one.
               constraint_iri=[f"{smn('Stock')}; {no_such('Constraint')}"])
    write_rows(root, "metadata/codes.csv", dataset_id=["term-test"], table_id=["observations"],
               column_name=["value"], code_value=["a"], term_iri=[gcdfo("NoSuchCode")],
               # The ontology itself is a legitimate vocabulary_iri.
               vocabulary_iri=["https://w3id.org/gcdfo/salmon"])
    write_rows(root, "metadata/methods.csv", method_iri=[no_such("Method")])
    write_rows(root, "metadata/semantic/measurement-decompositions.csv",
               component_iri=[no_such("Component")])
    write_rows(root, "metadata/structure/observation_components.csv",
               component_relation_iri=[no_such("Relation")])
    write_rows(root, "metadata/semantic_vocabulary.csv", iri=[no_such("VocabularyTerm")],
               source_url=[no_such("SourceDocument")])
    write_rows(root, "reviewed_semantic_selections.csv",
               iri=[no_such("Rejected"), no_such("Accepted")], decision=["rejected", "accepted"])
    # Candidates are not selections.
    write_rows(root, "semantic_suggestions.csv", iri=[no_such("Candidate")])

    def mapping(subject, modifier, target):
        return "\t".join([f"https://example.org/subject/{subject}", "skos:closeMatch", modifier,
                          target, "semapv:ManualMappingCuration"])

    def mapping_set(name, *mappings):
        source = root / f"{name}.sssom.tsv"
        source.write_text("\n".join([
            "# sssom_version: 1.1", f"# mapping_set_id: https://example.org/mappings/{name}",
            "# mapping_set_version: v0", "# license: https://creativecommons.org/licenses/by/4.0/",
            "# subject_source: https://example.org/subject/", "# subject_source_version: v0",
            "# object_source: https://w3id.org/smn/", "# object_source_version: v0",
            "# curie_map:", "#   smn: https://w3id.org/smn/",
            "\t".join(["subject_id", "predicate_id", "predicate_modifier", "object_id",
                       "mapping_justification"]),
            *mappings,
        ]) + "\n", encoding="utf-8")
        return source

    write_sdp_sssom(root, [
        mapping_set(
            "term-test-1",
            # A rejected candidate, and a CURIE, which is SSSOM's own notation.
            mapping("S-0001", "Not", no_such("Negated")),
            mapping("S-0002", "", no_such("Mapped")),
            mapping("S-0003", "", "smn:NoSuchCurie"),
        ),
        # Every set that the manifest names is read, and not only the first.
        mapping_set("term-test-2", mapping("S-0001", "", no_such("MappedInTheSecondSet"))),
    ])
    first_set, second_set = [entry["path"] for entry in json.loads(
        (root / "metadata/semantic/mapping-sets.json").read_text(encoding="utf-8")
    )["mapping_sets"]]

    findings = _shared_term_findings(root)
    # In this order, which is metasalmon's.
    expected = [
        f"metadata/dataset.csv row 1 (dataset_id=term-test) field protocol_iri: {no_such('DatasetProtocol')}",
        f"metadata/tables.csv row 1 (table_id=observations) field method_iri: {gcdfo('NoSuchTableMethod')}",
        "metadata/column_dictionary.csv row 1 (table_id=observations, column_name=value) "
        f"field constraint_iri: {no_such('Constraint')}",
        "metadata/codes.csv row 1 (table_id=observations, column_name=value, code_value=a) "
        f"field term_iri: {gcdfo('NoSuchCode')}",
        f"metadata/methods.csv row 1 field method_iri: {no_such('Method')}",
        f"metadata/semantic/measurement-decompositions.csv row 1 field component_iri: {no_such('Component')}",
        "metadata/structure/observation_components.csv row 1 field component_relation_iri: "
        + no_such("Relation"),
        f"metadata/semantic_vocabulary.csv row 1 field iri: {no_such('VocabularyTerm')}",
        # The number of a row counts the rows that select nothing.
        f"{first_set} row 2 field object_id: {no_such('Mapped')}",
        f"{second_set} row 1 field object_id: {no_such('MappedInTheSecondSet')}",
        f"reviewed_semantic_selections.csv row 2 field iri: {no_such('Accepted')}",
    ]
    assert [one["message"].split(" is not in the list of ")[0] for one in findings] == expected
    assert {(one["outcome"], one["level"]) for one in findings} == {("unlisted", "strict")}

    # The same package through the collector that verify_sdp_semantic_iris() reads:
    # every IRI reported above is one that it selects, so the two checks agree about
    # what a package selects.
    selected = _selected_iris(root)
    assert {one.rsplit(": ", 1)[-1] for one in expected} <= set(selected)
    assert not [iri for iri in selected if re.search(
        "Rejected|Negated|Candidate|SourceDocument|NoSuchCurie", iri)]


@pytest.mark.parametrize("space", ["\u00a0", "\f", "\v"])
def test_the_collectors_trim_only_what_readr_trims(tmp_path, space):
    # str.strip() removes each of these and readr removes none. So the value is not the
    # IRI of the term, and it reaches both checks as the cell holds it.
    root = metadata_without_iris(tmp_path)
    write_rows(root, "metadata/column_dictionary.csv",
               table_id=["x", "x"], column_name=["plain", "odd"],
               constraint_iri=[f" {smn('Stock')} ;\t{smn('Stock')}\n", f"{smn('Stock')}{space}"])
    (found,) = _shared_term_findings(root)
    assert found["message"].startswith(
        "metadata/column_dictionary.csv row 2 (table_id=x, column_name=odd) field "
        f"constraint_iri: {smn('Stock')}{space} is not in the list of smn terms"
    )
    assert _selected_iris(root) == [smn("Stock"), f"{smn('Stock')}{space}"]


def test_the_term_findings_follow_the_unresolved_markers(coho):
    # In metasalmon's order: a REVIEW: marker is what the author still has to decide.
    set_sdp_column(coho, "WATERBODY", table=TABLE, term_iri=INVENTED, quiet=True)
    set_sdp_table(coho, TABLE, observation_unit_iri=f"REVIEW:{smn('Stock')}", quiet=True)
    result, _, _ = validated(coho, False)
    marker, term = result["semantic_validation"]["issues"]["message"]
    assert "REVIEW-prefixed" in marker and "observation_unit_iri" in marker
    assert f"field term_iri: {INVENTED} is not in the list" in term


def test_a_package_with_no_metadata_csvs_is_judged_from_its_descriptor(coho):
    # metadata/ is the canonical form, and a package can have only datapackage.json.
    set_sdp_column(coho, "WATERBODY", table=TABLE, term_iri=INVENTED, quiet=True)
    shutil.rmtree(coho / "metadata")
    result, _, _ = validated(coho, False)
    messages = list(result["semantic_validation"]["issues"]["message"])
    assert [one for one in messages if f"field term_iri: {INVENTED} is not in the list" in one]


def test_a_ledger_in_another_form_is_reported_as_not_checked_and_is_never_a_refusal(coho):
    # The specification's own mixed-grain example writes these column names.
    write_rows(coho, "reviewed_semantic_selections.csv",
               selected_iri=[smn("NoSuchTerm")], review_status=["accepted"])
    for require_iris in (False, True):
        _, error, warned = validated(coho, require_iris)
        assert error is None
        assert len(warned) == 1
        assert (
            "The reviewed semantic selections were not checked against the smn and gcdfo term "
            "lists: Reviewed semantic selections need decision and iri in " in warned[0]
        )
    # The dereference report keeps its own behaviour for the same file: it stops.
    with pytest.raises(ValueError, match="Reviewed semantic selections need"):
        _selected_iris(coho)

    # In the form the collector reads, an accepted row is judged and a rejected row
    # is not.
    write_rows(coho, "reviewed_semantic_selections.csv",
               table_id=[TABLE, TABLE], column_name=["WATERBODY", "SPECIES"],
               iri=[smn("NoSuchRejected"), smn("NoSuchAccepted")],
               decision=["rejected", "accepted"])
    _, error, _ = validated(coho, True)
    assert (
        f"reviewed_semantic_selections.csv row 2 (table_id={TABLE}, column_name=SPECIES) "
        f"field iri: {smn('NoSuchAccepted')} is not in the list of smn terms" in error
    )
    assert "NoSuchRejected" not in error
    assert "failed with 1 unresolved review issue" in error


def test_a_ledger_that_a_sidecar_selects_is_reported_as_not_checked_without_pyyaml(
    coho, monkeypatch
):
    # Which ledger an EML mapping sidecar names is read with PyYAML, which is in the
    # [eml] extra. Validation is on the core path, so it says that the ledger was not
    # read, and goes on.
    (coho / "metadata" / "eml-mapping.yml").write_text(
        "semantic_review:\n  path: reviewed_semantic_selections.csv\n", encoding="utf-8"
    )
    write_rows(coho, "reviewed_semantic_selections.csv",
               iri=[smn("NoSuchTerm")], decision=["accepted"])
    monkeypatch.setitem(sys.modules, "yaml", None)
    _, error, warned = validated(coho, True)
    assert error is None
    assert len(warned) == 1
    assert "The reviewed semantic selections were not checked" in warned[0]
    assert "Install metasalmonpy[eml]" in warned[0]

    # Neither is passed over: a sidecar that names a ledger the package does not have,
    # which is an error to report with PyYAML, and a ledger that the sidecar does not
    # name, which is read with PyYAML.
    ledger, sidecar = coho / LEDGER, coho / "metadata" / "eml-mapping.yml"
    ledger.rename(coho / "elsewhere.csv")
    assert "Install metasalmonpy[eml]" in validated(coho, True)[2][0]
    (coho / "elsewhere.csv").rename(ledger)
    sidecar.write_text("title: Coho\n", encoding="utf-8")
    assert "Install metasalmonpy[eml]" in validated(coho, True)[2][0]


def test_a_sidecar_in_a_package_with_no_ledger_needs_no_pyyaml(coho, monkeypatch):
    # Every package with an EML sidecar got the warning of the test above in a core
    # install, although there was no ledger to check.
    (coho / "metadata" / "eml-mapping.yml").write_text("title: Coho\n", encoding="utf-8")
    expected = _selected_iris(coho) if importlib.util.find_spec("yaml") else None
    monkeypatch.setitem(sys.modules, "yaml", None)
    for require_iris in (False, True):
        _, error, warned = validated(coho, require_iris)
        assert error is None and warned == []
    assert expected in (None, _selected_iris(coho))


def test_an_evidence_file_that_cannot_be_read_is_reported_as_not_checked(coho):
    # Nothing else in validation reads metadata/semantic_vocabulary.csv, so a package
    # with one that Python cannot read passed before this item. It still does, and
    # the warning names the file.
    evidence = write_rows(coho, "metadata/semantic_vocabulary.csv",
                          iri=[smn("NoSuchTerm")], label=["Invented"])
    # POSITIVE CONTROL: the file is judged when it can be read.
    _, error, _ = validated(coho, True)
    assert (
        f"metadata/semantic_vocabulary.csv row 1 field iri: {smn('NoSuchTerm')} is not in the list"
        in error
    )

    # As a file saved in Windows-1252 has it, in the IRI itself. The two tests below have
    # the byte in another column, which hides no IRI.
    evidence.write_bytes("iri,label\nhttps://example.org/café,Coffee\n".encode("cp1252"))
    for require_iris in (False, True):
        _, error, warned = validated(coho, require_iris)
        assert error is None
        assert len(warned) == 1
        assert (
            "metadata/semantic_vocabulary.csv was not checked against the smn and gcdfo term lists: "
            in warned[0]
        )
    # The other sources are still judged.
    set_sdp_column(coho, "WATERBODY", table=TABLE, term_iri=smn("NoSuchTerm"), quiet=True)
    assert "NoSuchTerm is not in the list" in validated(coho, True)[1]
    # The dereference report keeps its own behaviour for the same file: it stops.
    with pytest.raises(UnicodeDecodeError):
        _selected_iris(coho)


# Nothing else in validation reads these two files. So a row that the reader moves or
# leaves out is an invented term that passes strict validation.


@pytest.mark.parametrize("before", ["", f"{TABLE},SPECIES,{smn('Stock')},accepted,fine\n"])
@pytest.mark.parametrize("reason", ["fits well, reviewed", "fits well,", "a, b, c"])
def test_a_ledger_row_with_a_comma_too_many_is_judged(coho, before, reason):
    # pandas takes the first column for an index when the FIRST row is the long one, and
    # moves every value one column left. It stops at a long row further down. readr
    # reads the row in both places.
    (coho / LEDGER).write_text(
        "table_id,column_name,iri,decision,decision_reason\n" + before
        + f"{TABLE},WATERBODY,{smn('NoSuchTerm')},accepted,{reason}\n", encoding="utf-8"
    )
    row = 2 if before else 1
    message = (
        f"{LEDGER} row {row} (table_id={TABLE}, column_name=WATERBODY) field iri: "
        f"{smn('NoSuchTerm')} is not in the list of smn terms"
    )
    _, error, warned = validated(coho, True)
    assert message in error and "failed with 1 unresolved review issue" in error
    # The rest of the row is not read, and the reader learns which line it is.
    assert len(warned) == 1 and f"{LEDGER} has more fields than its header in line {row + 1}." in warned[0]
    assert message in validated(coho, False)[2][-1]


def test_a_comma_that_moves_the_iri_is_reported(coho):
    # The comma is in front of the IRI, so the row selects nothing in either package.
    # Without the warning nothing would say so.
    (coho / LEDGER).write_text(
        "column_name,reason,iri,decision\n"
        f"SPECIES,fine,{smn('Stock')},accepted\n\n"
        f"WATERBODY,fits well, reviewed,{smn('NoSuchTerm')},accepted\n", encoding="utf-8"
    )
    _, error, warned = validated(coho, True)
    assert error is None
    assert len(warned) == 1 and "has more fields than its header in line 4." in warned[0]


@pytest.mark.parametrize("text", [
    # A blank line first, and one between two rows.
    f"\niri,decision,reason\n\n{smn('NoSuchTerm')},accepted,fine\n",
    # A byte-order mark in front of a quoted header, and a space in front of a quoted value.
    f'\ufeff"reason, or why",iri,decision\n "fits well, reviewed",{smn("NoSuchTerm")},accepted\n',
])
def test_a_row_of_the_right_length_gives_no_warning(coho, text):
    (coho / LEDGER).write_text(text, encoding="utf-8")
    _, error, warned = validated(coho, True)
    assert f"{LEDGER} row 1 field iri: {smn('NoSuchTerm')} is not in the list" in error
    assert warned == []


def test_the_evidence_file_with_a_comma_too_many_is_judged(coho):
    (coho / EVIDENCE).write_text(f"iri,label\n{smn('NoSuchTerm')},x,\n", encoding="utf-8")
    _, error, warned = validated(coho, True)
    assert f"{EVIDENCE} row 1 field iri: {smn('NoSuchTerm')} is not in the list" in error
    assert len(warned) == 1 and "has more fields than its header in line 2." in warned[0]


def test_a_byte_that_is_not_utf_8_hides_no_iri_in_another_column(coho):
    # A spreadsheet can save a CSV as Windows-1252, and a reason or a label can hold an
    # accent. readr reads the IRI beside it.
    (coho / LEDGER).write_bytes((
        "table_id,column_name,iri,decision,decision_reason\r\n"
        f"{TABLE},WATERBODY,{smn('NoSuchTerm')},accepted,Rivière Nass – ok\r\n"
    ).encode("cp1252"))
    (coho / EVIDENCE).write_bytes(
        f"iri,étiquette\r\n{smn('NoSuchLabel')},Rivière\r\n".encode("cp1252"))
    _, error, warned = validated(coho, True)
    assert (
        f"{LEDGER} row 1 (table_id={TABLE}, column_name=WATERBODY) field iri: "
        f"{smn('NoSuchTerm')} is not in the list" in error
    )
    assert f"{EVIDENCE} row 1 field iri: {smn('NoSuchLabel')} is not in the list" in error
    assert warned == []
    # The dereference report reads the same cells.
    assert {smn("NoSuchTerm"), smn("NoSuchLabel")} <= set(_selected_iris(coho))


@pytest.mark.parametrize("text, refused, said", [
    # An extra field is not read here, and readr joins it to the last column. There, the
    # first decision is "accepted,", which selects nothing, and the second IRI is
    # "<Stock>,", which names no term.
    (f"iri,decision\n{smn('NoSuchTerm')},accepted,\n", " row 1 field iri: ", "line 2"),
    (f"decision,iri\naccepted,{smn('Stock')},\n", None, "line 2"),
    # A row whose name is not UTF-8 is refused, with a mark in place of the byte.
    # metasalmon stops on the name and reports the ledger as not checked.
    (f"table_id,column_name,iri,decision\n{TABLE},année,{smn('NoSuchTerm')},accepted\n",
     f"row 1 (table_id={TABLE}, column_name=ann\ufffde) field iri: ", None),
    # A quote that is never closed stops pandas. readr takes the rest of the file for one
    # cell, so it still has the IRI.
    (f"iri,decision,reason\n{smn('NoSuchTerm')},accepted,\"fits\n", None, "were not checked"),
])
def test_a_ledger_that_readr_reads_in_another_way(coho, text, refused, said):
    # PARITY.md row 69, (b) to (d).
    (coho / LEDGER).write_bytes(text.encode("cp1252"))
    _, error, warned = validated(coho, True)
    if refused is None:
        assert error is None
    else:
        assert f"{refused}{smn('NoSuchTerm')} is not in the list" in error
    assert len(warned) == (said is not None) and all(said in one for one in warned)


@pytest.mark.parametrize("data", [
    f"iri,decision\n{smn('Stöck')},accepted\n".encode("cp1252"),
    f"iri,decision\n{smn('NoSuchTerm')},accepted\n".encode("utf-16"),
])
def test_a_file_whose_iris_are_not_utf_8_is_reported_as_not_checked(coho, data):
    for relative in (LEDGER, EVIDENCE):
        (coho / relative).write_bytes(data)
        _, error, warned = validated(coho, True)
        assert error is None
        assert len(warned) == 1 and "not checked against the smn and gcdfo term lists" in warned[0]
        assert "'utf-8' codec can't decode byte" in warned[0]
        with pytest.raises(UnicodeDecodeError):
            _selected_iris(coho)
        (coho / relative).unlink()


@pytest.mark.parametrize("decision", ["rejected", "", "Accepted"])
def test_a_byte_that_is_not_utf_8_in_an_iri_nobody_accepted_stops_nothing(coho, decision):
    # Hub item B-523. Only the accepted rows select an IRI, so the accepted row is still
    # judged, and the dereference report still reads the package.
    (coho / LEDGER).write_bytes((
        f"table_id,column_name,iri,decision\n{TABLE},WATERBODY,{smn('NoSuchTerm')},accepted\n"
        f"{TABLE},SPECIES,{smn('Stöck')},{decision}\n"
    ).encode("cp1252"))
    _, error, warned = validated(coho, True)
    assert (
        f"{LEDGER} row 1 (table_id={TABLE}, column_name=WATERBODY) field iri: "
        f"{smn('NoSuchTerm')} is not in the list" in error
    )
    assert warned == []
    selected = _selected_iris(coho)
    assert smn("NoSuchTerm") in selected and not [iri for iri in selected if "\ufffd" in iri]


def test_a_secret_in_the_reason_a_file_was_not_checked_is_redacted(tmp_path, monkeypatch):
    def fail(_root):
        raise RuntimeError("could not read it; Authorization: Bearer test-credential")

    root = metadata_without_iris(tmp_path)
    monkeypatch.setattr(shared_vocabulary_terms, "_ledger_iri_cells", fail)
    (found,) = _shared_term_findings(root)
    assert found["outcome"] == "unread" and found["level"] == "warning"
    assert "test-credential" not in found["message"] and "[REDACTED]" in found["message"]


# --- cells that the published vocabulary decides as well --------------------------


def no_route(vocabulary):
    raise RuntimeError("no route to host")


def test_a_cell_that_the_vocabulary_and_the_list_both_refuse_is_one_issue(coho, monkeypatch):
    # A table's method is held to the published vocabulary (hub item B-463). The suite
    # reads extracts that do not declare the invented term, so that rule reports the
    # cell as absent, in both modes. That message alone has no list version and no
    # advice, so it ends with what the list says.
    invented = smn("NoSuchMethod")
    set_sdp_table(coho, TABLE, method_iri=invented, quiet=True)
    cell = f"field method_iri: {invented}"
    said = (
        f"{cell} is absent: the smn vocabulary was read and does not declare it. It is not in "
        f"the list of smn terms that metasalmonpy ships ({listed('smn')}). Correct the "
        "spelling, or choose a term with `find_terms()`."
    )
    _, strict, _ = validated(coho, True)
    assert said in strict and "failed with 1 unresolved review issue" in strict
    assert strict.count(cell) == 1
    # The vocabulary was read and does not declare the term, so the term is not one
    # that is newer than the list.
    assert "newer than the list" not in strict
    _, default, warned = validated(coho, False)
    assert "1 metadata value breaks an SDP rule" in default and said in default
    assert warned == []

    # Without a network the rule cannot decide, and the list still can: the two
    # messages say different things, and both are given.
    monkeypatch.setattr(vocabulary_graph, "_vocabulary_graph", no_route)
    _, error, _ = validated(coho, True)
    assert f"{cell} was not checked" in error
    assert f"{cell} is not in the list of smn terms" in error
    assert "If the term is newer than the list, update metasalmonpy." in error
    assert "failed with 2 unresolved review issues" in error


def test_another_spelling_there_is_one_issue_with_the_iri_to_write(coho):
    # The vocabulary says only that it does not declare the IRI as written.
    spelling = "http://w3id.org/gcdfo/salmon#AreaUnderTheCurve"
    set_sdp_table(coho, TABLE, method_iri=spelling, quiet=True)
    _, error, _ = validated(coho, True)
    assert (
        f"field method_iri: {spelling} is absent: the gcdfo vocabulary was read and does not "
        "declare it. It is not the exact IRI of a term in the list that metasalmonpy ships "
        f"({listed('gcdfo')}). Write it as {gcdfo('AreaUnderTheCurve')}." in error
    )
    assert "failed with 1 unresolved review issue" in error


def test_a_retired_term_there_is_refused_and_the_message_says_retired(coho):
    # A retired term is a warning everywhere else. The published vocabulary no longer
    # declares a term that was removed, and refuses it in both modes. The reader must
    # still learn that the term was real once.
    retired = gcdfo("CensusByManualCountAtFixedSite")
    set_sdp_table(coho, TABLE, method_iri=retired, quiet=True)
    said = (
        f"field method_iri: {retired} is absent: the gcdfo vocabulary was read and does not "
        f"declare it. It is a retired term: {listed('gcdfo')} has deprecated or removed it. "
        "Choose a current term with `find_terms()`."
    )
    _, strict, warned = validated(coho, True)
    assert said in strict and "failed with 1 unresolved review issue" in strict
    # One issue: the retired warning is not given beside the refusal.
    assert warned == []
    _, default, warned = validated(coho, False)
    assert "1 metadata value breaks an SDP rule" in default and said in default
    assert warned == []


def test_a_code_term_that_both_refuse_is_one_issue_named_by_its_row_in_the_file(tmp_path):
    # The rule for the codes of a procedure column looked at a part of codes.csv and
    # numbered the rows of the part. The list numbers the rows of the file. With a code
    # of another column first in the file the two named one cell by two rows, and it
    # was two issues.
    root = conforming_package(tmp_path)
    assert validated(root, True)[1] is None  # POSITIVE CONTROL
    invented = smn("NoSuchMethod")

    def change(rows):
        for row in rows:
            if row["code_value"] == "expanded_count":
                row["term_iri"] = invented
        # A code of a column that nothing binds as a procedure. Its term is a real one
        # that is not a procedure, and the rule must not judge it.
        other = dict(rows[0], column_name="stock_id", code_value="fraser", code_label="fraser",
                     code_description="Fraser stock", term_iri=smn("Stock"))
        return [other, *rows]

    edit_csv(root, "metadata/codes.csv", change)
    _, error, _ = validated(root, True)
    assert "failed with 1 unresolved review issue" in error
    assert (
        "metadata/codes.csv row 3 (table_id=stock_recruit, column_name=estimate_method, "
        f"code_value=expanded_count) field term_iri: {invented} is absent: the smn vocabulary was "
        "read and does not declare it. It is not in the list of smn terms that metasalmonpy ships "
        f"({listed('smn')})." in error
    )
    assert error.count(invented) == 1
    assert "code_value=fraser" not in error


def test_a_row_is_named_only_where_a_finding_reports_its_cell(tmp_path, monkeypatch):
    # The collectors return each IRI with a function that names its row, and do not
    # call it. A package with nothing wrong pays for no name, and neither does the
    # dereference report.
    named = []
    name_row = semantic_iri_verification._validation_row_context
    monkeypatch.setattr(
        semantic_iri_verification, "_validation_row_context",
        lambda *args: named.append(args[1]) or name_row(*args),
    )
    good, bad = example(tmp_path / "good"), example(tmp_path / "bad")
    assert len(_selected_iris(good)) > 5
    assert _shared_term_findings(good) == [] and named == []

    # POSITIVE CONTROL: the count hears a name, once for the one cell reported.
    set_sdp_column(bad, "WATERBODY", table=TABLE, term_iri=smn("NoSuchTerm"), quiet=True)
    (found,) = _shared_term_findings(bad)
    assert f"(table_id={TABLE}, column_name=WATERBODY) field term_iri" in found["message"]
    assert named == [3]


# --- what the package itself shows a reader ---------------------------------------


def test_the_documentation_names_only_terms_that_are_in_the_list():
    # Until this item the semantic review guide showed
    # https://w3id.org/smn/SpawnerAbundance, which no release of smn has held. A term
    # in an example is copied into packages, so every full smn or gcdfo IRI in the text
    # a user reads must be one that validation accepts. CHANGELOG.md is left out: an
    # entry is the record of a release and may name a term as it was then.
    files = [
        CHECKOUT / "README.md",
        *sorted(CHECKOUT.glob("*.qmd")),
        *sorted((CHECKOUT / "guides").glob("*.qmd")),
        *sorted(CHECKOUT.glob("*.py")),
        *(path for path in sorted((CHECKOUT / "data").glob("*"))
          if path.suffix in {".csv", ".md"} and path != TERMS_PATH),
    ]
    pattern = re.compile(
        r"https?://w3id[.]org/(?:smn|gcdfo/salmon)[/#][A-Za-z0-9._~/#%-]*[A-Za-z0-9_]"
    )
    cited = [
        (path.name, iri)
        for path in files
        for iri in pattern.findall(path.read_text(encoding="utf-8"))
    ]
    # POSITIVE CONTROL: the scan reads the guide's example.
    assert ("semantic-review.qmd", gcdfo("SpawnerAbundance")) in cited
    assert len(cited) > 20

    wrong = {(name, iri, outcome(iri)) for name, iri in cited if outcome(iri)}
    # One address in the package's own code is the start of other addresses and not a
    # term a reader copies: term_search_smn.py joins a module's name to it.
    # RETIRES WHEN term_search_smn.py stops building the module addresses from it.
    assert wrong == {("term_search_smn.py", "https://w3id.org/smn/modules", "unlisted")}
