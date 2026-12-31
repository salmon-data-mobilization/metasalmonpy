"""The rules that ask a shared vocabulary a question (hub item B-463).

Mirrors metasalmon's ``R/vocabulary-graph.R`` (B-48).
``methods_are_sosa_procedures`` and ``row_varying_procedures_use_codes`` ask
whether an IRI reaches a resource typed ``sosa:Procedure`` by a
``skos:broader`` path of zero or more steps. No IRI shape answers that; the
vocabulary does. The rule text in ``sdp.rules.yaml`` is the authority for the
reading, and ``docs/adr/0002-sosa-procedure-reachability.md`` in the
specification's repository for its reasons.

**Where the vocabulary is read from:** the published smn and gcdfo, fetched once
per session. So a verdict is about the vocabulary as published on the day, and a
run without a network cannot reach one, which it reports.

The list of terms that ships under ``data/`` (hub item B-462,
``shared_vocabulary_terms.py``) does not answer these rules. It says that a term
exists and has neither its ``rdf:type`` nor its ``skos:broader``, and a rule here
needs both. *The "unresolved" outcome retires when* a pinned snapshot of smn and
gcdfo that carries each term's types and its ``skos:broader`` ships under
``data/``: every namespace is then either readable or outside the specification's
knowledge. The term list is not that snapshot, and no hub item asks for one yet.

The RDF/XML is read with the standard library, because validation is on the core
path and lxml is in the ``[eml]`` extra.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import pandas as pd

from .observation_structures import (
    _column_keys,
    _observation_paths,
    _uses_procedure,
    read_sdp_observation_structures,
)
from .ontology_fetch import fetch_salmon_ontology
from .package_io import _collect_placement_iri_issues, _validation_row_context
from .sdp_methods import _is_absolute_iri, _is_blank
from .sdp_rule_checks import _rule_finding
from .shared_vocabulary_terms import _iri_cell_text, _shared_term_note
from .term_search import (
    _RDFXML_ACCEPT,
    _SHARED_VOCABULARIES,
    _cached_term_index,
    _require_vocabulary_document,
    _vocabulary_session_cache_dir,
)
from .term_search_smn import _OWL_NS, _RDF_NS, _RDFS_NS, _SKOS_NS
from .text_safety import redact_secrets

SOSA_PROCEDURE = "http://www.w3.org/ns/sosa/Procedure"
IOP_STATISTICAL_MODIFIER = "https://w3id.org/iadopt/ont/StatisticalModifier"

# The Hyatt (1997) estimate types, which the rule names: they grade an estimate
# and say nothing about how it was made, so nothing under this concept is a
# method, whatever else it reaches.
_ESTIMATE_TYPE_CONCEPT = "https://w3id.org/gcdfo/salmon#EstimateType"

# skos:semanticRelation and its sub-properties in SKOS. Each has domain and
# range skos:Concept, so an edge from one to an OWL class types the class as a
# concept and says nothing about a Procedure. Neither vocabulary declares a
# sub-property of its own; one that did would have to be read from it.
_SKOS_SEMANTIC_RELATIONS = frozenset(
    (
        "semanticRelation", "broader", "narrower", "related", "broaderTransitive",
        "narrowerTransitive", "mappingRelation", "closeMatch", "exactMatch",
        "broadMatch", "narrowMatch", "relatedMatch",
    )
)


# ---------------------------------------------------------------------------
# Reading a vocabulary
# ---------------------------------------------------------------------------

_vocabulary_graph_caches: Dict[str, dict] = {name: {} for name in _SHARED_VOCABULARIES}


def _read_vocabulary_graph(path, vocabulary: Optional[str] = None) -> dict:
    """The parts of one vocabulary the rules ask about.

    From RDF/XML in the shape both ontologies publish: a flat list of subjects
    under ``rdf:RDF``, every object an ``rdf:resource``.
    ``term_search._parse_salmon_rdfxml()`` reads the same files for search and
    cannot answer here: it joins broader and superclass parents, and drops a
    type written as the element's own name. With ``vocabulary``, the document must
    be that vocabulary's (``term_search._require_vocabulary_document()``).
    """

    def split(tag: str) -> Tuple[str, str]:
        namespace, _, name = tag.lstrip("{").rpartition("}")
        return namespace, name

    root = ET.parse(path).getroot()
    subjects = [node for node in root if f"{{{_RDF_NS}}}about" in node.attrib]
    if split(root.tag) != (_RDF_NS, "RDF") or not subjects:
        raise ValueError("the document has no terms in it")
    if vocabulary is not None:
        _require_vocabulary_document(root, vocabulary)
    types: Dict[str, List[str]] = {}
    relations: Dict[str, List[Tuple[str, str]]] = {}
    for node in subjects:
        subject = node.attrib[f"{{{_RDF_NS}}}about"]
        if split(node.tag) != (_RDF_NS, "Description"):
            types.setdefault(subject, []).append("".join(split(node.tag)))
        for child in node:
            target = child.attrib.get(f"{{{_RDF_NS}}}resource")
            if target is None:
                continue
            namespace, name = split(child.tag)
            if (namespace, name) == (_RDF_NS, "type"):
                types.setdefault(subject, []).append(target)
            elif namespace == _SKOS_NS and name in _SKOS_SEMANTIC_RELATIONS:
                relations.setdefault(subject, []).append((name, target))
    return {"types": types, "relations": relations}


def _vocabulary_graph(vocabulary: str) -> dict:
    """One published vocabulary, read once per session.

    Ten seconds for each connection and each wait for bytes, where a search waits
    30. A network that never answers costs that on every validation, because only
    a success is cached, and ``requests`` starts it again for every IP address of
    a host and every redirect. Where packets are dropped, gcdfo's three addresses
    take a minute over IPv4 alone. The larger file is 42 kB compressed, so a slow
    link still has time for it.

    An answer that is not the vocabulary raises, as an address that does not
    answer does. So nothing is cached, the next validation asks again, and the
    IRI is reported as not checked and not as absent (hub item B-525).
    """
    url, fallback_urls, _ = _SHARED_VOCABULARIES[vocabulary]

    def resolve() -> dict:
        return _read_vocabulary_graph(
            fetch_salmon_ontology(
                url=url,
                accept=_RDFXML_ACCEPT,
                cache_dir=_vocabulary_session_cache_dir(),
                fallback_urls=list(fallback_urls),
                timeout_seconds=10,
            ),
            vocabulary,
        )

    return _cached_term_index(_vocabulary_graph_caches[vocabulary], False, resolve)


def _shared_vocabulary_of(iri: str) -> Optional[str]:
    """The shared vocabulary an IRI's namespace belongs to."""
    for name, (_, _, pattern) in _SHARED_VOCABULARIES.items():
        if re.match(pattern, iri):
            return name
    return None


