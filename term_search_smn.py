"""
Salmon Domain Ontology (SMN) module indexing helpers.

Mirrors metasalmon's ``R/term_search_smn.R``. The shared SMN root
(``https://w3id.org/smn/``) is the canonical entrypoint for the latest
ontology. For lightweight lexical search we index the canonical module IRIs
under ``https://w3id.org/smn/modules/...``, which currently remain
Turtle-first on W3ID (the W3ID redirects resolve to the
``salmon-data-mobilization/salmon-domain-ontology`` repository).

Turtle parsing is deliberately regex/line based to mirror the R
implementation exactly; neither package uses an RDF library for this.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Dict, List, Mapping, Optional, Sequence, Tuple, Union

try:
    import pandas as pd
except ImportError as exc:  # pragma: no cover - import guard
    raise ImportError("metasalmonpy requires pandas; install via `pip install pandas`.") from exc


_SMN_MODULE_BASE = "https://w3id.org/smn/modules"

# The namespaces the RDF/XML readers name, by URI. A document's own prefixes
# are the serializer's choice (the smn 0.0.3 release binds the OBO namespace to
# `ns1`), so the readers match a child's namespace, never its prefix. Mirrors
# metasalmon's `.ms_rdfxml_ns()`.
_RDF_NS = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
_RDFS_NS = "http://www.w3.org/2000/01/rdf-schema#"
_OWL_NS = "http://www.w3.org/2002/07/owl#"
_SKOS_NS = "http://www.w3.org/2004/02/skos/core#"
_OBO_NS = "http://purl.obolibrary.org/obo/"
_DCTERMS_NS = "http://purl.org/dc/terms/"

# Column contract shared with the gcdfo index and consumed by
# term_search._filter_local_index. Mirrors R's parsed index tibbles, plus the
# `is_statistical_modifier` flag column (sdp-0.3.0 forward-compatibility; in R
# the TTL parse carries the flag only inside `role_hints`).
SMN_INDEX_COLUMNS: Tuple[str, ...] = (
    "iri",
    "label",
    "alt_labels",
    "definition",
    "resource_kind",
    "in_scheme",
    "parent_iris",
    "type_iris",
    "search_text",
    "is_variable",
    "is_property",
    "is_entity",
    "is_constraint",
    "is_method",
    "is_statistical_modifier",
    "role_hints",
)


def _smn_module_urls() -> List[str]:
    """Canonical SMN module URLs, in the same order as R's `.smn_module_urls()`."""
    return [
        f"{_SMN_MODULE_BASE}/01-entity-systematics",
        f"{_SMN_MODULE_BASE}/02-observation-measurement",
        f"{_SMN_MODULE_BASE}/03-assessment-benchmarks",
        f"{_SMN_MODULE_BASE}/04-management-governance",
        f"{_SMN_MODULE_BASE}/05-provenance-quality",
        f"{_SMN_MODULE_BASE}/06-data-interoperability",
        f"{_SMN_MODULE_BASE}/07-controlled-vocabularies",
        f"{_SMN_MODULE_BASE}/08-rda-case-study-profile-bridges",
        f"{_SMN_MODULE_BASE}/09-rda-neville-decomposition-profile-bridges",
        f"{_SMN_MODULE_BASE}/alignment-main",
        f"{_SMN_MODULE_BASE}/alignment-research",
    ]


def _smn_ttl_prefixes(text: str) -> Dict[str, str]:
    """Extract `@prefix name: <iri> .` declarations from a Turtle document."""
    prefixes: Dict[str, str] = {}
    for line in text.split("\n"):
        match = re.match(r"^\s*@prefix\s+([A-Za-z][A-Za-z0-9_-]*):\s*<([^>]+)>\s*\.", line)
        if match:
            prefixes[match.group(1)] = match.group(2)
    return prefixes


def _smn_expand_curie(term: str, prefixes: Mapping[str, str]) -> Optional[str]:
    """Expand a CURIE (or unwrap an IRI) using the document's prefix map."""
    term = term.strip()
    if not term:
        return None
    if term.startswith("<") and term.endswith(">"):
        return term[1:-1]
    if ":" not in term:
        return term

    prefix, _, local = term.partition(":")
    base = prefixes.get(prefix)
    if not base:
        return term
    return base + local


