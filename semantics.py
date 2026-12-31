from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from typing import Callable, Optional, Sequence
import warnings

try:
    import pandas as pd
except ImportError as exc:  # pragma: no cover - import guard
    raise ImportError("metasalmonpy requires pandas; install via `pip install pandas`.") from exc

import re

from .metadata import (
    R_SPACE_CLASS,
    _is_review_iri,
    is_text_like_field_name,
    normalize_codes,
    normalize_dataset_meta,
    normalize_dictionary,
    normalize_table_meta,
    scalar_text,
)
from .term_search import _search_failed_sources, find_terms
from .term_search_smn import _is_retired_term
from .dwc_dp import suggest_dwc_mappings
from .semantic_review_deprecation import deprecated_llm_entry_point

ROLE_MAP = {
    "term_iri": "variable",
    "property_iri": "property",
    "entity_iri": "entity",
    "unit_iri": "unit",
    "constraint_iri": "constraint",
    # sdp-0.3.0 removed the dictionary method slot; the statistical modifier
    # is part of variable identity (I-ADOPT StatisticalModifier) and is the
    # sixth dictionary slot. The code-level `method` role survives for
    # codes.csv term_iri targets only (S10 chunk B).
    "statistical_modifier_iri": "statistical_modifier",
}


def _is_missing(value) -> bool:
    if value is None:
        return True
    try:
        if pd.isna(value):
            return True
    except Exception:
        pass
    return isinstance(value, str) and value.strip() == ""


def _semantic_code_value_is_empty(code_value) -> bool:
    """Whether a ``codes.csv`` row's ``code_value`` is empty, which gives the
    row no semantic target in any role.

    Hub item B-277, the mirror half of metasalmon's B-276, ruled by Brett
    2026-09-25. The codes schema defines ``term_iri`` as "the specific term
    that code_value represents" and lets a row leave ``code_value`` empty when
    it supplies ``vocabulary_iri`` instead, so such a row has no code value for
    a term to represent.

    Empty is a missing value (``NaN``, ``pd.NA``, ``None``), or text that is
    blank once trimmed: the review console reads a code value trimmed, so a
    blank one had no address there either. The trim is :func:`scalar_text`'s,
    which strips what R's ``trimws()`` strips and nothing more, so U+00A0 is a
    code value here as it is in R. :func:`_is_missing` strips all Unicode
    whitespace, which would read that code as empty. The texts ``NA`` and
    ``nan`` are code values, not empty ones.

    One predicate for both places the rule is applied: target discovery in
    :func:`suggest_semantics`, which forms no target for such a row, and
    ``review_semantics()``, which drops one from suggestions recorded before
    the rule existed. Mirrors R's ``.ms_semantic_code_value_is_empty()``.
    """
    return not scalar_text(code_value)


def _first_non_empty(*values) -> str:
    for value in values:
        if isinstance(value, (list, tuple)):
            nested = _first_non_empty(*value)
            if nested:
                return nested
        elif not _is_missing(value):
            return str(value)
    return ""


def _clean_query(value: str) -> str:
    value = re.sub(r"[._]+", " ", str(value))
    value = re.sub(r"\s+", " ", value)
    return value.strip()


def _clean_measurement_text(value) -> str:
    """Discovery's clean_query(): split camel case before cleaning separators."""
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", scalar_text(value))
    return re.sub(rf"[._{R_SPACE_CLASS}]+", " ", text).strip(" ")


_MEASUREMENT_PLACEHOLDER = re.compile(
    rf"^[{R_SPACE_CLASS}]*(REVIEW REQUIRED|MISSING DESCRIPTION|MISSING METADATA)"
    rf"[{R_SPACE_CLASS}]*:[{R_SPACE_CLASS}]*", re.I
)


def _strip_measurement_placeholder(value) -> str:
    text = _MEASUREMENT_PLACEHOLDER.sub("", scalar_text(value))
    text = re.sub(rf"^[{R_SPACE_CLASS}]*define what[{R_SPACE_CLASS}]+'?", "", text, flags=re.I)
    text = re.sub(rf"'?[{R_SPACE_CLASS}]*means in table.*$", "", text, flags=re.I | re.S)
    return _clean_measurement_text(text)


def _measurement_description(row) -> str:
    value = row.get("column_description")
    # Keep the existing exclusion of draft IRIs and MISSING text. The new
    # reader also skips R's REVIEW REQUIRED: placeholder before using a header.
    if isinstance(value, str) and (value.upper().startswith("MISSING ") or _is_review_iri(value)):
        return ""
    text = scalar_text(value)
    return "" if _MEASUREMENT_PLACEHOLDER.match(text) else _strip_measurement_placeholder(text)


def _table_context_has(row, dictionary, pattern: str) -> bool:
    """Mirror R's ``context_has(table_context(row, dict), pattern)``.

    True when any OTHER column of the same dataset/table names the pattern in
    its name, label, or description.
    """
    if dictionary is None or len(dictionary) == 0:
        return False
    context = dictionary
    for key in ("dataset_id", "table_id"):
        if key not in context.columns:
            return False
        context = context[
            context[key].apply(_scalar_text) == _scalar_text(row.get(key))
        ]
    if "column_name" in context.columns:
        context = context[
            context["column_name"].apply(_scalar_text)
            != _scalar_text(row.get("column_name"))
        ]
    for column in ("column_name", "column_label", "column_description"):
        if column not in context.columns:
            continue
        for value in context[column]:
            text = _scalar_text(value)
            if text and re.search(pattern, text, re.IGNORECASE):
                return True
    return False


def _measurement_query(
    row, role: str, base_query: str, dictionary=None, table_data=None
) -> tuple[str, str]:
    name = _strip_measurement_placeholder(row.get("column_name"))
    label = _strip_measurement_placeholder(row.get("column_label"))
    count_like = _is_count_like_measurement(row, f"{name} {label} {base_query}".lower())
    if role == "unit":
        unit = _strip_measurement_placeholder(row.get("unit_label"))
        if unit:
            return unit, "unit_label"
        unit, basis = _extract_measurement_header_unit(row.get("column_label"), row.get("column_name"))
        if unit:
            return unit, basis
        unit = _paired_unit_query_from_data(row.get("column_name"), table_data)
        if unit:
            return unit, "paired_unit"
        return ("count", "count_like_fallback") if count_like else ("", "missing_unit_context")
    if role == "constraint":
        # Mirror of R's constraint branch (present since era 0.1.7 but never
        # ported — an undocumented divergence the chunk-B differential caught:
        # the raw description leaked into the constraint search).
        base_lower = base_query.lower()
        if re.search(r"\bnatural\b", base_lower):
            return "natural origin", "role_shaping"
        if re.search(r"\bhatchery\b", base_lower):
            return "hatchery origin", "role_shaping"
        return base_query, "column_context"
    if role == "entity":
        # Mirror of R's entity branch (same story as the constraint branch).
        if _table_context_has(row, dictionary, "stock"):
            return "stock", "role_shaping"
        if _table_context_has(row, dictionary, "population"):
            return "population", "role_shaping"
        if re.search(r"spawner", base_query.lower()):
            return "population", "role_shaping"
        return base_query, "column_context"
    if role == "statistical_modifier":
        # Part of variable identity, and deliberately conservative: a
        # statistical-modifier target is emitted only when the column text
        # names an aggregation, so plain measurements do not gain a slot.
        # Checked across name, label, AND description -- the aggregation is
        # often only in the column name (`mean_temperature`), and underscores
        # do not form \b word boundaries, so they are split first (mirrors
        # metasalmon's measurement_role_query; a placeholder description
        # contributes nothing, exactly as R's desc_query does).
        description = row.get("column_description")
        desc_query = "" if _MEASUREMENT_PLACEHOLDER.match(scalar_text(description)) else _strip_measurement_placeholder(description)
        modifier_text = f"{desc_query} {label} {name}".lower()
        if re.search(r"\b(total|cumulative|sum)\b", modifier_text):
            return "total", "aggregation_evidence"
        if re.search(r"\b(mean|average)\b", modifier_text):
            return "mean", "aggregation_evidence"
        if re.search(r"\bmax(imum)?\b", modifier_text):
            return "maximum", "aggregation_evidence"
        if re.search(r"\bmin(imum)?\b", modifier_text):
            return "minimum", "aggregation_evidence"
        if re.search(r"\bpeak\b", modifier_text):
            return "peak", "aggregation_evidence"
        return "", "no_aggregation_evidence"
    if role in ("variable", "property") and count_like:
        # R evaluates the count-like *test* over name + label + base query, but
        # shapes the query from `base_lower` -- the base query alone. Feeding
        # the wider text to the shaper would let a column name ("smolt count")
        # override a description that never mentions the life stage.
        return _count_like_role_query(role, base_query.lower()), "role_shaping"
    return base_query, "column_context"


# --- Column queries for controlled (categorical and attribute) columns -------
#
# The Python twin of the non-measurement helpers inside metasalmon's
# ``.ms_semantic_discover_targets()``: which of these columns get a ``term_iri``
# target, the role each is searched under, and the words searched for. Until
# hub item B-598 this package searched every categorical column as a
# ``variable`` for its description, or for the text of the
# ``MISSING DESCRIPTION:`` note where there was none.

_ATTRIBUTE_TOKEN_EXPANSIONS = (
    ("cu", "conservation unit"),
    ("cus", "conservation units"),
    ("waterbody", "water body"),
    ("cde", "code"),
    ("dtt", "date time"),
    ("yr", "year"),
    ("pfma", "pacific fisheries management area"),
    ("yn", "indicator"),
    ("avg", "average"),
)

_NAMED_TAXA = (
    "atlantic salmon",
    "chinook salmon",
    "coho salmon",
    "sockeye salmon",
    "chum salmon",
    "pink salmon",
    "steelhead trout",
    "rainbow trout",
    "cutthroat trout",
    "salmo salar",
)

_LONG_FORMAT_HELPER_COLUMNS = frozenset(
    (
        "parameter",
        "unit",
        "unit_code",
        "vmv_code",
        "flag",
        "status",
        "grade",
        "method_detect_limit",
        "station_name",
        "location name",
    )
)


def _has_words(pattern: str, text: str) -> bool:
    return bool(re.search(rf"\b(?:{pattern})\b", text, re.ASCII))


def _expand_attribute_tokens(value) -> str:
    text = _clean_measurement_text(value).lower()
    for token, words in _ATTRIBUTE_TOKEN_EXPANSIONS:
        text = re.sub(rf"\b{token}\b", words, text, flags=re.ASCII)
    return _clean_measurement_text(text)


def _attribute_column_texts(row) -> tuple[str, str]:
    """The text to search for by default, and all the column's text.

    The first is the description, else the label, else the name. A placeholder
    description counts as none.
    """
    description = row.get("column_description")
    if _MEASUREMENT_PLACEHOLDER.match(scalar_text(description)):
        description = ""
    texts = [
        _strip_measurement_placeholder(value)
        for value in (description, row.get("column_label"), row.get("column_name"))
    ]
    base = next((text for text in texts if text), "")
    return _expand_attribute_tokens(base), _expand_attribute_tokens(" ".join(texts))


def _named_taxon(text: str) -> str:
    for taxon in _NAMED_TAXA:
        if _has_words(taxon, text):
            return taxon
    latin = re.search(r"\boncorhynchus\s+[a-z]+\b", text, re.ASCII)
    return latin.group(0) if latin else ""