class _VocabularyReader:
    """The vocabularies one validation reads.

    Each is read when an IRI first needs it, so a package that names no method
    reads none, and one that cannot be read is asked for once rather than once
    per IRI.
    """

    def __init__(self) -> None:
        self._graphs: Dict[str, dict] = {}

    def read(self, vocabulary: str) -> dict:
        if vocabulary not in self._graphs:
            try:
                self._graphs[vocabulary] = _vocabulary_graph(vocabulary)
            except Exception as error:  # noqa: BLE001 - any failure is "unread"
                self._graphs[vocabulary] = {"error": redact_secrets(error)}
        return self._graphs[vocabulary]

    # What the vocabularies read so far say about a resource. Either one may
    # restate a term of the other's.
    def types(self, iri: str) -> List[str]:
        return [
            one for graph in self._graphs.values() for one in graph.get("types", {}).get(iri, ())
        ]

    def relations(self, iri: str) -> List[Tuple[str, str]]:
        return [
            one
            for graph in self._graphs.values()
            for one in graph.get("relations", {}).get(iri, ())
        ]


# ---------------------------------------------------------------------------
# The question
# ---------------------------------------------------------------------------


def _is_class(iri: str, reader: _VocabularyReader) -> bool:
    return iri == SOSA_PROCEDURE or any(
        one in (_OWL_NS + "Class", _RDFS_NS + "Class") for one in reader.types(iri)
    )


