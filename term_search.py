from __future__ import annotations

import atexit
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import warnings
import xml.etree.ElementTree as ET
from typing import Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Union

try:
    import pandas as pd
except ImportError as exc:  # pragma: no cover - import guard
    raise ImportError("metasalmonpy requires pandas; install via `pip install pandas`.") from exc

try:
    import requests
except ImportError as exc:  # pragma: no cover - import guard
    raise ImportError("metasalmonpy requires requests; install via `pip install requests`.") from exc

from .ontology_fetch import _cache_entry, _store
from .ontology_release import (
    _RELEASE_REGISTRY,
    OntologyReleaseError,
    _find_terms_release_pins,
    _release_version_from_iri,
    _resolve_release_file,
)
from .term_search_smn import (
    _DCTERMS_NS,
    _OBO_NS,
    _OWL_NS,
    _RDF_NS,
    _RDFS_NS,
    _RETIRED_TERM_PENALTY,
    _SKOS_NS,
    SMN_INDEX_COLUMNS,
    _is_retired_term,
    _mark_retired_term,
    _smn_module_urls,
    _smn_release_index,
    _smn_role_hints,
    parse_smn_ttl_modules,
)
from .text_safety import redact_secrets

try:
    from importlib import resources
except ImportError as exc:  # pragma: no cover
    raise

try:  # pragma: no cover - best effort metadata lookup
    from importlib.metadata import version as _pkg_version
except ImportError:  # pragma: no cover
    _pkg_version = None


_warned_bioportal_missing = False
_term_cache: Dict[tuple, pd.DataFrame] = {}

# Legacy SALMONPY_* spellings that already warned once this process, so the
# deprecation nudge fires once per variable rather than once per call.
_legacy_env_warned: set = set()


def _env_flag(name: str) -> bool:
    """Read the ``METASALMONPY_<name>`` on/off switch **at call time**.

    A module-level binding is evaluated when the module is imported, so an
    installed package captured the importing process's environment once and a
    user who set the variable afterwards was never heard — the exact bug class
    metasalmon 0.2.2 fixed for ``METASALMON_CACHE`` (a top-level R binding
    evaluated when the namespace was built). Mirrors
    ``.metasalmon_cache_enabled()``: unset and empty are both "off".

    The pre-rename ``SALMONPY_<name>`` spelling still works with a
    ``DeprecationWarning`` while the S10 deprecation window is open; it is
    consulted only when the current spelling is unset or empty, and is removed
    in the first tagged release after the S10 parity release (see CHANGELOG).
    """
    current = os.getenv(f"METASALMONPY_{name}", "")
    if current != "":
        return current.lower() in {"1", "true", "yes"}
    legacy = os.getenv(f"SALMONPY_{name}", "")
    if legacy != "":
        if name not in _legacy_env_warned:
            warnings.warn(
                f"SALMONPY_{name} is deprecated; set METASALMONPY_{name} "
                "instead. The old spelling is removed in the first release "
                "after the S10 parity release.",
                DeprecationWarning,
                stacklevel=3,
            )
            _legacy_env_warned.add(name)
        return legacy.lower() in {"1", "true", "yes"}
    return False


def _cache_enabled() -> bool:
    return _env_flag("CACHE")


def _debug_fetch_enabled() -> bool:
    return _env_flag("DEBUG_FETCH")

_USER_AGENT = "metasalmonpy/unknown"
if _pkg_version:
    try:
        _USER_AGENT = f"metasalmonpy/{_pkg_version('metasalmonpy')}"
    except Exception:  # pragma: no cover - fallback
        _USER_AGENT = "metasalmonpy/unknown"


def _empty_terms(role=None) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "label": pd.Series(dtype=object),
            "iri": pd.Series(dtype=object),
            "source": pd.Series(dtype=object),
            "ontology": pd.Series(dtype=object),
            "role": pd.Series(dtype=object),
            "match_type": pd.Series(dtype=object),
            "definition": pd.Series(dtype=object),
            "alignment_only": pd.Series(dtype=bool),
            "score": pd.Series(dtype=float),
            "agreement_sources": pd.Series(dtype="Int64"),
        }
    )


class _PerThreadSinks(threading.local):
    """A stack of failure sinks that each thread sees its own copy of.

    An R handler is installed around one call stack and hears only the
    failures inside it. One stack shared by the process broke that once two
    calls ran on two threads: one call's ``pop()`` could remove the other's
    sink, and a failure landed in whichever sink was installed last, anywhere
    in the process, so a failed ICES request could lose its warning and a
    ``find_terms()`` source could read as answered (hub item B-378). Each
    caller pushes and pops on the thread it runs on, so this thread's stack is
    its call stack's.
    """

    def __init__(self) -> None:
        self._sinks: List[List[str]] = []

    def append(self, sink: List[str]) -> None:
        self._sinks.append(sink)

    def pop(self) -> List[str]:
        return self._sinks.pop()

    def __getitem__(self, index: int) -> List[str]:
        return self._sinks[index]

    def __len__(self) -> int:
        return len(self._sinks)


# Per-call sinks, so a failed vocabulary lookup can be *recorded* without
# discarding the rows that did resolve. find_terms() installs one around each
# source function, and ices_vocab one around each request it makes. Mirrors
# metasalmon's `.ms_signal_search_failure()` + withCallingHandlers pair: R
# signals a classed condition that is silent when nobody handles it, so where
# no sink is installed a failure stays quiet here too.
_search_failure_sinks = _PerThreadSinks()

# How every recorded failure begins. What follows it is the detail, which R's
# condition carries on its own as `detail`, and which ices_vocab names.
_SEARCH_FAILURE_PREFIX = "Vocabulary API request failed: "


def _signal_search_failure(url: str, detail: str) -> None:
    """Record a vocabulary lookup that did not answer.

    The point is that a failed lookup must never be indistinguishable from a
    successful empty one. It was: ``_safe_json`` returned ``None`` for both,
    every caller collapsed ``None`` into ``_empty_terms()``, and the
    diagnostic recorded ``status="success", count=0``. A degraded OLS
    therefore looked exactly like "no such term exists", which is the input
    that drives ``request_new_term`` escalation — so an outage manufactured
    ontology gaps (metasalmon 0.2.2).
    """
    if _search_failure_sinks:
        _search_failure_sinks[-1].append(f"{_SEARCH_FAILURE_PREFIX}{detail}")


_TIMEOUT_ERROR_PATTERN = re.compile(
    r"timeout|timed out|operation timed out|timeout exceeded|timedout"
)


def _is_timeout_error(message: object) -> bool:
    """Mirror ``.ms_is_timeout_error``."""
    if message is None:
        return False
    return bool(_TIMEOUT_ERROR_PATTERN.search(str(message).lower().strip()))


def _warn_request_timeout(safe_url: str, detail: str) -> None:
    warnings.warn(
        "Vocabulary API request timed out while querying "
        f"{safe_url}. {detail}",
        RuntimeWarning,
        stacklevel=3,
    )


def _safe_json(url: str, headers: Optional[Dict[str, str]] = None, timeout: int = 30) -> Optional[dict]:
    merged_headers = headers.copy() if headers else {}
    merged_headers.setdefault("User-Agent", _USER_AGENT)

    _debug = _debug_fetch_enabled()
    # Redacted at capture, not at display: the redacted form is what reaches
    # warnings, failure records and the diagnostics frame, all of which
    # outlive this call. metasalmon no longer puts a key in a URL either, but
    # a user-supplied endpoint or a future source could, and this is the one
    # place every source's URL is recorded (metasalmon 0.2.3).
    safe_url = redact_secrets(url)

    try:
        req = urllib.request.Request(url, headers=merged_headers)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status >= 300:
                if _debug:
                    print(f"[_safe_json] HTTP error {resp.status}", file=sys.stderr)
                if resp.status == 408:
                    _warn_request_timeout(safe_url, "HTTP 408 (Request Timeout)")
                _signal_search_failure(safe_url, f"HTTP {resp.status}")
                return None
            body = resp.read().decode("utf-8")
            return json.loads(body)
    except urllib.error.HTTPError as http_err:
        # A real server answer. The curl fallback below exists for broken
        # local HTTPS stacks; re-asking a server that already said 404/503
        # would only repeat the same answer, so this signals immediately —
        # matching R, whose httr GET never falls back at all.
        if _debug:
            print(f"[_safe_json] HTTP error {http_err.code}", file=sys.stderr)
        if http_err.code == 408:
            _warn_request_timeout(safe_url, "HTTP 408 (Request Timeout)")
        _signal_search_failure(safe_url, f"HTTP {http_err.code}")
        return None
    except Exception as _urllib_err:
        # Some environments ship Python builds that fail to establish HTTPS
        # connections (e.g., Errno 8/9 "nodename nor servname provided" or
        # "Bad file descriptor"). Fall back to curl if available.
        if _debug:
            print(f"[_safe_json] urllib failed: {type(_urllib_err).__name__}", file=sys.stderr)
        urllib_detail = redact_secrets(str(_urllib_err))
        try:
            if shutil.which("curl") is None:
                if _debug:
                    print("[_safe_json] curl not found", file=sys.stderr)
                if _is_timeout_error(urllib_detail):
                    _warn_request_timeout(safe_url, urllib_detail)
                _signal_search_failure(safe_url, urllib_detail)
                return None
            # --fail keeps the fallback honest: without it an HTTP error page
            # served as valid JSON would masquerade as a successful lookup —
            # the exact failure mode the signalling above exists to prevent.
            cmd = ["curl", "-s", "--fail", "-L", url]
            for key, value in merged_headers.items():
                cmd.extend(["-H", f"{key}: {value}"])
            if _debug:
                print(f"[_safe_json] running curl (timeout={timeout})...", file=sys.stderr)
            body = subprocess.check_output(cmd, timeout=timeout).decode("utf-8")
            if _debug:
                print(f"[_safe_json] curl success: {len(body)} bytes", file=sys.stderr)
            # An empty body is no answer. json.loads() refuses it, so it is
            # recorded below as the failure it is on the urlopen path above,
            # and as metasalmon's .safe_json() records it (hub item B-378).
            return json.loads(body)
        except Exception as _curl_err:
            if _debug:
                print(f"[_safe_json] curl failed: {type(_curl_err).__name__}: {_curl_err}", file=sys.stderr)
            curl_detail = redact_secrets(str(_curl_err))
            if _is_timeout_error(urllib_detail) or _is_timeout_error(curl_detail):
                _warn_request_timeout(safe_url, urllib_detail)
            _signal_search_failure(safe_url, f"{urllib_detail}; {curl_detail}")
            return None


def _load_iadopt_vocab() -> pd.DataFrame:
    try:
        vocab_path = resources.files("metasalmonpy").joinpath("data/iadopt-terminologies.csv")
        with resources.as_file(vocab_path) as path:
            df = pd.read_csv(path)
    except Exception:
        return pd.DataFrame()

    df["host"] = df["ttl_url"].apply(lambda u: urllib.parse.urlparse(u).hostname or "")
    df["slug"] = df["ttl_url"].apply(lambda u: os.path.splitext(os.path.basename(u))[0])
    df["label_tokens"] = df["label"].apply(lambda x: re.sub(r"[^a-z0-9]+", " ", str(x).lower()))
    return df