def _attribute_search_role(all_text: str) -> str:
    if _named_taxon(all_text) and _has_words("confirm|confirmed|identify|identified|species|taxon", all_text):
        return "entity"
    if _has_words("method|protocol|procedure|gear|enumeration", all_text):
        return "method"
    if _has_words(
        "watershed|water body|river|stream|location|site|area|conservation unit|management unit", all_text
    ):
        return "entity"
    if _has_words(
        "stage|classification|class|type|status|context|origin|accuracy|precision|reliability|index", all_text
    ):
        return "constraint"
    if _has_words("species|taxon|population|stock", all_text):
        return "entity"
    return "variable"


def _attribute_query(row, role: str, dictionary) -> str:
    base, text = _attribute_column_texts(row)
    if not base:
        return ""
    if role == "method" and _has_words("method", text):
        if _has_words("estimate", text):
            return "estimate method"
        if _has_words("count(?:ing)?", text):
            return "counting method"
        if _has_words("catch", text):
            return "capture method"
    if role == "constraint":
        if _has_words("run", text) and _has_words("type", text):
            return "run context"
        if _has_words("estimate", text) and _has_words("stage", text):
            return "spawner stage context"
        if _has_words("estimate", text) and _has_words("classification", text):
            return "abundance data type"
        if _has_words("origin", text):
            return "origin"
    if role == "entity":
        taxon = _named_taxon(text)
        if taxon:
            return taxon
        for pattern, query in (
            ("conservation unit", "conservation unit"),
            ("aquaculture management unit", "aquaculture management unit"),
            ("management unit", "management unit"),
            ("species|taxon", "species"),
            ("population", "population"),
            ("watershed", "watershed"),
            ("water body|river|stream", "water body"),
            ("site|location", "site"),
        ):
            if _has_words(pattern, text):
                return query
        if _has_words("area", text):
            if _table_context_has(row, dictionary, "waterbody|watershed|river|stream"):
                return "water body"
            return "area"
    return base


def _is_long_format_helper(row, dictionary) -> bool:
    """A companion column of a long table with ``value``, variable and unit columns."""
    if _scalar_text(row.get("column_name")).lower() not in _LONG_FORMAT_HELPER_COLUMNS:
        return False
    same = pd.Series(True, index=dictionary.index)
    for key in ("dataset_id", "table_id"):
        value = _scalar_text(row.get(key))
        if value and key in dictionary.columns:
            same &= dictionary[key].apply(_scalar_text) == value
    names = set(dictionary.loc[same, "column_name"].apply(_scalar_text).str.lower())
    return (
        "value" in names
        and bool(names & {"variable_name", "measurement_name", "parameter_name", "parameter", "analyte_name"})
        and bool(names & {"unit_code", "unit", "unit_label"})
    )


def _attribute_target_role(row, has_codes: bool, dictionary) -> str:
    """The role to search a controlled column under, or ``""`` for no target.

    A categorical column has a target, and so has an attribute with a code list
    or with text that names a place. Free text, and the companion columns of a
    long table, have none. metasalmon also leaves out a categorical column that
    has no code list and names no place (hub item B-600).
    """
    column_role = _scalar_text(row.get("column_role")).lower()
    if column_role not in {"categorical", "attribute"}:
        return ""
    if is_text_like_field_name(row.get("column_name")) or _is_long_format_helper(row, dictionary):
        return ""
    _, text = _attribute_column_texts(row)
    role = _attribute_search_role(text)
    names_place = role == "entity" and _has_words("watershed|water body|river|stream|location|site", text)
    return role if column_role == "categorical" or has_codes or names_place else ""


# metasalmon v0.1.7 widened the organism vocabulary: smolt, fry and juvenile
# are biology-bearing tokens, so "total smolts" is a count-like measurement and
# keeps its life-stage word instead of collapsing to a bare "count".
_ORGANISM_RE = re.compile(
    r"\b(spawner|spawners|fish|salmon|organism|organisms|recruit|recruits"
    r"|smolt|smolts|fry|juvenile|juveniles|population|populations"
    r"|adult|adults)\b"
)
_EXPLICIT_COUNT_RE = re.compile(r"\b(count|counts|number|numbers|num|abundance)\b")
_INTEGERISH_VALUE_TYPES = ("integer", "int", "number", "numeric", "double")
# A column that names a physical quantity measures that quantity, whatever
# organism it is measured on (hub item B-441, mirroring metasalmon's B-440).
_PHYSICAL_QUANTITY_RE = re.compile(
    r"\b(length|len|weight|wt|mass|depth|height|width|diameter|girth|distance"
    r"|temperature|temp)\b"
)

# A unit named by the last token of a column name or label: `fish_length_mm`,
# `fork_length_cm`, `weightKg`, `depth_m` (hub item B-441, the mirror of
# metasalmon's B-440 and its trailing_unit_token()). Without it, a numeric
# column whose name mentioned fish was taken for a count and seeded the QUDT
# COUNT unit. Only length and mass units are read; `cms`, `m2` and `km/h` are
# not.
#
# Metres and grams are read only beside a word for the quantity they measure,
# because a bare `m` or `g` suffix is as often "males" or "group", and
# `water_meter` is a device. Millimetres, centimetres and kilograms are not
# ambiguous in a column name, so they need no such word.
_UNIT_SUFFIX_UNITS = (
    (re.compile(r"mm|millimet(?:er|re)s?"), "millimeter"),
    (re.compile(r"cm|centimet(?:er|re)s?"), "centimeter"),
    (re.compile(r"m|met(?:er|re)s?"), "meter"),
    (re.compile(r"g|gram(?:me)?s?"), "gram"),
    (re.compile(r"kg|kilogram(?:me)?s?"), "kilogram"),
)
_UNIT_SUFFIX_LENGTH_WORDS = frozenset(
    {
        "length", "len", "depth", "height", "width", "distance", "dist",
        "elevation", "elev", "altitude", "diameter",
    }
)
_UNIT_SUFFIX_MASS_WORDS = frozenset({"weight", "wt", "mass"})
# Tokens that, just before the last one, make it the denominator of a ratio
# (`mg_kg`, `eggs_per_kg`) rather than the unit of the whole column.
_UNIT_SUFFIX_RATIO_LEADS = frozenset(
    {
        "per", "ng", "ug", "mg", "g", "kg", "mm", "cm", "m", "km",
        "ml", "l", "mol", "mmol", "umol", "ppm", "ppt",
    }
)


def _trailing_unit_token(text) -> tuple[str, list[str]]:
    """The unit a header's last token names, and the tokens before it.

    Returns ``(unit, stem)``: the normalized unit query (``""`` when there is
    none) and the lower-cased tokens before the last one, so the variable
    query can leave the unit token out. Parenthesised text is ignored, and
    camel case splits, as metasalmon's ``clean_query()`` splits it.
    """
    cleaned = _clean_measurement_text(re.sub(r"\([^)]*\)", " ", scalar_text(text))).lower()
    tokens = [token for token in re.split(r"[^a-z0-9]+", cleaned) if token]
    # A name that is only a unit (`mm`) names no measurement to attach it to.
    if len(tokens) < 2:
        return "", tokens
    stem = tokens[:-1]
    # A compound unit is a ratio: `mercury_mg/kg` is a concentration, and its
    # last token is only the denominator, so reading it would draft kilogram
    # for something that is not a mass. Nothing is read, which leaves the
    # unit unresolved.
    if re.search(r"/\s*[a-z0-9]+\s*$", cleaned) or stem[-1] in _UNIT_SUFFIX_RATIO_LEADS:
        return "", stem

    last = tokens[-1]
    unit = next(
        (name for pattern, name in _UNIT_SUFFIX_UNITS if pattern.fullmatch(last)),
        "",
    )
    if unit == "meter" and not _UNIT_SUFFIX_LENGTH_WORDS.intersection(stem):
        unit = ""
    elif unit == "gram" and not _UNIT_SUFFIX_MASS_WORDS.intersection(stem):
        unit = ""
    return unit, stem


_IN_MEASUREMENT_UNIT = re.compile(
    r"\bin\s+(square\s+met(?:er|re)s?|met(?:er|re)s?|centimet(?:er|re)s?|"
    r"millimet(?:er|re)s?|degree\s+celsius|celsius|kilomet(?:er|re)\s+per\s+hour|"
    r"km/h|cms|cumecs|m3/s)\b", re.ASCII
)


def _normalize_measurement_unit_query(value) -> str:
    """Read only the units R recognizes for discovery (not candidate comparison)."""
    text = scalar_text(value).lower().replace("â", "").replace("°", " degree ").replace("³", "3")
    text = _clean_measurement_text(re.sub(r"[^a-z0-9/ ]+", " ", _clean_measurement_text(text)))
    if re.search(r"\b(degree\s*c|deg\s*c|celsius)\b", text):
        return "degree celsius"
    if text in {"cms", "cumec", "cumecs", "m3/s", "m3 s"}:
        return "cubic meter per second"
    if text in {"km/h", "km h", "kph"}:
        return "kilometer per hour"
    if re.fullmatch(r"square\s+met(?:er|re)s?|sq\s*m|m2", text):
        return "square meter"
    return next((name for pattern, name in _UNIT_SUFFIX_UNITS if pattern.fullmatch(text)), "")


def _extract_measurement_header_unit(*headers) -> tuple[str, str]:
    """Try every reader on the label before consulting the column name."""
    for header in headers:
        text = scalar_text(header)
        pieces = [p.strip(" \t\r\n") for p in re.findall(r"\(([^)]{1,20})\)", text)]
        last_piece = next((piece for piece in reversed(pieces) if piece), "")
        unit = _normalize_measurement_unit_query(last_piece) or _normalize_measurement_unit_query(text)
        if unit:
            return unit, "unit_header"
        cleaned = _clean_measurement_text(re.sub(r"\([^)]*\)", " ", text)).lower()
        match = _IN_MEASUREMENT_UNIT.search(cleaned)
        if match:
            unit = _normalize_measurement_unit_query(match[1])
            if unit:
                return unit, "unit_header"
        unit, _ = _trailing_unit_token(text)
        if unit:
            return unit, "unit_suffix"
    return "", ""


def _paired_unit_query_from_data(column_name, table_data) -> str:
    """Read the most frequent raw unit in a Value column's sibling Unit column."""
    name = "" if pd.isna(column_name) else str(column_name)
    if not name.lower().endswith("value") or not isinstance(table_data, pd.DataFrame):
        return ""
    sibling = name[:-5].lower() + "unit"
    for index, column in enumerate(table_data.columns):
        if str(column).lower() == sibling:
            counts = Counter(filter(None, map(scalar_text, table_data.iloc[:, index])))
            if counts:
                # Rank raw spellings before normalization: an unknown modal unit
                # stays unresolved. Break ties by Unicode codepoint, not locale.
                winner = min(counts, key=lambda value: (-counts[value], value))
                return _normalize_measurement_unit_query(winner)
            break
    return ""


