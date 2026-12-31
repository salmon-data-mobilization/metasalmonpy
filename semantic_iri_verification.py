"""Selected SDP semantic-IRI dereferencing (R B-130 behavioral companion).

HTTP resolution is evidence about transport, never term suitability or RDF
fragment presence. This module makes no model call and never searches for or
substitutes an identifier. Every requested IRI is already selected metadata.

Integration obligation: when the B-58 condition hierarchy lands, classify this
module's authored errors in its validation family and extend that source guard.
The pending R verifier has the same obligation; no conditional shim is added.
"""

from __future__ import annotations

import csv
import io
import json
from importlib import import_module
import re
import subprocess
import sys
import time
import warnings
from pathlib import Path
from typing import Callable, List, Mapping, NamedTuple, Optional, Sequence, Tuple, Union

import pandas as pd
import requests

from .atomic_io import atomic_write
from .metadata import READR_TRIM_CHARS, read_sdp_csv
from .package_io import (
    _metadata_path,
    _package_metadata_frames,
    _read_metadata_csv,
    _validation_row_context,
    read_salmon_datapackage,
)
from .sdp_methods import (
    _assert_safe_directory,
    _assert_safe_file,
    _csv_bytes,
    _extension_root,
)
from .sssom import (
    _NEGATED,
    _expand_short_name,
    _ShortName,
    read_sssom_mapping_set,
    validate_sdp_sssom,
)
from .text_safety import redact_secrets