def _load_role_preferences() -> pd.DataFrame:
    try:
        pref_path = resources.files("metasalmonpy").joinpath("data/ontology-preferences.csv")
        with resources.as_file(pref_path) as path:
            df = pd.read_csv(path)
    except Exception:
        return pd.DataFrame(
            columns=[
                "role",
                "ontology",
                "priority",
                "source_hint",
                "iri_pattern",
                "alignment_only",
                "notes",
            ]
        )

    if "alignment_only" in df.columns:
        df["alignment_only"] = df["alignment_only"].astype(str).str.lower().isin({"true", "1", "yes"})
    return df


def _search_ols(query: str, role) -> pd.DataFrame:
    encoded = urllib.parse.quote(query, safe="")
    url = f"https://www.ebi.ac.uk/ols4/api/search?q={encoded}&rows=50"
    data = _safe_json(url)
    docs = data.get("response", {}).get("docs", []) if data else []
    if not docs:
        return _empty_terms(role)

    docs_df = pd.DataFrame(docs)
    desc_series = docs_df.get("description", pd.Series([], dtype=object)).apply(
        lambda x: x[0] if isinstance(x, list) and x else ""
    )
    return pd.DataFrame(
        {
            "label": docs_df.get("label", pd.Series([], dtype=object)).fillna(""),
            "iri": docs_df.get("iri", pd.Series([], dtype=object)).fillna(""),
            "source": "ols",
            "ontology": docs_df.get("ontology_name", pd.Series([], dtype=object)).fillna(""),
            "role": role,
            "match_type": docs_df.get("type", pd.Series([], dtype=object)).fillna(""),
            "definition": desc_series,
        }
    )


def _search_nvs(query: str, role) -> pd.DataFrame:
    tokens = list({tok for tok in re.sub(r"[^a-z0-9]+", " ", str(query).lower()).split() if tok})
    if not tokens:
        return _empty_terms(role)

    # NVS search_nvs endpoints are not reliable; use the SPARQL endpoint instead.
    # Restrict to P01 (observables) and P06 (units).
    # Use simple CONTAINS on prefLabel for speed (REGEX + OPTIONAL is too slow on P01).
    pattern = ".*".join(tokens)
    sparql = (
        "PREFIX skos: <http://www.w3.org/2004/02/skos/core#>\n"
        "SELECT DISTINCT ?uri ?label ?definition WHERE {\n"
        "  ?uri skos:prefLabel ?label .\n"
        "  OPTIONAL { ?uri skos:definition ?definition . }\n"
        "  FILTER(\n"
        "    STRSTARTS(STR(?uri), \"http://vocab.nerc.ac.uk/collection/P01/\") ||\n"
        "    STRSTARTS(STR(?uri), \"http://vocab.nerc.ac.uk/collection/P06/\")\n"
        "  )\n"
        f"  FILTER(REGEX(LCASE(STR(?label)), \"{pattern}\"))\n"
        "}\n"
        "LIMIT 50\n"
    )

    url = "https://vocab.nerc.ac.uk/sparql/?" + urllib.parse.urlencode({"query": sparql})
    data = _safe_json(url, headers={"Accept": "application/sparql-results+json"}, timeout=60)
    bindings = data.get("results", {}).get("bindings", []) if data else []
    if not bindings:
        return _empty_terms(role)

    rows = []
    for b in bindings:
        iri = b.get("uri", {}).get("value", "")
        label = b.get("label", {}).get("value", "")
        definition = b.get("definition", {}).get("value", "") if isinstance(b.get("definition"), dict) else ""
        match = re.match(r"^http://vocab\.nerc\.ac\.uk/collection/([^/]+)/", iri)
        ontology = match.group(1) if match else ""
        rows.append(
            {
                "label": label,
                "iri": iri,
                "source": "nvs",
                "ontology": ontology,
                "role": role,
                "match_type": "concept",
                "definition": definition,
            }
        )

    df = pd.DataFrame(rows)
    if df.empty:
        return _empty_terms(role)
    return df.drop_duplicates(subset=["iri"]).reset_index(drop=True)


def _search_zooma(query: str, role) -> pd.DataFrame:
    encoded = urllib.parse.quote(query, safe="")
    url = f"https://www.ebi.ac.uk/spot/zooma/v2/api/services/annotate?propertyValue={encoded}"
    data = _safe_json(url, headers={"Accept": "application/json"}, timeout=60)
    if not isinstance(data, list) or not data:
        return _empty_terms(role)

    hrefs: List[str] = []
    confidence_by_iri: Dict[str, str] = {}
    for ann in data:
        if not isinstance(ann, dict):
            continue
        conf = str(ann.get("confidence") or "")
        for tag in ann.get("semanticTags", []) or []:
            if isinstance(tag, str) and tag and tag not in confidence_by_iri:
                confidence_by_iri[tag] = conf
        links = (ann.get("_links") or {}).get("olslinks", []) or []
        for link in links:
            if not isinstance(link, dict):
                continue
            href = link.get("href")
            if isinstance(href, str) and href and href not in hrefs:
                hrefs.append(href)

    hrefs = hrefs[:25]
    rows = []
    for href in hrefs:
        term_data = _safe_json(href)
        terms = (term_data.get("_embedded") or {}).get("terms", []) if isinstance(term_data, dict) else []
        if not terms:
            continue
        term = terms[0] if isinstance(terms[0], dict) else {}
        iri = str(term.get("iri") or "")
        label = str(term.get("label") or "")
        ontology = str(term.get("ontology_name") or "")
        desc = term.get("description") or []
        definition = desc[0] if isinstance(desc, list) and desc else ""
        confidence = confidence_by_iri.get(iri) or "unknown"
        match_type = f"zooma_{confidence.lower()}" if confidence else "zooma_unknown"
        rows.append(
            {
                "label": label,
                "iri": iri,
                "source": "zooma",
                "ontology": ontology,
                "role": role,
                "match_type": match_type,
                "definition": definition,
            }
        )

    df = pd.DataFrame(rows)
    if df.empty:
        return _empty_terms(role)
    return df.drop_duplicates(subset=["iri"]).reset_index(drop=True)


def _search_bioportal(query: str, role) -> pd.DataFrame:
    apikey = os.getenv("BIOPORTAL_APIKEY", "")
    if not apikey:
        global _warned_bioportal_missing
        if not _warned_bioportal_missing:
            warnings.warn(
                "BioPortal API key missing; set env BIOPORTAL_APIKEY and restart your session. "
                "Example (bash/zsh): export BIOPORTAL_APIKEY=your_key_here "
                "Persist it in ~/.Renviron or ~/.zshrc with a line: BIOPORTAL_APIKEY=your_key_here "
                "Get a key at https://bioportal.bioontology.org/register. "
                "Do not paste keys into chat; keep them in your environment.",
                RuntimeWarning,
            )
            _warned_bioportal_missing = True
        return _empty_terms(role)
    encoded = urllib.parse.quote(query, safe="")
    # The key travels in a header, not the query string. In the URL it was
    # written into request logs and proxy logs at both ends, and would be
    # quoted verbatim by any warning or diagnostic that records the URL
    # (metasalmon 0.2.3).
    url = f"https://data.bioontology.org/search?q={encoded}"
    data = _safe_json(url, headers={"Authorization": f"apikey token={apikey}"})
    coll = data.get("collection", []) if data else []
    if not coll:
        return _empty_terms(role)

    coll_df = pd.DataFrame(coll)
    ontology_series = coll_df.get("links", pd.Series([], dtype=object)).apply(
        lambda x: x.get("ontology") if isinstance(x, dict) else ""
    )

    return pd.DataFrame(
        {
            "label": coll_df.get("prefLabel", pd.Series([], dtype=object)).fillna(""),
            "iri": coll_df.get("@id", pd.Series([], dtype=object)).fillna(""),
            "source": "bioportal",
            "ontology": ontology_series.fillna(""),
            "role": role,
            "match_type": coll_df.get("matchType", pd.Series([], dtype=object)).fillna(""),
            "definition": [
                (desc[0] if isinstance(desc, list) and desc else "")
                for desc in coll_df.get("definition", pd.Series([], dtype=object))
            ],
        }
    )


def _search_qudt(query: str, role) -> pd.DataFrame:
    tokens = list({tok for tok in re.sub(r"[^a-z0-9]+", " ", str(query).lower()).split() if tok})
    if not tokens:
        return _empty_terms(role)

    pattern = ".*".join(tokens)
    # metasalmon v0.1.7: QUDT is a preferred source for the *property* role
    # too, where the matching resource class is QuantityKind rather than Unit.
    resource_class = "QuantityKind" if str(role or "").lower() == "property" else "Unit"
    match_type = "quantity_kind" if resource_class == "QuantityKind" else "unit"
    sparql = (
        "PREFIX qudt: <http://qudt.org/schema/qudt/>\n"
        "PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>\n"
        "PREFIX skos: <http://www.w3.org/2004/02/skos/core#>\n"
        "SELECT DISTINCT ?uri ?label ?definition WHERE {\n"
        f"  ?uri a qudt:{resource_class} .\n"
        "  ?uri rdfs:label ?label .\n"
        "  OPTIONAL { ?uri skos:definition ?definition . }\n"
        "  OPTIONAL { ?uri qudt:description ?definition . }\n"
        f"  FILTER(REGEX(LCASE(STR(?label)), \"{pattern}\", \"i\"))\n"
        "}\n"
        "LIMIT 50\n"
    )
    url = "https://www.qudt.org/fuseki/qudt/sparql?" + urllib.parse.urlencode({"query": sparql})
    data = _safe_json(url, headers={"Accept": "application/sparql-results+json"}, timeout=60)
    bindings = data.get("results", {}).get("bindings", []) if data else []
    if not bindings:
        return _empty_terms(role)

    rows = []
    for b in bindings:
        iri = b.get("uri", {}).get("value", "")
        label = b.get("label", {}).get("value", "")
        definition = b.get("definition", {}).get("value", "") if isinstance(b.get("definition"), dict) else ""
        rows.append(
            {
                "label": label,
                "iri": iri,
                "source": "qudt",
                "ontology": "qudt",
                "role": role,
                "match_type": match_type,
                "definition": definition,
            }
        )
    df = pd.DataFrame(rows)
    if df.empty:
        return _empty_terms(role)
    return df.drop_duplicates(subset=["iri"]).reset_index(drop=True)