def _normalize_measurement_header_query(value) -> str:
    text = re.sub(r"\([^)]*\)", " ", _clean_measurement_text(value))
    text = _clean_measurement_text(re.split(r"\s/\s", text, maxsplit=1, flags=re.ASCII)[0]).lower()
    text = _IN_MEASUREMENT_UNIT.sub(" ", text)
    unit, stem = _trailing_unit_token(text)
    if unit:
        text = " ".join(stem)
    replacements = {"temp": "temperature", "spd": "speed", "dir": "direction",
                    "max": "maximum", "min": "minimum", "grnd": "ground"}
    text = re.sub(r"\b(temp|spd|dir|max|min|grnd)\b", lambda m: replacements[m[0]], text, flags=re.ASCII)
    for phrase, query in (("total rain", "rainfall"), ("total snow", "snowfall"),
                          ("water level", "water level"), ("discharge", "discharge")):
        if re.search(rf"\b{phrase}\b", text):
            return query
    return _clean_measurement_text(text)


def _is_count_like_measurement(row, text: str) -> bool:
    """Mirror ``is_count_like_measurement`` (metasalmon v0.1.7, and B-440)."""
    if not text.strip():
        return False
    value_type = _scalar_text(row.get("value_type")).lower()
    has_explicit_count = _EXPLICIT_COUNT_RE.search(text) is not None
    # `fish_length_mm` is a length, not a count of fish: searching it as a
    # count seeded the QUDT COUNT unit and a count variable (hub item B-441,
    # mirroring B-440). Only an explicit count word overrides it.
    if _PHYSICAL_QUANTITY_RE.search(text) is not None and not has_explicit_count:
        return False
    has_total = re.search(r"\btotal\b", text) is not None
    has_organism = _ORGANISM_RE.search(text) is not None
    looks_integer = value_type in _INTEGERISH_VALUE_TYPES
    return (
        has_explicit_count
        or (has_total and has_organism)
        or (re.search(r"\babundance\b", text) is not None
            and (has_organism or looks_integer))
        or (looks_integer and has_organism)
    )


def _count_like_role_query(role: str, text: str) -> str:
    """Mirror the count-like branch of ``measurement_role_query`` (v0.1.7).

    0.1.7 added the effective-female-spawner special case and the recruit /
    smolt / fry whole-variable queries, so a life stage survives into the
    search instead of every count-like column asking for "count".
    """
    if re.search(r"spawner", text):
        if role == "variable":
            if (
                re.search(r"\beffective\b", text) and re.search(r"\bfemale\b", text)
            ) or re.search(r"\beggs?\s+not\s+spawned\b", text):
                return "effective female spawner abundance"
            if re.search(r"adult", text):
                return "adult spawner count"
        return "spawner abundance"

    if role == "variable":
        if re.search(r"\brecruits?\b", text):
            return "recruit abundance"
        if re.search(r"\bsmolts?\b", text):
            return "smolt abundance"
        if re.search(r"\bfry\b", text):
            return "fry abundance"

    if re.search(r"\babundance\b", text):
        return "abundance"
    return "count"


def _split_role_hints(value) -> list[str]:
    if _is_missing(value):
        return []
    return [part.strip() for part in re.split(r"\|", str(value)) if part.strip()]


def _role_hint_status(role: str, role_hints) -> str:
    hints = _split_role_hints(role_hints)
    if not hints:
        return "unknown"
    if role in hints:
        return "match"
    if role == "variable" and "property" in hints:
        return "mismatch_property"
    if role == "property" and "variable" in hints:
        return "mismatch_variable"
    return "unknown"


def _role_hint_bonus(status: str) -> float:
    return {"match": 0.35, "mismatch_property": -0.35, "mismatch_variable": -0.35}.get(status, 0.0)


def _role_hint_explanation(status: str, role: str):
    if status == "match":
        return f"Candidate carries a {role} role hint."
    if status == "mismatch_property":
        return "Candidate carries a property hint; kept lower for variable destination."
    if status == "mismatch_variable":
        return "Candidate carries a variable hint; kept lower for property destination."
    return pd.NA


# --- candidate identity, the shortlist retriever and the second-pass merge ---
#
# Counterparts of metasalmon's .ms_semantic_candidate_identity() and
# .ms_semantic_text_hash() (R/semantic-suggestions.R) and of
# .ms_retrieve_semantic_target_candidates() and
# .ms_merge_semantic_target_candidates() (R/semantics-helpers.R), for hub item
# B-363. The retriever is the loop that used to sit inline in
# suggest_semantics(); B-363 moved it unchanged and hub item B-382 gave its
# first pass R's rule, so both passes now retrieve as R does.
# tests/test_semantic_retrieval.py pins both passes, the merge and the identity
# against what R gives for the same inputs, and suggest_semantics()'s output
# against a capture re-taken under B-382.


def _semantic_trim_string(value, default=None):
    """``.ms_semantic_trim_string()``: the first value, trimmed as R trims."""
    if isinstance(value, pd.Series):
        value = value.iloc[0] if len(value) else None
    elif isinstance(value, (list, tuple)):
        value = value[0] if value else None
    if _is_missing(value):
        return default
    text = str(value).strip(" \t\r\n")
    return text if text else default


def _semantic_text_hash(parts) -> str:
    """``.ms_semantic_text_hash()``: two rolling hashes over the code points.

    R joins the parts with a carriage return, takes ``utf8ToInt()`` of the
    result and folds it twice modulo two primes below 2^31; the sixteen hex
    digits are the concatenation. Integer arithmetic here reproduces R's
    double arithmetic exactly, because every intermediate stays below 2^53.
    """
    code_points = [ord(char) for char in "\r".join(parts)]
    if not code_points:
        return "0000000000000000"

    def rolling(multiplier: int, seed: int, modulus: int) -> str:
        value = seed
        for point in code_points:
            value = (value * multiplier + point) % modulus
        return f"{value:08x}"

    return rolling(131, 216613626, 2147483629) + rolling(137, 16777619, 2147483587)


#: ``.ms_semantic_target_cols()``: the frozen 19-column semantic target row, in
#: order (``AGENTS.md``'s frozen column contracts). The one copy: the review
#: packet (:mod:`.semantic_review_packet`) reads it from here.
_SEMANTIC_TARGET_COLUMNS = (
    "dataset_id",
    "table_id",
    "column_name",
    "code_value",
    "dictionary_role",
    "search_role",
    "target_scope",
    "target_sdp_file",
    "target_sdp_field",
    "target_row_key",
    "target_label",
    "target_description",
    "search_query",
    "target_query_basis",
    "target_query_context",
    "column_label",
    "column_description",
    "code_label",
    "code_description",
)


_FINGERPRINT_COLUMNS = (
    "ontology",
    "label",
    "definition",
    "match_type",
    "role_hints",
    "resource_kind",
    "type_iris",
    "term_type",
)


def _is_na(value) -> bool:
    """``is.na()`` for one cell: a blank string is a value, not a missing one."""
    if value is None:
        return True
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False


def _semantic_candidate_identity(candidate_rows, role=None) -> list[str]:
    """R's identity of each candidate row, ``.ms_semantic_candidate_identity()``.

    ``<source>::<iri>`` when the row has an IRI (both trimmed, a missing
    source reading ``unknown``); otherwise ``blank::<role>::<fingerprint>``,
    the fingerprint hashing the role, the source and the eight fingerprint
    columns, so two IRI-less candidates that differ in any of them stay
    distinct. The role is the one passed, else the row's ``dictionary_role``,
    else its ``role``, else ``unknown``; a missing or blank role is
    ``unknown`` too. The merge deduplicates on this, and the retry
    bookkeeping counts candidate gain with it.
    """
    frame = pd.DataFrame() if candidate_rows is None else pd.DataFrame(candidate_rows)
    if len(frame) == 0:
        return []
    identities = []
    for _, row in frame.iterrows():
        if role is not None:
            role_value = role
        elif "dictionary_role" in frame.columns:
            role_value = row["dictionary_role"]
        elif "role" in frame.columns:
            role_value = row["role"]
        else:
            role_value = "unknown"
        if _is_na(role_value) or not str(role_value).strip():
            role_value = "unknown"
        role_value = str(role_value)
        iri = _semantic_trim_string(row.get("iri"))
        source = _semantic_trim_string(row.get("source"), default="unknown")
        if iri is not None:
            identities.append(f"{source}::{iri}")
            continue
        fingerprint = [role_value, source]
        for column in _FINGERPRINT_COLUMNS:
            value = row.get(column) if column in frame.columns else None
            fingerprint.append("" if _is_na(value) else str(value))
        identities.append(f"blank::{role_value}::{_semantic_text_hash(fingerprint)}")
    return identities


#: ``target_query_basis`` of a measurement column that is searched twice: for
#: its definition, which is the ``search_query``, and for its label or name.
_DEFINITION_AND_NAME = "definition_and_name"


def _measurement_name_query(target) -> str:
    """The query for a measurement column's term as if it had no definition.

    Worked out from the target alone, because the review packet searches again
    from a recorded target and has no dictionary row. The value type is not in a
    target, so a number is assumed.
    """
    row = {
        "column_name": target.get("column_name"),
        "column_label": target.get("column_label"),
        "value_type": "number",
    }
    header = _strip_measurement_placeholder(row["column_label"]) or _strip_measurement_placeholder(row["column_name"])
    query = _normalize_measurement_header_query(header)
    return _measurement_query(row, "variable", query)[0] if query else ""


def _shares_a_word(query, label) -> bool:
    """Whether a word of the query is a word of the label, singular or plural.

    A search can match a short name inside another word, such as "m" in
    "Abundance" or "esc" in "Escapement", and that match says nothing.
    """
    def words(value) -> set:
        found = re.findall(r"[a-z0-9]+", _clean_measurement_text(value).lower())
        return {word[:-1] if len(word) > 3 and word.endswith("s") else word for word in found}

    return not words(query).isdisjoint(words(label))


def _retrieve_semantic_target_candidates(
    target,
    source_policy: dict,
    max_per_role: int,
    search_fn: Callable,
    query: Optional[str] = None,
    retrieval_pass: int = 1,
) -> pd.DataFrame:
    """One target's shortlist, from one search or two.

    A measurement column with a definition is searched for the definition and
    for its name, and the shortlist holds the best scores of both (hub item
    B-602). A match for the name counts only when its label has a word of the
    name. A given ``query`` is searched alone.
    """
    found = _search_semantic_target(target, source_policy, max_per_role, search_fn, query, retrieval_pass)
    if query is not None or _scalar_text(target.get("target_query_basis")) != _DEFINITION_AND_NAME:
        return found
    name_query = _measurement_name_query(target)
    if not name_query or name_query.lower() == _scalar_text(target.get("search_query")).lower():
        return found

    def search_name(query, role=None, sources=None):
        answer = search_fn(query, role=role, sources=sources)
        if answer is None or answer.empty or "label" not in answer.columns:
            return answer
        return answer[[_shares_a_word(query, label) for label in answer["label"]]]

    by_name = _search_semantic_target(target, source_policy, max_per_role, search_name, name_query, retrieval_pass)
    if by_name.empty:
        return found
    return by_name if found.empty else _merge_semantic_target_candidates(found, by_name, max_per_role)