# What a quoted text, an address and a comment look like in Turtle. An address
# comes before a comment, because an address may hold a `#`. So may a name, as
# `smn:Run\#2`, and there a backslash comes first.
_TTL_QUOTED_OR_COMMENT = re.compile(
    r'"""(?P<long2>[^"\\]*(?:(?:\\.|"(?!""))[^"\\]*)*)"""'
    r"|'''(?P<long1>[^'\\]*(?:(?:\\.|'(?!''))[^'\\]*)*)'''"
    r'|"(?P<short2>[^"\\\n]*(?:\\.[^"\\\n]*)*)"'
    r"|'(?P<short1>[^'\\\n]*(?:\\.[^'\\\n]*)*)'"
    r'|(?P<kept><[^\x00-\x20<>"{}|^`]*>|\\.)'
    r"|#[^\n]*",
    re.DOTALL,
)
_TTL_ESCAPE = re.compile(r"\\(?:u([0-9A-Fa-f]{4})|U([0-9A-Fa-f]{8})|(.))", re.DOTALL)
_TTL_ESCAPED_CHARS = {"t": "\t", "b": "\b", "n": "\n", "r": "\r", "f": "\f"}


def _smn_unescape(text: str) -> str:
    """The characters that the escapes of a Turtle text stand for.

    An escape whose number is no character that metasalmon can hold in a text,
    such as half of a surrogate pair, stays as it is written.
    """

    def character(match: "re.Match[str]") -> str:
        code = match.group(1) or match.group(2)
        if code:
            number = int(code, 16)
            if (
                number in (0, 0xFFFE, 0xFFFF)
                or 0xD800 <= number <= 0xDFFF
                or number > 0x10FFFF
            ):
                return match.group(0)
            return chr(number)
        return _TTL_ESCAPED_CHARS.get(match.group(3), match.group(3))

    return _TTL_ESCAPE.sub(character, text)


def _smn_set_texts_aside(text: str) -> Tuple[str, List[str]]:
    """
    Take the quoted texts out of a Turtle document, and its comments.

    A text may hold the semicolon, the comma, the full stop, the blank line and
    the ``#`` that the reader splits a document at. Each text is replaced by its
    number in quotes, so that the reader splits at the punctuation of Turtle
    only, and ``_smn_literal_values()`` puts the text back.
    """
    texts: List[str] = []

    def set_aside(match: "re.Match[str]") -> str:
        if match.group("kept") is not None:
            return match.group("kept")
        written = [
            match.group(name)
            for name in ("long2", "long1", "short2", "short1")
            if match.group(name) is not None
        ]
        if not written:
            return ""
        texts.append(re.sub(r"[ \t\r\n]+", " ", _smn_unescape(written[0])).strip(" "))
        return f'"{len(texts) - 1}"'

    return _TTL_QUOTED_OR_COMMENT.sub(set_aside, text), texts


def _smn_literal_values(chunk: str, texts: Sequence[str]) -> List[str]:
    """The quoted texts of a predicate value chunk, without a language tag."""
    values = [texts[int(number)] for number in re.findall(r'"(\d+)"', chunk)]
    return [value for value in values if value]


def _smn_term_values(text: str, prefixes: Mapping[str, str]) -> List[str]:
    """
    Extract IRIs and CURIEs from a predicate value chunk, expanded to IRIs.

    The datatype of a text, as in ``"7"^^xsd:string``, is not a value.
    """
    text = re.sub(r'"\d+"\s*\^\^\s*(?:<[^>]*>|[^\s,;]+)', " ", text)
    values = re.findall(r"(<[^>]+>|[A-Za-z][A-Za-z0-9_-]*:[^\s,;]+)", text)
    out = []
    for value in values:
        expanded = _smn_expand_curie(value, prefixes)
        if expanded:
            out.append(expanded)
    return out


def _smn_boolean_values(chunk: str, texts: Sequence[str]) -> List[str]:
    """The value of an ``owl:deprecated`` chunk: ``true`` or ``"true"^^xsd:boolean``."""
    values = _smn_literal_values(chunk, texts) or [chunk]
    return re.findall(r"^(true|false|1|0)\b", values[0])


def _smn_predicate_chunks(rest: str, predicate: str) -> List[str]:
    """Return the value chunk following each occurrence of `predicate`."""
    pattern = r"(?:^|;)\s*" + re.escape(predicate) + r"\s+([^;]+)"
    return [chunk.strip() for chunk in re.findall(pattern, rest)]