_COLUMNS = ("iri", "status", "final_url", "error", "attempts")
_DEFAULT_REPORT = "reproducibility/provenance/semantic-iri-dereference.csv"
# Bundled metadata schemas declare these owner-specific fields as scalar IRIs.
# constraint_iri owns semicolon lists; ambiguous extension fields keep their
# existing handling. Do not infer a new representation from an _iri suffix.
# review_metadata() reads this too, so it splits a cell as the validator does.
_SCALAR_IRI_FIELDS = {
    "dataset.csv": ("protocol_iri",),
    "tables.csv": ("observation_unit_iri", "protocol_iri", "method_iri"),
    "column_dictionary.csv": ("unit_iri", "term_iri", "property_iri", "entity_iri",
                              "statistical_modifier_iri"),
    "codes.csv": ("term_iri", "vocabulary_iri"),
}
# These already-read extension files also own scalar IRIs. The first retains
# the frozen SDP-0.2 legacy registry contract; this does not restore that table
# to the current profile. Other extension columns keep their existing handling.
_EXTENSION_SCALAR_FIELDS = {
    "metadata/methods.csv": ("method_iri", "protocol_iri"),
    "metadata/semantic/measurement-decompositions.csv": (
        "measurement_concept_iri", "component_iri"),
    "metadata/structure/observation_components.csv": ("component_relation_iri",),
}
_DELAYS = (0.1, 0.25)
_REQUEST_TIMEOUT = 30
# Fixed source and JSON stdin keep the selected IRI out of shell/code syntax.
# A separate process gives DNS, headers, redirects and socket waits one real
# deadline without leaking a blocked thread or requiring notebook main guards.
# Retires when a shared verified transport provides the same finite deadline.
_REQUEST_WORKER = """
import json
from contextlib import ExitStack
from http.cookiejar import CookieJar
import netrc
import os
from pathlib import Path
import ssl
import sys
import httpx
from requests.utils import get_environ_proxies, prepend_scheme_if_needed, select_proxy

iri = json.load(sys.stdin)
try:
    # Preserve the existing environment conventions through public HTTPX
    # auth/SSL configuration; no Requests transport or connection shim remains.
    netrc_info = None
    locations = ([os.environ["NETRC"]] if "NETRC" in os.environ else
                 ["~/.netrc", "~/_netrc"])
    for location in locations:
        try:
            path = Path(location).expanduser()
            if path.exists():
                netrc_info = netrc.netrc(str(path))
                break
        except (OSError, netrc.NetrcParseError):
            # Requests also ignores unreadable/malformed optional netrc files.
            # Retires when a reviewed configuration contract replaces that rule.
            break
    verify = True
    bundle = os.environ.get("REQUESTS_CA_BUNDLE") or os.environ.get("CURL_CA_BUNDLE")
    if bundle:
        verify = ssl.create_default_context(
            capath=bundle if Path(bundle).is_dir() else None,
            cafile=None if Path(bundle).is_dir() else bundle)
    # Apply Requests' per-request environment routing decision at each hop.
    # Native HTTPX NO_PROXY differs for CIDR and scheme-qualified entries.
    # Clients share the public stdlib jar; no transport or response shim.
    with ExitStack() as stack:
        cookies = CookieJar()
        clients = {}
        def client_for(url):
            proxy = select_proxy(str(url), get_environ_proxies(str(url)))
            if proxy:
                proxy = prepend_scheme_if_needed(proxy, "http")
            if proxy not in clients:
                options = ({"proxy": proxy} if proxy else {"transport":
                    httpx.HTTPTransport(verify=verify, trust_env=True)})
                clients[proxy] = stack.enter_context(httpx.Client(
                    verify=verify, timeout=30, trust_env=True, max_redirects=30,
                    cookies=cookies, **options))
            return clients[proxy]
        request = client_for(iri).build_request("GET", iri, headers={"Accept": "*/*"})
        for redirects in range(31):
            client = client_for(request.url)
            # Automatic follow_redirects reads redirect bodies even with stream.
            # next_request is HTTPX's documented public manual redirect seam.
            credentials = (netrc_info.authenticators(request.url.host)
                           if netrc_info is not None else None)
            # Missing optional usernames use the current stdlib empty string;
            # older netrc None values must not break supported BasicAuth.
            options = ({"auth": (credentials[0] or credentials[1] or "", credentials[2])}
                       if credentials else {})
            response = client.send(request, stream=True, follow_redirects=False, **options)
            try:
                following = response.next_request
                if following is None:
                    result = {"status": response.status_code,
                              "final_url": str(response.url)}
                    break
                if redirects == client.max_redirects:
                    raise httpx.TooManyRedirects("Exceeded 30 redirects.", request=request)
                request = following
            finally:
                response.close()  # Final and redirect bodies are never needed.
except Exception as error:
    result = {"error": str(error) or type(error).__name__,
              "transport_failure": isinstance(error, (
                  httpx.NetworkError, httpx.TimeoutException,
                  httpx.ProxyError, httpx.RemoteProtocolError))}
json.dump(result, sys.stdout)
"""
# Retires when a shared verified transport keeps this bound and failure evidence.
_TRANSIENT_MESSAGE = re.compile(
    r"TLS|SSL|connect|connection reset|timed?[ -]?out|timeout|"
    r"could not resolve|network is unreachable|empty reply|recv failure",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Which IRIs a package selects, and the cell that holds each
# ---------------------------------------------------------------------------
#
# Two checks ask about the selected semantic IRIs of a package:
# ``verify_sdp_semantic_iris()`` requests each one, and
# ``validate_salmon_datapackage()`` asks the shipped term list about each one
# (``shared_vocabulary_terms.py``, hub item B-462). Both read the four
# collectors below, so they cannot disagree about which IRIs a package selects.


class _IriCell(NamedTuple):
    """One IRI of a package's metadata, and where it is.

    ``iri`` is trimmed. It is not only HTTP(S): a CURIE or other text in an IRI
    field is a cell too, and each check keeps what it judges. ``row`` is the
    position in the file, counted from zero before any row is left out.

    ``named`` gives a row the name that validation messages use: the file, the
    row and the values that identify it. It is a function, because a collector
    reads only the IRI columns, and only a cell that a finding reports needs a
    name. ``source`` is the file alone.

    ``short_name`` is set only for a CURIE of an SSSOM mapping set, and has the
    address that the set gives it.
    """

    iri: str
    field: str
    row: int
    named: Callable[[int], str]
    source: str
    short_name: Optional[_ShortName] = None


_ROW_ID_FIELDS = ("table_id", "column_name", "code_value")


def _cell_iris(value, separator: Optional[str] = ";") -> List[str]:
    """The values of one IRI cell, trimmed: a list, or one where ``separator`` is ``None``."""
    if pd.isna(value):
        return []
    parts = [str(value)] if separator is None else str(value).split(separator)
    return [part for part in (one.strip(READR_TRIM_CHARS) for one in parts) if part]


def _iri_cells(
    rows: Optional[pd.DataFrame],
    source: str,
    fields: Optional[Sequence[str]] = None,
    separator: Optional[str] = ";",
    scalar_fields: Sequence[str] = (),
    id_fields: Sequence[str] = _ROW_ID_FIELDS,
    keep: Optional[Sequence[bool]] = None,
) -> List[_IriCell]:
    """The IRIs in ``fields`` of ``rows``, by default every ``*_iri`` column.

    A field holds a ``separator``-separated list, unless it is one of
    ``scalar_fields`` or ``separator`` is ``None``. ``source`` is the name that a
    message gives the file. A row where ``keep`` is false is left out, and it is
    still counted.
    """
    if rows is None or rows.empty:
        return []
    if fields is None:
        fields = [name for name in rows.columns if str(name).endswith("_iri")]

    def named(row: int) -> str:
        return f"{source} {_validation_row_context(rows, row, id_fields)}"

    cells = []
    for field in fields:
        if field not in rows.columns:
            continue
        split = None if field in scalar_fields else separator
        for row, value in enumerate(rows[field]):
            if keep is None or keep[row]:
                cells.extend(_IriCell(iri, field, row, named, source)
                             for iri in _cell_iris(value, split))
    return cells


def _iri_cells_of_csv(path: Path, source: str, **options) -> List[_IriCell]:
    """The IRIs of one CSV file, or none where the package does not have it."""
    return _iri_cells(_read_metadata_csv(path), source, **options) if path.exists() else []


def _read_review_csv(path: Path, counts: Optional[Callable] = None) -> pd.DataFrame:
    """The reviewed-selections ledger or ``metadata/semantic_vocabulary.csv``.

    Nothing else in validation reads these two files. In every other metadata file, a
    row that is out of place breaks a check that owns the file. Here a row that the
    reader moves, or a file that it stops on, takes an invented IRI through strict
    validation. So this reads each row that ``readr`` reads (PARITY.md row 69):

    * **A row with more fields than the header stays in its columns.** Where the first
      row is such a row, pandas takes the first column for an index and moves every
      value one column left; ``index_col=False`` prevents that. It stops at such a row
      further down, unless ``usecols`` is given. The extra fields are not read, and a
      warning names the line, because the comma may stand before the IRI and move it.
    * **A byte that is not UTF-8 stops the read only in the ``iri`` column**, or where
      there is no such column. A reason or a label can hold one: a spreadsheet can save
      a CSV as Windows-1252. ``counts`` says which rows are used, and a byte in the
      ``iri`` of another row stops nothing.
    """
    rows = read_sdp_csv(path, index_col=False, usecols=lambda name: True,
                        encoding_errors="replace")
    used = rows if counts is None else rows[counts(rows)]
    if "iri" not in rows.columns or any("\ufffd" in str(iri) for iri in used["iri"]):
        path.read_text(encoding="utf-8")  # Raises where the file is not UTF-8.
    text = path.read_text(encoding="utf-8-sig", errors="replace").replace("\0", "")
    table = csv.reader(io.StringIO(text, newline=""), skipinitialspace=True)
    lengths = [(table.line_num, len(row)) for row in table if row]
    long = [str(line) for line, length in lengths if length > lengths[0][1]]
    if long:
        warnings.warn(
            f"{path} has more fields than its header in line{'s' if len(long) > 1 else ''} "
            f"{', '.join(long[:5])}{', ...' if len(long) > 5 else ''}. The extra fields were not "
            "read. Put a value that holds a comma in double quotes.",
            UserWarning,
            stacklevel=2,
        )
    return rows


def _is_http_iri(iri: str) -> bool:
    return re.match(r"^https?://", iri, re.IGNORECASE) is not None


_LEDGER_NAMES = ("reviewed_semantic_selections.csv",
                 "reproducibility/reviewed_semantic_selections.csv")


def _review_ledgers(root) -> List[Tuple[str, Path]]:
    """Each ledger to read, as its name in the package and its path.

    An explicit reviewed sidecar owns one ledger; unqualified inputs retain fallback.
    """
    from .eml import SUPPORTED_REVIEW_PATHS, _read_mapping_yaml, _resource_path, _scalar
    from .semantic_closure import _first_unsupported_sidecar_tag, _mapping_file

    fallback = [(name, root / name) for name in _LEDGER_NAMES]
    # Reuse the closure sidecar's containment/link check and native EML parser.
    # This selects references; EML's later hash/target gates remain independent.
    mapping_file = _mapping_file(root)
    if mapping_file is None:
        return fallback
    try:
        mapping = _read_mapping_yaml(mapping_file)
    except ModuleNotFoundError as error:
        if error.name != "yaml":
            raise
        # PyYAML is needed to choose between ledgers, and to report a ledger that the
        # sidecar names and the package does not have. Both ledger names end with the
        # text looked for here. With neither, there is no ledger to read.
        source = Path(mapping_file).read_text(encoding="utf-8", errors="replace")
        if _LEDGER_NAMES[0] not in source and not any(path.exists() for _, path in fallback):
            return fallback
        raise ImportError(
            "Reading a mapped semantic-review ledger requires optional PyYAML. "
            "Install metasalmonpy[eml]; packages without a sidecar and injected "
            "requesters remain usable without that extra."
        ) from None
    except (OSError, ValueError) as error:
        # Ordinary malformed/read failures do not declare an authority. Q62's
        # native unsupported-tag evidence must still refuse before requests.
        if isinstance(error, ValueError):
            import yaml
            try:
                source = Path(mapping_file).read_text(encoding="utf-8")
            except (OSError, UnicodeError):
                return fallback
            tag = _first_unsupported_sidecar_tag(yaml, source)
            if tag is not None:
                raise ValueError(
                    f"EML mapping sidecar {mapping_file} is not valid YAML: "
                    f"unsupported tag {tag!r}"
                ) from None
        return fallback
    if not isinstance(mapping, dict):
        return fallback
    review = mapping.get("semantic_review")
    # Screen shape before normalization: _scalar also coerces singleton lists,
    # while actual scalar strings retain the native producer's trimmed value.
    if not isinstance(review, dict) or not isinstance(review.get("path"), str):
        return fallback
    selected = _scalar(review, "path", required=False)
    if selected not in SUPPORTED_REVIEW_PATHS:
        return fallback
    # Missing or escaped selected ledgers cannot silently become another ledger.
    return [(selected, Path(_resource_path(root, selected)))]


def _metadata_iri_cells(root: Path, package: Optional[dict] = None) -> List[_IriCell]:
    """The IRIs of the metadata that a package's author writes.

    These are the four canonical files and the extension files. ``package`` is
    the package as ``read_salmon_datapackage()`` returned it, when the caller has
    read it. Only a package that has no metadata CSVs needs it.
    """
    # The source names and the identifying fields are those of the other
    # validation messages, so one cell is named one way.
    paths = {name: _metadata_path(root, name) for name in _SCALAR_IRI_FIELDS}
    if all(paths[name].exists() for name in ("dataset.csv", "tables.csv", "column_dictionary.csv")):
        frames = _package_metadata_frames({})
        cells = [cell for name, path in paths.items() for cell in _iri_cells_of_csv(
            path, frames[name]["source"], scalar_fields=_SCALAR_IRI_FIELDS[name],
            id_fields=frames[name]["id_fields"])]
    elif (root / "datapackage.json").exists():
        frames = _package_metadata_frames(
            read_salmon_datapackage(str(root)) if package is None else package)
        cells = [cell for name, scalar_fields in _SCALAR_IRI_FIELDS.items() for cell in _iri_cells(
            frames[name]["frame"], frames[name]["source"], scalar_fields=scalar_fields,
            id_fields=frames[name]["id_fields"])]
    else:
        raise ValueError("An SDP needs complete canonical metadata CSVs or datapackage.json "
                         "for semantic IRI verification.")
    # Retires when the SDP profile exposes one authoritative selected-slot inventory.
    for relative, scalar_fields in _EXTENSION_SCALAR_FIELDS.items():
        cells.extend(_iri_cells_of_csv(root / relative, relative, scalar_fields=scalar_fields))
    return cells


def _vocabulary_iri_cells(root: Path) -> List[_IriCell]:
    """The IRIs of the reviewed vocabulary evidence, ``metadata/semantic_vocabulary.csv``.

    A collector of its own, because nothing else in validation reads the file: the
    validator reports one that cannot be read and goes on, where the dereference
    report stops.
    """
    relative = "metadata/semantic_vocabulary.csv"
    path = root / relative
    if not path.exists():
        return []
    return _iri_cells(_read_review_csv(path), relative, fields=["iri"], separator=None)


def _ledger_iri_cells(root: Path) -> List[_IriCell]:
    """The IRIs of the accepted rows of the reviewed-selections ledger."""
    def accepted(rows: pd.DataFrame) -> List[bool]:
        if "decision" not in rows.columns:
            return [True] * len(rows)  # The caller refuses this ledger by its columns.
        return (rows["decision"] == "accepted").tolist()

    cells = []
    for name, path in _review_ledgers(root):
        if not path.exists():
            continue
        rows = _read_review_csv(path, accepted)
        if not {"decision", "iri"} <= set(rows.columns):
            raise ValueError(f"Reviewed semantic selections need decision and iri in {path}.")
        cells.extend(_iri_cells(rows, name, fields=["iri"], separator=None,
                                keep=accepted(rows)))
    return cells


def _sssom_iri_cells(
    root: Path, validate: bool = True, short_names: bool = False
) -> List[_IriCell]:
    """The literal HTTP(S) IRIs of the package's SSSOM mapping sets.

    ``validate`` is false only for a caller that has just validated them. With
    ``short_names``, the CURIEs too, for the term check of validation (hub item
    B-555). The dereference report never asks for them: a CURIE is not an address to
    request, and its address is not an identifier that the package carries.
    """
    manifest_path = root / "metadata/semantic/mapping-sets.json"
    if not manifest_path.exists():
        return []
    if validate:
        validate_sdp_sssom(root)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    # Retires when SSSOM exposes semantic-reference roles directly. Author,
    # license and issue URLs are provenance rather than term selections.
    fields = ("subject_id", "subject_category", "predicate_id", "object_id",
              "object_category", "mapping_justification", "subject_type",
              "predicate_type", "object_type")
    cells = []
    for entry in manifest["mapping_sets"]:
        mapping_set = read_sssom_mapping_set(root / entry["path"])
        mappings = mapping_set.mappings
        # A negated (predicate_modifier Not) row records a reviewed,
        # rejected candidate, so it selects nothing, as an unaccepted
        # ledger row selects nothing (hub B-451, the mirror of B-450).
        keep = ([value != _NEGATED for value in mappings["predicate_modifier"].map(str)]
                if "predicate_modifier" in mappings.columns else None)
        for cell in _iri_cells(mappings, entry["path"], fields=fields, separator="|",
                               id_fields=(), keep=keep):
            if _is_http_iri(cell.iri):
                cells.append(cell)
            elif short_names:
                short = _expand_short_name(cell.iri, mapping_set.metadata["curie_map"])
                if short is not None:
                    cells.append(cell._replace(short_name=short))
    return cells


def _selected_iris(root):
    # In this order, because each can stop on a file it cannot read, and the
    # first stop is the one a caller sees.
    cells = (_metadata_iri_cells(root) + _vocabulary_iri_cells(root)
             + _ledger_iri_cells(root) + _sssom_iri_cells(root))
    # Explicit UTF-8 byte ordering is R's C/radix ordering, independent of locale.
    return sorted({cell.iri for cell in cells if _is_http_iri(cell.iri)},
                  key=lambda iri: iri.encode("utf-8"))


class _PermanentRequestError(RuntimeError):
    """Keep the default worker's permanent classification through capture."""


def _require_httpx():
    # Core imports and injected requesters need only pandas + Requests. Check
    # the optional backend only when the default verifier is actually used;
    # do not start a worker that can only produce an opaque import failure.
    try:
        import_module("httpx")
    except ModuleNotFoundError as error:
        if error.name != "httpx":
            raise  # An installed but broken backend keeps its real diagnosis.
        raise ImportError(
            "The default semantic IRI verifier needs the optional HTTPX backend. "
            "Install metasalmonpy[verify] or supply a requester callable."
        ) from None


def _request(iri):
    _require_httpx()
    process = subprocess.Popen(
        [sys.executable, "-c", _REQUEST_WORKER], stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        output, _ = process.communicate(json.dumps(iri), timeout=_REQUEST_TIMEOUT)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()  # Reap the worker before retrying or returning.
        raise requests.exceptions.Timeout(
            f"Semantic IRI request timed out after {_REQUEST_TIMEOUT:g} seconds."
        ) from None
    except BaseException:
        process.kill()
        process.communicate()
        raise
    if process.returncode:
        # stderr may contain external request text; never expose it unredacted.
        raise RuntimeError(f"Semantic IRI request worker failed (exit {process.returncode}).")
    try:
        response = json.loads(output)
    except (TypeError, ValueError):
        raise RuntimeError("Semantic IRI request worker returned invalid JSON.") from None
    if "error" in response:
        failure = (requests.exceptions.ConnectionError if response.get("transport_failure")
                   else _PermanentRequestError)
        raise failure(response["error"])
    return response


def _attempt(iri, requester):
    try:
        response = requester(iri)
    except Exception as error:
        message = str(error)
        # Keep existing injected Requests errors and the worker's normalized
        # transport failures. InvalidURL/arbitrary implementation errors stay permanent.
        transient = not isinstance(error, _PermanentRequestError) and (
            isinstance(error, (requests.exceptions.ConnectionError,
                               requests.exceptions.Timeout)) or bool(
                                   _TRANSIENT_MESSAGE.search(message)))
        return None, None, redact_secrets(message), transient

    if not isinstance(response, Mapping):
        response = {"error": "Requester did not return a response mapping."}
    raw_status = response.get("status")
    # bool is an int in Python, but cannot be an HTTP status. R accepts integer,
    # exact integral numeric and three-digit character statuses, so do the same.
    status_valid = raw_status is None or (
        not isinstance(raw_status, bool) and
        isinstance(raw_status, (int, float, str)) and
        re.fullmatch(r"[1-5][0-9][0-9]", str(raw_status)) is not None)
    if isinstance(raw_status, float) and raw_status.is_integer():
        status_valid = 100 <= raw_status <= 599
    status = int(raw_status) if status_valid and raw_status is not None else None
    raw_url = response.get("final_url")
    final_url = raw_url if isinstance(raw_url, str) and raw_url else None
    raw_error = response.get("error")
    error = raw_error if isinstance(raw_error, str) else None
    malformed = []
    if raw_status is not None and not status_valid:
        malformed.append("invalid status")
    if status is not None and final_url is None:
        malformed.append("missing final URL")
    if raw_error is not None and error is None:
        malformed.append("invalid error field")
    if malformed:
        error = "Malformed requester response: " + ", ".join(malformed) + "."
    elif status is None and error is None:
        error = "Requester returned neither an HTTP status nor an error."
    transient = (status in (408, 429) or 500 <= status <= 599) if status is not None else (
        not malformed and error is not None and bool(_TRANSIENT_MESSAGE.search(error)))
    if final_url is not None:
        # External redirect targets may contain HTTP Basic-auth userinfo.
        # Remove the entire authority prefix through its last @ before any
        # capture, preserving scheme/host/path/query/fragment bytes otherwise.
        # This is URL normalization, not a second generic text redactor.
        final_url = re.sub(r"^(https?://)[^/?#]*@", r"\1", final_url,
                           count=1, flags=re.IGNORECASE)
    return (status, redact_secrets(final_url) if final_url is not None else None,
            redact_secrets(error) if error is not None else None, transient)


def verify_sdp_semantic_iris(
    path: Union[str, Path],
    report_path: Optional[Union[str, Path]] = None,
    *,
    requester: Callable = _request,
    sleep_fn: Callable = time.sleep,
) -> pd.DataFrame:
    """Dereference exact selected HTTP semantic IRIs and persist every result.

    GET follows redirects and reads response headers without downloading the
    final or redirect body. The default transport has a 30-second worker deadline, including
    startup, DNS, connection and redirects; an expired worker is killed and
    reaped. Injected requesters keep their own execution behavior.
    The default backend requires ``metasalmonpy[verify]``; package imports and
    injected requesters remain available with core pandas + Requests alone.
    Only HTTP 408, 429, 5xx,
    or classified transient transport failures retry, at most three times,
    after delays of 0.1 and 0.25 seconds. Candidate suggestions, arbitrary data
    URLs and non-HTTP identifiers are excluded; manifest-bound SSSOM semantic
    references are included after validation, except those on a negated
    (``predicate_modifier`` ``Not``) row, which records a rejected candidate.
    No model provider is called.

    Parameters
    ----------
    path : str or pathlib.Path
        Existing Salmon Data Package directory.
    report_path : str or pathlib.Path, optional
        Defaults to ``reproducibility/provenance/semantic-iri-dereference.csv``
        inside the package. The default refuses symlinked output paths.
    requester : callable, optional
        Offline test hook receiving one exact IRI and returning a mapping with
        ``status`` and ``final_url``; a status-less error may use ``error``.
    sleep_fn : callable, optional
        Offline test hook receiving the retry delay in seconds.

    Returns
    -------
    pandas.DataFrame
        UTF-8/C-sorted rows with ``iri``, ``status``, ``final_url``, ``error``
        and ``attempts``. Stable CSV bytes contain no timestamps.

    Raises
    ------
    ValueError
        Invalid metadata, no selected HTTP IRI, or failed dereferences. For
        dereference failures, the complete report is atomically written before
        an aggregate exception names every failed IRI and final status.
    ImportError
        The default requester was selected without the optional HTTPX backend.
        No request worker starts and an existing report is left unchanged.

    Notes
    -----
    HTTP success proves resolution only. A fragment's HTTP 200 does not prove
    RDF term presence or semantic suitability: the ``smn`` and ``gcdfo``
    addresses answer for any name. :func:`validate_salmon_datapackage` is what
    refuses an ``smn`` or ``gcdfo`` IRI that names no term. An aborted atomic
    write keeps the prior report; atomic replacement does not promise crash
    durability.
    The default HTTPX/HTTPcore transport consumes HTTP 103 Early Hints before
    returning the complete final response headers. Redirects use the public
    manual flow so neither final nor redirect bodies need to arrive. Client
    cookies, origin-aware auth and proxy environment settings are preserved.
    Captured final URLs omit embedded userinfo before returning or persistence;
    the selected ``iri`` column and input metadata remain exact.
    """
    root = _extension_root(path)
    default_path = Path(path) / _DEFAULT_REPORT
    if report_path is not None and (
        not isinstance(report_path, (str, Path)) or not str(report_path)
    ):
        raise ValueError("report_path must be one non-empty file path.")
    target = default_path if report_path is None else Path(report_path)
    if not callable(requester) or not callable(sleep_fn):
        raise ValueError("requester and sleep_fn must both be functions.")
    iris = _selected_iris(root)
    if not iris:
        raise ValueError("At least one HTTP semantic IRI is required for dereference checking.")
    if requester is _request:
        _require_httpx()
    rows = []
    for iri in iris:
        for attempt in range(1, len(_DELAYS) + 2):
            status, final_url, error, transient = _attempt(iri, requester)
            succeeded = status is not None and 200 <= status < 300 and bool(final_url)
            if succeeded or not transient or attempt > len(_DELAYS):
                break
            sleep_fn(_DELAYS[attempt - 1])
        rows.append((iri, status, final_url, error, attempt))
    results = pd.DataFrame(rows, columns=_COLUMNS)
    # Keep status as integer-or-missing, rather than inferred floating 200.0.
    results["status"] = pd.array(results.status, dtype="Int64")
    if target == default_path:
        _assert_safe_directory(root, "reproducibility/provenance", create=True)
        target = _assert_safe_file(root, _DEFAULT_REPORT, must_exist=False)
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_symlink():
        raise ValueError(f"Refusing to atomically replace SDP metadata symlink {target}.")
    atomic_write(_csv_bytes(_COLUMNS, results), target)
    failed = [(iri, status) for iri, status, final_url, _, _ in rows
              if status is None or not 200 <= status < 300 or not final_url]
    if failed:
        details = ", ".join(f"{redact_secrets(iri)} (status={status if status is not None else 'request-error'})"
                            for iri, status in failed)
        raise ValueError(f"Semantic IRI(s) did not dereference successfully: {details}.")
    return results


__all__ = ["verify_sdp_semantic_iris"]