def _search_semantic_target(
    target,
    source_policy: dict,
    max_per_role: int,
    search_fn: Callable,
    query: Optional[str] = None,
    retrieval_pass: int = 1,
) -> pd.DataFrame:
    """The shortlist of one search: ``.ms_search_semantic_target()``.

    ``target`` is one discovered target, a mapping or a row of the
    ``semantic_targets`` frame. Its ``search_role`` (else ``dictionary_role``)
    chooses the sources under ``source_policy`` and is the role the search is
    asked for; ``query`` overrides the target's ``search_query`` for a second
    pass, and ``retrieval_pass`` is recorded on every row. Returns an empty
    frame, without searching, when there is no role or no query.

    The body is the loop ``suggest_semantics()`` ran inline before hub item
    B-363: the search answer's ``attrs`` dropped from the copy (hub B-370),
    the explicit allowlist applied on the way out as well as in (metasalmon
    0.1.7), one row per candidate identity (:func:`_semantic_candidate_identity`,
    so IRI-less candidates that differ in any fingerprint column all survive),
    the role-hint status and bonus, the sort on score (or bonus) then source,
    ontology, label and iri with a missing score left missing so that it sorts
    last, bonus or not, the cap floored at 1, and the target's own columns
    copied onto every row.

    **Both passes take R's rule** (hub B-382). Until then pass 1 kept one row
    per ``(source, iri)``, filled a missing score with 0 before adding the
    bonus, so an unscored hinted candidate could outrank a scored one, and
    capped at ``max_per_role`` as given, so a depth of 0 kept nothing. The
    packet exporter re-retrieves each pass-1 target through this function
    (B-327), so a pass-1 shortlist has to be the one metasalmon builds, and
    B-327 took the last three points of R's rule: the query is trimmed as
    ``trimws()`` trims it, a role with no sources to search is not searched,
    and only the 19 target columns are stamped onto a candidate row.
    ``tests/test_semantic_retrieval.py`` pins both passes against what R gives
    on shared inputs.
    """
    from .llm_review import policy_sources

    search_role = target.get("search_role")
    if _is_missing(search_role):
        search_role = target.get("dictionary_role")
    search_role = "" if _is_missing(search_role) else str(search_role)
    if not search_role:
        return pd.DataFrame()
    query_text = target.get("search_query") if query is None else query
    # R trims the query with ``trimws()`` -- space, tab, CR and LF, nothing
    # else -- and searches with, and records, the trimmed text (hub B-327).
    query_text = "" if _is_missing(query_text) else str(query_text).strip(" \t\r\n")
    if not query_text:
        return pd.DataFrame()
    target_sources = policy_sources(source_policy, search_role)
    if not target_sources:
        # A role with no sources to search -- an explicit, empty allowlist --
        # is not searched at all, as in R (hub B-327): the answer would be
        # filtered to nothing anyway, and a search_fn that must not run, ran.
        return pd.DataFrame()
    res = search_fn(query_text, role=search_role, sources=target_sources)
    if res is None or res.empty:
        return pd.DataFrame()
    # The copy is a candidate table, not a search answer, so it drops the
    # answer's attrs (hub B-370). find_terms() keeps a diagnostics DataFrame
    # there, and the pd.concat() that suggest_semantics() and
    # _merge_semantic_target_candidates() run over shortlists compares its
    # inputs' attrs whenever every input has some: a DataFrame has no single
    # truth value, so two targets with candidates raised. The answer itself is
    # not touched, so find_terms()'s caller, and _search_once_per_call(), which
    # has already read the diagnostics, see them as before.
    res = res.copy()
    res.attrs = {}
    # metasalmon v0.1.7 made an explicit source list a strict allowlist on
    # the way *out* as well as the way in: results are filtered to the
    # allowed sources, so an injected search_fn cannot widen a deliberately
    # bounded source set.
    if source_policy["explicit"]:
        if "source" not in res.columns:
            return pd.DataFrame()
        allowed = {str(name).strip().lower() for name in target_sources}
        candidate_sources = res["source"].map(
            lambda value: "" if _is_missing(value) else str(value).strip().lower()
        )
        res = res[candidate_sources.isin(allowed) & (candidate_sources != "")].copy()
        if res.empty:
            return pd.DataFrame()
    # A candidate is ranked on these four columns and identified by two of
    # them, so a ``search_fn`` that leaves one out is told which (hub B-611).
    # It used to reach the sort below and raise ``KeyError: 'ontology'``.
    absent = [key for key in ("source", "ontology", "label", "iri") if key not in res.columns]
    if absent:
        noun = "column" if len(absent) == 1 else "columns"
        raise ValueError(
            f"`search_fn` returned candidates without the {noun} "
            + ", ".join(f"`{key}`" for key in absent)
            + ". Each candidate needs `iri`, `label`, `source` and `ontology`; "
            "`find_terms()` returns all four."
        )
    if "role_hints" not in res.columns:
        res["role_hints"] = pd.NA
    identities = pd.Series(
        _semantic_candidate_identity(res, role=search_role), index=res.index
    )
    res = res.loc[~identities.duplicated(keep="first")].copy()
    res["role_hint_status"] = res["role_hints"].apply(lambda value: _role_hint_status(search_role, value))
    res["role_hint_bonus"] = res["role_hint_status"].apply(_role_hint_bonus)
    res["role_hint_explanation"] = res["role_hint_status"].apply(lambda status: _role_hint_explanation(status, search_role))
    if "score" in res.columns:
        score = pd.to_numeric(res["score"], errors="coerce")
        res["score"] = score + res["role_hint_bonus"]
        res = res.sort_values(["score", "source", "ontology", "label", "iri"], ascending=[False, True, True, True, True])
    else:
        res = res.sort_values(["role_hint_bonus", "source", "ontology", "label", "iri"], ascending=[False, True, True, True, True])
    res = res.head(max(1, int(max_per_role))).copy()
    res["retrieval_query"] = query_text
    res["retrieval_pass"] = retrieval_pass
    # Only the frozen 19 target columns are stamped onto a candidate row, as R
    # stamps ``intersect(.ms_semantic_target_cols(), names(target))`` (hub
    # B-327). A discovered target also carries ``unit_label``, the column's
    # unit, which is not candidate evidence: stamped here it became a 20th
    # target column on every measurement candidate, and so an ``extra``
    # member of the review packet's candidate record that metasalmon's never
    # carries. Nothing read it from a candidate row.
    for key in _SEMANTIC_TARGET_COLUMNS:
        if key in target:
            res[key] = target[key]
    return res


_MERGE_TIE_BREAK_KEYS = ("source", "ontology", "label", "iri", "retrieval_pass", "retrieval_query")


def _merge_semantic_target_candidates(existing_rows, extra_rows, max_per_role) -> pd.DataFrame:
    """Merge a second retrieval pass into the first, as metasalmon does.

    A port of ``.ms_merge_semantic_target_candidates()``: the two frames are
    bound (column union in order of first appearance), sorted on seven keys
    in C order -- ``score`` descending, or ``role_hint_bonus`` descending when
    there is no score column, then ``source``, ``ontology``, ``label``,
    ``iri``, ``retrieval_pass`` and ``retrieval_query`` ascending, missing
    values last at every key -- deduplicated by candidate identity keeping
    the first row, and capped at ``max(1, max_per_role)``. The sort is stable,
    so rows equal on all seven keys keep first-pass-before-second-pass order.
    pandas compares strings by code point, which is the UTF-8 byte order R's
    radix sort uses, so no locale can change the result. A missing key column
    is an error here as it is in R.
    """
    existing = pd.DataFrame() if existing_rows is None else pd.DataFrame(existing_rows)
    extra = pd.DataFrame() if extra_rows is None else pd.DataFrame(extra_rows)
    columns = list(dict.fromkeys([*existing.columns, *extra.columns]))
    frames = [frame for frame in (existing, extra) if len(frame)]
    if not frames:
        return pd.DataFrame(columns=columns)
    combined = pd.concat(frames, ignore_index=True, sort=False).reindex(columns=columns)

    first_key = "score" if "score" in combined.columns else "role_hint_bonus"
    keys = [first_key, *_MERGE_TIE_BREAK_KEYS]
    missing = [key for key in keys if key not in combined.columns]
    if missing:
        raise KeyError(
            "Cannot merge candidate rows without the sort key column(s) "
            + ", ".join(repr(key) for key in missing)
            + "."
        )
    sort_key = "_ms_merge_sort_key"
    ordered = combined.assign(**{sort_key: pd.to_numeric(combined[first_key], errors="coerce")})
    ordered = ordered.sort_values(
        by=[sort_key, *_MERGE_TIE_BREAK_KEYS],
        ascending=[False] + [True] * len(_MERGE_TIE_BREAK_KEYS),
        na_position="last",
        kind="mergesort",
    ).drop(columns=[sort_key])

    identities = pd.Series(_semantic_candidate_identity(ordered), index=ordered.index)
    ordered = ordered.loc[~identities.duplicated(keep="first")]
    cap = 3 if max_per_role is None else int(max_per_role)
    return ordered.head(max(1, cap)).reset_index(drop=True)


def _scalar_text(value) -> str:
    return "" if _is_missing(value) else str(value).strip()


def _is_review_placeholder(value) -> bool:
    return bool(
        re.match(
            r"^\s*(MISSING METADATA|MISSING DESCRIPTION|REVIEW REQUIRED)\s*:",
            _scalar_text(value),
            flags=re.IGNORECASE,
        )
    )


def _semantic_tokens(*values) -> set[str]:
    text = " ".join(_scalar_text(value) for value in values)
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    tokens = re.sub(r"[^a-z0-9]+", " ", text.lower()).split()
    stop_words = {
        "the", "and", "for", "with", "from", "into", "column", "field",
        "data", "dataset", "table", "metadata", "missing", "review",
        "required", "code", "codes", "value", "values", "record", "records",
        "attribute", "attributes", "category", "categories", "variable",
        "variables", "measurement", "measurements", "type",
    }
    return {token for token in tokens if token not in stop_words and len(token) >= 3}


def _numeric_score(suggestion) -> Optional[float]:
    if "score" not in suggestion or _is_missing(suggestion.get("score")):
        return None
    try:
        return float(suggestion.get("score"))
    except (TypeError, ValueError):
        return None


def _non_measurement_suggestion_is_compatible(suggestion, dict_row) -> bool:
    role = _scalar_text(dict_row.get("column_role")).lower()
    if role not in {"attribute", "categorical"}:
        return True

    label = _scalar_text(suggestion.get("label"))
    if not label or _is_review_placeholder(label):
        return False
    if _scalar_text(suggestion.get("role_hint_status")).lower() in {
        "mismatch_property",
        "mismatch_variable",
    }:
        return False

    match_type = _scalar_text(suggestion.get("match_type")).lower()
    if match_type and "label" not in match_type:
        return False
    score = _numeric_score(suggestion)
    if score is not None and score < 0.75:
        return False

    query_tokens = _semantic_tokens(
        suggestion.get("search_query"),
        suggestion.get("target_label"),
        suggestion.get("column_label"),
        suggestion.get("column_name"),
    )
    label_tokens = _semantic_tokens(label)
    return bool(query_tokens and label_tokens and query_tokens & label_tokens)


def _measurement_query_looks_physical(*values) -> bool:
    text = " ".join(_scalar_text(value) for value in values)
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text).lower()
    return bool(
        re.search(
            r"\b(water|level|discharge|flow|temperature|temp|rain|rainfall|"
            r"snow|snowfall|precip|gust|wind|speed|depth|width|height|meter|"
            r"metre|celsius)\b",
            text,
        )
    )