def _vocabulary_reach(iri: str, target: str, reader: _VocabularyReader) -> Tuple[str, str]:
    """Whether ``iri`` reaches a resource typed ``target``.

    By zero or more ``skos:broader`` steps. Returns the outcome and, for anything
    but ``"reached"``, why:

    ``absent``
        the vocabulary that owns the namespace does not declare the IRI, or
        mentions it without a type, which neither does for its own
    ``unreachable``
        it does, and no path ends at a typed resource
    ``unresolved``
        a vocabulary that would have decided it could not be read
    """

    def unread(node: str) -> Optional[str]:
        vocabulary = _shared_vocabulary_of(node)
        named = "it" if node == iri else node
        if vocabulary is None:
            return (
                f"was not checked: {named} is not in a vocabulary metasalmonpy "
                f"reads ({', '.join(_SHARED_VOCABULARIES)})."
            )
        error = reader.read(vocabulary).get("error")
        if error is None:
            return None
        return (
            f"was not checked: the {vocabulary} vocabulary, which decides "
            f"{named}, could not be read ({error})."
        )

    blocked = unread(iri)
    if blocked is not None:
        return "unresolved", blocked
    home = _shared_vocabulary_of(iri)
    if iri not in reader.read(home)["types"]:
        return "absent", (
            f"is absent: the {home} vocabulary was read and does not declare it."
        )

    refused: List[str] = []
    reached = False
    seen = set()
    waiting = [iri]
    while waiting:
        node = waiting.pop(0)
        if node in seen:
            continue
        seen.add(node)
        if node == _ESTIMATE_TYPE_CONCEPT:
            # Ends the search, not the path: no other ancestor redeems it, and
            # neither does a type of its own.
            return "unreachable", (
                "is a Hyatt estimate type, which grades an estimate and does not "
                "say how it was made."
            )
        reached = reached or target in reader.types(node)
        if not reached:
            reason = unread(node)
            if reason is not None:
                blocked = blocked or reason
                continue
            # Asking read the vocabulary the node belongs to.
            reached = target in reader.types(node)
        # Once a typed resource is reached nothing more is read. The walk goes
        # on over what is already in hand, for the estimate types alone.
        for relation, other in reader.relations(node):
            if _is_class(other, reader):
                refused.append(f"{node} skos:{relation} {other}")
            elif relation == "broader":
                waiting.append(other)

    if reached:
        return "reached", ""
    if blocked is not None:
        return "unresolved", blocked
    detail = (
        f"is unreachable: the {home} vocabulary declares it, and no skos:broader "
        f"path from it ends at a resource typed {target}."
    )
    if refused:
        detail += (
            " An edge to an OWL class does not count: "
            + "; ".join(dict.fromkeys(refused))
            + "."
        )
    return "unreachable", detail


# ---------------------------------------------------------------------------
# The metadata-stage checks
# ---------------------------------------------------------------------------
#
# ``context`` holds ``package``, ``path`` and ``reader``.


def _strict(iri: str) -> str:
    return "strict"


def _accepts_outside(iri: str) -> str:
    """The level of an undecided IRI in a field whose value may come from outside.

    One from outside the shared vocabularies is reported and accepted. One in a
    vocabulary's own namespace is that vocabulary's to settle, so failing to read
    the vocabulary is not a pass.
    """
    return "warning" if _shared_vocabulary_of(iri) is None else "strict"


def _vocabulary_findings(
    frame: pd.DataFrame,
    field: str,
    source: str,
    id_fields: Sequence[str],
    target: str,
    reader: _VocabularyReader,
    unresolved: Callable[[str], str] = _strict,
    rows: Optional[Sequence[bool]] = None,
) -> List[dict]:
    """One finding for each cell of ``frame[field]`` whose IRI falls short.

    Cells another check reports are left to it: a blank one, a REVIEW marker, and
    text that is not an absolute IRI (for a modifier, that check runs only under
    ``require_iris=True``). ``unresolved`` gives the level of an IRI that could
    not be decided. ``rows`` says for each row of ``frame`` whether to check it. It
    is not done by passing a part of the frame, because a finding names a row by
    its number in the file.

    An IRI that its vocabulary does not declare is refused in every mode, and the
    vocabulary cannot say more than that. The shipped term list can: which version
    it was built from, that a term is retired, or which IRI to write (hub item
    B-462). So an ``absent`` message ends with what the list says.
    """
    findings = []
    for position, value in enumerate(frame[field] if field in frame.columns else ()):
        if not _is_absolute_iri(value) or (rows is not None and not rows[position]):
            continue
        iri = str(value)
        outcome, detail = _vocabulary_reach(iri, target, reader)
        if outcome == "reached":
            continue
        place = f"{source} {_validation_row_context(frame, position, id_fields)}"
        listed = _shared_term_note(iri) if outcome == "absent" else ""
        findings.append(
            _rule_finding(
                f"{_iri_cell_text(place, field, iri)} {detail}{listed}",
                unresolved(iri) if outcome == "unresolved" else "error",
                outcome,
            )
        )
    return findings


