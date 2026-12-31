"""The smn and gcdfo terms that metasalmonpy knows without a network (hub item B-462).

Mirrors metasalmon's ``R/shared-vocabulary-terms.R`` (B-461), which has the
reasons in full.

**Why a list.** ``https://w3id.org/smn/<anything>`` and
``https://w3id.org/gcdfo/salmon#<anything>`` answer HTTP 200, because each site
serves the whole ontology for any name. So ``verify_sdp_semantic_iris()``, which
asks only whether an address answers, cannot tell a term from an invented one.
Validation asks this list instead, and makes no request to do it.

**What is shipped.** ``data/shared-vocabulary-terms.csv`` has one row for each
term: its IRI, its label, its kind and whether it is retired.
``data/shared-vocabulary-terms.json`` names each vocabulary's version, its source
files, and the SHA-256 of the CSV. Both are metasalmon's files, byte for byte.
metasalmon's ``scripts/build-shared-vocabulary-terms.py`` builds them, and this
repository has no builder. To take a new list, copy both files.
``tests/test_shared_vocabulary_terms_parity.py`` compares the copies.

**What the list does not answer:** whether a term is the right kind of thing for
the field that names it. It has no ``rdf:type`` and no ``skos:broader``, so the
rules that ask whether a method reaches a ``sosa:Procedure`` still read the
published vocabulary (``vocabulary_graph.py``).

**A list goes out of date.** Strict validation refuses a term that a vocabulary
gained after the list was built, until metasalmonpy ships a new list. The message
says so. ``find_terms()`` reads both vocabularies from addresses that serve a main
branch and not a release, so it can offer such a term before validation knows it.

*Retires when* both sites answer 404 for a name that the vocabulary does not
declare. Validation can then ask them.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import string
from functools import lru_cache
from pathlib import Path
from typing import Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple, Union

from .metadata import READR_TRIM_CHARS
from .sdp_rule_checks import _rule_finding
from .semantic_iri_verification import (
    _IriCell,
    _ledger_iri_cells,
    _metadata_iri_cells,
    _sssom_iri_cells,
    _vocabulary_iri_cells,
)
from .sssom import _BUILTIN_PREFIXES, _ShortName
from .text_safety import redact_secrets

_DATA_DIR = Path(__file__).resolve().parent / "data"


# ---------------------------------------------------------------------------
# Reading the list
# ---------------------------------------------------------------------------


class _Term(NamedTuple):
    iri: str
    name: str
    retired: bool


class _VocabularyTerms:
    """One vocabulary of the list.

    ``namespace`` is the address that its terms begin with. ``by_name`` finds a term by
    its name without regard to letter case; no two terms of a vocabulary differ by case
    alone. ``ontologies`` are the names of the ontology documents that sit where a term
    name would.
    """

    def __init__(
        self, version: str, namespace: str, terms: Sequence[_Term], ontologies: Sequence[str]
    ) -> None:
        self.version = version
        self.namespace = namespace
        self.ontologies = frozenset(ontologies)
        self.by_iri: Dict[str, _Term] = {term.iri: term for term in terms}
        self.by_name: Dict[str, _Term] = {_ascii_lower(term.name): term for term in terms}
        self.current: Dict[str, _Term] = {
            term.name: term for term in terms if not term.retired
        }


@lru_cache(maxsize=None)
def _shared_term_list() -> Dict[str, _VocabularyTerms]:
    """The shipped list, read once in a process."""
    return _read_shared_term_list(_DATA_DIR / "shared-vocabulary-terms.json")


def _read_shared_term_list(manifest_path: Path) -> Dict[str, _VocabularyTerms]:
    """The list that a manifest describes.

    The hash is checked on every read, and not only by a test, because the list
    decides what strict validation refuses. A terms file with a row added would
    pass an invented term, one with a row lost would refuse a real one, and
    neither would say why. A file that differs is not repaired or read in part.
    """
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    path = manifest_path.parent / manifest["terms_file"]
    data = path.read_bytes()
    found = hashlib.sha256(data).hexdigest()
    if found != manifest["terms_sha256"]:
        raise RuntimeError(
            f"The list of smn and gcdfo terms at {path} is not the one metasalmonpy "
            f"shipped.\nExpected SHA-256 {manifest['terms_sha256']}; the file has "
            f"{found}.\nInstall metasalmonpy again."
        )
    rows = list(csv.DictReader(io.StringIO(data.decode("utf-8"), newline="")))
    vocabularies = {}
    for vocabulary, described in manifest["vocabularies"].items():
        namespace = described["namespace"]
        vocabularies[vocabulary] = _VocabularyTerms(
            described["version"],
            namespace,
            [
                _Term(row["iri"], row["iri"][len(namespace):], row["retired"] == "TRUE")
                for row in rows
                if row["iri"].startswith(namespace)
            ],
            [iri.rsplit("/", 1)[-1] for iri in described["ontology_iris"]],
        )
    return vocabularies


# ---------------------------------------------------------------------------
# Which IRIs the list is asked about
# ---------------------------------------------------------------------------
#
# A term of smn is https://w3id.org/smn/<name>, and a term of gcdfo is
# https://w3id.org/gcdfo/salmon#<name>. An IRI spelled exactly so is looked up.
#
# THE RISK IS THE IRI THAT IS NEARLY SO. ``http://`` for ``https://``, another
# letter case, ``smn#Stock``, a trailing slash, ``St%6Fck`` and the CURIE
# ``smn:Stock`` all look like smn terms to a reader, and all would pass as "not an
# smn IRI" if only the exact namespace were recognized. So each pattern takes the
# spellings of the place where a vocabulary's terms are, and what follows it is a
# term spelled exactly, another spelling of a term (refused, and the message gives
# the exact IRI), or a name that the list does not hold (refused). The spellings
# that are known to pass are the "known limits" of
# ``tests/test_shared_vocabulary_terms.py``.
#
# The site, in the spellings that still name it: any number of slashes after the
# scheme, a user part, ``www.``, a dot after the host, a port. The patterns are
# lower case, and are matched against text that ``_ascii_lower()`` has lowered.
_SITE = r"https?:/*(?:[^/?#]*@)?(?:www[.])?w3id[.]org[.]?(?::[0-9]+)?/+"

_TERM_FORMS = {
    "smn": re.compile(rf"{_SITE}smn[/#]+|smn:"),
    # gcdfo's terms are below ``gcdfo/salmon``. A fragment on ``gcdfo`` itself, with
    # ``salmon`` left out, is a term position too, because https://w3id.org/gcdfo
    # answers 200. A path below ``gcdfo`` that is not ``salmon`` is not one: it may
    # be another ontology, and https://w3id.org/gcdfo/<name> answers 404.
    "gcdfo": re.compile(rf"{_SITE}gcdfo(?:/+salmon[/#]+|/*#[/#]*)|gcdfo:"),
}

# The sentence that tells the reader of an unlisted name what the list cannot
# know. ``_shared_term_note()`` leaves it out where it cannot be true.
_NEWER = " If the term is newer than the list, update metasalmonpy."

_ENCODED_PRINTABLE_ASCII = re.compile(
    r"%(2[1-9A-Fa-f]|[3-6][0-9A-Fa-f]|7[0-9A-Ea-e])"
)

_ASCII_LOWER = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)


def _percent_decode(text: str) -> str:
    """Decode each percent-encoded printable ASCII character.

    ``St%6Fck`` is then compared as ``Stock``. A value that was encoded twice is
    decoded twice: each pass makes it shorter, so the loop ends.
    """
    while _ENCODED_PRINTABLE_ASCII.search(text):
        text = _ENCODED_PRINTABLE_ASCII.sub(lambda found: chr(int(found[1], 16)), text)
    return text


def _ascii_lower(text: str) -> str:
    """Lower the 26 letters and nothing else.

    ``str.lower()`` maps other characters into them, such as the Kelvin sign to
    ``k``, and can change the length of a text.
    """
    return text.translate(_ASCII_LOWER)


def _spelled(address: str) -> str:
    """An address as the patterns compare it: the encoding undone and a query dropped."""
    return re.sub(r"[?][^#]*", "", _percent_decode(address), count=1)


def _shared_term_problem(
    iri: object, vocabularies: Optional[Dict[str, _VocabularyTerms]] = None
) -> Tuple[Optional[str], Optional[str]]:
    """What is wrong with one IRI, as an outcome and a detail.

    The detail is the rest of a sentence that begins with the IRI. The outcomes:

    ``None``
        nothing: a term as the list spells it, or an IRI the list is not asked
        about
    ``unlisted``
        an smn or gcdfo term position, and the list has no term of that name
    ``respelled``
        another spelling of a term in the list, current or retired
    ``retired``
        a term that its vocabulary has deprecated or removed, spelled as the list
        spells it

    The list is **not** asked about the ontology itself (``https://w3id.org/smn``),
    a version of it (``.../smn/0.0.5``), a path below the namespace
    (``.../smn/modules/...``) or an ontology document that the manifest names
    (``.../smn/research``). None is a term, and a ``vocabulary_iri`` may name any of
    them.
    """
    if not isinstance(iri, str):
        return None, None
    if vocabularies is None:
        vocabularies = _shared_term_list()
    iri = iri.strip(READR_TRIM_CHARS)
    # The spellings are compared with a query dropped and the encoding undone. An
    # exact term is looked up as written, so neither makes an IRI pass that the
    # list does not hold.
    spelled = _spelled(iri)
    lowered = _ascii_lower(spelled)
    for vocabulary, known in vocabularies.items():
        form = _TERM_FORMS[vocabulary].match(lowered)
        if form is None:
            continue
        exact = known.by_iri.get(iri)
        if exact is not None and not exact.retired:
            return None, None
        root = form[0]
        rest = spelled[len(root):]
        name = rest.partition("#")[0].rstrip("/")
        if exact is None and _is_not_a_term_position(root, rest, name, known):
            return None, None

        near = known.by_name.get(_ascii_lower(name))
        listed = f"{vocabulary} {known.version}"
        # Asked by the name as the list spells it, so that ``gcdfo:stock`` learns of
        # ``smn:Stock``.
        elsewhere = _shared_term_elsewhere(
            name if near is None else near.name,
            {other: terms for other, terms in vocabularies.items() if other != vocabulary},
        )
        retired = (
            f"{listed} has deprecated or removed it. Choose a current term with "
            f"`find_terms()`.{elsewhere}"
        )
        if exact is not None:
            return "retired", f"is a retired term: {retired}"
        if near is None:
            return "unlisted", (
                f"is not in the list of {vocabulary} terms that metasalmonpy ships "
                f"({listed}). Correct the spelling, or choose a term with "
                f"`find_terms()`.{_NEWER}{elsewhere}"
            )
        if near.retired:
            # The exact IRI of a retired term only moves the reader to the next
            # message, so this one says where that leads.
            return "respelled", (
                f"is another spelling of {near.iri}, which is a retired term: {retired}"
            )
        return "respelled", (
            "is not the exact IRI of a term in the list that metasalmonpy ships "
            f"({listed}). Write it as {near.iri}."
        )
    return None, None


def _is_not_a_term_position(root: str, rest: str, name: str, known: _VocabularyTerms) -> bool:
    if not name:
        return True
    # Only a name that follows a slash can be a version, an ontology document or
    # the head of a path. After ``#``, and in a CURIE, it is one name: a slash in a
    # fragment does not make a path.
    if not root.endswith("/") or "#" in root:
        return False
    # The first segment of a path is a plain name. ``Stock;https://...``, which is
    # two IRIs in a field that holds one, and ``./Stock`` are not paths below the
    # namespace.
    if re.match(r"[A-Za-z0-9][A-Za-z0-9._~-]*/", name):
        return True
    # No term is a fragment of a version or of an ontology document, so with a
    # fragment after it neither is what the IRI names.
    if "#" in rest[:-1]:
        return False
    # A version is three numbers. Both sites send only that form to a release;
    # ``smn/2024`` and ``smn/v2`` go where a term name goes, and are judged as names.
    return (
        re.fullmatch(r"[0-9]+[.][0-9]+[.][0-9]+", name) is not None
        or name in known.ontologies
    )


def _shared_term_note(iri: str) -> str:
    """What the list adds to a finding that the vocabulary does not declare ``iri``.

    A sentence that begins with "It", after a space, or nothing. The rules that
    read a published vocabulary refuse such an IRI in every mode as absent
    (``vocabulary_graph._vocabulary_findings()``). That message alone does not name
    the list's version, does not say that a term is retired and does not give the
    IRI to write.
    """
    detail = _shared_term_problem(iri)[1]
    if detail is None:
        return ""
    # The vocabulary was read for this validation and does not declare the term, so
    # the term is not newer than the list.
    return " It " + detail.replace(_NEWER, "", 1)


def _shared_term_elsewhere(name: str, others: Dict[str, _VocabularyTerms]) -> str:
    """Which other vocabulary has a current term of this name, or nothing.

    Terms have moved from gcdfo to smn, and a person who knows a term's name does
    not always know which of the two it is in.
    """
    for vocabulary, terms in others.items():
        term = terms.current.get(name)
        if term is not None:
            return f" {vocabulary} has a term of that name: {term.iri}."
    return ""


# ---------------------------------------------------------------------------
# A short name in an SSSOM mapping set (hub item B-555)
# ---------------------------------------------------------------------------
#
# A mapping set writes ``smn:Stock`` and declares in its ``curie_map`` which address
# ``smn:`` stands for. The list is asked about that address, and never about the text
# ``smn:Stock``: the set decides what a prefix means, and its name does not.

# The place of each vocabulary's terms without the separator at its end.
# ``gcdfo`` alone is not here: a name after it is not below ``gcdfo/salmon``, so it may
# belong to another ontology.
_OPEN_PLACES = {
    "smn": re.compile(rf"{_SITE}smn"),
    "gcdfo": re.compile(rf"{_SITE}gcdfo/+salmon"),
}


def _misplaced_prefix(
    short: _ShortName, vocabularies: Dict[str, _VocabularyTerms]
) -> Optional[str]:
    """The vocabulary that the prefix of ``short`` means and has the wrong address of.

    The prefix is then the one thing to correct, whatever the number of short names. There
    are three such addresses:

    - another spelling of the place of the terms, such as ``http://w3id.org/smn/``
    - that place without its separator, ``https://w3id.org/smn``, where ``smn:Stock`` is
      then ``https://w3id.org/smnStock``. It is right for a short name that brings the
      separator, ``root:/Stock``, and for one that begins with a query, which leaves the
      ontology.
    - a name that is not a term, with a ``#`` after it: ``terms#`` below the namespace
      (hub item B-597). Every short name is then a fragment of that name, and the list
      refuses each one for the name in the prefix. metasalmon reports each of them.
    """
    place = _ascii_lower(_spelled(short.expansion))
    brings_separator = _percent_decode(short.name).startswith(("/", "#", "?"))
    for vocabulary, known in vocabularies.items():
        if short.expansion == known.namespace:
            continue
        if _OPEN_PLACES[vocabulary].fullmatch(place):
            return None if brings_separator else vocabulary
        form = _TERM_FORMS[vocabulary].match(place)
        if form is None:
            continue
        rest = place[form.end():]
        if not rest or (
            "#" in rest and _shared_term_problem(short.address, vocabularies)[0] is not None
        ):
            return vocabulary
    return None


# The properties of SKOS: the 28 of the table in appendix A of the SKOS Reference
# (https://www.w3.org/TR/skos-reference/, W3C Recommendation 18 August 2009), as
# metasalmon's ``.ms_skos_properties`` has them. A class of SKOS is not a predicate, so it
# is not here. No request can check a predicate, because no request sends a fragment.
# *Retires when* W3C publishes a later SKOS Recommendation: compare this list then.
_SKOS_PROPERTIES = (
    "altLabel", "broadMatch", "broader", "broaderTransitive", "changeNote",
    "closeMatch", "definition", "editorialNote", "exactMatch", "example",
    "hasTopConcept", "hiddenLabel", "historyNote", "inScheme", "mappingRelation",
    "member", "memberList", "narrowMatch", "narrower", "narrowerTransitive",
    "notation", "note", "prefLabel", "related", "relatedMatch", "scopeNote",
    "semanticRelation", "topConceptOf",
)
_SKOS_PLACE = re.compile(r"https?://www[.]w3[.]org/2004/02/skos/core#")


def _skos_predicate_problem(
    address: str, is_short: bool
) -> Tuple[Optional[str], Optional[str]]:
    """What is wrong with a predicate, as ``_shared_term_problem()`` returns it.

    Nothing is wrong with an address outside the SKOS namespace. The namespace is
    recognized with ``https://`` and in any letter case, because a reader takes both for
    SKOS. ``is_short`` says whether the file writes a short name, which decides the form
    of the text to write.
    """
    if _SKOS_PLACE.match(_ascii_lower(address)) is None:
        return None, None
    namespace = _BUILTIN_PREFIXES["skos"]
    name = address.partition("#")[2]
    if address.startswith(namespace) and name in _SKOS_PROPERTIES:
        return None, None
    mapping = (
        "The mapping properties of SKOS are skos:exactMatch, skos:closeMatch, "
        "skos:broadMatch, skos:narrowMatch and skos:relatedMatch."
    )
    for known in _SKOS_PROPERTIES:
        if _ascii_lower(known) == _ascii_lower(name):
            return "respelled", (
                "is not a SKOS property as SKOS writes it. Write it as "
                f"{'skos:' if is_short else namespace}{known}. {mapping}"
            )
    return "unlisted", f"is not a SKOS property: SKOS has no property of that name. {mapping}"


# ---------------------------------------------------------------------------
# The findings of one package
# ---------------------------------------------------------------------------


def _iri_cell_text(place: str, field: str, iri: str) -> str:
    """One cell of package metadata that holds an IRI, as a finding names it.

    The rules that read a published vocabulary and the findings below both start a
    message with this text, which is how one cell that both report is known to be
    one cell.
    """
    return f"{place} field {field}: {iri}"


def _shared_term_findings(
    path: Union[str, Path], package: Optional[dict] = None, reported: Sequence[dict] = ()
) -> List[dict]:
    """What the list says about every selected semantic IRI of a package.

    These are the cells that ``verify_sdp_semantic_iris()`` requests, read by the
    same collectors, and the short names of the mapping sets, which it does not request.
    The findings are shaped as ``_rule_finding()`` shapes them:

    ``strict``
        an unlisted or respelled IRI, and a prefix of a mapping set with the wrong
        address: a warning, and refused under ``require_iris=True``
    ``warning``
        a retired term, which was real when the package was written; a
        ``predicate_id`` in the SKOS namespace that is not a SKOS property; and a
        file that could not be read (below)

    ``package`` is the package as ``read_salmon_datapackage()`` returned it.
    ``reported`` is the findings of the SDP rule checks. A cell they report as
    absent from the published vocabulary is not reported again: that message ends
    with what the list says, and a person corrects one cell.

    **Two files are read here and by nothing else in validation:** the
    reviewed-selections ledger and ``metadata/semantic_vocabulary.csv``. A package
    can hold either in a form that the collector does not read, such as the
    specification's own mixed-grain example, whose ledger has other column names.
    For a dereference report that is a reason to stop. Here it would refuse a
    package for the form of a file that this check does not own, so the reason is a
    warning in both modes, and the other files are still judged. *That exception
    retires when* validation itself checks the form of both files.
    """
    # Read before any file, and outside ``judged_if_read()``. A list that is not the
    # shipped one is an error for every package, and not a file left unchecked.
    vocabularies = _shared_term_list()
    root = Path(path)
    absent = [one["message"] for one in reported if one["outcome"] == "absent"]

    def judged(cells: Sequence[_IriCell]) -> List[dict]:
        findings = []
        for cell in cells:
            outcome, detail = _shared_term_problem(cell.iri, vocabularies)
            if outcome is None:
                continue
            text = _iri_cell_text(cell.named(cell.row), cell.field, cell.iri)
            if any(message.startswith(text + " ") for message in absent):
                continue
            level = "warning" if outcome == "retired" else "strict"
            findings.append(_rule_finding(f"{text} {detail}", level, outcome))
        return findings

    def cell_finding(cell: _IriCell, shown: str, detail: str, level: str, outcome: str) -> dict:
        text = _iri_cell_text(cell.named(cell.row), cell.field, shown)
        return _rule_finding(f"{text} {detail}", level, outcome)

    def judged_mappings(cells: Sequence[_IriCell]) -> List[dict]:
        # No rule check reads a mapping set, so no cell of one is in ``absent``.
        prefixes: Dict[Tuple[str, str], dict] = {}
        terms, predicates = [], []
        for cell in cells:
            short = cell.short_name
            shown = address = asked = cell.iri
            if short is not None:
                address = asked = short.address
                shown = f"{cell.iri} ({address})"
                vocabulary = _misplaced_prefix(short, vocabularies)
                if vocabulary is not None:
                    # One finding for the prefix of the set, and its short names are asked
                    # about as the exact address gives them.
                    known = vocabularies[vocabulary]
                    asked = known.namespace + short.name
                    prefixes.setdefault((cell.source, short.prefix), _rule_finding(
                        f"{cell.source} curie_map prefix {short.prefix}: {short.expansion} "
                        f"is not the exact address of the {vocabulary} terms. Write it as "
                        f"{known.namespace}. The short names with this prefix were compared "
                        f"with the list that metasalmonpy ships ({vocabulary} "
                        f"{known.version}) as that address gives them.",
                        "strict", "respelled",
                    ))
            outcome, detail = _shared_term_problem(asked, vocabularies)
            if outcome is not None:
                level = "warning" if outcome == "retired" else "strict"
                terms.append(cell_finding(cell, shown, detail, level, outcome))
            if cell.field == "predicate_id":
                outcome, detail = _skos_predicate_problem(address, short is not None)
                if outcome is not None:
                    predicates.append(cell_finding(cell, shown, detail, "warning", outcome))
        return [*prefixes.values(), *terms, *predicates]

    def judged_if_read(read: Callable[[Path], List[_IriCell]], unread: str) -> List[dict]:
        try:
            return judged(read(root))
        except Exception as error:  # noqa: BLE001 - any failure is "unread"
            reason = redact_secrets(" ".join(str(error).split()))
            return [
                _rule_finding(
                    f"{unread} not checked against the smn and gcdfo term lists: {reason}",
                    "warning",
                    "unread",
                )
            ]

    return (
        judged(_metadata_iri_cells(root, package))
        + judged_if_read(
            _vocabulary_iri_cells, "metadata/semantic_vocabulary.csv was"
        )
        # ``validate_salmon_datapackage()`` has validated the mapping sets by now.
        + judged_mappings(_sssom_iri_cells(root, validate=False, short_names=True))
        + judged_if_read(_ledger_iri_cells, "The reviewed semantic selections were")
    )