def _normalize_measurement_unit(value) -> str:
    text = _scalar_text(value)
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text).lower()
    text = text.replace("°", " degree ").replace("³", "3")
    text = re.sub(r"[^a-z0-9/ ]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    aliases = {
        "cubic meter per second": "cubic meter per second",
        "cubic metre per second": "cubic meter per second",
        "m3/s": "cubic meter per second",
        "cms": "cubic meter per second",
        "cumec": "cubic meter per second",
        "cumecs": "cubic meter per second",
        "degree celsius": "degree celsius",
        "degrees celsius": "degree celsius",
        "deg c": "degree celsius",
        "celsius": "degree celsius",
        "kilometer per hour": "kilometer per hour",
        "kilometre per hour": "kilometer per hour",
        "km/h": "kilometer per hour",
        "kph": "kilometer per hour",
        "square meter": "square meter",
        "square metre": "square meter",
        "square meters": "square meter",
        "square metres": "square meter",
        "sq m": "square meter",
        "m2": "square meter",
    }
    if text in aliases:
        return aliases[text]
    if re.fullmatch(r"millimet(er|re)s?", text):
        return "millimeter"
    if re.fullmatch(r"centimet(er|re)s?", text):
        return "centimeter"
    if re.fullmatch(r"met(er|re)s?", text):
        return "meter"
    return text


def _measurement_has_paired_unit_column(dict_row, dictionary) -> bool:
    column_name = _scalar_text(dict_row.get("column_name"))
    if not re.search(r"value$", column_name, flags=re.IGNORECASE):
        return False

    matches = pd.Series(True, index=dictionary.index)
    for key in ("dataset_id", "table_id"):
        key_value = _scalar_text(dict_row.get(key))
        if key_value and key in dictionary.columns:
            matches &= dictionary[key].apply(_scalar_text) == key_value
    sibling = re.sub(r"value$", "unit", column_name, flags=re.IGNORECASE)
    return bool(
        (
            matches
            & dictionary["column_name"].apply(_scalar_text).str.lower().eq(
                sibling.lower()
            )
        ).any()
    )


def _measurement_suggestion_is_compatible(
    suggestion,
    dict_row,
    dictionary,
) -> bool:
    target_field = _scalar_text(suggestion.get("target_sdp_field"))
    if (
        target_field != "unit_iri"
        and _measurement_has_paired_unit_column(dict_row, dictionary)
    ):
        return False

    evidence_text = " ".join(
        _scalar_text(value)
        for value in (
            suggestion.get("search_query"),
            suggestion.get("target_label"),
            suggestion.get("target_description"),
            dict_row.get("column_label"),
            dict_row.get("column_description"),
            dict_row.get("column_name"),
        )
    ).lower()
    if target_field == "constraint_iri" and not re.search(
        r"\b(origin|life[ -]?stage|stage|run|season|age|sex|maturity|status|"
        r"class|type|phase|terminal|ocean|freshwater|wild|hatchery|population|"
        r"stock|species group|reporting unit|benchmark)\b",
        evidence_text,
    ):
        return False
    if target_field == "statistical_modifier_iri" and not re.search(
        # Mirror .ms_measurement_supports_statistical_modifier_slot: applying
        # a modifier changes what the variable means, so the column itself
        # must name an aggregation. (sdp-0.3.0 removed the dictionary
        # method_iri slot this branch used to gate.)
        r"\b(mean|average|max(imum)?|min(imum)?|total|cumulative|sum|peak|"
        r"median|aggregate|aggregated|index)\b",
        evidence_text,
    ):
        return False

    query_text = " ".join(
        _scalar_text(value)
        for value in (
            suggestion.get("search_query"),
            suggestion.get("target_label"),
            suggestion.get("column_label"),
            suggestion.get("column_name"),
        )
    )
    if not _measurement_query_looks_physical(query_text):
        return True

    label = _scalar_text(suggestion.get("label"))
    if not label or _is_review_placeholder(label):
        return False
    score = _numeric_score(suggestion)
    if target_field == "unit_iri":
        query_unit = _normalize_measurement_unit(suggestion.get("search_query"))
        label_unit = _normalize_measurement_unit(label)
        return bool(
            query_unit
            and label_unit
            and query_unit == label_unit
            and (score is None or score >= 0.75)
        )

    iri = _scalar_text(suggestion.get("iri")).lower()
    ontology = _scalar_text(suggestion.get("ontology")).lower()
    source = _scalar_text(suggestion.get("source")).lower()
    if (
        "rs.tdwg.org/dwc/terms/" in iri
        or ontology in {"dwc", "darwin core"}
        or source in {"dwc", "tdwg"}
    ):
        return False
    match_type = _scalar_text(suggestion.get("match_type")).lower()
    if match_type and not re.search(r"label|unit", match_type):
        return False
    if score is not None and score < 0.75:
        return False
    query_tokens = _semantic_tokens(query_text)
    label_tokens = _semantic_tokens(label)
    return bool(query_tokens and label_tokens and query_tokens & label_tokens)


def _filter_auto_apply_suggestions(
    dictionary: pd.DataFrame,
    suggestions: pd.DataFrame,
) -> pd.DataFrame:
    if suggestions.empty:
        return suggestions

    keep = []
    for _, suggestion in suggestions.iterrows():
        target_field = _scalar_text(suggestion.get("target_sdp_field"))
        if not target_field:
            keep.append(True)
            continue

        matches = (
            dictionary["column_name"].apply(_scalar_text)
            == _scalar_text(suggestion.get("column_name"))
        )
        for key in ("dataset_id", "table_id"):
            key_value = _scalar_text(suggestion.get(key))
            if key_value and key in dictionary.columns:
                matches &= dictionary[key].apply(_scalar_text) == key_value
        rows = dictionary.loc[matches]
        compatible = False
        for _, dict_row in rows.iterrows():
            role = _scalar_text(dict_row.get("column_role")).lower()
            if role in {"identifier", "temporal"}:
                continue
            if role == "measurement":
                if _measurement_suggestion_is_compatible(
                    suggestion,
                    dict_row,
                    dictionary,
                ):
                    compatible = True
                    break
            elif _non_measurement_suggestion_is_compatible(
                suggestion,
                dict_row,
            ):
                compatible = True
                break
        keep.append(compatible)
    return suggestions.loc[keep].copy()


def _table_target_query_context(row) -> tuple[str, str, str]:
    values = {
        "observation_unit": row.get("observation_unit"),
        "description": row.get("description"),
        "table_label": row.get("table_label"),
        "table_id": row.get("table_id"),
    }
    parts = {
        key: _scalar_text(value)
        for key, value in values.items()
        if not _is_review_placeholder(value)
    }
    basis = next((key for key, value in parts.items() if value), "")
    query = parts.get(basis, "")
    context = " ".join(value for value in parts.values() if value)
    return basis, query, context


def _table_text_tokens(value) -> set[str]:
    tokens = re.sub(r"[^a-z0-9]+", " ", _scalar_text(value).lower()).split()
    stop_words = {
        "the", "and", "for", "with", "from", "into", "table", "tables",
        "data", "dataset", "metadata", "missing", "review", "required",
        "describe", "what", "each", "row", "rows", "main", "records",
        "record", "values", "value", "observation", "unit", "identifier",
        "code", "field",
    }
    return {
        token
        for token in tokens
        if token not in stop_words and (len(token) >= 3 or token in {"cu", "id"})
    }


def _table_suggestion_is_compatible(suggestion, table_row) -> bool:
    query_basis = _scalar_text(suggestion.get("target_query_basis"))
    query_context = _scalar_text(suggestion.get("target_query_context"))
    if not query_basis or not query_context:
        derived_basis, _, derived_context = _table_target_query_context(table_row)
        query_basis = query_basis or derived_basis
        query_context = query_context or derived_context
    if query_basis not in {
        "observation_unit",
        "description",
        "table_label",
        "table_id",
    }:
        return False

    label = _scalar_text(suggestion.get("label"))
    if (
        not label
        or _is_review_placeholder(label)
        or re.search(r"\b(missing|metadata|review required)\b", label, re.IGNORECASE)
    ):
        return False
    match_type = _scalar_text(suggestion.get("match_type")).lower()
    if not match_type.startswith("label"):
        return False
    score = _numeric_score(suggestion)
    if score is not None and score < 0.75:
        return False
    return bool(_table_text_tokens(query_context) & _table_text_tokens(label))


def _search_once_per_call(search_fn: Callable) -> Callable:
    """``search_fn``, answering each distinct (query, role, sources) call once.

    Made for one ``suggest_semantics()`` call and dropped with it (backlog #56;
    hub items B-56 and B-243). The port of metasalmon's
    ``.ms_search_once_per_call()`` (``R/semantics-helpers.R``).

    The retrieval loop runs once per target, and targets repeat a tuple
    whenever tables share a column or columns share a unit query: four tables
    carrying the same two columns are 40 targets and 9 distinct tuples, and
    every one of the 40 used to be a search. A repeat now gets the answer the
    first search returned, and the loop builds its rows from it exactly as
    before, so each target keeps the candidates and order its own search would
    have given it. The answer is kept as a copy and handed out as a copy, as
    ``find_terms()`` keeps its own cache, so no target can change what the next
    one receives.

    Three things this is deliberately not:

    * Not a second result cache. ``find_terms()`` has a session cache behind
      ``METASALMONPY_CACHE``; this one lives inside one call, so it never
      serves an answer across calls or across a change of ranking settings,
      and it covers an injected ``search_fn``, which that cache never sees.
    * Never a store for a degraded answer. An answer whose diagnostics say a
      source did not answer goes to the target that asked and is not kept, so
      the next target with that tuple searches again. Keeping it would hand
      one outage's short or empty result to every later target, where it
      reads as a gap. This is the rule ``find_terms()`` applies to its own
      cache, read through the one copy of the status list,
      ``_search_failed_sources()``, from ``result.attrs.get("diagnostics")``.
      A search that raises keeps nothing either, and its exception propagates
      as before.
    * Not keyed on sorted sources. The key is the arguments exactly as
      ``search_fn`` receives them, sources in their given order. Within one
      call a role's sources are one fixed tuple (``policy_sources()``), so
      sorting would merge no more targets, and it would assume an injected
      ``search_fn`` ignores source order.

    A call whose query is not a string, or whose arguments cannot key a dict,
    is passed straight through and never kept.
    """
    kept: dict = {}

    def search_once(query, role=None, sources=None):
        key = (query, role, sources) if isinstance(query, str) else None
        if key is not None:
            try:
                if key in kept:
                    return _copy_search_answer(kept[key])
            except TypeError:  # an unhashable role or sources
                key = None
        result = search_fn(query, role=role, sources=sources)
        attrs = getattr(result, "attrs", None)
        diagnostics = attrs.get("diagnostics") if isinstance(attrs, Mapping) else None
        if key is not None and not _search_failed_sources(diagnostics):
            kept[key] = _copy_search_answer(result)
        return result

    return search_once


def _copy_search_answer(answer):
    return answer.copy() if isinstance(answer, pd.DataFrame) else answer


_COLLISION_GROUP_COLUMNS = (
    "dataset_id",
    "table_id",
    "column_name",
    "code_value",
    "target_scope",
    "target_sdp_file",
)