def _check_dictionary_method(dictionary: pd.DataFrame) -> List[dict]:
    """A method in ``column_dictionary.csv``, where sdp-0.2.0 recorded one.

    The rule leaves that file no method field, and nothing reads one there, so a
    value in it is a method the package fails to record. An empty column, which a
    package written for sdp-0.2.0 can still have, records none.
    """
    if "method_iri" not in dictionary.columns:
        return []
    recorded = dictionary.loc[[not _is_blank(value) for value in dictionary["method_iri"]]]
    if recorded.empty:
        return []
    columns = ", ".join(
        f"{table}.{column}"
        for table, column in zip(recorded["table_id"], recorded["column_name"])
    )
    return [
        _rule_finding(
            f"metadata/column_dictionary.csv records a method_iri for {columns}, a "
            "field sdp-0.3.0 removed. Run migrate_sdp_methods() to move it.",
            "error",
            "misplaced",
        )
    ]


def _check_method_placements(context: dict) -> List[dict]:
    """``methods_are_sosa_procedures``: every recorded method and protocol."""
    package = context["package"]
    tables = (package["tables"], "metadata/tables.csv", ("table_id", "file_name"))
    dataset = (package["dataset"], "metadata/dataset.csv", ("dataset_id",))
    malformed = _collect_placement_iri_issues(*tables) + _collect_placement_iri_issues(
        *dataset, fields=("protocol_iri",)
    )

    # THE RULE AND THE FIELD DISAGREE ABOUT A PROTOCOL, and this follows both as
    # far as they agree. The rule holds "every method or protocol IRI" to a
    # shared vocabulary; the ``protocol_iri`` field is defined as "IRI (DOI or
    # stable URL) of the documented protocol", which no vocabulary declares. So a
    # protocol in a vocabulary's own namespace is held to the rule, and one
    # outside is reported as unchecked without being refused.
    # *Retires when* the specification says which of the two it means.
    def check(place, field, unresolved=_strict):
        frame, source, id_fields = place
        return _vocabulary_findings(
            frame, field, source, id_fields, SOSA_PROCEDURE, context["reader"], unresolved
        )

    return (
        [_rule_finding(message, "strict", "malformed") for message in malformed]
        + _check_dictionary_method(package["dictionary"])
        + check(tables, "method_iri")
        + check(tables, "protocol_iri", _accepts_outside)
        + check(dataset, "protocol_iri", _accepts_outside)
    )


def _check_procedure_code_terms(context: dict) -> List[dict]:
    """``row_varying_procedures_use_codes``: each code's term is a method.

    Only the codes of a column bound with ``sosa:usedProcedure``: an estimate
    classification is an ordinary attribute.
    """
    codes = context["package"]["codes"]
    root = Path(context["path"])
    if codes is None or not all(path.exists() for path in _observation_paths(root).values()):
        return []
    components = read_sdp_observation_structures(root, validate=False)["components"]
    bound = set(_column_keys(components.loc[_uses_procedure(components)]))
    return _vocabulary_findings(
        codes,
        "term_iri",
        "metadata/codes.csv",
        ("table_id", "column_name", "code_value"),
        SOSA_PROCEDURE,
        context["reader"],
        rows=[key in bound for key in _column_keys(codes)],
    )


def _check_modifier_concepts(context: dict) -> List[dict]:
    """``statistical_modifier_is_variable_identity``: the concept.

    smn holds the RECOMMENDED modifiers, so a modifier from another vocabulary is
    unchecked and allowed in every mode.
    """
    return _vocabulary_findings(
        context["package"]["dictionary"],
        "statistical_modifier_iri",
        "metadata/column_dictionary.csv",
        ("table_id", "column_name"),
        IOP_STATISTICAL_MODIFIER,
        context["reader"],
        _accepts_outside,
    )