def _search_gbif(query: str, role) -> pd.DataFrame:
    encoded = urllib.parse.quote(query, safe="")
    url = f"https://api.gbif.org/v1/species/match?name={encoded}&verbose=true"
    data = _safe_json(url, timeout=30)
    if not data or not data.get("usageKey"):
        url = f"https://api.gbif.org/v1/species/search?q={encoded}&limit=20"
        data = _safe_json(url, timeout=30)
        results = data.get("results", []) if data else []
        if not results:
            return _empty_terms(role)
        rows = []
        for item in results:
            label = item.get("scientificName") or item.get("canonicalName") or ""
            key = item.get("key")
            if not key:
                continue
            rows.append(
                {
                    "label": label,
                    "iri": f"https://www.gbif.org/species/{key}",
                    "source": "gbif",
                    "ontology": "gbif_backbone",
                    "role": role,
                    "match_type": str(item.get("rank") or "taxon").lower(),
                    "definition": "; ".join(
                        part
                        for part in [
                            f"Kingdom: {item.get('kingdom')}" if item.get("kingdom") else None,
                            f"Phylum: {item.get('phylum')}" if item.get("phylum") else None,
                            f"Class: {item.get('class')}" if item.get("class") else None,
                            f"Order: {item.get('order')}" if item.get("order") else None,
                            f"Family: {item.get('family')}" if item.get("family") else None,
                        ]
                        if part
                    ),
                }
            )
        df = pd.DataFrame(rows)
        if df.empty:
            return _empty_terms(role)
        return df.drop_duplicates(subset=["iri"]).reset_index(drop=True)

    label = data.get("scientificName") or data.get("canonicalName") or ""
    key = data.get("usageKey")
    if not key:
        return _empty_terms(role)
    return pd.DataFrame(
        {
            "label": [label],
            "iri": [f"https://www.gbif.org/species/{key}"],
            "source": ["gbif"],
            "ontology": ["gbif_backbone"],
            "role": [role],
            "match_type": [str(data.get("rank") or "taxon").lower()],
            "definition": [
                "; ".join(
                    part
                    for part in [
                        f"Kingdom: {data.get('kingdom')}" if data.get("kingdom") else None,
                        f"Phylum: {data.get('phylum')}" if data.get("phylum") else None,
                        f"Class: {data.get('class')}" if data.get("class") else None,
                        f"Order: {data.get('order')}" if data.get("order") else None,
                        f"Family: {data.get('family')}" if data.get("family") else None,
                    ]
                    if part
                )
            ],
        }
    )


def _search_worms(query: str, role) -> pd.DataFrame:
    encoded = urllib.parse.quote(query, safe="")
    url = (
        "https://www.marinespecies.org/rest/AphiaRecordsByName/"
        f"{encoded}?like=true&marine_only=false&offset=1"
    )
    data = _safe_json(url, timeout=30)
    if not isinstance(data, list) or not data:
        url = (
            "https://www.marinespecies.org/rest/AphiaRecordsByMatchNames"
            f"?scientificnames%5B%5D={encoded}"
        )
        data = _safe_json(url, timeout=30)
        if not data or not isinstance(data, list) or not data[0]:
            return _empty_terms(role)
        data = data[0]

    rows = []
    for item in data:
        if not isinstance(item, dict):
            continue
        aphia_id = item.get("AphiaID")
        if not aphia_id:
            continue
        rows.append(
            {
                "label": item.get("scientificname") or "",
                "iri": f"urn:lsid:marinespecies.org:taxname:{aphia_id}",
                "source": "worms",
                "ontology": "worms",
                "role": role,
                "match_type": str(item.get("rank") or "taxon").lower(),
                "definition": "; ".join(
                    part
                    for part in [
                        f"Kingdom: {item.get('kingdom')}" if item.get("kingdom") else None,
                        f"Phylum: {item.get('phylum')}" if item.get("phylum") else None,
                        f"Class: {item.get('class')}" if item.get("class") else None,
                        f"Order: {item.get('order')}" if item.get("order") else None,
                        f"Family: {item.get('family')}" if item.get("family") else None,
                    ]
                    if part
                ),
            }
        )
    df = pd.DataFrame(rows)
    if df.empty:
        return _empty_terms(role)
    return df.drop_duplicates(subset=["iri"]).reset_index(drop=True)


def _ontology_index_empty() -> pd.DataFrame:
    return pd.DataFrame(columns=list(SMN_INDEX_COLUMNS))


# Ontology sources for the two local term indexes, and for the vocabularies
# validation reads (``vocabulary_graph.py``). The W3ID IRIs are the
# canonical entrypoints; they currently redirect to the
# salmon-data-mobilization GitHub organization. No ref is pinned because the
# R implementation follows the unpinned W3ID redirects.
_SMN_TTL_ACCEPT = "text/turtle, text/plain;q=0.9"
_RDFXML_ACCEPT = "application/rdf+xml"
_SMN_ROOT_URL = "https://w3id.org/smn/"
_SMN_ROOT_FALLBACK_URLS = ("https://w3id.org/smn",)
_GCDFO_URL = "https://w3id.org/gcdfo/salmon"
_GCDFO_FALLBACK_URLS = (
    "https://w3id.org/gcdfo/salmon/",
    "https://dfo-pacific-science.github.io/dfo-salmon-ontology/gcdfo.owl",
)
_SMN_IRI_PATTERN = r"^https?://w3id\.org/smn(#|/|$)"
_GCDFO_IRI_PATTERN = r"^https?://w3id\.org/gcdfo/salmon(#|$)"
_SHARED_VOCABULARIES = {
    "smn": (_SMN_ROOT_URL, _SMN_ROOT_FALLBACK_URLS, _SMN_IRI_PATTERN),
    "gcdfo": (_GCDFO_URL, _GCDFO_FALLBACK_URLS, _GCDFO_IRI_PATTERN),
}


def _fetch_ontology_text(
    url: str,
    accept: str,
    fallback_urls: Sequence[str] = (),
    timeout: int = 30,
) -> str:
    """
    Fetch one ontology document and return its text.

    Always from the network. An RDF/XML answer is also kept in
    ``_vocabulary_session_cache_dir()``, for validation. Raises
    ``RuntimeError`` when every URL fails or the body is empty — a failed
    lookup must never masquerade as an empty index.
    """
    urls = [url, *fallback_urls]
    last_error: Optional[str] = None
    for attempt_url in urls:
        try:
            response = requests.get(
                attempt_url,
                headers={"Accept": accept, "User-Agent": _USER_AGENT},
                timeout=timeout,
            )
        except requests.RequestException as exc:
            last_error = str(exc)
            continue
        if response.status_code == 200:
            if response.text.strip():
                if accept == _RDFXML_ACCEPT:
                    try:
                        entry = _cache_entry(_vocabulary_session_cache_dir(), attempt_url, accept)
                        _store(entry, response.content, response.headers)
                    except OSError:
                        pass  # The search has its answer; only the copy is lost.
                return response.text
            last_error = "empty response body"
        else:
            last_error = f"HTTP {response.status_code}"
    raise RuntimeError(
        f"Failed to fetch ontology from {', '.join(urls)}; last error: {last_error}"
    )


def _rdfxml_root(xml_text: str) -> "ET.Element":
    try:
        return ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise RuntimeError(f"Failed to parse ontology RDF/XML: {exc}") from exc


def _require_vocabulary_document(root: "ET.Element", vocabulary: str) -> None:
    """Raises unless ``root``, parsed RDF/XML, is the document of ``vocabulary``.

    An address can answer HTTP 200 with something else (hub item B-525). A
    document that is read as the vocabulary and holds none of its terms says
    that every term is absent. Three such answers are known: only the ontology
    header, as smn published its release 0.0.0; a web page that is well-formed
    XML; and the file of the other vocabulary, which restates terms of this one.

    Two rules, which are those of metasalmon's
    ``.ms_require_vocabulary_document()``:

    1. At least one subject other than an ontology header is in the namespace of
       the vocabulary. One is not enough to tell the two apart, because each
       vocabulary restates terms of the other.
    2. When the document declares an ontology, one that it declares is in that
       namespace. No header is no evidence that it is another ontology.

    The search indexes below and the graph that validation reads
    (``vocabulary_graph.py``) all ask this, so they cannot disagree about
    whether an answer is the vocabulary.
    """
    pattern = _SHARED_VOCABULARIES[vocabulary][2]
    subjects = set()
    ontologies = set()
    if root.tag == f"{{{_RDF_NS}}}RDF":
        for node in root:
            iri = node.attrib.get(f"{{{_RDF_NS}}}about")
            if iri is None:
                continue
            subjects.add(iri)
            # A header is an `owl:Ontology` element, or another element with
            # that type. A subject can be spread over several elements, so it is
            # a header when any of them says so.
            if node.tag == f"{{{_OWL_NS}}}Ontology" or f"{_OWL_NS}Ontology" in (
                _xml_resource_values(node, _RDF_NS, "type")
            ):
                ontologies.add(iri)
    if not any(re.search(pattern, iri) for iri in subjects - ontologies):
        raise RuntimeError(
            f"the document that answered declares no term of the {vocabulary} vocabulary"
        )
    if ontologies and not any(re.search(pattern, iri) for iri in ontologies):
        raise RuntimeError(
            f"the document that answered is another ontology ({', '.join(sorted(ontologies))}), "
            f"and not the {vocabulary} vocabulary"
        )


def _iri_local_name(value: Optional[str]) -> str:
    if not value:
        return ""
    return re.sub(r"^.*[#/]", "", value)


def _camel_words(value: str) -> str:
    value = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", value)
    return re.sub(r"[_-]+", " ", value).strip()


def _xml_local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _xml_text_values(node: "ET.Element", namespace: str, local: str) -> List[str]:
    values = []
    qualified = f"{{{namespace}}}{local}"
    for child in node:
        if child.tag == qualified:
            value = (child.text or "").strip()
            if value:
                values.append(value)
    return values


def _xml_text_values_local(node: "ET.Element", local: str) -> List[str]:
    values = []
    for child in node:
        if _xml_local_tag(child.tag) == local:
            value = (child.text or "").strip()
            if value:
                values.append(value)
    return values


def _xml_resource_values(node: "ET.Element", namespace: str, local: str) -> List[str]:
    resource_attr = f"{{{_RDF_NS}}}resource"
    qualified = f"{{{namespace}}}{local}"
    values = []
    for child in node:
        if child.tag == qualified:
            value = child.attrib.get(resource_attr)
            if value:
                values.append(value)
    return values


def _xml_resource_values_local(node: "ET.Element", local: str) -> List[str]:
    resource_attr = f"{{{_RDF_NS}}}resource"
    values = []
    for child in node:
        if _xml_local_tag(child.tag) == local:
            value = child.attrib.get(resource_attr)
            if value:
                values.append(value)
    return values


def _first_non_empty(values: Iterable[str]) -> str:
    for value in values:
        if value and value.strip():
            return value.strip()
    return ""


#: IAO's "measurement datum": it and every class below it is a whole measured
#: quantity.
_MEASUREMENT_DATUM = "http://purl.obolibrary.org/obo/IAO_0000109"

#: Terms whose ``iadoptProperty`` typing the parser ignores, because each is
#: never a property. The class tree cannot decide this: gcdfo:SpawnerAbundance
#: has the same parent as the trend, change, percentile and relative classes,
#: and those four are ruled to be the properties of their status metrics while
#: gcdfo:SpawnerAbundance is only ever a term (hub question Q9).
#: Retires when: no gcdfo file the package reads, pinned releases included,
#: names it with ``iadoptProperty`` (hub B-460 changes the last metric that
#: does). Mirrors metasalmon's ``.ms_never_a_property``.
_NEVER_A_PROPERTY = frozenset({"https://w3id.org/gcdfo/salmon#SpawnerAbundance"})