def _smn_subject_local_name(iri: Optional[str]) -> str:
    if not iri:
        return ""
    return re.sub(r"^.*/", "", iri)


def _smn_resource_kind(type_iris: List[str]) -> Optional[str]:
    types = [t.lower() for t in type_iris]
    if any(t.endswith("skos/core#conceptscheme") for t in types):
        return "ConceptScheme"
    if any(t.endswith("skos/core#concept") for t in types):
        return "Concept"
    if any(t.endswith("owl#namedindividual") for t in types):
        return "NamedIndividual"
    if any(t.endswith("owl#objectproperty") for t in types):
        return "ObjectProperty"
    if any(t.endswith("owl#dataproperty") for t in types):
        return "DataProperty"
    if any(t.endswith("owl#annotationproperty") for t in types):
        return "AnnotationProperty"
    if any(t.endswith("owl#class") for t in types):
        return "Class"
    return None


def _smn_role_flags(
    label: str,
    definition: str,
    resource_kind: Optional[str],
    module_name: str,
    in_scheme: str,
    parent_iris: str,
    type_iris: str,
    iri: str,
) -> Dict[str, bool]:
    """Port of R's `.smn_role_flags` (metasalmon 0.3.0, incl. statistical modifiers)."""
    local_name = _smn_subject_local_name(iri)
    subject_text = " ".join(
        [
            label or "",
            resource_kind or "",
            in_scheme or "",
            parent_iris or "",
            type_iris or "",
            local_name,
        ]
    ).lower()
    evidence_text = f"{subject_text} {definition or ''}".lower()

    # Treat only the vocabulary container itself as a scheme. A SKOS concept's
    # `inScheme` value is evidence about the concept, not evidence that the
    # concept is a ConceptScheme.
    is_scheme = (
        (resource_kind or "").lower() == "conceptscheme"
        or bool(re.search(r"\bscheme$", (label or "").strip().lower()))
        or bool(re.search(r"scheme$", local_name.lower()))
    )

    # Role exclusions describe the term itself, so evaluate them against its
    # label/type/parents rather than incidental words in a prose definition.
    entity_exclusion = (
        bool(
            re.search(
                r"measurement|benchmark|reference point|procedure|method|characteristic|property",
                subject_text,
            )
        )
        or bool(re.search(r"\bstock assessment\b", subject_text))
        or bool(re.search(r"\b(phase|context|origin)\b", subject_text))
    )
    is_entity = (
        (
            "entity-systematics" in module_name
            or bool(
                re.search(
                    r"entity|population|stock|river|habitat|taxon|organism|individual|group|stratum|species",
                    subject_text,
                )
            )
        )
        and not is_scheme
        and not entity_exclusion
    )
    is_property = bool(
        re.search(r"property|characteristic|length|weight|size|status|confidence|phase", subject_text)
    )
    if "sosa/property" in subject_text:
        is_property = True
    # A method is not the property that it measures, although "Fork-length field
    # method" has the word "length". Only the types decide this: the relation
    # smn:usesObservationProcedure has the word "procedure" and is a property.
    # The class of a property is sosa:ObservableProperty in the 2017 SOSA
    # Recommendation, which smn follows, and sosa:Property in a later draft.
    # Only the blanks that R's trimws() removes go: an address that ends with a
    # no-break space is another address.
    # Retires when: the property role is read from the types and not from words.
    types = [value.strip(" \t\r\n").lower() for value in (type_iris or "").split("|")]
    if any(value.endswith("/sosa/procedure") for value in types) and not any(
        value.endswith(("/sosa/property", "/sosa/observableproperty")) for value in types
    ):
        is_property = False
    is_method = bool(re.search(r"method|procedure|protocol|enumeration", subject_text))
    if "sosa/procedure" in subject_text:
        is_method = True
    is_constraint = "controlled-vocabularies" in module_name or bool(
        re.search(
            r"constraint|context|phase|origin|benchmark|reference point|target|limit|status zone",
            subject_text,
        )
    )
    # sdp-0.3.0: statistical modifiers are their own I-ADOPT component, and smn
    # 0.0.3 gives them a scheme of their own. Without this hint every real
    # modifier concept reaches review carrying only the broad
    # "controlled-vocabularies" constraint hint.
    is_statistical_modifier = bool(
        re.search(r"statisticalmodifier|statistical modifier", subject_text)
    ) or (
        # Token fallback only inside the controlled-vocabulary module, so a
        # variable named TotalRunSize does not pick up a modifier hint.
        "controlled-vocabularies" in module_name
        and bool(
            re.search(
                r"\b(mean|median|average|maximum|minimum|total|cumulative|peak)\b",
                subject_text,
            )
        )
    )
    is_variable = (
        bool(re.search(r"measurement|abundance|count|rate|escapement|recruit", subject_text))
        or (
            bool(re.search(r"measurement datum|abundance|count|rate|escapement", evidence_text))
            and bool(re.search(r"observedrateorabundance|measurement", subject_text))
        )
    ) and not bool(re.search(r"context|scheme|benchmark|reference point", subject_text))

    return {
        "is_variable": is_variable,
        "is_property": is_property,
        "is_entity": is_entity,
        "is_constraint": is_constraint,
        "is_method": is_method,
        "is_statistical_modifier": is_statistical_modifier,
    }