def _semantic_flag_role_collisions(suggestions_df: pd.DataFrame) -> pd.DataFrame:
    """Flag a label that surfaces as both a variable and a property candidate.

    For the same target column, so a reviewer sees that the row targets one
    role's semantics: ``collision_roles`` (the roles the label appears for,
    ``|``-joined in code-point order), ``role_collision`` and
    ``role_collision_note``. Moved out of :func:`suggest_semantics` unchanged
    for hub item B-327, as metasalmon moved its copy into
    ``.ms_semantic_flag_role_collisions()`` for B-326, so the review-packet
    exporter marks a re-retrieved shortlist the same way. Any earlier flags
    are recomputed rather than kept.
    """
    suggestions_df = suggestions_df.drop(
        columns=[
            column
            for column in ("collision_roles", "role_collision", "role_collision_note")
            if column in suggestions_df.columns
        ]
    ).copy()
    if suggestions_df.empty:
        return suggestions_df
    for column in _COLLISION_GROUP_COLUMNS + ("target_sdp_field", "dictionary_role"):
        if column not in suggestions_df.columns:
            suggestions_df[column] = pd.NA
    suggestions_df["_candidate_label_norm"] = suggestions_df["label"].fillna("").astype(str).str.strip().str.lower()
    group_cols = [*_COLLISION_GROUP_COLUMNS, "_candidate_label_norm"]
    suggestions_df["_collision_key"] = suggestions_df[group_cols].apply(
        lambda row: "\r".join("<NA>" if _is_missing(value) else str(value) for value in row),
        axis=1,
    )
    collision_roles = suggestions_df.groupby("_collision_key")["dictionary_role"].agg(
        lambda values: "|".join(sorted(set(values.dropna().astype(str))))
    )
    suggestions_df["collision_roles"] = suggestions_df["_collision_key"].map(collision_roles)
    suggestions_df["role_collision"] = suggestions_df["collision_roles"].apply(
        lambda value: {"variable", "property"}.issubset(set(str(value).split("|")))
    )
    suggestions_df["role_collision_note"] = pd.NA
    variable_collision = suggestions_df["role_collision"] & (suggestions_df["dictionary_role"] == "variable")
    property_collision = suggestions_df["role_collision"] & (suggestions_df["dictionary_role"] == "property")
    suggestions_df.loc[variable_collision, "role_collision_note"] = (
        "Label appears for variable and property candidates; this row targets variable semantics for "
        + suggestions_df.loc[variable_collision, "target_sdp_field"].astype(str)
        + "."
    )
    suggestions_df.loc[property_collision, "role_collision_note"] = (
        "Label appears for variable and property candidates; this row targets property semantics for "
        + suggestions_df.loc[property_collision, "target_sdp_field"].astype(str)
        + "."
    )
    return suggestions_df.drop(columns=["_candidate_label_norm", "_collision_key"])


def _semantic_discover_targets(dictionary, codes_df, table_df, dataset_df,
                               resource_lookup=None, default_df=None) -> list:
    """The semantic targets of a dictionary and its metadata, one per unfilled slot.

    Measurement columns in every dictionary role, controlled non-measurement
    columns' ``term_iri``, code values, tables' observation units and datasets'
    keywords -- each a dict carrying the target columns (and, for a column,
    its ``unit_label``). The counterpart of metasalmon's
    ``.ms_semantic_discover_targets()``. Moved out of :func:`suggest_semantics`
    unchanged for hub item B-327: the review-packet exporter recovers a
    package's blank slots by running this discovery again, and calling it
    rather than :func:`suggest_semantics` keeps the in-package model call off
    the exporter's call graph, which ``tests/test_semantic_review_packet.py``
    walks. The frames are the ones :func:`suggest_semantics` normalised.
    """
    targets = []

    for _, row in dictionary.iterrows():
        if row.get("column_role") != "measurement":
            continue

        query = _measurement_description(row)
        if not query:
            header = (_strip_measurement_placeholder(row.get("column_label"))
                      or _strip_measurement_placeholder(row.get("column_name")))
            query = _normalize_measurement_header_query(header)
        if not query:
            continue
        data = default_df
        table_id = row.get("table_id")
        if resource_lookup is not None and not pd.isna(table_id) and str(table_id):
            data = resource_lookup.get(str(table_id), default_df)
        for col_name, role_name in ROLE_MAP.items():
            if col_name not in dictionary.columns:
                continue
            if not _is_missing(row[col_name]):
                continue
            role_query, query_basis = _measurement_query(
                row,
                role_name,
                query,
                dictionary=dictionary,
                table_data=data,
            )
            if not role_query.strip():
                # Mirror R's discovery: a role whose query shaper found no
                # evidence (an empty unit context, a measurement that names no
                # aggregation) emits NO target. This matters twice: the LLM
                # bundle never reviews an evidence-free slot, and the
                # `semantic_targets` attribute -- which gap detection reads to
                # find zero-candidate targets -- must not carry targets that
                # were never searched.
                continue
            if col_name == "term_iri" and _measurement_description(row):
                query_basis = _DEFINITION_AND_NAME
            targets.append(
                {
                    "dataset_id": row.get("dataset_id"),
                    "table_id": row.get("table_id"),
                    "column_name": row.get("column_name"),
                    "code_value": pd.NA,
                    "dictionary_role": role_name,
                    "search_role": role_name,
                    "target_scope": "column",
                    "target_sdp_file": "column_dictionary.csv",
                    "target_sdp_field": col_name,
                    "target_row_key": f"{row.get('dataset_id')}/{row.get('table_id')}/{row.get('column_name')}",
                    "target_label": row.get("column_label"),
                    "target_description": row.get("column_description"),
                    "search_query": role_query,
                    "target_query_basis": query_basis,
                    "target_query_context": query,
                    "column_label": row.get("column_label"),
                    "column_description": row.get("column_description"),
                    "unit_label": row.get("unit_label"),
                    "code_label": pd.NA,
                    "code_description": pd.NA,
                }
            )

    controlled_columns = set()
    if codes_df is not None and not codes_df.empty:
        controlled_columns = set(
            zip(
                codes_df["dataset_id"].astype(str),
                codes_df["table_id"].astype(str),
                codes_df["column_name"].astype(str),
            )
        )
    for _, row in dictionary.iterrows():
        if not _is_missing(row.get("term_iri")):
            continue
        key = (
            str(row.get("dataset_id")),
            str(row.get("table_id")),
            str(row.get("column_name")),
        )
        search_role = _attribute_target_role(row, key in controlled_columns, dictionary)
        if not search_role:
            continue
        query = _attribute_query(row, search_role, dictionary)
        if not query:
            continue
        targets.append(
            {
                "dataset_id": row.get("dataset_id"),
                "table_id": row.get("table_id"),
                "column_name": row.get("column_name"),
                "code_value": pd.NA,
                "dictionary_role": "variable",
                "search_role": search_role,
                "target_scope": "column",
                "target_sdp_file": "column_dictionary.csv",
                "target_sdp_field": "term_iri",
                "target_row_key": (
                    f"{row.get('dataset_id')}/{row.get('table_id')}/"
                    f"{row.get('column_name')}"
                ),
                "target_label": row.get("column_label"),
                "target_description": row.get("column_description"),
                "search_query": query,
                "target_query_basis": "controlled_non_measurement",
                "target_query_context": query,
                "column_label": row.get("column_label"),
                "column_description": row.get("column_description"),
                "unit_label": row.get("unit_label"),
                "code_label": pd.NA,
                "code_description": pd.NA,
            }
        )

    if codes_df is not None and not codes_df.empty:
        for _, row in codes_df.iterrows():
            if not _is_missing(row.get("term_iri")):
                continue
            # No code value, no target in any role (hub item B-277, the mirror
            # of metasalmon's B-276); the other rows of this column keep theirs.
            if _semantic_code_value_is_empty(row.get("code_value")):
                continue
            dataset_id = row.get("dataset_id")
            table_id = row.get("table_id")
            column_name = row.get("column_name")
            parent = dictionary[
                (dictionary["dataset_id"] == dataset_id)
                & (dictionary["table_id"] == table_id)
                & (dictionary["column_name"] == column_name)
            ]
            parent_row = parent.iloc[0] if not parent.empty else {}
            parent_role = parent_row.get("column_role", pd.NA) if hasattr(parent_row, "get") else pd.NA
            role_set = ["constraint", "entity", "method"] if parent_role == "measurement" else ["entity"]
            query = _clean_query(
                _first_non_empty(
                    row.get("code_description"),
                    row.get("code_label"),
                    row.get("code_value"),
                    parent_row.get("column_description", pd.NA) if hasattr(parent_row, "get") else pd.NA,
                    parent_row.get("column_label", pd.NA) if hasattr(parent_row, "get") else pd.NA,
                    column_name,
                )
            )
            if not query:
                continue
            for role_name in role_set:
                targets.append(
                    {
                        "dataset_id": dataset_id,
                        "table_id": table_id,
                        "column_name": column_name,
                        "code_value": row.get("code_value"),
                        "dictionary_role": role_name,
                        "target_scope": "code",
                        "target_sdp_file": "codes.csv",
                        "target_sdp_field": "term_iri",
                        "target_row_key": f"{dataset_id}/{table_id}/{column_name}/{row.get('code_value')}",
                        "target_label": _first_non_empty(row.get("code_label"), row.get("code_value")),
                        "target_description": row.get("code_description"),
                        "search_query": query,
                        "column_label": parent_row.get("column_label", column_name) if hasattr(parent_row, "get") else column_name,
                        "column_description": parent_row.get("column_description", pd.NA) if hasattr(parent_row, "get") else pd.NA,
                        "code_label": row.get("code_label"),
                        "code_description": row.get("code_description"),
                    }
                )

    if not table_df.empty:
        for _, row in table_df.iterrows():
            if not _is_missing(row.get("observation_unit_iri")):
                continue
            query_basis, raw_query, query_context = _table_target_query_context(row)
            query = _clean_query(raw_query)
            if not query:
                continue
            targets.append(
                {
                    "dataset_id": row.get("dataset_id"),
                    "table_id": row.get("table_id"),
                    "column_name": pd.NA,
                    "code_value": pd.NA,
                    "dictionary_role": "entity",
                    "target_scope": "table",
                    "target_sdp_file": "tables.csv",
                    "target_sdp_field": "observation_unit_iri",
                    "target_row_key": f"{row.get('dataset_id')}/{row.get('table_id')}",
                    "target_label": row.get("table_label"),
                    "target_description": row.get("description"),
                    "search_query": query,
                    "target_query_basis": query_basis,
                    "target_query_context": query_context,
                    "column_label": pd.NA,
                    "column_description": pd.NA,
                    "code_label": pd.NA,
                    "code_description": pd.NA,
                }
            )

    if not dataset_df.empty:
        for _, row in dataset_df.iterrows():
            if not _is_missing(row.get("keywords")):
                continue
            query = _clean_query(_first_non_empty(row.get("description"), row.get("title"), row.get("dataset_id")))
            if not query:
                continue
            targets.append(
                {
                    "dataset_id": row.get("dataset_id"),
                    "table_id": pd.NA,
                    "column_name": pd.NA,
                    "code_value": pd.NA,
                    "dictionary_role": "entity",
                    "target_scope": "dataset",
                    "target_sdp_file": "dataset.csv",
                    "target_sdp_field": "keywords",
                    "target_row_key": row.get("dataset_id"),
                    "target_label": row.get("title"),
                    "target_description": row.get("description"),
                    "search_query": query,
                    "column_label": pd.NA,
                    "column_description": pd.NA,
                    "code_label": pd.NA,
                    "code_description": pd.NA,
                }
            )

    return targets