def _measured_quantity_iris(records: Sequence[dict]) -> set:
    """The IRIs in a parsed ontology that are whole measured quantities.

    A whole quantity is a column's term, and its property is the characteristic
    measured, never the same IRI (hub question Q9). The class tree says which
    terms are whole quantities: IAO's "measurement datum" and every class below
    it, however many steps down. The walk needs the whole document, because
    gcdfo's file carries the smn classes between its own and the datum.

    Only the reader of gcdfo's RDF/XML calls this. smn's module and release
    readers take their roles from the words ``_smn_role_flags()`` reads, which
    make the seven smn classes below the datum variables and not properties
    (measured 2026-12-23 on the published modules). The file at the root of smn
    is read with the release reader (hub item B-528). Retires when: both
    ontologies give each of these classes its I-ADOPT role themselves. Mirrors
    metasalmon's ``.ms_measured_quantity_iris()``.
    """
    found = {_MEASUREMENT_DATUM}
    while True:
        below = {r["iri"] for r in records if not found.isdisjoint(r["_superclasses"])}
        if below <= found:
            return found
        found |= below


def _parse_salmon_rdfxml(xml_text: str, iri_pattern: str) -> pd.DataFrame:
    """
    Parse an RDF/XML salmon ontology document into the shared term-index frame.

    Mirrors R's `.parse_salmon_rdfxml`: direct children of the root that carry
    ``rdf:about`` (excluding ``owl:Ontology``) become rows; I-ADOPT
    decomposition targets drive the role flags, and a whole measured quantity is
    a variable (``_measured_quantity_iris()``).
    """
    root = _rdfxml_root(xml_text)

    about_attr = f"{{{_RDF_NS}}}about"
    ontology_tag = f"{{{_OWL_NS}}}Ontology"

    # A subject can be written as more than one node: gcdfo writes a punned term
    # as a class, an individual and a description, and the annotations are on one
    # of them. What the vocabulary says about a retired term is therefore read
    # from every node of its subject, so that each of its rows has the notice.
    subject_nodes: Dict[str, List["ET.Element"]] = {}
    for node in list(root):
        iri = node.attrib.get(about_attr)
        if iri and node.tag != ontology_tag:
            subject_nodes.setdefault(iri, []).append(node)

    def subject_values(iri: str, values: Callable, namespace: str, local: str) -> List[str]:
        return [value for one in subject_nodes[iri] for value in values(one, namespace, local)]

    records: List[dict] = []
    for node in list(root):
        iri = node.attrib.get(about_attr)
        if not iri or node.tag == ontology_tag:
            continue

        label = _first_non_empty(
            _xml_text_values(node, _SKOS_NS, "prefLabel")
            + _xml_text_values(node, _RDFS_NS, "label")
        )
        definition = _first_non_empty(
            _xml_text_values(node, _SKOS_NS, "definition")
            + _xml_text_values_local(node, "IAO_0000115")
            + _xml_text_values(node, _RDFS_NS, "comment")
            + _xml_text_values(node, _DCTERMS_NS, "description")
        )
        alt_labels = _xml_text_values(node, _SKOS_NS, "altLabel")
        in_scheme = _xml_resource_values(node, _SKOS_NS, "inScheme")
        rdf_types = _xml_resource_values(node, _RDF_NS, "type")
        superclasses = _xml_resource_values(node, _RDFS_NS, "subClassOf")
        parents = list(
            dict.fromkeys(_xml_resource_values(node, _SKOS_NS, "broader") + superclasses)
        )
        iadopt_property = _xml_resource_values_local(node, "iadoptProperty")
        iadopt_entity = _xml_resource_values_local(node, "iadoptEntity")
        iadopt_constraint = _xml_resource_values_local(node, "iadoptConstraint")
        used_procedure = _xml_resource_values_local(node, "usedProcedure")

        iri_local = _iri_local_name(iri)
        label_fallback = label if label else _camel_words(iri_local)
        search_text = " ".join(
            [label_fallback]
            + alt_labels
            + [_camel_words(iri_local)]
            + [_camel_words(_iri_local_name(value)) for value in in_scheme]
            + [_camel_words(_iri_local_name(value)) for value in rdf_types]
            + [definition]
        ).lower()

        records.append(
            {
                "iri": iri,
                "label": label_fallback,
                "alt_labels": " | ".join(alt_labels),
                "definition": _mark_retired_term(
                    definition,
                    subject_values(iri, _xml_text_values, _OWL_NS, "deprecated"),
                    subject_values(iri, _xml_resource_values, _DCTERMS_NS, "isReplacedBy")
                    + subject_values(iri, _xml_resource_values, _OBO_NS, "IAO_0100001"),
                    subject_values(iri, _xml_resource_values, _SKOS_NS, "exactMatch"),
                    subject_values(iri, _xml_resource_values, _RDFS_NS, "seeAlso"),
                ),
                "resource_kind": _xml_local_tag(node.tag),
                "in_scheme": " | ".join(in_scheme),
                "parent_iris": " | ".join(parents),
                "type_iris": " | ".join(rdf_types),
                "search_text": search_text,
                "is_variable": len(iadopt_property + iadopt_entity + iadopt_constraint) > 0,
                "_superclasses": superclasses,
                "_iadopt_property_targets": iadopt_property,
                "_iadopt_entity_targets": iadopt_entity,
                "_iadopt_constraint_targets": iadopt_constraint,
                "_used_procedure_targets": used_procedure,
            }
        )

    measured_quantities = _measured_quantity_iris(records)
    records = [record for record in records if re.search(iri_pattern, record["iri"])]
    if not records:
        return _ontology_index_empty()

    property_targets = {
        t for record in records for t in record["_iadopt_property_targets"]
    } - _NEVER_A_PROPERTY
    entity_targets = {t for record in records for t in record["_iadopt_entity_targets"]}
    constraint_targets = {t for record in records for t in record["_iadopt_constraint_targets"]}
    method_targets = {t for record in records for t in record["_used_procedure_targets"]}

    rows: List[dict] = []
    for record in records:
        flags = {
            "is_variable": bool(record["is_variable"]) or record["iri"] in measured_quantities,
            "is_property": record["iri"] in property_targets,
            "is_entity": record["iri"] in entity_targets,
            "is_constraint": record["iri"] in constraint_targets,
            "is_method": record["iri"] in method_targets
            or bool(re.search(r"method|procedure|enumeration", record["in_scheme"].lower())),
            "is_statistical_modifier": bool(
                re.search(
                    r"statistical modifier|statisticalmodifier",
                    f"{record['in_scheme']} {record['type_iris']} {record['label']}".lower(),
                )
            ),
        }
        rows.append(
            {
                "iri": record["iri"],
                "label": record["label"],
                "alt_labels": record["alt_labels"],
                "definition": record["definition"],
                "resource_kind": record["resource_kind"],
                "in_scheme": record["in_scheme"],
                "parent_iris": record["parent_iris"],
                "type_iris": record["type_iris"],
                "search_text": record["search_text"],
                **flags,
                "role_hints": _smn_role_hints(flags),
            }
        )

    return pd.DataFrame(rows, columns=list(SMN_INDEX_COLUMNS))


# An index that has already been resolved in this session is returned without
# touching the network or the parser (metasalmon 0.2.2).
#
# The trade is deliberate: an index is resolved once per session, so a module
# updated upstream mid-session is not picked up until ``refresh=True``. That
# matches the decision already taken for the schema bundle — once a session
# resolves an identity, everything it writes carries that same identity — and
# it is the stronger guarantee for seeding, where two columns in one package
# must not be seeded against two different ontology versions.
_smn_index_cache: Dict[str, pd.DataFrame] = {}
_gcdfo_index_cache: Dict[str, pd.DataFrame] = {}


def _cached_term_index(cache: Dict[str, pd.DataFrame], refresh: bool, resolve) -> pd.DataFrame:
    """Mirror ``.ms_cached_term_index``: resolve once per session.

    A failed ``resolve()`` raises and caches nothing, so the next call tries
    again rather than freezing an outage for the rest of the session.
    """
    if not refresh and "index" in cache:
        return cache["index"]
    index = resolve()
    cache["index"] = index
    return index


def _smn_term_index(refresh: bool = False) -> pd.DataFrame:
    """
    Build the Salmon Domain Ontology (smn) term index.

    Resolved once per session; ``refresh=True`` bypasses and replaces the
    session cache (metasalmon 0.2.2 parity).
    """

    def resolve() -> pd.DataFrame:
        try:
            texts = {
                url: _fetch_ontology_text(url, _SMN_TTL_ACCEPT) for url in _smn_module_urls()
            }
            index: Optional[pd.DataFrame] = parse_smn_ttl_modules(texts)
        except Exception:
            index = None
        if index is not None and not index.empty:
            return index

        # The modules are Turtle-first on W3ID; the root is the RDF/XML
        # fallback for when they are unavailable or parse to nothing. It is the
        # same merged graph as a release, so the reader of a release reads it and
        # each term gets the role hints that the modules give it.
        # ``_parse_salmon_rdfxml()`` gave 18 of the 151 terms those hints, and
        # the release reader gives 148 (hub item B-528; smn at df2ff25).
        xml_text = _fetch_ontology_text(
            _SMN_ROOT_URL, _RDFXML_ACCEPT, fallback_urls=_SMN_ROOT_FALLBACK_URLS
        )
        _require_vocabulary_document(_rdfxml_root(xml_text), "smn")
        index = _smn_release_index(xml_text)
        if index.empty:
            raise RuntimeError(
                "Salmon Domain Ontology (smn) fetch succeeded but parsed to an empty "
                "term index; refusing to return a silently empty index."
            )
        return index

    return _cached_term_index(_smn_index_cache, refresh, resolve)


def _gcdfo_term_index(refresh: bool = False) -> pd.DataFrame:
    """
    Build the DFO Salmon Ontology (gcdfo) term index.

    Resolved once per session; ``refresh=True`` bypasses and replaces the
    session cache (metasalmon 0.2.2 parity).
    """

    def resolve() -> pd.DataFrame:
        xml_text = _fetch_ontology_text(
            _GCDFO_URL, _RDFXML_ACCEPT, fallback_urls=_GCDFO_FALLBACK_URLS
        )
        _require_vocabulary_document(_rdfxml_root(xml_text), "gcdfo")
        return _parse_salmon_rdfxml(xml_text, iri_pattern=_GCDFO_IRI_PATTERN)

    return _cached_term_index(_gcdfo_index_cache, refresh, resolve)


def _query_tokens(value: object) -> List[str]:
    return list(dict.fromkeys(re.findall(r"[a-z0-9]+", str(value).lower())))


def _is_count_like_query(query: object, role) -> bool:
    """Whether a variable or property search asks for a count of fish.

    Mirrors metasalmon's ``.is_count_like_query()``.
    """
    return role in {"variable", "property"} and not {
        "count", "counts", "number", "numbers", "abundance", "spawner", "spawners",
    }.isdisjoint(_query_tokens(query))


#: Words of a query that say nothing about what is measured. They would match
#: inside another word, as "of" does in "often".
_STOP_WORDS = frozenset("a an and as at by for from in of on or per the to with".split())