def _smn_role_hints(role_flags: Mapping[str, bool]) -> str:
    hints = [
        hint
        for flag, hint in (
            ("is_variable", "variable"),
            ("is_property", "property"),
            ("is_entity", "entity"),
            ("is_constraint", "constraint"),
            ("is_method", "method"),
            ("is_statistical_modifier", "statistical_modifier"),
        )
        if role_flags.get(flag)
    ]
    return "|".join(hints)


# A term that smn or gcdfo has deprecated stays in the file that the readers
# index, so a search still finds it. Three things follow, and all of them read
# this one notice at the start of its definition:
#
# * ``term_search._score_and_rank_terms()`` ranks it below every current term, by
#   a penalty that no other part of the score can reach;
# * ``semantics.apply_semantic_suggestions()`` never drafts it without a person's
#   decision;
# * a reader of any candidate table sees it.
#
# THE NOTICE IS IN THE DEFINITION, and not in a column of its own, because a
# candidate row passes through the review packet, ``semantic_suggestions.csv``
# and the review console, whose columns are contracts with metasalmon and with
# the harness. Each of them already shows the definition to the person or the
# model that chooses. The text a query is matched with (``search_text``) does not
# have the notice, so a search for "retired" does not find these terms.
# Retires when: the two vocabularies stop publishing the terms they deprecate.
# Mirrors metasalmon's ``.ms_mark_retired_term()``.
_RETIRED_TERM_NOTICE = "RETIRED TERM:"
_RETIRED_TERM_PENALTY = 100


def _mark_retired_term(
    definition: str,
    deprecated: Sequence[str],
    replaced_by: Sequence[str] = (),
    exact_match: Sequence[str] = (),
    see_also: Sequence[str] = (),
) -> str:
    """``definition``, with the notice first when the vocabulary has retired the term.

    The notice gives the first of these that the vocabulary has, in its words:

    * ``replaced_by``: what replaces the term (``dcterms:isReplacedBy``, or OBO's
      ``IAO_0100001``);
    * ``exact_match``: a term with the same meaning (``skos:exactMatch``);
    * ``see_also``: a related term or page (``rdfs:seeAlso``).

    Every address is given, whatever its namespace: gcdfo points to W3C terms, and
    a pointer that is left out makes the notice deny what the vocabulary says. A
    value that is text, and not an address, is not read. The last sentence is about
    what was found, because a note can name a term that no property points to.
    """
    if not any(value.strip().lower() in ("true", "1") for value in deprecated):
        return definition

    def joined(values: Sequence[str], word: str) -> str:
        address = re.compile(r'[A-Za-z][A-Za-z0-9+.-]*:[^\s"<>]+')
        return word.join(_unique_preserving_order([one for one in values if address.fullmatch(one)]))

    if use := joined(replaced_by, " or "):
        advice = f"use {use} instead."
    elif same := joined(exact_match, " and "):
        advice = f"see {same} (exact match)."
    elif near := joined(see_also, " and "):
        advice = f"its vocabulary names no term with the same meaning; see {near}."
    else:
        advice = "no replacement was found in its vocabulary."
    return f"{_RETIRED_TERM_NOTICE} {advice} {definition}".strip(" \t\r\n")