@deprecated_llm_entry_point("suggest_semantics")
def suggest_semantics(
    df,
    dict_df: pd.DataFrame,
    sources: Optional[Sequence[str]] = None,
    include_dwc: bool = False,
    max_per_role: int = 3,
    search_fn: Callable = find_terms,
    codes: Optional[pd.DataFrame] = None,
    table_meta: Optional[pd.DataFrame] = None,
    dataset_meta: Optional[pd.DataFrame] = None,
    llm_assess: bool = False,
    llm_provider: str = "openai",
    llm_model: Optional[str] = None,
    llm_api_key: Optional[str] = None,
    llm_base_url: Optional[str] = None,
    llm_reasoning_effort: Optional[str] = None,
    llm_top_n: int = 5,
    llm_context_files=None,
    llm_context_text=None,
    llm_timeout_seconds: int = 60,
    llm_request_fn=None,
) -> pd.DataFrame:
    """
    Suggest semantic annotations for SDP metadata targets.

    Candidate retrieval covers dictionary columns, controlled codes, table
    observation units, and dataset keywords. Measurement columns are expanded
    into variable, property, entity, unit, constraint, and
    statistical_modifier roles; the code-level method role survives for
    codes.csv term_iri targets.

    A measurement column with a definition is searched for its ``term_iri``
    twice, once for the definition and once for the label or the name, and the
    best matches of both are kept. ``retrieval_query`` says which search found
    a suggestion.

    Parameters
    ----------
    df
        A DataFrame, a named mapping of DataFrames, or ``None`` when only
        supplied metadata targets are being reviewed.
    dict_df
        SDP column dictionary.
    sources
        Retrieval sources. ``None`` uses role-aware defaults; any explicit
        value is a strict allowlist for initial and retry retrieval.
    llm_assess
        Enable opt-in LLM assessment. Context alone never enables a provider
        request.
    max_per_role
        Minimum number of candidates retained per role for deterministic
        suggestions. LLM review may widen this to ``llm_top_n``.
    llm_top_n
        Maximum number of retained candidates shown to the LLM per target.
    llm_context_files
        Local context file paths. Parsed DataFrames or document objects are
        rejected.

    Returns
    -------
    pandas.DataFrame
        A normalized dictionary carrying ``semantic_suggestions`` in
        ``DataFrame.attrs`` and, when requested, the stable 30-column
        ``semantic_llm_assessments`` table. The dictionary also carries a
        ``semantic_targets`` attribute with the discovered search targets
        (one row per unfilled semantic field);
        :func:`~metasalmonpy.term_requests.detect_semantic_term_gaps` reads it
        to report targets whose retrieval returned zero candidates, which by
        construction have no suggestion rows at all.
    """
    from .llm_review import (
        _assess_semantic_suggestions,
        make_source_policy,
        validate_context_files,
    )

    if llm_context_files is not None:
        validate_context_files(llm_context_files)
    if (llm_context_files is not None or llm_context_text is not None) and not llm_assess:
        warnings.warn(
            "LLM context is ignored unless llm_assess=True.",
            UserWarning,
            # 3, not 2: the LLM deprecation scope (semantic_review_deprecation) wraps
            # this entry point, so its caller is one frame further out (hub B-327).
            stacklevel=3,
        )
    source_policy = make_source_policy(sources)
    if isinstance(df, Mapping):
        if not df:
            raise ValueError("df cannot be an empty resource mapping.")
        if any(not isinstance(value, pd.DataFrame) for value in df.values()):
            raise TypeError("All df resources must be pandas DataFrames.")
        resource_lookup = {str(key): value for key, value in df.items()}
        default_df = next(iter(resource_lookup.values()))
    elif isinstance(df, pd.DataFrame):
        resource_lookup = None
        default_df = df
    elif df is None:
        resource_lookup = None
        default_df = None
    else:
        raise TypeError(
            "df must be a pandas DataFrame, a named mapping of DataFrames, or None."
        )

    dictionary = normalize_dictionary(pd.DataFrame(dict_df))
    codes_df = normalize_codes(codes)
    table_df = normalize_table_meta(table_meta) if table_meta is not None else pd.DataFrame()
    dataset_df = normalize_dataset_meta(dataset_meta) if dataset_meta is not None else pd.DataFrame()

    if dictionary.empty and (codes_df is None or codes_df.empty) and table_df.empty and dataset_df.empty:
        dictionary.attrs["semantic_suggestions"] = pd.DataFrame()
        dictionary.attrs["semantic_targets"] = pd.DataFrame()
        if llm_assess:
            from .llm_review import normalize_assessment_rows

            dictionary.attrs["semantic_llm_assessments"] = (
                normalize_assessment_rows()
            )
        if include_dwc:
            dictionary.attrs["dwc_mappings"] = pd.DataFrame()
        return dictionary

    targets = _semantic_discover_targets(dictionary, codes_df, table_df, dataset_df,
                                         resource_lookup=resource_lookup, default_df=default_df)

    targets_df = pd.DataFrame(targets)
    suggestion_rows = []
    leading = [
        "column_name",
        "dictionary_role",
        "table_id",
        "dataset_id",
        "target_row_key",
        "target_label",
        "target_description",
        "target_scope",
        "target_sdp_file",
        "target_sdp_field",
        "search_query",
        "column_label",
        "column_description",
        "code_value",
        "code_label",
        "code_description",
    ]

    # One search per distinct (query, role, sources) tuple rather than one per
    # target, and never a degraded answer reused (backlog #56, hub B-243), and
    # one shortlist per target through the retriever the LLM retry pass also
    # uses (hub B-363): pass 1 here, through the once-per-call search; pass 2
    # in llm_review._retry_candidates(), which still calls search_fn directly.
    search_once = _search_once_per_call(search_fn)
    # The first retrieval pass needs to keep every candidate the LLM can see.
    # Its retained width and the number sent in one request are separate:
    # max_per_role may exceed llm_top_n (hub B-302, port of R's B-57).
    shortlist_size = max(max_per_role, llm_top_n) if llm_assess else max_per_role
    for target in targets:
        res = _retrieve_semantic_target_candidates(
            target,
            source_policy,
            shortlist_size,
            search_once,
            retrieval_pass=1,
        )
        if res.empty:
            continue
        suggestion_rows.append(res)

    if suggestion_rows:
        suggestions_df = pd.concat(suggestion_rows, ignore_index=True)
        optional = [
            col
            for col in [
                "score",
                "alignment_only",
                "agreement_sources",
                "zooma_confidence",
                "zooma_annotator",
                "role_hints",
                "role_hint_status",
                "role_hint_bonus",
                "role_hint_explanation",
            ]
            if col in suggestions_df.columns
        ]
        core = ["label", "iri", "source", "ontology", "role", "match_type", "definition"]
        ordered = [col for col in leading + core + optional if col in suggestions_df.columns]
        suggestions_df = suggestions_df[ordered + [col for col in suggestions_df.columns if col not in ordered]]
    else:
        suggestions_df = pd.DataFrame(
            columns=leading + ["label", "iri", "source", "ontology", "role", "match_type", "definition"]
        )

    if not suggestions_df.empty:
        suggestions_df = _semantic_flag_role_collisions(suggestions_df)

    if llm_assess:
        if targets_df.empty:
            from .llm_review import normalize_assessment_rows

            assessments = normalize_assessment_rows()
        else:
            suggestions_df, assessments = _assess_semantic_suggestions(
                targets_df,
                suggestions_df,
                dictionary,
                source_policy=source_policy,
                search_fn=search_fn,
                max_per_role=shortlist_size,
                top_n=llm_top_n,
                provider=llm_provider,
                model=llm_model,
                api_key=llm_api_key,
                base_url=llm_base_url,
                reasoning_effort=llm_reasoning_effort,
                context_files=llm_context_files,
                context_text=llm_context_text,
                timeout_seconds=llm_timeout_seconds,
                request_fn=llm_request_fn,
            )
        dictionary.attrs["semantic_llm_assessments"] = assessments

    dictionary.attrs["semantic_suggestions"] = suggestions_df
    # The discovered targets ride along so `detect_semantic_term_gaps()` can
    # see the targets retrieval found NOTHING for. Without them, a concept
    # absent from every vocabulary -- the strongest possible term-gap evidence
    # -- contributed zero suggestion rows and therefore zero gaps (hub backlog
    # #97; the mirror had the same defect, measured 2026-08-21).
    dictionary.attrs["semantic_targets"] = targets_df
    if include_dwc:
        dictionary.attrs["dwc_mappings"] = suggest_dwc_mappings(
            dictionary
        ).attrs.get("dwc_mappings", pd.DataFrame())
    return dictionary


_OWL_OBJECT_PROPERTY_KINDS = ("objectproperty", "owl_object_property")
_OWL_CLASS_KINDS = ("class", "owlclass", "owl_class")
_SKOS_CONCEPT_KINDS = ("concept", "skosconcept", "skos_concept")


def _infer_term_type(suggestion) -> Optional[str]:
    """Mirror ``infer_term_type`` inside ``apply_semantic_suggestions`` (v0.1.7).

    0.1.7 stopped stamping every accepted whole-variable term as
    ``skos_concept`` and started preserving the candidate's native ontology
    type. An OWL class picked as the variable term keeps ``owl_class``, which
    is what the EML exporter checks against the term's own type evidence --
    the flat ``skos_concept`` made an OWL variable term unexportable.
    """
    declared = _scalar_text(suggestion.get("term_type"))
    if declared:
        return declared
    if str(suggestion.get("dictionary_role")) != "variable":
        return None

    type_iris = _scalar_text(suggestion.get("type_iris")).lower()
    resource_kind = _scalar_text(suggestion.get("resource_kind")).lower()
    if (
        re.search(r"owl[#/]objectproperty", type_iris)
        or resource_kind in _OWL_OBJECT_PROPERTY_KINDS
    ):
        return "owl_object_property"
    if re.search(r"owl[#/]class", type_iris) or resource_kind in _OWL_CLASS_KINDS:
        return "owl_class"
    if re.search(r"skos[/#]concept", type_iris) or resource_kind in _SKOS_CONCEPT_KINDS:
        return "skos_concept"
    return "skos_concept"


def _fill_missing_term_type(out: pd.DataFrame, row_ids, term_type: str) -> None:
    targets = [
        row_id for row_id in row_ids if _is_missing(out.at[row_id, "term_type"])
        or str(out.at[row_id, "term_type"]) == ""
    ]
    if targets:
        out.loc[targets, "term_type"] = term_type


def _fill_missing_unit_label(out: pd.DataFrame, row_ids, suggestion) -> None:
    label = suggestion.get("label")
    if _is_missing(label):
        return
    targets = [
        row_id for row_id in row_ids if _is_missing(out.at[row_id, "unit_label"])
        or str(out.at[row_id, "unit_label"]) == ""
    ]
    if targets:
        out.loc[targets, "unit_label"] = label