def _asks_for_a_rate(query: object) -> bool:
    """Whether a query names a rate, and no count or abundance."""
    tokens = set(_query_tokens(query))
    return tokens.isdisjoint({"count", "counts", "number", "numbers", "abundance"}) and not (
        tokens.isdisjoint({"rate", "rates", "per", "mortality", "exploitation", "survival"})
    )


def _count_like_label_bonus(q_tokens: Sequence[str], label: str) -> float:
    """What a label adds to a row's score when the query asks for a count of fish.

    A port of metasalmon's ``.count_like_query_bonus()``, value for value.
    """
    label_tokens = _query_tokens(label)

    def asks(*words: str) -> bool:
        return not set(q_tokens).isdisjoint(words)

    def has(*words: str) -> bool:
        return not set(label_tokens).isdisjoint(words)

    if not label_tokens:
        return 0.0
    count = ("count", "counts", "number", "numbers")
    spawner = ("spawner", "spawners")
    bonus = 0.0
    if asks(*count) and has(*count):
        bonus += 4
    if asks("abundance") and has("abundance"):
        bonus += 3
    if asks(*spawner) and has(*spawner):
        bonus += 2.5
    if asks(*count) and asks(*spawner) and has("abundance") and has(*spawner):
        bonus += 1.5
    if asks(*count) and label == "count":
        bonus += 3
    if asks("abundance") and label == "abundance":
        bonus += 3
    if asks(*count) and not asks(*spawner) and has(*spawner):
        bonus -= 2.5
    if has("unit"):
        bonus -= 4
    # A label that names something the query does not ask for.
    for penalty, words in (
        (2.5, ("rate",)),
        (3, ("mortality", "mortalities")),
        (3, ("exploitation", "exploit")),
        (3, ("benchmark", "benchmarks")),
    ):
        if has(*words) and not asks(*words):
            bonus -= penalty
    return bonus


def _count_like_match(row, q_lower: str, q_tokens: Sequence[str]) -> tuple:
    """How well an index row matches a query for a count: its score and ``match_type``.

    A port of the scoring in metasalmon's ``.gcdfo_match_terms()``, with the
    label bonus that metasalmon adds later, to the terms of every source. Here
    only smn and gcdfo terms get it. On ZOOMA's terms it would lead a search for
    "spawner count" with "foam row count", as it does there.
    """
    label = row.label.strip().lower()
    hits = sum(token in row.search_text for token in q_tokens)
    in_label = q_lower in f"{label} {row.alt_labels.lower()}"
    in_text = q_lower in row.search_text
    exact = q_lower == label
    score = hits + 1.5 * in_text + 2.0 * in_label + 3.0 * exact + (hits == len(q_tokens))
    score += _count_like_label_bonus(q_tokens, label)
    if exact:
        match_type = "label_exact"
    elif in_label:
        match_type = "label_partial"
    else:
        match_type = "definition" if in_text else row.resource_kind.lower()
    return score, match_type


#: What a term gains when its label is the query, as in metasalmon's
#: ``.gcdfo_match_terms()``. An smn term scores above a gcdfo term by its source,
#: so without this "Exploitation rate" of smn leads "Ocean mortality rate" of
#: gcdfo for a column with that definition and the name "rate".
_EXACT_LABEL_BONUS = 3.0


def _filter_local_index(index: pd.DataFrame, query: str, role, source: str, ontology: str) -> pd.DataFrame:
    if index.empty:
        return _empty_terms(role)
    q_tokens = _query_tokens(query)
    if not q_tokens:
        return _empty_terms(role)
    role_col = (
        f"is_{role}"
        if role in {"variable", "property", "entity", "constraint", "method", "statistical_modifier"}
        else None
    )
    df = index.copy()
    if role_col and role_col in df.columns:
        df = df[df[role_col].fillna(False).astype(bool)]
    if role == "property":
        # The role-type check refuses an ontology relation in every slot, and
        # smn:catchYear would be the whole answer for "catch". Retires when:
        # `_smn_role_flags()` stops reading the type `owl:ObjectProperty` as the
        # word "property".
        native_type = (df["resource_kind"] + " " + df["type_iris"]).str.lower()
        df = df[~native_type.str.contains(r"(?:object|datatype|annotation)property")]
    count_like = _is_count_like_query(query, role)
    text = df.get("search_text", df.get("label", pd.Series("", index=df.index))).fillna("").astype(str).str.lower()
    # A term matches when its text has every word of the query, and as the
    # property of a count of fish when it has any word but a stop word. That
    # property is smn:Abundance, whose text says "counts" and does not name an
    # animal. metasalmon matches any word in every search. Here that would lead
    # a property search for "mortality rate" with gcdfo:IntegratedStatusOutcome,
    # where neither ontology has the property, so a rate of spawners has to match
    # every word too. Retires when: hub B-467 and B-468 settle what a search for
    # a property that the ontologies lack returns.
    any_word = count_like and role == "property" and not _asks_for_a_rate(query)
    if any_word:
        q_tokens = [token for token in q_tokens if token not in _STOP_WORDS]
    hits = text.apply(lambda value: sum(token in value for token in q_tokens))
    df = df[hits > 0 if any_word else hits == len(q_tokens)]
    if df.empty:
        return _empty_terms(role)
    if count_like:
        q_lower = str(query).strip().lower()
        matches = [_count_like_match(row, q_lower, q_tokens) for row in df.itertuples(index=False)]
        df = df.assign(
            backend_score=[score for score, _ in matches],
            match_type=[match_type for _, match_type in matches],
        ).sort_values(["backend_score", "label"], ascending=[False, True], kind="stable")
    else:
        exact = df["label"].fillna("").astype(str).str.strip().str.lower() == str(query).strip().lower()
        df = df.assign(
            backend_score=exact * _EXACT_LABEL_BONUS,
            match_type=exact.map({True: "label_exact", False: "label"}),
        )
    return pd.DataFrame(
        {
            "label": df["label"].fillna(""),
            "iri": df["iri"].fillna(""),
            "source": source,
            "ontology": ontology,
            "role": role,
            "match_type": df["match_type"],
            "definition": df.get("definition", pd.Series("", index=df.index)).fillna(""),
            "role_hints": df.get("role_hints", pd.Series(pd.NA, index=df.index)),
            "backend_score": df["backend_score"],
        }
    ).drop_duplicates(subset=["iri"], keep="first").reset_index(drop=True)


def _search_smn(query: str, role, index: Optional[pd.DataFrame] = None) -> pd.DataFrame:
    index = _smn_term_index() if index is None else index
    return _filter_local_index(index, query, role, "smn", "smn")


def _search_gcdfo(query: str, role, index: Optional[pd.DataFrame] = None) -> pd.DataFrame:
    index = _gcdfo_term_index() if index is None else index
    if role == "variable":
        # A mortality, an exploitation or a survival is found only when the query
        # names it and no count or abundance. gcdfo's mortality rates mention a
        # total and a catch, and "count" is in their "accounting", so one would be
        # the whole answer for "total catch" or "catch count". Retires when: a
        # search stops matching a query's words in a definition.
        kinds = {"mortality", "exploitation", "survival"}
        asked = kinds.intersection(_query_tokens(query)) if _asks_for_a_rate(query) else set()
        index = index[[kinds.intersection(_query_tokens(v)) <= asked for v in index["label"]]]
    found = _filter_local_index(index, query, role, "gcdfo", "gcdfo")
    # A gcdfo term can be a whole quantity and the property of a status metric,
    # such as gcdfo:SpawnerAbundanceTrend. When the query asks for a count of
    # fish, a match with its words says that the term is the column's term, so
    # as a property it ranks lower. 9 is enough to put a term searched by its
    # exact name (19.6 without it) second to smn:Abundance (at least 11.85). A
    # weaker match can go below zero. Retires when: no gcdfo term is both a whole
    # quantity and a property.
    if role == "property" and not found.empty and _is_count_like_query(query, role):
        whole = found["iri"].isin(index.loc[index["is_variable"], "iri"])
        found["backend_score"] -= 9.0 * whole
    return found


# ---------------------------------------------------------------------------
# Pinned releases (tern ECOSYSTEM M-12). `ontology_release` finds, downloads
# and checks a release's files; the indexes built from them live here, beside
# the latest indexes. Mirrors `.ms_release_term_index()` and
# `.ms_find_terms_pinned_indexes()` (metasalmon's `R/ontology-release.R`).
# ---------------------------------------------------------------------------

# The columns of `find_terms()`'s `attrs["ontology_release"]`, one row per
# pinned ontology searched.
_RELEASE_RECORD_COLUMNS = (
    "ontology",
    "version",
    "version_iri",
    "file",
    "sha256",
    "manifest_verified",
    "source",
)

# Parsed release indexes, by ontology and the SHA-256 of the bytes they were
# parsed from, so a session reads one snapshot's bytes into an index once
# however many searches pin it.
_release_index_cache: Dict[str, dict] = {}

# Where `find_terms()` downloads a remote release, and where the latest smn and
# gcdfo are kept: a directory of this process's own, made on first use and
# removed at exit, as metasalmon downloads into the R session's `tempdir()`.
_release_session_root: Optional[str] = None
_release_session_lock = threading.Lock()


def _release_session_cache_root() -> str:
    global _release_session_root
    with _release_session_lock:
        if _release_session_root is None or not os.path.isdir(_release_session_root):
            _release_session_root = tempfile.mkdtemp(prefix="metasalmonpy-ontology-releases-")
            atexit.register(shutil.rmtree, _release_session_root, True)
        return _release_session_root


def _vocabulary_session_cache_dir() -> str:
    """Where a search and validation share the RDF/XML of the latest smn and gcdfo.

    As metasalmon's ``.ms_vocabulary_cache_dir()``. One directory serves both:
    ``fetch_salmon_ontology()`` names a copy by its URL.
    """
    directory = os.path.join(_release_session_cache_root(), "latest")
    os.makedirs(directory, exist_ok=True)
    return directory


def _release_term_index(pin: dict, cache_root: str, timeout_seconds: float = 30) -> tuple:
    """The term index of one pinned release, and the record of which release it is.

    The snapshot is read through its RDF/XML. When it declares an
    ``owl:versionIRI``, that must be the version pinned; with no version pinned,
    the declared one is recorded.
    """
    ontology = pin["ontology"]
    entry = _RELEASE_REGISTRY[ontology]
    resolved = _resolve_release_file(
        ontology,
        pin["version"],
        pin["snapshot_dir"],
        {"application/rdf+xml": f"{entry['stem']}.owl"},
        cache_root=cache_root,
        timeout_seconds=timeout_seconds,
    )

    key = f"{ontology}@{resolved['sha256']}"
    cached = _release_index_cache.get(key)
    if cached is None:
        try:
            root = ET.fromstring(resolved["data"])
        except ET.ParseError as exc:
            raise OntologyReleaseError(
                f"The {ontology} snapshot file {resolved['path']} is not readable RDF/XML: {exc}"
            ) from exc
        # The first `owl:versionIRI` of an `owl:Ontology` under `rdf:RDF`, as
        # metasalmon's `xml_find_first()` reads it.
        declared = None
        if root.tag == f"{{{_RDF_NS}}}RDF":
            version_nodes = root.findall(f"{{{_OWL_NS}}}Ontology/{{{_OWL_NS}}}versionIRI")
            if version_nodes:
                declared = version_nodes[0].attrib.get(f"{{{_RDF_NS}}}resource")
        if ontology == "smn":
            index = _smn_release_index(resolved["data"])
        else:
            index = _parse_salmon_rdfxml(resolved["data"], iri_pattern=_GCDFO_IRI_PATTERN)
        if index.empty:
            raise OntologyReleaseError(
                f"The {ontology} snapshot file {resolved['path']} holds no {ontology} terms."
            )
        cached = {"index": index, "version_iri": declared}
        _release_index_cache[key] = cached

    version = pin["version"]
    declared = cached["version_iri"]
    if declared is not None:
        declared_version = _release_version_from_iri(declared, entry["iri"])
        if version is not None and declared_version != version:
            raise OntologyReleaseError(
                f"The {ontology} snapshot is not release {version}: its owl:versionIRI "
                f"is {declared} (snapshot: {resolved['source']})."
            )
        if version is None:
            version = declared_version

    record = {
        "ontology": ontology,
        "version": version,
        "version_iri": declared,
        "file": resolved["file"],
        "sha256": resolved["sha256"],
        "manifest_verified": resolved["manifest_verified"],
        "source": resolved["source"],
    }
    return cached["index"], record