def _is_retired_term(definition: object) -> bool:
    return isinstance(definition, str) and definition.startswith(_RETIRED_TERM_NOTICE)


_RETIRED_TERM_ADDRESS = r'[A-Za-z][A-Za-z0-9+.-]*:[^\s"<>]+'
_RETIRED_TERM_NOTICE_PATTERN = re.compile(
    "^"
    + re.escape(_RETIRED_TERM_NOTICE)
    + " (?:"
    + rf"use {_RETIRED_TERM_ADDRESS}(?: or {_RETIRED_TERM_ADDRESS})* instead\.|"
    + rf"see {_RETIRED_TERM_ADDRESS}(?: and {_RETIRED_TERM_ADDRESS})* \(exact match\)\.|"
    + "its vocabulary names no term with the same meaning; see "
    + rf"{_RETIRED_TERM_ADDRESS}(?: and {_RETIRED_TERM_ADDRESS})*\.|"
    + r"no replacement was found in its vocabulary\."
    + ") ?"
)


def _unmark_retired_term(definition: str) -> str:
    """The definition that the vocabulary gives: ``definition`` without the notice.

    The notice is the one that ``_mark_retired_term()`` put first. An address has
    no space, so each form of the notice ends at its own full stop.
    ``write_sdp_semantic_closure()`` uses it, because the closure records what the
    vocabulary says. Mirrors metasalmon's ``.ms_unmark_retired_term()``.
    """
    return _RETIRED_TERM_NOTICE_PATTERN.sub("", definition, count=1)


def _smn_index_empty() -> pd.DataFrame:
    return pd.DataFrame(columns=list(SMN_INDEX_COLUMNS))


def _unique_preserving_order(values: List[str]) -> List[str]:
    return list(dict.fromkeys(values))