def apply_semantic_suggestions(
    dict_df: pd.DataFrame,
    suggestions: Optional[pd.DataFrame] = None,
    strategy: str = "top",
    columns: Optional[Sequence[str]] = None,
    roles: Optional[Sequence[str]] = None,
    min_score: Optional[float] = None,
    min_llm_confidence: Optional[float] = None,
    overwrite: bool = False,
    verbose: bool = True,
) -> pd.DataFrame:
    """
    Apply selected column-level semantic suggestions to a dictionary.

    Parameters
    ----------
    dict_df
        Dictionary to update.
    suggestions
        Candidate table. When omitted, uses
        ``dict_df.attrs["semantic_suggestions"]``.
    strategy
        ``"top"`` keeps the original lexical ranking and chooses the first
        filtered candidate. ``"reviewed"`` applies only rows whose ``decision``
        is ``accepted`` (or the equivalent ``accept``). ``"llm"`` requires a
        reviewed candidate with decision ``accept``.

        ``"reviewed"`` is **exempt from the unattended auto-apply gate**
        (``_filter_auto_apply_suggestions()``): on that path a human has read
        the definition and said yes, so a lexical heuristic must not overrule
        it. ``"top"`` and ``"llm"`` keep the gate, which is the whole reason it
        exists. metasalmon backlog #118.

        When reviewed or LLM-reviewed selections contain multiple constraints
        for one measurement, their IRIs are deduplicated in first-occurrence
        order and written to ``constraint_iri`` as the SDP-compatible
        semicolon-separated value. Other roles continue to select one value
        per column-role pair, and ``"top"`` stays single-winner for every role.
    roles
        Optional semantic-role filter; ``None`` applies every role, leaving
        the per-suggestion gates in ``_filter_auto_apply_suggestions()`` as the
        only restriction. ``create_sdp()``'s LLM path passes the four core
        roles (variable, property, entity, unit); its deterministic path
        passes ``None``, because for ``constraint_iri`` and
        ``statistical_modifier_iri`` the gate that matters is evidence in the
        column's own text, not the role name. See
        ``package_io._auto_apply_package_suggestions()`` and PARITY.md row 57.
    overwrite
        Replace existing IRIs when ``True``. Existing values are preserved by
        default.

    Returns
    -------
    pandas.DataFrame
        Updated normalized dictionary.
    """
    if strategy not in {"top", "reviewed", "llm"}:
        raise ValueError(
            "Unsupported strategy: use 'top', 'reviewed' or 'llm'."
        )
    out = normalize_dictionary(dict_df)
    if suggestions is None:
        suggestions = dict_df.attrs.get("semantic_suggestions")
    if suggestions is None:
        raise ValueError("No semantic suggestions supplied.")
    suggestions_df = pd.DataFrame(suggestions).copy()
    if suggestions_df.empty:
        if verbose:
            print("No semantic suggestions to apply.")
        return out
    required = {"column_name", "dictionary_role", "iri"}
    missing = required - set(suggestions_df.columns)
    if missing:
        raise ValueError(f"Suggestions are missing required columns: {sorted(missing)}")
    if min_score is not None and "score" not in suggestions_df.columns:
        raise ValueError("min_score requires scored suggestions.")
    if strategy == "llm":
        required_llm = {"llm_selected", "llm_decision", "llm_confidence"}
        missing_llm = required_llm - set(suggestions_df.columns)
        if missing_llm:
            raise ValueError(
                "strategy='llm' requires reviewed suggestions with columns: "
                f"{sorted(missing_llm)}"
            )
    if strategy == "reviewed" and "decision" not in suggestions_df.columns:
        raise ValueError(
            "strategy='reviewed' requires explicit review decisions. Supply a "
            "decision column whose accepted rows use 'accepted' or 'accept'."
        )

    role_to_field = {
        "variable": "term_iri",
        "property": "property_iri",
        "entity": "entity_iri",
        "unit": "unit_iri",
        "constraint": "constraint_iri",
        "statistical_modifier": "statistical_modifier_iri",
    }
    if roles is not None:
        invalid = set(roles) - set(role_to_field)
        if invalid:
            raise ValueError(f"Unsupported roles: {sorted(invalid)}")

    suggestions_df["_row_id"] = range(len(suggestions_df))
    suggestions_df = suggestions_df[~suggestions_df["iri"].isna() & (suggestions_df["iri"] != "")]
    if "target_scope" in suggestions_df.columns:
        suggestions_df = suggestions_df[suggestions_df["target_scope"].isna() | (suggestions_df["target_scope"] == "column")]
    if "target_sdp_file" in suggestions_df.columns:
        suggestions_df = suggestions_df[
            suggestions_df["target_sdp_file"].isna() | (suggestions_df["target_sdp_file"] == "column_dictionary.csv")
        ]
    if columns is not None:
        suggestions_df = suggestions_df[suggestions_df["column_name"].isin(columns)]
    if roles is not None:
        suggestions_df = suggestions_df[suggestions_df["dictionary_role"].isin(roles)]
    if min_score is not None:
        suggestions_df = suggestions_df[pd.to_numeric(suggestions_df["score"], errors="coerce") >= min_score]
    if strategy == "reviewed":
        decisions = (
            suggestions_df["decision"]
            .map(lambda value: "" if _is_missing(value) else str(value).strip().lower())
        )
        suggestions_df = suggestions_df[decisions.isin(["accepted", "accept"])]
    if strategy == "llm":
        from .semantic_review_packet import _flag

        # A package's semantic_suggestions.csv holds the flag as the text TRUE
        # or FALSE, and astype(bool) read "FALSE", a non-empty string, as true.
        selected = suggestions_df["llm_selected"].map(lambda value: _flag(value) is True).astype(bool)
        suggestions_df = suggestions_df[selected & (suggestions_df["llm_decision"] == "accept")]
        if min_llm_confidence is not None:
            suggestions_df = suggestions_df[
                pd.to_numeric(
                    suggestions_df["llm_confidence"],
                    errors="coerce",
                )
                >= min_llm_confidence
            ]
    # ``_filter_auto_apply_suggestions()`` is the *unattended* auto-apply gate:
    # a lexical compatibility heuristic that decides whether a seeded top-1 hit
    # is safe to write into a dictionary nobody has looked at.
    # ``strategy="reviewed"`` is the opposite situation -- a human read the
    # definition and said yes -- so running the heuristic there means a regex
    # silently overrules the decision, and the caller is told nothing beyond a
    # count of rows that "did not meet the requested filters". metasalmon
    # backlog #118, found while building ``apply_sdp_semantics()`` (S5):
    # ``review_semantics()`` shows a candidate, the user accepts it, and the
    # write-back drops it because the label does not lexically match the column
    # name. Retires when: never -- this is the intended split. If a future
    # strategy also represents an explicit human decision, add it to this
    # exemption.
    if strategy != "reviewed":
        # A term that its vocabulary has retired is offered last, with a notice,
        # and it is the first candidate only when no current term matched. Then
        # nothing is drafted: the field stays blank, which is what the review
        # asks about.
        if "definition" in suggestions_df.columns:
            retired = suggestions_df["definition"].map(_is_retired_term).astype(bool)
            if verbose and retired.any():
                count = int(retired.sum())
                print(
                    f"{count} suggestion{'' if count == 1 else 's'} "
                    f"name{'s' if count == 1 else ''} a retired term and "
                    f"{'was' if count == 1 else 'were'} not applied."
                )
            suggestions_df = suggestions_df[~retired]
        suggestions_df = _filter_auto_apply_suggestions(out, suggestions_df)
    suggestions_df = suggestions_df[suggestions_df["dictionary_role"].isin(role_to_field)]
    if suggestions_df.empty:
        if verbose:
            print("No semantic suggestions met the requested filters.")
        return out

    match_keys = [key for key in ["dataset_id", "table_id", "column_name", "dictionary_role"] if key in suggestions_df.columns]
    selected = suggestions_df.sort_values("_row_id")

    # The lexical "top" strategy still chooses one winner per role. Explicitly
    # reviewed and LLM-reviewed bundles can instead accept more than one
    # constraint for the same measurement: an effective-female-spawner count is
    # qualified by BOTH a spawner-stage and a sex constraint, and dropping
    # either one silently changes what the column means. Preserve reviewed
    # order, remove exact duplicates, and use the SDP column_dictionary.csv
    # semicolon representation.
    if strategy in {"reviewed", "llm"}:
        selected = selected.copy()
        constraint_rows = selected["dictionary_role"] == "constraint"
        if constraint_rows.any():
            groups = selected.loc[constraint_rows].groupby(
                match_keys, sort=False, dropna=False
            )
            for _, group in groups:
                unique_iris: list = []
                for value in group["iri"]:
                    if value not in unique_iris:
                        unique_iris.append(value)
                selected.at[group.index[0], "iri"] = "; ".join(
                    str(value) for value in unique_iris
                )

    selected = selected.drop_duplicates(subset=match_keys, keep="first")
    applied = 0
    skipped_existing = 0
    unmatched = 0

    for _, suggestion in selected.iterrows():
        field = role_to_field[str(suggestion["dictionary_role"])]
        matches = out["column_name"] == suggestion["column_name"]
        for key in ["dataset_id", "table_id"]:
            if key in out.columns and key in suggestion and not _is_missing(suggestion[key]):
                matches = matches & (out[key] == suggestion[key])
        row_ids = out.index[matches].tolist()
        if not row_ids:
            unmatched += 1
            continue
        term_type_guess = (
            _infer_term_type(suggestion) if field == "term_iri" else None
        )
        has_term_type = "term_type" in out.columns

        if overwrite:
            out.loc[row_ids, field] = suggestion["iri"]
            # An overwrite replaces the term, so its type is replaced with it.
            if term_type_guess and has_term_type:
                out.loc[row_ids, "term_type"] = term_type_guess
            if field == "unit_iri" and "unit_label" in out.columns:
                _fill_missing_unit_label(out, row_ids, suggestion)
            applied += len(row_ids)
            continue

        missing_now = out.loc[row_ids, field].apply(_is_missing)
        fill_rows = missing_now[missing_now].index
        if len(fill_rows) > 0:
            out.loc[fill_rows, field] = suggestion["iri"]
            if term_type_guess and has_term_type:
                _fill_missing_term_type(out, fill_rows, term_type_guess)
            if field == "unit_iri" and "unit_label" in out.columns:
                _fill_missing_unit_label(out, fill_rows, suggestion)
            applied += len(fill_rows)

        # A row that already carried this exact IRI still gets its type filled
        # in; a row carrying a *different* IRI keeps whatever type describes it.
        if term_type_guess and has_term_type:
            existing_rows = [
                row_id
                for row_id in missing_now[~missing_now].index
                if not _is_missing(out.at[row_id, field])
                and out.at[row_id, field] == suggestion["iri"]
            ]
            if existing_rows:
                _fill_missing_term_type(out, existing_rows, term_type_guess)
        skipped_existing += int((~missing_now).sum())

    if verbose:
        print(f"Applied {applied} semantic suggestion fields using the {strategy} strategy.")
        if skipped_existing:
            print(f"{skipped_existing} fields were left alone because the dictionary already had an IRI.")
        if unmatched:
            print(f"{unmatched} suggestions did not match any dictionary row.")
    return out


__all__ = ["apply_semantic_suggestions", "suggest_semantics"]