def _find_terms_pinned_indexes(pins: dict, sources: Sequence[str]) -> tuple:
    """The indexes ``find_terms()`` searches for the pinned ontologies it will query.

    Returns those indexes keyed by ontology, the record of the releases they came
    from (``None`` when nothing pinned is searched) and the identity of those
    releases for the result cache. An ontology pinned but not searched is not
    read. A remote snapshot is downloaded once per process, into
    ``_release_session_cache_root()``, the way the latest indexes are resolved
    once per session.
    """
    searched = [ontology for ontology in pins if ontology in sources]
    if not searched:
        return {}, None, ""
    indexes: Dict[str, pd.DataFrame] = {}
    records: List[dict] = []
    cache_root = _release_session_cache_root()
    for ontology in searched:
        index, record = _release_term_index(pins[ontology], cache_root)
        indexes[ontology] = index
        records.append(record)
    identity = ";".join(
        f"{record['ontology']}={record['version']}@{record['sha256']}" for record in records
    )
    return indexes, pd.DataFrame(records, columns=list(_RELEASE_RECORD_COLUMNS)), identity


def _expand_query(query: str, role) -> List[str]:
    query = str(query)
    if role is None or pd.isna(role) or str(role) == "":
        return [query]
    role_key = str(role).lower()
    out = [query]
    q_lower = query.lower().strip()
    if role_key == "unit":
        unit_map = {"kg": "kilogram", "g": "gram", "m": "meter", "cm": "centimeter", "mm": "millimeter"}
        if q_lower in unit_map:
            out.append(unit_map[q_lower])
        if "unit" not in q_lower:
            out.append(f"{query} unit")
    elif role_key == "method" and "method" not in q_lower:
        out.append(f"{query} method")
    elif role_key == "entity":
        parts = query.split()
        if len(parts) >= 2 and re.match(r"^[A-Z][a-z]+$", parts[0]):
            out.append(parts[0])
    seen = set()
    result = []
    for item in out:
        if item and item.lower() not in seen:
            result.append(item)
            seen.add(item.lower())
    return result


# metasalmon's default ``match_type_weights`` (``.ranking_profile_defaults()``).
# Every value here was read back out of the R v0.1.8 tag rather than copied from
# source, including the ladder's fall-through.
MATCH_TYPE_WEIGHTS = {
    "label_exact": 1.0,
    "label": 0.45,
    "label_partial": 0.45,
    "zooma_high": 0.3,
    "zooma": 0.3,
    "definition": 0.15,
    "concept": 0.15,
    "other": 0.05,
}


def _match_type_score(match_type: object, weights: Optional[dict] = None) -> float:
    """Mirror ``.match_type_score_profiled``: how well the provider matched.

    ``match_type`` is an **optional** field: several providers (QUDT units,
    GBIF/WoRMS taxa, the local term indexes) never populate it, and a caller
    can hand-build a candidate frame without it. A missing value therefore
    means *unclassified*, and scores as such — it is not an error, and it must
    never abort the search.

    metasalmon 0.1.8 fixed exactly that: before the fix a ``None``/``NA``
    ``match_type`` reached a scalar ``if`` and aborted ``suggest_semantics()``
    for the whole dictionary, throwing away every legitimate candidate
    alongside it.
    """
    weights = MATCH_TYPE_WEIGHTS if weights is None else weights
    other = weights.get("other", 0.05)
    # These two guards are intent-stating, not behaviour-changing today:
    # ``str(None)``, ``str(pd.NA)``, ``str(nan)`` and ``str([...])`` all fall
    # through the ladder to ``other`` anyway. They stay because that is a
    # coincidence of ``str()`` and the ladder's current shape -- add one
    # substring branch and ``"nan"`` or ``"<NA>"`` could start matching it.
    # R needs the same two checks for a harder reason: without them a missing
    # value reaches a scalar ``if`` and aborts the whole search (0.1.8's fix).
    if match_type is None or isinstance(match_type, (list, tuple, dict, set)):
        return other
    if match_type is pd.NA or (
        isinstance(match_type, float) and match_type != match_type
    ):
        return other
    text = str(match_type).strip().lower()
    if not text:
        return other
    if text == "label_exact":
        return weights.get("label_exact", 1.0)
    if text.startswith("label"):
        return weights.get("label", 0.45)
    if text.startswith("zooma"):
        return weights.get("zooma", 0.3)
    if text in ("definition", "concept"):
        return weights.get("definition", 0.15)
    return other


def _apply_cross_source_agreement(df: pd.DataFrame, iri_boost: float = 0.5, label_boost: float = 0.2) -> pd.DataFrame:
    if df.empty:
        return df
    out = df.copy()
    if "score" not in out.columns:
        out["score"] = 0.0
    out["agreement_sources"] = 1
    iri_counts = (
        out[~out["iri"].isna() & (out["iri"].astype(str) != "")]
        .groupby("iri")["source"]
        .nunique()
        .to_dict()
    )
    label_counts = out.groupby(out["label"].fillna("").astype(str).str.lower())["source"].nunique().to_dict()
    for idx, row in out.iterrows():
        iri_count = iri_counts.get(row.get("iri"), 1)
        label_count = label_counts.get(str(row.get("label", "")).lower(), 1)
        agreement = max(int(iri_count), int(label_count), 1)
        out.at[idx, "agreement_sources"] = agreement
        if iri_count > 1:
            out.at[idx, "score"] = out.at[idx, "score"] + ((iri_count - 1) * iri_boost)
        elif label_count > 1:
            out.at[idx, "score"] = out.at[idx, "score"] + ((label_count - 1) * label_boost)
    out["agreement_sources"] = out["agreement_sources"].astype(int)
    return out


#: The ranking source weights, hoisted to module scope so the role-contract
#: guard can enumerate them. R keeps the same two tables inside
#: ``.ranking_profile_defaults()``; this package has no ranking-profile
#: override system (hub backlog #87, PARITY.md row 32), so these are constants
#: rather than a merged profile.
BASE_SOURCE_WEIGHT = {
    "smn": 1.2,
    "gcdfo": 1.0,
    "ols": 0.3,
    "nvs": 0.6,
    "zooma": 0.5,
    "bioportal": 0.2,
    "qudt": 0.7,
    "gbif": 0.6,
    "worms": 0.6,
}

#: ``gcdfo`` is the DFO fallback behind the shared ``smn`` namespace, which is
#: what ontology-preferences.csv declares (smn priority 1, gcdfo 2 where it is
#: listed at all). Keep gcdfo at a flat 1.0: a per-role boost of 1.3 puts it
#: within 0.5 of smn, and routine per-candidate bonuses -- label overlap plus
#: cross-source agreement reach 0.6 on their own -- then overturn the source
#: preference entirely. metasalmon 0.4.0 adopted this package's margin after
#: Brett's 2026-08-17 ruling.
#:
#: **Every role the retrieval layer ranks needs an entry here.** A role absent
#: from this table is scored on base weight alone -- a 0.1-0.2 spread across
#: sources, which is effectively no source preference at all. That is the
#: seventh surface of the role contract, and it is what
#: ``tests/test_role_contract_guard.py`` now checks.
ROLE_BOOST = {
    "unit": {"qudt": 1.5, "nvs": 1.2, "ols": 0.3},
    "property": {"smn": 1.4, "gcdfo": 1.0, "nvs": 1.0, "ols": 0.4},
    "variable": {
        "smn": 1.5,
        "gcdfo": 1.0,
        "nvs": 0.6,
        "ols": 0.2,
        "bioportal": 0.4,
    },
    "entity": {
        "smn": 1.5,
        "gcdfo": 1.0,
        "gbif": 1.3,
        "worms": 1.3,
        "bioportal": 0.4,
        "ols": 0.4,
    },
    "constraint": {"smn": 1.3, "gcdfo": 1.0, "ols": 0.4, "bioportal": 0.4},
    "method": {"smn": 1.3, "gcdfo": 1.0, "bioportal": 0.4, "ols": 0.4},
    # sources_for_role() serves this role from smn and ols only, so there is
    # no gcdfo entry to give it. Without the row the role reached ranking on
    # base weight alone, which is the defect metasalmon 0.4.0 fixed on the R
    # side and this entry fixes here.
    "statistical_modifier": {"smn": 1.5, "ols": 0.4},
}