def parse_smn_ttl_modules(texts: Mapping[str, str]) -> pd.DataFrame:
    """
    Parse SMN Turtle modules into the shared term-index frame.

    Parameters
    ----------
    texts
        Mapping of module URL (or reference) to the module's Turtle text.
        The URL basename becomes the module name used for role hints.

    Returns
    -------
    pandas.DataFrame
        One row per subject, deduplicated on ``iri`` (first occurrence wins),
        with the columns in ``SMN_INDEX_COLUMNS``. Row order follows module
        and document order, so the result is a pure, deterministic function
        of the input texts.
    """
    rows: List[dict] = []

    for module_reference, text in texts.items():
        if not text:
            continue

        module_name = re.sub(r"/+$", "", str(module_reference)).rsplit("/", 1)[-1]
        # A module may legitimately contribute zero rows -- the RDA
        # profile-bridge modules (08, 09) hold foreign-subject statements
        # only, per smn CONVENTIONS 5b, and R indexes them to zero rows too.
        # But every real Turtle module declares prefixes, so a non-empty body
        # without a single @prefix is not Turtle (an error page served with
        # 200, or a format change) and silently skipping it would drop every
        # term it carries while the aggregate still looks healthy.
        if not re.search(r"^\s*@prefix\s", text, flags=re.MULTILINE):
            raise RuntimeError(
                f"SMN module '{module_name}' returned non-Turtle content; "
                "refusing to build a silently partial term index."
            )
        without_texts, texts_aside = _smn_set_texts_aside(text)
        # Read here, so that a line inside a text that looks like a declaration
        # is not one.
        prefixes = _smn_ttl_prefixes(without_texts)
        stripped = re.sub(r"^\s*@prefix\s+.*$", "", without_texts, flags=re.MULTILINE)
        blocks = [block.strip() for block in re.split(r"\n\s*\n+", stripped)]
        blocks = [block for block in blocks if block]

        for block in blocks:
            # ASCII blanks only, as R's gsub(perl = TRUE) does, so that a no-break
            # space in an address stays.
            collapsed = re.sub(r"\s+", " ", block.strip(), flags=re.ASCII)
            if not collapsed:
                continue

            subject = re.sub(r"\s.*$", "", collapsed)
            if not subject.startswith("smn:"):
                continue

            iri = _smn_expand_curie(subject, prefixes)
            if not iri or not re.search(r"^https?://w3id\.org/smn/", iri):
                continue

            rest = re.sub(r"^\S+\s+", "", collapsed, count=1)
            type_iris = _unique_preserving_order(
                [
                    value
                    for chunk in _smn_predicate_chunks(rest, "a")
                    for value in _smn_term_values(chunk, prefixes)
                ]
            )
            labels = _unique_preserving_order(
                [
                    value
                    for chunk in _smn_predicate_chunks(rest, "rdfs:label")
                    for value in _smn_literal_values(chunk, texts_aside)
                ]
                + [
                    value
                    for chunk in _smn_predicate_chunks(rest, "skos:prefLabel")
                    for value in _smn_literal_values(chunk, texts_aside)
                ]
            )
            alt_labels = _unique_preserving_order(
                [
                    value
                    for chunk in _smn_predicate_chunks(rest, "skos:altLabel")
                    for value in _smn_literal_values(chunk, texts_aside)
                ]
            )
            definition = _unique_preserving_order(
                [
                    value
                    for predicate in ("iao:0000115", "skos:definition", "rdfs:comment")
                    for chunk in _smn_predicate_chunks(rest, predicate)
                    for value in _smn_literal_values(chunk, texts_aside)
                ]
            )
            in_scheme = _unique_preserving_order(
                [
                    value
                    for chunk in _smn_predicate_chunks(rest, "skos:inScheme")
                    for value in _smn_term_values(chunk, prefixes)
                ]
            )
            parents = _unique_preserving_order(
                [
                    value
                    for predicate in (
                        "rdfs:subClassOf",
                        "skos:broader",
                        "owl:equivalentClass",
                        "rdfs:subPropertyOf",
                    )
                    for chunk in _smn_predicate_chunks(rest, predicate)
                    for value in _smn_term_values(chunk, prefixes)
                ]
            )

            rows.append(
                _smn_index_row(
                    iri=iri,
                    type_iris=type_iris,
                    labels=labels,
                    alt_labels=alt_labels,
                    definition=definition,
                    in_scheme=in_scheme,
                    parents=parents,
                    module_name=module_name,
                    search_module=module_name,
                    deprecated=[
                        value
                        for chunk in _smn_predicate_chunks(rest, "owl:deprecated")
                        for value in _smn_boolean_values(chunk, texts_aside)
                    ],
                    replaced_by=[
                        value
                        for predicate in ("dcterms:isReplacedBy", "iao:0100001")
                        for chunk in _smn_predicate_chunks(rest, predicate)
                        for value in _smn_term_values(chunk, prefixes)
                    ],
                    exact_match=[
                        value
                        for chunk in _smn_predicate_chunks(rest, "skos:exactMatch")
                        for value in _smn_term_values(chunk, prefixes)
                    ],
                    see_also=[
                        value
                        for chunk in _smn_predicate_chunks(rest, "rdfs:seeAlso")
                        for value in _smn_term_values(chunk, prefixes)
                    ],
                )
            )

    if not rows:
        return _smn_index_empty()

    frame = pd.DataFrame(rows, columns=list(SMN_INDEX_COLUMNS))
    return frame.drop_duplicates(subset=["iri"], keep="first").reset_index(drop=True)