def _score_and_rank_terms(df: pd.DataFrame, role, vocab_tbl: pd.DataFrame, query: Optional[str] = None) -> pd.DataFrame:
    if df.empty:
        return df

    df = df.copy()
    role_prefs = _load_role_preferences()
    base_source_weight = BASE_SOURCE_WEIGHT
    role_boost = ROLE_BOOST

    df["score"] = df["source"].map(base_source_weight).fillna(0)

    # How well an smn or gcdfo term matched the query: a label that is the query,
    # or a query for a count of fish. No other source sets it.
    if "backend_score" in df.columns:
        df["score"] += pd.to_numeric(df["backend_score"], errors="coerce").fillna(0)

    query_tokens: List[str] = []
    if query:
        query_tokens = list({tok for tok in re.sub(r"[^a-z0-9]+", " ", query.lower()).split() if tok})

    role_key = role if role is not None else None
    if role_key and role_key in role_boost:
        df["score"] += df["source"].map(role_boost.get(role_key, {})).fillna(0)

    if not role_prefs.empty and role_key:
        role_specific = role_prefs[(role_prefs["role"] == role_key) | (role_prefs["role"] == "wikidata")]
        alignment_flags: List[bool] = [False] * len(df)
        boosts: List[float] = [0.0] * len(df)
        for idx, iri in enumerate(df["iri"].fillna("").astype(str)):
            for _, pref in role_specific.iterrows():
                pattern = str(pref.get("iri_pattern") or "")
                if pattern and re.search(pattern, iri, re.IGNORECASE):
                    if bool(pref.get("alignment_only")):
                        boosts[idx] = -0.5
                        alignment_flags[idx] = True
                    else:
                        try:
                            priority = float(pref.get("priority"))
                        except (TypeError, ValueError):
                            priority = None
                        boost = max(0, 2.5 - (priority * 0.5)) if priority is not None else 0
                        boosts[idx] = boost
                    break
        df["score"] += pd.Series(boosts, index=df.index)
        df["alignment_only"] = alignment_flags

    role_vocabs = vocab_tbl[vocab_tbl["role"] == role_key] if (role_key and not vocab_tbl.empty) else pd.DataFrame()
    if not role_vocabs.empty:
        host_pattern = "|".join(role_vocabs["host"].dropna().unique())
        slug_pattern = "|".join(role_vocabs["slug"].dropna().unique())
        label_pattern = "|".join(role_vocabs["label_tokens"].dropna().unique())

        if host_pattern:
            df.loc[df["iri"].str.contains(host_pattern, case=False, na=False), "score"] += 1
        if slug_pattern:
            df.loc[
                df["iri"].str.contains(slug_pattern, case=False, na=False)
                | df["ontology"].str.contains(slug_pattern, case=False, na=False),
                "score",
            ] += 1
        if label_pattern:
            df.loc[df["ontology"].str.contains(label_pattern, case=False, na=False), "score"] += 0.5

    # How well the provider said it matched. metasalmon adds this term
    # unconditionally (``match_type_enabled`` defaults to TRUE); a candidate
    # with no ``match_type`` scores as unclassified rather than aborting.
    if "match_type" in df.columns:
        df["score"] += df["match_type"].map(_match_type_score)
    else:
        df["score"] += MATCH_TYPE_WEIGHTS["other"]

    if query_tokens:
        def _label_overlap(lbl: str) -> float:
            lbl_tokens = {tok for tok in re.sub(r"[^a-z0-9]+", " ", str(lbl).lower()).split() if tok}
            return len(lbl_tokens.intersection(query_tokens)) * 0.2

        df["score"] += df["label"].apply(_label_overlap)

    if "alignment_only" not in df.columns:
        df["alignment_only"] = df["iri"].str.contains("wikidata.org", case=False, na=False)
    else:
        df["alignment_only"] = df["alignment_only"] | df["iri"].str.contains("wikidata.org", case=False, na=False)

    df = _apply_cross_source_agreement(df)
    # Last, so that nothing that is added to a score lifts a retired term over a
    # current one.
    if "definition" in df.columns:
        df["score"] -= df["definition"].map(_is_retired_term).astype(int) * _RETIRED_TERM_PENALTY
    return df.sort_values(by=["score", "source", "ontology", "label", "iri"], ascending=[False, True, True, True, True])


def sources_for_role(role: Optional[str]) -> List[str]:
    """
    Return the ordered default retrieval sources for a semantic role.

    Parameters
    ----------
    role
        One of variable, property, entity, unit, constraint,
        statistical_modifier, or method. Unknown and empty roles receive the
        generic default.

    Returns
    -------
    list of str
        Ordered source identifiers. These defaults apply only when callers omit
        sources; an explicit source list remains a strict allowlist.
    """
    if role is None or role == "":
        return ["smn", "gcdfo", "ols", "nvs"]

    role_key = str(role).lower()
    if role_key == "unit":
        return ["qudt", "nvs", "ols"]
    if role_key == "property":
        # v0.1.7 added qudt: its QuantityKind vocabulary is the canonical
        # source for the property half of an I-ADOPT decomposition.
        return ["smn", "gcdfo", "qudt", "nvs", "ols", "zooma"]
    if role_key == "entity":
        return ["smn", "gcdfo", "gbif", "worms", "bioportal", "ols"]
    if role_key == "method":
        return ["smn", "gcdfo", "bioportal", "ols", "zooma"]
    if role_key == "statistical_modifier":
        # The reviewed smn StatisticalModifierScheme first; OLS reaches the
        # I-ADOPT vocabulary and STATO (see data/ontology-preferences.csv).
        return ["smn", "ols"]
    if role_key == "variable":
        return ["smn", "gcdfo", "nvs", "ols", "zooma"]
    if role_key == "constraint":
        return ["smn", "gcdfo", "ols"]
    return ["smn", "gcdfo", "ols", "nvs"]


# The per-source diagnostic statuses that mean a source did NOT ANSWER, and the
# sources one result's diagnostics report that way.
#
# ONE COPY, ON PURPOSE. A lookup that failed and a lookup that found nothing
# arrive in the same shape -- an empty frame -- and the ``diagnostics`` attribute
# is the only thing that tells them apart. ``find_terms()`` reads this for its
# own warning below, and so must every caller that would otherwise treat an
# outage as an ontology gap (``write_sdp_semantic_closure()`` is one). A second
# copy of the status list would let one caller keep manufacturing gaps after the
# other stopped, and nothing in either copy would say which was current. Mirrors
# ``.ms_search_degraded_statuses()`` / ``.ms_search_failed_sources()``
# (R/term_search.R), hoisted out of ``find_terms()`` for the same reason.
#
# *Retires when:* a failed lookup stops being representable as an empty result --
# if ``find_terms()`` ever raises or returns a typed failure for a degraded
# source, there is nothing left to distinguish and this goes with the warning.
_DEGRADED_STATUSES = ("error", "http_error", "unsupported")


def _search_failed_sources(diagnostics: object) -> List[str]:
    """The sources a ``find_terms()`` diagnostics frame says did not answer.

    Accepts whatever ``result.attrs.get("diagnostics")`` yields, including
    ``None`` and a frame missing the two columns, because a caller reading that
    attribute off an arbitrary (possibly injected) search result cannot promise
    its shape. Returns codepoint-sorted names: the list is displayed and is
    compared by callers that decide whether to abort.
    """
    if not isinstance(diagnostics, pd.DataFrame) or diagnostics.empty:
        return []
    if not {"source", "status"}.issubset(diagnostics.columns):
        return []
    failed = set()
    for source, status in zip(diagnostics["source"], diagnostics["status"]):
        if _is_missing_status(status) or str(status) not in _DEGRADED_STATUSES:
            continue
        failed.add(str(source).strip())
    return sorted(failed)


def _is_missing_status(value: object) -> bool:
    """``pd.isna`` for a scalar, without raising on a list-like cell."""
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):  # pragma: no cover - list-like cell
        return False


def _normalize_explicit_sources(sources: Sequence[str]) -> tuple[str, ...]:
    """An explicit source list, read the way metasalmon reads one.

    Each name is trimmed (``str.strip()``) and lower-cased, a name that is
    missing or empty after trimming is dropped, and a repeat is dropped after
    its first appearance, in the caller's order. metasalmon's
    ``.ms_normalize_explicit_sources()`` (``R/term_search.R``) applies the same
    rule since hub B-421, trimming exactly the code points ``str.strip()``
    removes. A missing entry (``None``, NaN, ``pd.NA``) names no source: it
    used to become the name ``"none"``, ``"nan"`` or ``"<na>"``, searched as
    nothing and reported as a search that found nothing, where metasalmon drops
    its ``NA``.
    """
    values = (sources,) if isinstance(sources, str) else sources
    return tuple(
        dict.fromkeys(
            str(source).strip().lower()
            for source in values
            if not _is_missing_status(source) and str(source).strip()
        )
    )


def _query_text(query):
    """The one text value ``find_terms()`` searches for, or ``None`` for none.

    A missing query is no search, as it always was. A number or a logical
    value is searched as its text, as metasalmon searches it. Anything that is
    not one value is refused by name (hub B-613): a number reached
    ``query.lower()`` and raised ``AttributeError``, ``pd.NA`` raised
    ``TypeError`` from a comparison, and a list was searched as nothing at all.
    """
    if query is None or isinstance(query, str):
        return query
    if pd.api.types.is_scalar(query) and not isinstance(query, (bytes, bytearray)):
        return None if pd.isna(query) else str(query)
    raise ValueError(
        "`query` must be one text value, not "
        f"{type(query).__name__}. Call find_terms() once for each term."
    )