def _smn_index_row(
    *,
    iri: str,
    type_iris: List[str],
    labels: List[str],
    alt_labels: List[str],
    definition: List[str],
    in_scheme: List[str],
    parents: List[str],
    module_name: str,
    search_module: Optional[str] = None,
    deprecated: Sequence[str] = (),
    replaced_by: Sequence[str] = (),
    exact_match: Sequence[str] = (),
    see_also: Sequence[str] = (),
) -> dict:
    """One row of the smn term index, and the one place its role hints are emitted.

    Both smn readers build their rows here -- the module reader for the latest
    ontology and the release reader for a pinned one -- so a term reaches
    ranking and the role-type validator with the same hints whichever way smn
    was read. ``module_name`` is the evidence ``_smn_role_flags()`` reads;
    ``search_module`` is the module name the module reader also folds into
    ``search_text`` (the release reader has none to fold). Mirrors metasalmon's
    ``.smn_index_row()``.

    ``deprecated``, ``replaced_by``, ``exact_match`` and ``see_also`` are what the
    vocabulary says about a term it has retired. They change the definition that a
    person reads (``_mark_retired_term()``), and not the hints or the text a query
    is matched with, which are made from the vocabulary's own definition.
    """
    label = labels[0] if labels else _smn_subject_local_name(iri)
    definition_text = " | ".join(definition) if definition else ""
    resource_kind = _smn_resource_kind(type_iris)
    role_flags = _smn_role_flags(
        label=label,
        definition=definition_text,
        resource_kind=resource_kind,
        module_name=module_name,
        in_scheme=" | ".join(in_scheme),
        parent_iris=" | ".join(parents),
        type_iris=" | ".join(type_iris),
        iri=iri,
    )
    search_parts = [
        label,
        " ".join(alt_labels),
        definition_text,
        " ".join(in_scheme),
        " ".join(parents),
        _smn_subject_local_name(iri),
    ]
    if search_module is not None:
        search_parts.append(search_module)

    return {
        "iri": iri,
        "label": label,
        "alt_labels": " | ".join(alt_labels),
        "definition": _mark_retired_term(
            definition_text, deprecated, replaced_by, exact_match, see_also
        ),
        "resource_kind": resource_kind if resource_kind is not None else "Resource",
        "in_scheme": " | ".join(in_scheme),
        "parent_iris": " | ".join(parents),
        "type_iris": " | ".join(type_iris),
        "search_text": " ".join(search_parts).lower(),
        "is_variable": bool(role_flags["is_variable"]),
        "is_property": bool(role_flags["is_property"]),
        "is_entity": bool(role_flags["is_entity"]),
        "is_constraint": bool(role_flags["is_constraint"]),
        "is_method": bool(role_flags["is_method"]),
        "is_statistical_modifier": bool(role_flags["is_statistical_modifier"]),
        "role_hints": _smn_role_hints(role_flags),
    }


# The type every individual in a release carries because the serializer
# declares it, and no smn module asserts it. Kept as type evidence, its word
# "individual" gave every SKOS concept an entity hint.
_SERIALIZER_TYPES = (f"{_OWL_NS}NamedIndividual",)

# What `_smn_release_index()` gathers for a subject: the element that names its
# value, and whether the value is a resource (``rdf:resource``) or a literal.
_RELEASE_PREDICATES: Tuple[Tuple[str, str, bool], ...] = (
    ("type", f"{{{_RDF_NS}}}type", True),
    ("label", f"{{{_RDFS_NS}}}label", False),
    ("pref_label", f"{{{_SKOS_NS}}}prefLabel", False),
    ("alt_label", f"{{{_SKOS_NS}}}altLabel", False),
    ("iao_definition", f"{{{_OBO_NS}}}IAO_0000115", False),
    ("skos_definition", f"{{{_SKOS_NS}}}definition", False),
    ("comment", f"{{{_RDFS_NS}}}comment", False),
    ("in_scheme", f"{{{_SKOS_NS}}}inScheme", True),
    ("sub_class_of", f"{{{_RDFS_NS}}}subClassOf", True),
    ("broader", f"{{{_SKOS_NS}}}broader", True),
    ("equivalent_class", f"{{{_OWL_NS}}}equivalentClass", True),
    ("sub_property_of", f"{{{_RDFS_NS}}}subPropertyOf", True),
    ("deprecated", f"{{{_OWL_NS}}}deprecated", False),
    ("replaced_by", f"{{{_DCTERMS_NS}}}isReplacedBy", True),
    ("obo_replaced_by", f"{{{_OBO_NS}}}IAO_0100001", True),
    ("exact_match", f"{{{_SKOS_NS}}}exactMatch", True),
    ("see_also", f"{{{_RDFS_NS}}}seeAlso", True),
)


def _element_iri(tag: str) -> str:
    """The IRI an element's ElementTree tag names: its namespace and local name."""
    if tag.startswith("{"):
        namespace, _, local = tag[1:].partition("}")
        return namespace + local
    return tag


def _release_literal(element: "ET.Element") -> str:
    """An element's text, its whitespace runs collapsed as metasalmon collapses them.

    R's ``gsub("\\s+", " ", perl = TRUE)`` matches ASCII whitespace only, and
    ``trimws()`` then trims the spaces left at either end.
    """
    return re.sub(r"[ \t\n\r\f\v]+", " ", "".join(element.itertext())).strip(" ")