def find_terms(
    query: str,
    role: Optional[str] = None,
    sources: Optional[Sequence[str]] = None,
    expand_query: bool = True,
    release: Optional[Mapping[str, str]] = None,
    snapshot_dir: Optional[Mapping[str, Union[str, "os.PathLike[str]"]]] = None,
) -> pd.DataFrame:
    """
    Find ontology terms across OLS, NVS, and other vocab sources.

    Parameters
    ----------
    query
        Search text. One value: a missing value returns no rows, and a list or
        a tuple raises ``ValueError``, so call ``find_terms()`` once for each
        term.
    role
        Optional I-ADOPT role. It shapes ranking and, when ``sources`` is
        ``None``, chooses the sources searched.
        A gcdfo term for a whole measured quantity, such as
        ``gcdfo:SpawnerAbundance``, is found as a ``"variable"`` and not as a
        ``"property"``, whose terms are characteristics such as
        ``smn:Abundance``. The exceptions are the four that gcdfo uses as the
        property of a status metric, such as ``gcdfo:SpawnerAbundanceTrend``: a
        property search finds those too, ranked lower when the query names a
        count, a number, an abundance or spawners. The same holds for a whole
        quantity in smn, such as ``smn:CatchAbundance``, but smn's length
        measurements, such as ``smn:TotalLengthMeasurement``, are found as both.
        A gcdfo mortality, exploitation or survival is found as a ``"variable"``
        only when the query names one and no count or abundance.
    sources
        Sources to search, or ``None`` (the default) for
        ``sources_for_role(role)``; with no role that is
        ``["smn", "gcdfo", "ols", "nvs"]``. A list you supply is a strict
        allowlist: each name is trimmed and lower-cased, a missing or empty
        name is dropped, and a repeat is dropped after its first appearance. An
        empty list returns an empty frame. metasalmon's ``find_terms()`` reads
        ``sources`` the same way (hub B-420 and B-421). An unknown name is
        reported with ``status="unsupported"`` and no lookup is performed
        for it; supported sources in the same call still return their results.
    expand_query
        Search role-aware variants of ``query`` as well as ``query`` itself.
    release
        Release versions of smn and gcdfo to search instead of the latest
        ontology, keyed by ontology: ``{"smn": "0.0.3"}``, or
        ``{"smn": "0.0.3", "gcdfo": "0.0.9"}``. Each is read from its release
        snapshot, downloaded from its version IRI
        (``https://w3id.org/smn/0.0.3``) once per process, and checked against
        the snapshot's ``MANIFEST.sha256`` when it carries one. A pin never
        falls back to the latest ontology: a release that cannot be read or
        does not match its manifest raises ``OntologyReleaseError``. Only smn
        and gcdfo can be pinned; other sources are searched as they are.
    snapshot_dir
        Local release snapshots, keyed by ontology the same way, such as a
        checkout's ``docs/releases/0.0.3/``. Each is read from disk, with no
        download. When ``release`` names the same ontology too, a snapshot that
        declares an ``owl:versionIRI`` must declare that version.

        A pinned smn release is read from its RDF/XML (``smn.owl``), which holds
        the same terms as the latest ontology's modules, and its terms get the
        role hints the module reader gives them, with one difference: a release
        records no module, so a term whose entity hint comes only from belonging
        to the ``01-entity-systematics`` module has no entity hint in a release.

    Returns
    -------
    pandas.DataFrame
        The ranked candidates, with per-source diagnostics in
        ``attrs["diagnostics"]``. Diagnostic status is ``success``,
        ``http_error``, ``error`` or ``unsupported``; a supported search with
        no matches remains ``success``. Unsupported and failed lookups warn
        that the result is incomplete and are not cached.

        A term that smn or gcdfo has deprecated (``owl:deprecated``) is ranked
        below every current term, whatever its label. Its ``definition`` begins
        with ``RETIRED TERM:`` and gives the term that its vocabulary points to,
        if it points to one. Its ``score`` is 100 lower than its match alone
        would give, so it is normally negative. The other sources are searched
        and ranked as they answer.

        When ``release`` or ``snapshot_dir`` pins an
        ontology the call searched, ``attrs["ontology_release"]`` records which
        release was searched: a DataFrame with one row per pinned ontology and
        the columns ``ontology``, ``version``, ``version_iri`` (as the snapshot
        declares it, or ``None``), ``file``, ``sha256`` (of the bytes read),
        ``manifest_verified`` (``True`` when the snapshot's ``MANIFEST.sha256``
        vouched for them, ``False`` when it carries none) and ``source`` (the
        version IRI or the snapshot directory). metasalmon's ``find_terms()``
        records the same in its ``"ontology_release"`` attribute.

    Examples
    --------
    Search smn release 0.0.3 rather than the latest ontology, and record it:

    >>> pinned = find_terms("escapement", sources=["smn"], release={"smn": "0.0.3"})  # doctest: +SKIP
    >>> pinned.attrs["ontology_release"]  # doctest: +SKIP

    Pin the searches ``suggest_semantics()`` makes:

    >>> def search_fn(query, role=None, sources=None):  # doctest: +SKIP
    ...     return find_terms(query, role=role, sources=sources, release={"smn": "0.0.3"})
    """
    # Checked before anything else, so a mistyped pin fails even on a call that
    # would search nothing.
    release_pins = _find_terms_release_pins(release, snapshot_dir)

    if isinstance(role, str):
        role = role.strip().lower()
    resolved_sources = (
        tuple(sources_for_role(role))
        if sources is None
        else _normalize_explicit_sources(sources)
    )
    query = _query_text(query)
    if not resolved_sources or query is None or query == "":
        return _empty_terms(role)

    # A pinned ontology is read from its release snapshot before any search
    # runs, so a snapshot that cannot be read or verified stops the call instead
    # of becoming a source that quietly answered nothing.
    pinned_indexes, release_record, release_identity = _find_terms_pinned_indexes(
        release_pins, resolved_sources
    )

    cache_key = (query, role, tuple(sorted(resolved_sources)), expand_query, release_identity)
    if _cache_enabled() and cache_key in _term_cache:
        cached = _term_cache[cache_key].copy()
        # The cache identity is the release's bytes, which two copies of one
        # release share while differing in where they came from and whether a
        # manifest verified them, so the record is the one this call made.
        if release_record is not None:
            cached.attrs["ontology_release"] = release_record
        return cached

    queries = _expand_query(query, role) if expand_query else [query]
    results = []
    diagnostics = []
    for query_variant in queries:
        # An entity search looks for the first word of the query too.
        first_word_only = query_variant != query and str(role).lower() == "entity"
        for src in resolved_sources:
            start_time = time.time()
            # Failures signalled by ``_safe_json`` are recorded here rather
            # than raised, so an optional enrichment request that fails does
            # not discard the rows that did resolve — but the source can no
            # longer report ``status="success"`` when it never heard back
            # (metasalmon 0.2.2). The sink is per source call, mirroring R's
            # call-local accumulator.
            failures: List[str] = []
            unsupported = False
            _search_failure_sinks.append(failures)
            try:
                # An unpinned search calls the two searches exactly as it always
                # has, so nothing that stands in for them needs to know about pins.
                if src == "smn" and "smn" in pinned_indexes:
                    res = _search_smn(query_variant, role, index=pinned_indexes["smn"])
                elif src == "smn":
                    res = _search_smn(query_variant, role)
                elif src == "gcdfo" and "gcdfo" in pinned_indexes:
                    res = _search_gcdfo(query_variant, role, index=pinned_indexes["gcdfo"])
                elif src == "gcdfo":
                    res = _search_gcdfo(query_variant, role)
                elif src == "ols":
                    res = _search_ols(query_variant, role)
                elif src == "nvs":
                    res = _search_nvs(query_variant, role)
                elif src == "zooma":
                    res = _search_zooma(query_variant, role)
                elif src == "bioportal":
                    res = _search_bioportal(query_variant, role)
                elif src == "qudt":
                    res = _search_qudt(query_variant, role)
                elif src == "gbif":
                    res = _search_gbif(query_variant, role)
                elif src == "worms":
                    res = _search_worms(query_variant, role)
                else:
                    res = _empty_terms(role)
                    unsupported = True
                if src in ("smn", "gcdfo") and first_word_only:
                    # Its label is a word of the query and not the query: "Stock"
                    # must not lead a search for "Stock Management Unit".
                    res = res.assign(match_type="label", backend_score=0.0)
                status = "success" if not failures else "http_error"
                error = None if not failures else "; ".join(failures)
                if unsupported:
                    status = "unsupported"
                    error = f"Unsupported vocabulary source {src!r}; no lookup was performed."
                diagnostics.append(
                    {
                        "source": src,
                        "query": query_variant,
                        # A source that returned rows despite a failed side
                        # request is still a partial answer, not a clean
                        # success.
                        "status": status,
                        "count": len(res),
                        "elapsed_secs": round(time.time() - start_time, 2),
                        "error": error,
                    }
                )
                results.append(res)
            except Exception as exc:
                err_msg = redact_secrets(str(exc))
                if _is_timeout_error(err_msg):
                    warnings.warn(
                        f"Vocabulary API lookup timed out for source {src!r} "
                        f"while searching {query_variant!r}. {err_msg}",
                        RuntimeWarning,
                        stacklevel=2,
                    )
                diagnostics.append(
                    {
                        "source": src,
                        "query": query_variant,
                        "status": "error",
                        "count": 0,
                        "elapsed_secs": round(time.time() - start_time, 2),
                        "error": err_msg,
                    }
                )
                results.append(_empty_terms(role))
            finally:
                _search_failure_sinks.pop()

    combined = pd.concat(results, ignore_index=True) if results else _empty_terms(role)
    vocab_tbl = _load_iadopt_vocab()
    ranked = _score_and_rank_terms(combined, role, vocab_tbl, query)
    if "alignment_only" not in ranked.columns:
        ranked["alignment_only"] = False
    if "score" not in ranked.columns:
        ranked["score"] = pd.Series(dtype=float)
    if "agreement_sources" not in ranked.columns:
        ranked["agreement_sources"] = 1
    ranked = ranked[
        [
            "label",
            "iri",
            "source",
            "ontology",
            "role",
            "match_type",
            "definition",
            "score",
            "alignment_only",
            "agreement_sources",
        ]
        + [col for col in ["role_hints", "zooma_confidence", "zooma_annotator"] if col in ranked.columns]
    ]
    diag_df = pd.DataFrame(diagnostics)
    ranked.attrs["diagnostics"] = diag_df
    if release_record is not None:
        ranked.attrs["ontology_release"] = release_record

    # The degraded-status test is `_search_failed_sources`, read rather than
    # restated, so this warning and `write_sdp_semantic_closure()`'s abort
    # cannot drift apart about what "did not answer" means.
    failed_sources = _search_failed_sources(diag_df)
    if failed_sources:
        warnings.warn(
            "Vocabulary lookup was incomplete: "
            f"{', '.join(repr(source) for source in failed_sources)} did not "
            "answer. Treat an empty or short result as unknown rather than as "
            'an ontology gap. See result.attrs["diagnostics"] for per-source '
            "detail.",
            RuntimeWarning,
            stacklevel=2,
        )

    # A degraded lookup is never cached. Caching it would freeze an outage's
    # empty result for the rest of the session, so every later column would
    # inherit the same manufactured gap (metasalmon 0.2.2).
    if _cache_enabled() and not failed_sources:
        _term_cache[cache_key] = ranked.copy()
    return ranked


def benchmark_term_ranking_fixtures(
    fixture_path: Optional[str] = None,
    profiles: Optional[dict] = None,
    top_k: int = 3,
    include_details: bool = True,
    fixture_path_override: Optional[list] = None,
) -> dict:
    """
    Evaluate deterministic term ranking against versioned fixtures.

    Parameters
    ----------
    fixture_path
        JSON fixture path. Uses the packaged fixture path when omitted.
    profiles
        Named profile mapping included in the benchmark result.
    top_k
        Rank threshold used for top-k accuracy.
    include_details
        Include one result row per case when ``True``.
    fixture_path_override
        In-memory fixture list for tests.

    Returns
    -------
    dict
        Summary metrics, optional per-case results, and the supplied profiles.
    """
    if fixture_path_override is not None:
        fixtures = fixture_path_override
    else:
        if fixture_path is None:
            fixture_path = str(resources.files("metasalmonpy").joinpath("tests/fixtures/semantic-ranking-fixtures.json"))
        with open(fixture_path, "r", encoding="utf-8") as fp:
            fixtures = json.load(fp)
    profiles = profiles or {"baseline": None}
    vocab = _load_iadopt_vocab()
    summary_rows = []
    per_case_rows = []
    for profile_name, _profile in profiles.items():
        top1_ok = 0
        topk_ok = 0
        mrr_total = 0.0
        for case in fixtures:
            candidates = pd.DataFrame(case.get("candidates", []))
            ranked = _score_and_rank_terms(candidates, case.get("role"), vocab, case.get("query"))
            expected = case.get("expected", {})
            expected_top = expected.get("top", {})
            expected_id = expected_top.get("candidate_id")
            ids = ranked.get("candidate_id", pd.Series(range(len(ranked)))).astype(str).tolist()
            position = (ids.index(str(expected_id)) + 1) if expected_id is not None and str(expected_id) in ids else None
            case_top1 = position == 1
            case_topk = position is not None and position <= top_k
            top1_ok += int(case_top1)
            topk_ok += int(case_topk)
            mrr_total += (1.0 / position) if position else 0.0
            if include_details:
                per_case_rows.append(
                    {
                        "profile": profile_name,
                        "case_id": case.get("case_id"),
                        "top1_ok": case_top1,
                        "top_k_ok": case_topk,
                        "mrr": (1.0 / position) if position else 0.0,
                        "top1_position": position,
                    }
                )
        n = max(len(fixtures), 1)
        summary_rows.append(
            {
                "profile": profile_name,
                "top1_accuracy": top1_ok / n,
                "top_k_accuracy": topk_ok / n,
                "mrr": mrr_total / n,
                "case_count": len(fixtures),
            }
        )
    return {
        "summary": pd.DataFrame(summary_rows),
        "per_case": pd.DataFrame(per_case_rows),
        "profiles": profiles,
    }


__all__ = ["benchmark_term_ranking_fixtures", "find_terms", "sources_for_role"]