def _smn_release_index(xml_text: Union[str, bytes]) -> pd.DataFrame:
    """The smn term index of one release snapshot, read from its RDF/XML.

    A release is one merged graph, ``docs/releases/<version>/smn.owl`` in the
    salmon-domain-ontology repository, so it has no modules for
    ``parse_smn_ttl_modules()`` to read, and its Turtle is a serializer's
    output, which that reader's line-based parse does not read (it found no
    terms in the 0.0.3 release). The RDF/XML is read with an XML parser and
    every row is built by ``_smn_index_row()``, so the terms carry the hints
    the module reader gives them. Two things differ between a release and the
    modules, and each is read so that the hints still agree:

    * The serializer declares every individual ``owl:NamedIndividual``, which no
      smn module asserts. The declaration is left out of the type evidence.
    * A release says nothing about which module a term came from. smn keeps its
      shared SKOS schemes and concepts, and only those, in
      ``07-controlled-vocabularies`` (its ``ontology/modules/README.md``, and
      Layer B of its CONVENTIONS.md), so a term typed ``skos:Concept`` or
      ``skos:ConceptScheme`` is read as that module's. The only other module
      the hints read is ``01-entity-systematics``, whose entity hint rests on
      the module alone, so a release cannot reproduce it.

    Measured on the smn main branch at 0e42037 (its modules against its own
    merged build): 126 of 129 shared terms carry the same hints. The other
    three are GeographicFeature, which loses the hint ``01-entity-systematics``
    gave it, and YearBasis and AgeNotation, whose label and definition sit in a
    module the module reader drops as a duplicate block. Mirrors metasalmon's
    ``.smn_release_index()``, and the two are held to one fixture.
    """
    root = ET.fromstring(xml_text)
    if root.tag != f"{{{_RDF_NS}}}RDF":
        return _smn_index_empty()

    about_attr = f"{{{_RDF_NS}}}about"
    resource_attr = f"{{{_RDF_NS}}}resource"
    description_tag = f"{{{_RDF_NS}}}Description"
    fields: Dict[str, Dict[str, List[str]]] = {}

    for node in root:
        iri = node.attrib.get(about_attr)
        if not iri or not re.search(r"^https?://w3id\.org/smn/", iri):
            continue
        # One subject can be spread over several nodes; its values are gathered
        # predicate by predicate, in the order the module reader reads them.
        gathered = fields.setdefault(iri, {name: [] for name, _, _ in _RELEASE_PREDICATES})
        # A typed node element (`<owl:Class rdf:about=...>`) states its type;
        # `rdf:Description` states none.
        if node.tag != description_tag:
            gathered["type"].append(_element_iri(node.tag))
        for name, tag, is_resource in _RELEASE_PREDICATES:
            for child in node:
                if child.tag != tag:
                    continue
                if is_resource:
                    value = child.attrib.get(resource_attr)
                else:
                    value = _release_literal(child)
                if value:
                    gathered[name].append(value)

    rows: List[dict] = []
    for iri, gathered in fields.items():
        type_iris = [
            value
            for value in _unique_preserving_order(gathered["type"])
            if value not in _SERIALIZER_TYPES
        ]
        if f"{_OWL_NS}Ontology" in type_iris:
            continue
        resource_kind = _smn_resource_kind(type_iris)
        module_name = (
            "07-controlled-vocabularies"
            if resource_kind in ("Concept", "ConceptScheme")
            else ""
        )
        rows.append(
            _smn_index_row(
                iri=iri,
                type_iris=type_iris,
                labels=_unique_preserving_order(gathered["label"] + gathered["pref_label"]),
                alt_labels=_unique_preserving_order(gathered["alt_label"]),
                definition=_unique_preserving_order(
                    gathered["iao_definition"] + gathered["skos_definition"] + gathered["comment"]
                ),
                in_scheme=_unique_preserving_order(gathered["in_scheme"]),
                parents=_unique_preserving_order(
                    gathered["sub_class_of"]
                    + gathered["broader"]
                    + gathered["equivalent_class"]
                    + gathered["sub_property_of"]
                ),
                module_name=module_name,
                deprecated=gathered["deprecated"],
                replaced_by=gathered["replaced_by"] + gathered["obo_replaced_by"],
                exact_match=gathered["exact_match"],
                see_also=gathered["see_also"],
            )
        )

    if not rows:
        return _smn_index_empty()
    return pd.DataFrame(rows, columns=list(SMN_INDEX_COLUMNS))


__all__ = ["SMN_INDEX_COLUMNS", "parse_smn_ttl_modules"]
