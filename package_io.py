from __future__ import annotations

import contextlib
import csv
import io
import json
import os
import shutil
import stat
import datetime as _dt
import re
import tempfile
import unicodedata
import urllib.parse
import warnings
from pathlib import Path, PurePosixPath
from typing import Dict, List, Mapping, Optional, Sequence, Union

try:
    import pandas as pd
except ImportError as exc:  # pragma: no cover - import guard
    raise ImportError("metasalmonpy requires pandas; install via `pip install pandas`.") from exc

from .atomic_io import atomic_write
from .dictionary import infer_dictionary, validate_dictionary
from .metadata import (
    EXTRA_CELLS_LEFT_OUT,
    csv_na_token,
    ensure_resource_mapping,
    fill_review_placeholders_dataset_meta,
    fill_review_placeholders_dictionary,
    fill_review_placeholders_table_meta,
    infer_codes_from_resources,
    infer_dataset_metadata_from_resources,
    infer_table_metadata_from_resources,
    is_review_placeholder,
    is_text_like_field_name,
    normalize_codes,
    normalize_dataset_meta,
    normalize_dictionary,
    normalize_table_meta,
    parse_logical,
    read_sdp_csv,
    scalar_text,
    READR_TRIM_CHARS,
    _absolute_iri_shape,
    _csv_rows,
    _is_review_iri,
    _PACKED_SUFFIXES,
    _quoted_cell,
)
from .nuseds import (
    nuseds_enumeration_method_crosswalk,
    nuseds_estimate_classification_crosswalk,
    nuseds_estimate_method_crosswalk,
)
from .resource_types import (
    VALUE_TYPES,
    canonical_value_tokens,
    convert_declared_tokens,
    cut_seconds_columns,
    format_number_token,
    is_instant,
    iso_instant_text,
    render_resource_frame,
    typed_series,
    value_type_mismatch_record,
)
from .sdp_methods import (
    SdpExtensionError,
    _atomic_write_set,
    _descriptor_objects,
    _parse_descriptor,
)
from .semantic_review_deprecation import deprecated_llm_entry_point
from .sdp_schema import (
    _run_sdp_rule_checks,
    _sdp_same_minor_version,
    load_sdp_schema,
    sdp_metadata_resource_entries,
)

# The package-ownership sentinel: one file name and one content line, shared by
# metasalmonpy and metasalmon (hub item B-127, the mirror of metasalmon's
# B-113; Brett's Q14 ruling, 2026-08-24). Neither names an implementation,
# because what owns the directory is the SDP tooling rather than one language's
# copy of it. metasalmon chose both and recorded them in parity row 51, and this
# package takes them from there, so they are a cross-repository contract that
# ``tests/test_package_ownership_sentinel.py`` pins. The content line is
# ``_package_ownership_bytes()``.
#
# The per-language ``.metasalmonpy-package`` this replaced is no longer
# written, managed or recognised. Q14 accepted that break, and a package that
# still has its SDP metadata is recognised by that. Nothing removes or renames
# an old sentinel: Q14 rules out either writer removing the other's file, and
# no migration is owed.
PACKAGE_SENTINEL = ".sdp-package"
METADATA_CSV_NAMES = (
    "dataset.csv",
    "tables.csv",
    "column_dictionary.csv",
    "codes.csv",
)


def _clean(value):
    """
    Normalize pandas/NumPy missing values to None for JSON serialization.
    """
    try:
        import pandas as pd  # type: ignore

        if pd.isna(value):
            return None
    except Exception:
        pass
    if isinstance(value, (pd.Timestamp, _dt.date, _dt.datetime)):
        return value.isoformat()
    return value


def _descriptor_temporal_text(value):
    """The descriptor's rendering of one temporal scalar.

    Mirrors ``.ms_descriptor_temporal_text()`` (metasalmon, hub item B-115),
    including its narrowness: an **instant** moves onto the ruled spelling and
    **every other type keeps ``_clean()`` unchanged**. Widening this to "render
    whatever the CSV writer would" would move a ``date`` and a character value
    too, which is a different question from the one Brett ruled on 2026-09-14.

    The defect this closes (hub item **B-145**) is that one value --
    ``dataset_meta["temporal_start"]`` -- landed in two files through two
    renderers. Measured 2026-09-16 on pandas 3.0.5 for
    ``datetime(999, 6, 5, 13, 45, 30)``: the descriptor wrote
    ``0999-06-05T13:45:30`` (``isoformat()``: ``T``, padded, **no** ``Z``) and
    ``metadata/dataset.csv`` wrote ``999-06-05 13:45:30`` (``to_csv`` on a
    ``datetime64`` column: space, **unpadded**). Both now read
    ``iso_instant_text()``.

    A ``datetime.date`` is deliberately **not** an instant here:
    ``datetime.datetime`` is a subclass of ``date``, not the other way round,
    so a plain date falls through to ``_clean()`` and keeps
    ``date.isoformat()`` -- which is pure Python, padded, and already agrees
    with what ``to_csv`` writes for an object column of dates.

    The writer now passes the text of :func:`_metadata_as_written`, and the
    validator and the setters pass the CSV's text, so none of them passes an
    instant any more.
    """
    if is_instant(value):
        return iso_instant_text(value)
    return _clean(value)


def _has_value(value) -> bool:
    return not (value is None or pd.isna(value) or value == "")


def _meta_scalar_present(value) -> bool:
    """Mirror ``.ms_meta_scalar_present``: the descriptor's presence test.

    Every scalar presence test in the descriptor builder goes through this,
    never a bare ``!= ""``. Two reasons, and the second is why it is not
    just ``_has_value``:

    * The value is rendered to text **before** presence is decided, so a
      ``date``/``Timestamp`` in ``temporal_start`` is a present value rather
      than a type comparison. (On the R side that comparison evaluated to
      ``NA`` and aborted the writer mid-write; here it merely returns the
      wrong answer, which is quieter and no more correct.)
    * The rendered text is **trimmed**. A whitespace-only ``primary_key``
      otherwise passed the presence test and then split to nothing, writing
      ``"primaryKey": []`` into the descriptor -- a key R cannot produce and
      the SDP publication validator has no reading for.
    """
    if value is None:
        return False
    try:
        if pd.isna(value):
            return False
    except (TypeError, ValueError):
        pass
    rendered = _clean(value)
    if rendered is None:
        return False
    return bool(str(rendered).strip())


def _metadata_csv_bytes(df: pd.DataFrame) -> bytes:
    """Render one SDP metadata CSV to bytes, installed later by the commit step.

    Mirrors ``.ms_sdp_extension_csv_bytes()``. Rendering to bytes rather than
    to a path is what lets ``write_salmon_datapackage()`` decide whether to
    touch the caller's package *after* every input-dependent computation has
    succeeded (hub backlog #96's ordering half).

    The bytes are the exact bytes the former ``to_csv(path, ...)`` call
    produced — same frame preparation, same keyword arguments, only the
    destination changed. ``to_csv(None)`` and ``to_csv(path)`` share one
    encoder, and ``test_metadata_csv_bytes_match_a_direct_to_csv_write``
    pins that rather than trusting it: the writer's job here is to reorder
    when bytes are installed, never to change what they are.
    """
    # A logical column renders as ``TRUE``/``FALSE``, not Python's
    # ``True``/``False``: ``column_dictionary.csv$required`` is written by both
    # implementations and read back by both, and the two spellings made every
    # Python-written dictionary differ from R's byte-for-byte. Found by driving
    # both writers over the same package at the 0.2.0 rung.
    #
    # An **instant** is rendered here rather than left to ``to_csv`` for the
    # same class of reason, and it is hub item **B-145**. ``to_csv`` renders a
    # ``datetime64`` column through pandas' own column-wise formatter, which
    # (measured 2026-09-16, pandas 3.0.5) writes an **unpadded** year below
    # 1000, a space separator, no zone marker, and -- because the formatter is
    # vector-wise -- **drops the time entirely when every value in the column
    # is midnight**, so ``datetime(2024, 12, 31, 0, 0, 0)`` became the bare
    # ``2024-12-31``. That is one cell's bytes depending on the other rows in
    # its column, which is the exact shape ``AGENTS.md``'s "one value, one
    # rendering" contract names. ``metasalmon`` has no equivalent branch
    # because ``readr::write_csv()`` already writes the ruled ISO instant form;
    # this is what it costs to reach the same bytes without readr.
    out = df.copy()
    for column in out.columns:
        series = out[column]
        if pd.api.types.is_bool_dtype(series.dtype):
            out[column] = [
                csv_na_token()
                if pd.isna(value)
                else ("TRUE" if value else "FALSE")
                for value in series
            ]
        elif pd.api.types.is_datetime64_any_dtype(series.dtype):
            out[column] = [
                csv_na_token() if pd.isna(value) else iso_instant_text(value)
                for value in series
            ]
        elif series.dtype == object and any(is_instant(value) for value in series):
            # A ``datetime.date`` is left alone deliberately: ``to_csv``
            # renders it with ``str()``, which is ``date.isoformat()`` -- pure
            # Python, padded, and the spelling the SDP profile already rules
            # for a date. ``is_instant`` rather than a bare ``isinstance``
            # because ``pd.NaT`` subclasses ``datetime``; see its docstring.
            out[column] = [
                iso_instant_text(value) if is_instant(value) else value
                for value in series
            ]
    # ``csv_na_token()`` is the one authority for the missing-value token
    # (metasalmon 0.2.4): a missing value writes as the empty field, so a
    # literal "NA" — a real fisheries gear code — stays distinguishable in the
    # bytes.
    return out.to_csv(index=False, na_rep=csv_na_token()).encode("utf-8")


def _metadata_as_written(df: pd.DataFrame) -> pd.DataFrame:
    """The metadata frame with each number, date or boolean as its CSV spells it.

    ``datapackage.json`` repeats metadata cells, so the writer takes them from
    this frame: the text is read back from :func:`_metadata_csv_bytes`, and no
    second renderer can disagree with the file. A cell that is text, or missing,
    is left alone.
    """
    out = df.copy()
    for column in out.columns:
        typed = [
            # A subclass of str too: ``str()`` of an enumeration member is its name.
            type(value) is not str and present
            for value, present in zip(df[column], df[column].notna())
        ]
        if any(typed):
            written = iter(
                pd.read_csv(
                    io.BytesIO(_metadata_csv_bytes(df.loc[typed, [column]])),
                    dtype=str,
                    na_filter=False,
                    skip_blank_lines=False,
                ).iloc[:, 0]
            )
            out[column] = pd.Series(
                [
                    next(written) if is_typed else value
                    for value, is_typed in zip(df[column], typed)
                ],
                dtype=object,
                index=df.index,
            )
    return out


def _resource_csv_bytes(resource_df: pd.DataFrame) -> bytes:
    """Render one data resource to bytes, installed later by the commit step.

    Typed columns are rendered canonically rather than handed to ``to_csv``'s
    repr: a float 100000.0 would otherwise be written as "100000.0" and a
    logical as "True", so a package read by ``read_salmon_datapackage()`` and
    written straight back would not reproduce its own bytes. See
    ``resource_types.render_resource_frame`` for the one deliberate difference
    from ``readr::write_csv``. ``na_rep=csv_na_token()``: a missing value is
    the empty field — the single token authority every canonical read and
    write shares.
    """
    return (
        render_resource_frame(resource_df)
        .to_csv(index=False, na_rep=csv_na_token())
        .encode("utf-8")
    )


def _datapackage_json_bytes(datapackage: Dict[str, object]) -> bytes:
    """Render ``datapackage.json`` with the exact writer it has always used.

    ``json.dumps(..., indent=2)`` plus the terminating newline is byte-for-byte
    the former ``json.dump(datapackage, fp, indent=2)`` followed by
    ``fp.write("\\n")`` into a UTF-8 handle: one encoder, and ``ensure_ascii``
    defaults to True on both, so nothing above U+007F reaches the encoding
    step.

    Deliberately NOT ``sdp_methods._json_bytes()`` or any other JSON helper in
    this package. Mirrors R's reason for keeping ``.ms_datapackage_json_bytes()``
    separate from ``.ms_sdp_extension_json_bytes()``: the sibling helpers differ
    in separators, sort order or NA handling, and changing the descriptor's
    bytes is an observable behaviour change this fix must not smuggle in. The
    terminating newline is itself the last byte that was ever wrong here — it
    was the final difference between an R-written and a Python-written
    descriptor for the same package.
    """
    return (json.dumps(datapackage, indent=2) + "\n").encode("utf-8")


def _package_ownership_bytes() -> bytes:
    """The content of the shared ``PACKAGE_SENTINEL``: ``sdp-owned`` and one LF.

    Mirrors ``.ms_package_ownership_bytes()``. A fixed ASCII line ending in LF,
    so it has one byte encoding on every platform and in either language, and
    the file is the same ten bytes whichever implementation wrote it.
    """
    return b"sdp-owned\n"


def _text_file_bytes(text: str) -> bytes:
    """Render text to the exact bytes ``Path.write_text(text, encoding="utf-8")``
    writes, without touching the file the text is for.

    Mirrors ``.ms_sdp_extension_text_bytes()``. It goes through the real writer,
    into a file in a scratch directory, rather than calling
    ``text.encode("utf-8")``, because ``write_text`` opens the file in text mode
    and translates every ``"\\n"`` to ``os.linesep``. So the two differ on
    Windows. ``create_sdp()``'s sidecars became atomic in hub queue B-179, and
    that change must not change their bytes. Using the writer the file always
    used is the only way to guarantee that on every platform. It also keeps the
    render on ``Path.write_text``, which is where
    ``tests/test_create_sdp_sidecar_atomicity.py`` injects its README abort. That
    hook is shared by the code before the fix and after it, and that is what lets
    the test fail on the old code.
    """
    with tempfile.TemporaryDirectory() as scratch:
        staging = Path(scratch) / "render.txt"
        staging.write_text(text, encoding="utf-8")
        return staging.read_bytes()


def _suggestions_csv_bytes(suggestions: pd.DataFrame) -> bytes:
    """Render ``semantic_suggestions.csv`` exactly as ``create_sdp()`` always wrote it.

    The frame and the keyword arguments are unchanged from the former
    ``to_csv(path, ...)`` call, and only the destination moved. This is the same
    move ``_metadata_csv_bytes()`` made, and for the same reason. It is
    deliberately NOT ``_metadata_csv_bytes()``, whose frame preparation renders
    a logical column as ``TRUE``/``FALSE``. Borrowing it would change this
    file's bytes, and an atomicity fix must not do that. The equality with a
    direct ``to_csv(path)`` write is pinned in
    ``tests/test_create_sdp_sidecar_atomicity.py``, not assumed.
    """
    return suggestions.to_csv(index=False, na_rep=csv_na_token()).encode("utf-8")


def _read_metadata_csv(path: Path) -> pd.DataFrame:
    return read_sdp_csv(path)


def _is_review_value(value) -> bool:
    if not _has_value(value):
        return False
    text = str(value).strip()
    return _is_review_iri(value) or text.upper().startswith(("MISSING ", "MISSING:"))


def _metadata_path(target: Path, name: str) -> Path:
    canonical = target / "metadata" / name
    if canonical.exists():
        return canonical
    return target / name


def _is_owned_package_dir(target: Path) -> bool:
    """Whether ``overwrite=True`` may replace ``target``.

    The shared ``PACKAGE_SENTINEL`` on its own is enough, so a package
    metasalmon wrote is recognised by it; without the sentinel the SDP-CSV test
    below decides. A per-language ``.metasalmonpy-package`` or
    ``.metasalmon-package`` on its own is not recognised, which is the break
    Brett's Q14 ruling accepted.
    """
    if (target / PACKAGE_SENTINEL).exists():
        return True
    canonical = target / "metadata"
    if all((canonical / name).exists() for name in ("dataset.csv", "tables.csv", "column_dictionary.csv")):
        return True
    return all((target / name).exists() for name in ("dataset.csv", "tables.csv", "column_dictionary.csv"))


def _lexical_dir(path: Path) -> Path:
    """A directory path whose final component is a real name.

    Mirrors ``.ms_lexical_dir()``. Trailing ``/`` and ``/.`` spellings are the
    ones that matter: ``Path("link/.").is_symlink()`` inspects the resolved
    target, so a symlinked root spelled ``pkg-link/.`` was accepted.
    Deliberately not ``resolve()``, which resolves the final component too and
    would make a symlinked root come back as its target and pass the check it
    exists to fail.
    """
    text = str(path)
    while True:
        stripped = re.sub(r"(?<=.)/+$", "", text)
        stripped = re.sub(r"(?<=.)/+\.$", "", stripped)
        if stripped == text:
            return Path(text)
        text = stripped


def _ends_in_parent_ref(path: Path) -> bool:
    """A trailing ``..`` is the one spelling no lexical check can make safe.

    ``readlink(2)`` resolves every component but the last, so ``a/../link``
    correctly inspects ``link`` — but ``link/..`` resolves ``link`` as an
    intermediate component and then reads ``..`` inside the target, which is a
    directory, so the check sees nothing and the root then denotes the
    *target's* parent. Collapsing ``..`` lexically would be wrong precisely
    when an earlier component is a symlink, and resolving it would follow the
    link this check exists to reject. Refusing the spelling costs nothing:
    ``a/../b`` and every other ``..`` position still works.
    """
    parts = [part for part in str(path).split("/") if part and part != "."]
    return bool(parts) and parts[-1] == ".."


def _assert_managed_paths_contained(target: Path, managed_paths) -> None:
    """Refuse to delete through a symbolic link.

    Mirrors ``.ms_assert_managed_path_contained()``. ``Path.exists()`` follows
    links, so a ``data/`` or ``metadata/`` replaced by a symlink would make
    every managed child resolve outside the package and be deleted there. The
    KNB archive already fails closed on symlinked path components; the writer
    must do the same before it removes anything.
    """
    root = _lexical_dir(target)
    if _ends_in_parent_ref(root):
        raise ValueError(
            f"Refusing to update {target}: the package root ends in '..'. Which "
            "directory that names depends on whether an earlier component is a "
            "symbolic link. Write to the directory itself instead."
        )
    # Only ``target`` is checked, never its ancestors: on macOS ``/tmp`` is a
    # link to ``/private/tmp``, so walking ancestors would reject every
    # ordinary tempdir write.
    if root.is_symlink():
        raise ValueError(
            f"Refusing to update {target}: the package root is a symbolic link. "
            "Write to the directory the link points at, or replace the link "
            "with a real directory."
        )

    for candidate in managed_paths:
        try:
            # As paths and not as text: ``data/a.csv`` is in ``.`` too (B-491).
            relative = Path(candidate).relative_to(root)
        except ValueError:
            continue
        current = root
        for part in relative.parts:
            current = current / part
            if current.is_symlink():
                raise ValueError(
                    f"Refusing to update {target}: {relative.as_posix()} contains a "
                    "symbolic-link path component. Replace the link with a real "
                    "directory or file, or write to a new directory."
                )
            if not current.exists():
                break


def _previous_declared_data_paths(target: Path) -> list[str]:
    """Data resources declared by a previous write.

    Mirrors ``.ms_previous_declared_data_paths()``.
    """
    return list(dict.fromkeys(name for _, name in _previous_tables(target)))


def _previous_tables(target: Path) -> list[tuple]:
    """The id and the path of each table that a previous write declared.

    Mirrors ``.ms_previous_tables()``. Retaining an orphan would
    leave undeclared data in ``data/`` that validation never looks at but a
    hand-made ZIP would carry. Degrades to nothing if the previous
    ``tables.csv`` is absent or unreadable — a corrupt file must never widen
    the deletion set.
    """
    tables_path = _metadata_path(target, "tables.csv")
    if not tables_path.exists():
        return []
    try:
        previous = read_sdp_csv(tables_path)
    except Exception:  # noqa: BLE001 - a corrupt file deletes nothing
        return []
    if "file_name" not in previous.columns:
        return []
    # Normalise (which rejects '..' and absolute paths) but do NOT force into
    # ``data/``: a previous write may legitimately have declared
    # ``exports/x.csv``. Relocating it would leave the real orphan behind and
    # delete an unrelated ``data/x.csv`` this write does not own.
    ids = previous["table_id"] if "table_id" in previous.columns else [""] * len(previous)
    return _named_paths(_ids_as_written(pd.Series(ids)), previous["file_name"])


def _opened_files(target: Path, names) -> set:
    """The files that the reader opens for ``names``, each with a path that has no ``..``."""
    opened = set()
    for name in names:
        for inner in (name, f"data/{name}"):
            if os.path.isfile(f"{target}/{inner}"):
                opened.add(target / os.path.normpath(inner).lstrip("/" + os.sep))
                break
    return opened


def _files_in_tables_text(target: Path, tables_path: Path, files: list) -> list:
    """Those of ``files`` that the text of a ``tables.csv`` names.

    Mirrors ``.ms_files_in_tables_text()``. A file counts where the reader opens it for a
    text between commas, quotes and line ends, or where its name is in the text: damage
    hides where a cell ends. A text with a NUL byte, or one that is not UTF-8, is in an
    encoding that is not known, and then each file whose name is not ASCII counts too.
    That can name a file that is not listed. The other answer deletes one that is.
    """
    raw = tables_path.read_bytes()
    for mark, encoding in ((b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be")):
        if raw.startswith(mark):
            raw = raw[2:].decode(encoding, "replace").encode("utf-8")
    try:
        raw.decode("utf-8")
        unknown = b"\0" in raw
    except UnicodeDecodeError:
        unknown = True
    raw = raw.replace(b"\0", b"")
    cells = {cell.strip() for cell in re.split(rb'[,"\r\n]', raw)} - {b""}
    opened = _opened_files(target, [cell.decode("utf-8", "surrogateescape") for cell in cells])
    text = raw.replace(b'""', b'"').replace(b"\\", b"/")

    def is_named(path: Path) -> bool:
        name = path.relative_to(target).as_posix()
        return (
            (unknown and not name.isascii())
            or name.removeprefix("data/").encode("utf-8", "surrogateescape") in text
            or any(_same_file(target, path, other) for other in opened)
        )

    return [path for path in files if is_named(path)]


def _hides_rows(raw: bytes) -> bool:
    """Whether a CSV has damage that pandas reads and metasalmon stops for.

    That is a NUL byte, or a value in quotes with a quote that is not written twice. Two
    rows can then become one, or a ``file_name`` names no file. Spaces and tabs after the
    quote that closes a value are no damage, because both readers trim them.
    """
    if b"\0" in raw:
        return True
    text = re.sub(r'"[ \t]+(?=[,\r\n]|$)', '"', raw.decode("utf-8-sig", "replace"))
    limit = csv.field_size_limit(2**31 - 1)
    try:
        for _ in csv.reader(io.StringIO(text, newline=""), strict=True, skipinitialspace=True):
            pass
    except csv.Error:
        return True
    finally:
        csv.field_size_limit(limit)
    return False


def _stop_pruning_unread_files(target: Path, given) -> None:
    """Stop ``prune=True`` where ``tables.csv`` on disk cannot be read.

    Mirrors the part of ``.ms_abort_pruning_unread_files()`` for a ``tables.csv`` that the
    reader stops for. Nobody has read the files that it lists, so the caller does not know
    that they go. ``given`` has the files of this call whose path the caller gave. A file
    at a path that the writer chose is lost too, because the caller did not ask for that
    file to be replaced.
    """
    tables_path = _metadata_path(target, "tables.csv")
    if not tables_path.is_file():
        return
    try:
        previous = read_sdp_csv(tables_path)
    except pd.errors.EmptyDataError:
        return
    except Exception:  # noqa: BLE001 - any damage hides what the file lists
        previous = None
    if previous is not None and _hides_rows(tables_path.read_bytes()):
        previous = None
    if previous is not None and ("file_name" in previous.columns or previous.empty):
        return
    not_lost = [target / name for name in given] + [target / "datapackage.json", target / PACKAGE_SENTINEL] + [
        folder / name
        for folder in (target, target / "metadata")
        for name in ("dataset.csv", "tables.csv", "column_dictionary.csv", "codes.csv")
    ]
    # Without the three CSVs the reader takes ``datapackage.json``, and has the rows of
    # the files that it lists with a name.
    needed = ("dataset.csv", "tables.csv", "column_dictionary.csv")
    if not all(_metadata_path(target, name).exists() for name in needed):
        descriptor = _load_descriptor(target / "datapackage.json")
        entries = descriptor.get("resources") if isinstance(descriptor, dict) else None
        # The reader keeps the later of two resources with one name.
        held = {
            str(entry["name"]): entry["path"]
            for entry in (entries if isinstance(entries, list) else [])
            if isinstance(entry, dict)
            and _has_value(entry.get("name"))
            and isinstance(entry.get("path"), str)
        }
        not_lost += _opened_files(target, held.values())
    files = [
        path
        for path in sorted(target.rglob("*"))
        if path.is_file() and not any(_same_file(target, path, other) for other in not_lost)
    ]
    lost = [path.relative_to(target).as_posix() for path in _files_in_tables_text(target, tables_path, files)]
    if lost:
        one = len(lost) == 1
        named = ", ".join(lost[:10]) + (f" and {len(lost) - 10} more" if len(lost) > 10 else "")
        # A name that is not UTF-8 would stop the print of the message.
        named = named.encode("utf-8", "backslashreplace").decode("utf-8")
        raise ValueError(
            f"prune=True would delete or replace {named}. tables.csv on disk can list "
            f"{'this file' if one else 'these files'}, and tables.csv cannot be read: it is not "
            "UTF-8, it is damaged, or it has no file_name column. To keep the rows, save "
            "tables.csv as UTF-8 or repair it, read the package again, and give those tables "
            f"to this call. If you do not want the rows, delete {'the file' if one else 'the files'}. "
            "No file was changed."
        )


def _read_name(target: Path, file_name) -> str:
    """The path inside the package that ``read_salmon_datapackage()`` opens for a ``file_name``.

    Mirrors ``.ms_read_path()``. It is the text as it is where something is there, or where
    the text starts with ``data/``. Else it is the file of that name in ``data/``.
    """
    if os.path.exists(f"{target}/{file_name}") or str(file_name).startswith("data/"):
        return str(file_name)
    return f"data/{file_name}"


def _rows_as_read(target: Path, table_ids, file_names) -> list:
    """What ``read_salmon_datapackage()`` does with each row of the table metadata.

    Mirrors ``.ms_rows_as_read()`` (hub item B-585, the other half of B-542). The reader
    and the writer ask this one rule.

    * ``"no file"``: the row names no file.
    * ``"no id"``: the row has no id, so its file is not read.
    * ``"missing"``: the path that the reader opens is no file. On Linux and macOS
      ``data\\b.csv`` is no file in ``data/``.
    * ``"replaced"``: the file is read, and a later row with the same id replaces its
      rows, because ``resources`` has one table for each id.
    * ``"held"``: the file is read, and the reader holds its rows.
    """
    reading = []
    for table_id, file_name in zip(table_ids, file_names):
        if not _has_value(file_name):
            reading.append("no file")
        elif not _has_value(table_id):
            reading.append("no id")
        elif not os.path.isfile(f"{target}/{_read_name(target, file_name)}"):
            reading.append("missing")
        else:
            reading.append("held")
    last: Dict[str, int] = {}
    for row, (table_id, how) in enumerate(zip(table_ids, reading)):
        if how == "held":
            if str(table_id) in last:
                reading[last[str(table_id)]] = "replaced"
            last[str(table_id)] = row
    return reading


def _descriptor_tables(target: Path) -> list:
    """The name and the path of each data resource in ``datapackage.json``, as they are there.

    Nothing where the file is not there or cannot be read: a reader has no table then
    either, and a broken file must not stop the rewrite that repairs it.
    """
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        descriptor = _load_descriptor(target / "datapackage.json")
    entries = descriptor.get("resources") if isinstance(descriptor, dict) else None
    if isinstance(entries, dict):
        entries = list(entries.values())
    return [
        (entry.get("name") if isinstance(entry.get("name"), _JSON_SCALAR) else None, entry["path"])
        for entry in (entries if isinstance(entries, list) else [])
        if isinstance(entry, dict)
        and isinstance(entry.get("path"), str)
        and not entry["path"].startswith("metadata/")
    ]


def _is_held(target: Path, file: Path, held) -> bool:
    """Whether ``file`` is one of ``held``, by its path or by where the path leads."""
    return any(_same_file(target, file, other) for other in held) or os.path.realpath(file) in {
        os.path.realpath(other) for other in held
    }


def _reader_files(target: Path) -> dict:
    """What ``read_salmon_datapackage()`` does with the data files of the package on disk.

    Mirrors ``.ms_reader_files()`` and ``.ms_unread_files()``. A caller cannot know of a
    file that the reader did not give, so a rewrite does not delete one (hub item B-585).

    * ``source``: the file that the reader takes the tables from, ``tables.csv`` or
      ``datapackage.json``. It takes the second where one of the three metadata CSVs is
      missing.
    * ``held``: the files whose rows the reader holds.
    * ``unread``: the files on disk that are listed and not held, each with the file that
      lists it and with the reason. That is ``"no id"``, ``"missing"`` or ``"replaced"``
      as :func:`_rows_as_read` has them, or ``"not asked"`` for a row with an id in a
      ``tables.csv`` that the reader does not ask, because it takes ``datapackage.json``.
    """
    tables = []
    tables_path = _metadata_path(target, "tables.csv")
    if tables_path.is_file():
        try:
            # ``_previous_tables()`` has read the file for this call, and has said what
            # there is to say about it.
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                previous = read_sdp_csv(tables_path)
        except Exception:  # noqa: BLE001 - as there: a file that cannot be read lists nothing
            previous = pd.DataFrame()
        if "file_name" in previous.columns:
            ids = previous["table_id"] if "table_id" in previous.columns else [None] * len(previous)
            tables = list(zip(ids, previous["file_name"]))
    needed = ("dataset.csv", "tables.csv", "column_dictionary.csv")
    from_descriptor = (
        not all(_metadata_path(target, name).exists() for name in needed)
        and (target / "datapackage.json").is_file()
    )

    def rows_of(rows):
        """Each row with what the reader does with it, the file that it lists and the one opened."""
        ids, names = [one for one, _ in rows], [name for _, name in rows]
        every = _named_paths(ids, names)
        out = []
        for table_id, name, how in zip(ids, names, _rows_as_read(target, ids, names)):
            named = _named_paths([table_id], [name])
            listed = _listed_file(target, named[0][1], every) if named else None
            opened = None
            if how == "held":
                opened = target / os.path.normpath(_read_name(target, name)).lstrip("/" + os.sep)
            out.append((how, listed, opened))
        return out

    asked = rows_of(_descriptor_tables(target) if from_descriptor else tables)
    held = [opened for how, _, opened in asked if how == "held"]
    source = "datapackage.json" if from_descriptor else "tables.csv"
    listed = [(file, source, how) for how, file, _ in asked]
    if from_descriptor:
        listed += [
            (file, "tables.csv", "no id" if how == "no id" else "not asked")
            for how, file, _ in rows_of(tables)
        ]
    unread: list = []
    for file, lists, how in listed:
        if (
            file is not None
            and file.is_file()
            and not _is_held(target, file, held)
            and not any(lists == other and _same_file(target, file, path) for path, other, _ in unread)
        ):
            unread.append((file, lists, how))
    return {"source": source, "held": held, "unread": unread}


def _stop_pruning_files_not_read(target: Path, given, chosen) -> None:
    """Stop ``prune=True`` before it deletes a data file that the reader did not read.

    Mirrors ``.ms_abort_pruning_unread_files()`` (hub item B-585). ``prune=True`` deletes
    each file that the call does not write. A caller cannot know of a file that
    ``read_salmon_datapackage()`` did not give: one that a row with no ``table_id`` lists,
    or a resource with no ``name``, or a row with a ``file_name`` at which the reader
    finds no file. A row with an id in a ``tables.csv`` that the reader does not ask does
    not stop the call, and a file whose rows a later row with the same id replaced does
    not: that option deletes what the call does not write.

    ``given`` has the files of this call whose path the caller gave, which are not lost.
    ``chosen`` has its other files, at the paths that the writer chose: the caller did not
    ask for such a file to be replaced. The message names one file that lists them and one
    reason, and a second stop names what is left.
    """
    files = _reader_files(target)
    stops = [
        (path, lists, how)
        for path, lists, how in files["unread"]
        if (how == "no id" or (how == "missing" and lists == files["source"]))
        and not any(_same_file(target, path, target / name) for name in given)
    ]
    if not stops:
        return
    _, lists, how = stops[0]
    lost = [path for path, other, why in stops if (other, why) == (lists, how)]
    named = ", ".join(path.relative_to(target).as_posix() for path in lost)
    replaced = any(_same_file(target, path, target / name) for path in lost for name in chosen)
    loss = "delete or replace" if replaced else "delete"
    count = f"{len(lost)} data file{'' if len(lost) == 1 else 's'}"
    in_json = lists == "datapackage.json"
    where, entry, field = (
        ("datapackage.json", "resource", "path") if in_json else ("tables.csv", "row", "file_name")
    )
    not_wanted = (
        f"If you do not want the rows, delete the {entry} from {where}, or delete the file. "
        "No file was changed."
    )
    if how == "missing":
        raise ValueError(
            f"prune=True would {loss} {count} that {where}{'' if in_json else ' on disk'} lists "
            f"with a {field} at which read_salmon_datapackage() finds no file: {named}. So this "
            f"call does not have its rows. To keep the rows, write the {field} in {where} as "
            "the path of the file, with a slash after each folder, then read the package "
            f"again. {not_wanted}"
        )
    if in_json:
        raise ValueError(
            f"prune=True would {loss} {count} that datapackage.json lists in a resource with no "
            f"name: {named}. read_salmon_datapackage() does not read such a file, so this call "
            "does not have its rows. To keep the rows, give the resource a name in "
            f"datapackage.json, then read the package again. {not_wanted}"
        )
    if files["source"] == "datapackage.json":
        raise ValueError(
            f"prune=True would {loss} {count} that tables.csv on disk lists in a row with no "
            f"table_id: {named}. read_salmon_datapackage() takes the tables of this package "
            "from datapackage.json, because a metadata CSV is missing. So it does not read "
            "tables.csv, and this call does not have the rows of such a file. To keep the "
            "rows, list the file in datapackage.json as a resource with a name, then read the "
            f"package again. {not_wanted}"
        )
    raise ValueError(
        f"prune=True would {loss} {count} that tables.csv on disk lists in a row with no "
        f"table_id: {named}. read_salmon_datapackage() does not read such a file, so this "
        "call does not have its rows. To keep the rows, give the row a table_id in tables.csv, "
        f"then read the package again. {not_wanted}"
    )


def _ids_as_written(table_ids: pd.Series) -> list:
    """The ids as a reader of their CSV gives them; a missing id is an empty cell.

    Mirrors ``.ms_ids_as_written()``.
    """
    written = _metadata_as_written(table_ids.to_frame("table_id"))["table_id"]
    return [_trimmed_id(table_id) if _has_value(table_id) else "" for table_id in written]


# What the writer and the reader say of rows that release 0.6.3 can have left.
_LOST_FILE = (
    "metasalmon and metasalmonpy 0.6.3 and the releases before them left a package like "
    "this after they lost a data file: two tables had one id, and the file of one of them "
    "is gone. Compare the package with a backup before you delete a row."
)
# Equal rows are left by that loss too, where the copied row had only another
# ``file_name``. Nothing in the package tells the two apart.
_LOST_FILE_OR_COPIES = (
    "metasalmon or metasalmonpy 0.6.3, or an earlier release, can leave equal rows like "
    "these after it lost a data file, so compare the package with a backup before you "
    "delete a row."
)


def _rows_of_one_id(rows: pd.DataFrame, files) -> tuple[str, list]:
    """What the rows of the table metadata with one ``table_id`` are to each other.

    Mirrors ``.ms_rows_of_one_id()`` (hub item B-539). The writer and the reader ask this
    one rule, so that they do not give opposite advice for one package. ``files`` has the
    file that each row names, in one spelling for one file, or ``None``.

    * ``"files"``: the rows name two files or more, so the data of a row is left out, or
      would be lost.
    * ``"unnamed"``: the rows name one file at most, and a row names none.
    * ``"copies"``: the rows name one file, and are equal in every other column.
    * ``"differ"``: the rows name one file, and differ in the columns of the second value.
      So they are the rows of two tables, and none is to be deleted on that.
    """
    if len({file for file in files if file is not None}) > 1:
        return "files", []
    if None in files:
        return "unnamed", []
    # A missing value and an empty text are one empty cell in ``tables.csv``.
    cells = _metadata_as_written(rows.drop(columns=["table_id", "file_name"]))
    differ = [
        column for column in cells
        if len({str(value) if _has_value(value) else "" for value in cells[column]}) > 1
    ]
    return ("differ" if differ else "copies"), differ


def _in_a_list(names) -> str:
    names = [str(name) for name in names]
    return " and ".join([", ".join(names[:-1]), names[-1]] if len(names) > 1 else names)


def _refuse_repeated_table_ids(table_meta: pd.DataFrame, resources) -> None:
    """Stop where a table that has data has more than one row in ``table_meta``.

    One table of data cannot go to two rows: the rows of one data file replaced those of
    the other (hub item B-539). The ids are compared as the file has them, because ``a``
    and ``a `` are one id to a reader.
    """
    ids = _ids_as_written(table_meta["table_id"])
    with_data = [
        table_id for table_id, has in zip(ids, table_meta["table_id"].isin(list(resources)))
        if has and ids.count(table_id) > 1
    ]
    if not with_data:
        return
    repeated = with_data[0]
    rows = table_meta[[table_id == repeated for table_id in ids]].reset_index(drop=True)
    # As the row gives it, and not the place in ``data/`` that the writer gives to it:
    # ``a.csv`` and ``data/a.csv`` are two files, and both can be there.
    files = [
        PurePosixPath(str(name).replace("\\", "/").strip()).as_posix()
        if _has_value(name) and str(name).strip() else None
        for name in rows["file_name"]
    ]
    # Each file once, as its first row spells it.
    spelled: Dict[object, str] = {}
    for file, name in zip(files, rows["file_name"]):
        spelled.setdefault(file, "(no file_name)" if file is None else str(name))
    kind, differ = _rows_of_one_id(rows, files)
    first = next(iter(spelled.values()))
    where = "Where the rows come from metadata/tables.csv, "
    if kind == "copies":
        advice = (
            f". These rows all name one file, {first}, and they are equal in every other "
            f"column, so they are copies of one row. {_LOST_FILE_OR_COPIES} Keep one of "
            f"these rows, and delete the rest. {where}delete them there, then read the "
            "package again."
        )
    elif kind == "differ":
        advice = (
            f". These rows all name one file, {first}, and they differ in "
            f"{_in_a_list(differ)}, so they are not copies of one row. {_LOST_FILE} Then "
            f"keep one row for {first}, and give each other table a table_id and a "
            f"file_name of its own. {where}change it there, then read the package again."
        )
    else:
        advice = (
            (", so the data of one row would be lost." if kind == "files" else ".")
            + f" The file_name of these rows: {_in_a_list(spelled.values())}. Give each row "
            f"its own table_id. {where}change it there, then read the package again."
        )
    raise ValueError(
        f"table_meta has {len(rows)} rows with the table_id {repeated!r}, and resources has "
        f"data for that id. One id is one table with one file{advice} No file was changed."
    )


def _warn_repeated_table_ids(table_meta: pd.DataFrame, read_from, read_file, source: str) -> None:
    """Say which rows of the table metadata the ``resources`` do not hold.

    Mirrors ``.ms_warn_repeated_table_ids()`` (hub item B-539). ``resources`` has one
    table for each id, so of two rows with one ``table_id`` the file of the later row
    replaces that of the earlier one. ``read_from`` is the ``file_name`` of each row whose
    file was read, and ``read_file`` is that file as it is on disk.
    """
    ids = [str(value) if _has_value(value) else None for value in table_meta["table_id"]]
    for repeated in dict.fromkeys(one for row, one in enumerate(ids) if one in ids[:row]):
        if repeated is None:
            continue
        at = [row for row, table_id in enumerate(ids) if table_id == repeated]
        # Each file once, as its first row names it.
        names: Dict[str, str] = {}
        held = None
        for row in at:
            if read_file[row] is not None:
                names.setdefault(read_file[row], read_from[row])
                held = read_file[row]
        kind, differ = _rows_of_one_id(table_meta.iloc[at], [read_file[row] for row in at])
        if held is None:
            said = "No file of these rows was read."
        else:
            # The row that was read last, which can spell the file in another way.
            held_name = next(read_from[row] for row in reversed(at) if read_file[row] == held)
            left_out = [name for file, name in names.items() if file != held]
            said = f"The resource {repeated!r} holds the rows of {held_name}" + (
                f", and not those of {_in_a_list(left_out)}." if left_out else "."
            )
        if kind == "copies":
            said += (
                " All of these rows name that file, and they are equal in every other "
                f"column, so they are copies of one row. {_LOST_FILE_OR_COPIES} Keep one of "
                f"them in {source}, and delete the rest."
            )
        elif kind == "differ":
            said += (
                " All of these rows name that file, and they differ in "
                f"{_in_a_list(differ)}, so they are not copies of one row. {_LOST_FILE} Then "
                f"keep one row for {held_name} in {source}, give each other table a table_id "
                "and a file_name of its own, and read the package again."
            )
        else:
            said += (
                f" Give each row its own table_id in {source}, then read the package again."
            )
        warnings.warn(
            f"{source} has {len(at)} rows with the table_id {repeated!r}, and resources has "
            f"one table for each id. {said}",
            UserWarning,
            stacklevel=3,
        )


def _listed_file(target: Path, name: str, on_disk) -> Path:
    """Where the file of a listed path is.

    Mirrors ``.ms_listed_file()``. ``on_disk`` has the paths in ``tables.csv`` on
    disk. The reader also looks for ``sites.csv`` at ``data/sites.csv``, so a path
    with no file stands for the one there, unless ``tables.csv`` lists that one
    itself.
    """
    in_data = target / "data" / name
    if (target / name).is_file() or any(
        _same_file(target, target / listed, in_data) for _, listed in on_disk
    ):
        return target / name
    return in_data


def _other_owners(target: Path, table_ids, file_names, row: int, on_disk, file: Path):
    """The other tables of the call that have ``file`` in ``tables.csv`` on disk.

    Mirrors ``.ms_other_owners()``. The first list has the ids of those that stay
    there in this call, and the second of those that left it.
    """
    owners = {
        table_id for table_id, name in on_disk
        if _same_file(target, _listed_file(target, name, on_disk), file)
    }
    stay, left = [], []
    for other, table_id in enumerate(table_ids):
        if table_id == table_ids[row] or table_id not in owners:
            continue
        now = _named_paths([table_id], [file_names.iloc[other]])
        stays = not now or _same_file(target, _listed_file(target, now[0][1], on_disk), file)
        (stay if stays else left).append(table_id)
    return stay, left


def _kept_file(target: Path, table_ids, file_names, row: int, on_disk):
    """The ``file_name`` of a table that is listed and the call has no data for.

    Mirrors ``.ms_kept_file()``. The writer has nothing to put at another path, and
    the file there can hold the rows of another table. So it stops where the path is
    not that of the table's own file, which is one that no other table has too.
    """

    def others(file):
        return _other_owners(target, table_ids, file_names, row, on_disk, file)

    def shown(path):
        return path.relative_to(target).as_posix()

    given, table_id = file_names.iloc[row], table_ids[row]
    listed = [_listed_file(target, name, on_disk) for at, name in on_disk if at == table_id]
    here = [file for file in listed if file.is_file()]
    own = [file for file in here if not others(file)[0]]
    if not _has_value(given) or not str(given).strip():
        return shown((own + here)[0]) if here else given
    named = _named_paths([table_id], [given])
    file = _listed_file(target, named[0][1], on_disk) if named else None
    if own and not (file and any(_same_file(target, file, path) for path in own)):
        raise ValueError(
            f"This call has no data for table {table_id!r}, so its file_name cannot "
            f"change from {shown(own[0])} to {given}. Give the data of the table too, "
            "or leave its file_name as it is. No file was changed."
        )
    if file is None or not file.is_file():
        return given
    stay, left = others(file)
    if not own and not stay and left:
        raise ValueError(
            f"This call has no data for table {table_id!r}, and its file_name, "
            f"{shown(file)}, has the data of table {left[0]!r}. Give the data of table "
            f"{table_id!r} too, or another file_name, or take it out of table_meta. "
            "No file was changed."
        )
    # As ``tables.csv`` on disk spells it: no file gets another name here.
    return shown(next((path for path in here if _same_file(target, path, file)), file))


def _named_paths(table_ids, file_names) -> list[tuple]:
    """The ids with their paths in one form, without the blank and refused paths.

    Mirrors ``.ms_named_paths()``. A path that is refused says nothing about the
    others.
    """
    named = []
    for table_id, value in zip(table_ids, file_names):
        if not _has_value(value):
            continue
        path = str(value).replace("\\", "/").strip()
        if re.match(r"^(?:[A-Za-z]:)?/", path) or ".." in path.split("/"):
            continue
        if path.split("/")[-1] in ("", "."):
            continue
        named.append((table_id, path))
    return named


def _package_managed_paths(target: Path, data_file_names) -> list[Path]:
    """Every path this call is authoritative for, written or not.

    Mirrors ``.ms_package_managed_paths()``. Anything absent from this list
    survives a rewrite. Deliberately NOT the KNB artifact inventory: that
    helper answers "what gets published" and aborts when a reviewed sidecar is
    absent; this one answers "what this call owns", and must degrade rather
    than abort.
    """
    managed = [target / "datapackage.json", target / PACKAGE_SENTINEL]
    for name in METADATA_CSV_NAMES:
        managed.append(target / "metadata" / name)
        # Legacy root-level shadows, which ``_metadata_path()`` still accepts.
        managed.append(target / name)
    seen = set()
    for name in list(data_file_names) + _previous_declared_data_paths(target):
        text = str(name).strip()
        if text and text not in seen:
            seen.add(text)
            managed.append(target / text)
    unique: list[Path] = []
    for candidate in managed:
        if candidate not in unique:
            unique.append(candidate)
    return unique


def _check_package_write_dir(
    target: Path,
    overwrite: bool,
    prune: bool = False,
) -> None:
    """Non-destructive preflight for a package write.

    Creates a missing directory and refuses the calls that must not proceed
    (missing ``overwrite``, ``prune`` without ``overwrite``, a non-metasalmonpy
    target). Deliberately performs **no deletion** — that is
    ``_commit_package_write()``'s job, and only after the entire write set has
    been rendered to bytes.

    Keeping deletion out of this function is the fix for hub backlog #96's
    ordering half. Its predecessor, ``_prepare_package_dir()``, unlinked the
    managed paths here — before the resource rendering, the schema load, the
    descriptor build and every metadata write — so any exception in that window
    destroyed the caller's package.
    """
    if prune and not overwrite:
        raise ValueError("prune=True requires overwrite=True.")
    if not target.exists():
        target.mkdir(parents=True, exist_ok=True)
        return
    if not list(target.iterdir()):
        return
    if not overwrite:
        raise FileExistsError(
            f"Directory {target} already exists. Set overwrite=True to replace."
        )
    if not _is_owned_package_dir(target):
        raise ValueError(
            f"Refusing to overwrite non-metasalmonpy directory {target}. "
            "Use a new or empty directory, or clean it manually."
        )


def _recorded_decisions(suggestions_path: Path) -> Optional[List[str]]:
    """The review decisions in a ``semantic_suggestions.csv``, or ``None`` where it can hide one.

    Mirrors ``.ms_recorded_decisions()``. ``create_sdp()`` writes the file with no column
    ``decision``, and the review adds it. So the header must prove that a file has no
    decision. ``not_selected`` marks a row beside the one that was accepted, so it is no
    decision of its own.
    """
    try:
        data = suggestions_path.read_bytes()
    except OSError:
        return None
    lines = [line for line in re.split(rb"[\r\n]+", data) if line.strip(b"\xef\xbb\xbf \t")]
    if not lines:
        return []
    if b"decision" not in lines[0].replace(b"\0", b"").lower():
        # The first line is a proof only where it is the header of a shortlist, with the
        # column ``iri``. Another line can be a title above the header, the first part of
        # a header that goes over two lines, or a header in another form.
        first = lines[0].removeprefix(b"\xef\xbb\xbf")
        cells = [cell.strip(b' \t"') for cell in first.split(b",")]
        if b"iri" in cells and first.count(b'"') % 2 == 0:
            return []
    try:
        # A byte that is not UTF-8, or a row with more cells than the header, is no
        # reason to delete a decision without a word.
        rows = read_sdp_csv(suggestions_path, utf8_columns=(), **EXTRA_CELLS_LEFT_OUT)
    except Exception:
        return None
    decisions = [] if "decision" not in rows.columns else [
        value
        for value in rows["decision"].map(
            lambda entry: "" if pd.isna(entry) else str(entry).strip()
        )
        if value and value != "not_selected"
    ]
    if decisions:
        return decisions
    # Two things hide a decision, and pandas warns of neither. Another program can write
    # the header in another way, such as with semicolons, as ``Decision`` or with the name
    # twice. And a row with too few or too many cells can have it in another column.
    cells = _csv_rows(suggestions_path)
    names = [name.strip() for name in cells[0] if "decision" in name.lower()] if cells else []
    known = names == ["llm_decision"] or (
        names.count("decision") == 1
        and set(names) <= {"decision", "decision_reason", "llm_decision"}
    )
    whole = len({len(row) for row in cells}) == 1 and (len(cells) > 1 or len(lines) == 1)
    return [] if known and whole and b"\0" not in lines[0] else None


def _install_suggestions(path: Path, suggestions: Optional[bytes]) -> bool:
    """Put the shortlist of this call in the place of the last one.

    Mirrors ``.ms_install_suggestions()`` (issue #166). ``suggestions`` is ``None`` where
    this call has no shortlist, and then an old one goes, because it is out of date. A
    file with review decisions is the work of a person, so it stays, or a copy of it does
    where a new one takes its name. A file that cannot be read can hold decisions too.
    The answer is whether the package has a ``semantic_suggestions.csv`` now.
    """
    decisions = _recorded_decisions(path) if path.is_file() else []
    if decisions == []:
        if suggestions is not None:
            atomic_write(suggestions, path)
        elif path.exists() or path.is_symlink():
            path.unlink()
        return suggestions is not None

    holds = (
        "could not be read in full and can hold review decisions" if decisions is None
        else f"records {len(decisions)} review decision{'' if len(decisions) == 1 else 's'}"
    )
    if suggestions is None:
        again = (
            "The new metadata does not have the decisions: review_semantics(pkg_path, "
            "include_filled=True) shows them, and apply_sdp_semantics() writes them again. "
        )
        said = (
            f"semantic_suggestions.csv {holds}, so it stays in the package. This call made "
            f"no new suggestions, and the file is from before it. {again if decisions else ''}"
            "Delete the file if you do not need it."
        )
    else:
        names = ["semantic_suggestions-reviewed.csv"]
        while os.path.lexists(path.with_name(names[-1])):
            names.append(f"semantic_suggestions-reviewed-{len(names) + 1}.csv")
        # The copy first: where it cannot be written, the old file is still there.
        atomic_write(path.read_bytes(), path.with_name(names[-1]))
        atomic_write(suggestions, path)
        said = (
            f"The semantic_suggestions.csv of before this call {holds}. It is now "
            f"{names[-1]}, and semantic_suggestions.csv has the new suggestions. The new "
            "metadata does not have the decisions: record them again where they still hold."
        )
    # 4: this function, create_sdp() and the LLM deprecation scope around it.
    warnings.warn(said, UserWarning, stacklevel=4)
    return True


def _warn_pruning_recorded_decisions(target: Path, writes) -> None:
    """Say what ``prune=True`` is about to destroy, when it is a review record.

    ``prune=True`` deletes everything that this call does not write, and
    ``semantic_suggestions.csv`` is not among the files a rewrite produces
    unless semantics were seeded again. When it holds recorded review decisions,
    that wipe destroys the audit trail this package exists to keep -- silently,
    and after the point where anything could be recovered. It is not an error (a
    caller may genuinely want a clean rebuild), but it must never be invisible.

    Retires when the write path preserves ``semantic_suggestions.csv`` and a
    ``review/`` record across a prune, at which point there is nothing left to
    warn about.
    """
    # A semantic review session under ``review/`` is a record too (hub item
    # B-327, mirroring metasalmon's B-326): the packet, the harness's answers
    # and the ingested assessments. ``prune=True`` would delete it just as
    # silently. It is asked first and on its own, because it does not depend
    # on the shortlist file: a packet that held only blank slots with no
    # candidates leaves a record and no ``semantic_suggestions.csv``, and the
    # return for a missing shortlist used to come first, so a prune deleted
    # that record without a word (hub item B-425, the mirror of B-424).
    review_record = target / "review" / "semantic-llm-assessments.csv"
    has_review_record = review_record.is_file()
    suggestions_path = target / "semantic_suggestions.csv"
    decisions = []
    if suggestions_path.is_file() and suggestions_path not in writes:
        decisions = _recorded_decisions(suggestions_path)
    saved = sorted(
        path.name for path in target.glob("semantic_suggestions-reviewed*.csv")
        if path.is_file() and path not in writes
    )
    if decisions == [] and not saved and not has_review_record:
        return
    parts = []
    if decisions:
        plural = "" if len(decisions) == 1 else "s"
        parts.append(
            "prune=True is about to delete semantic_suggestions.csv, which records "
            f"{len(decisions)} review decision{plural}."
        )
    elif decisions is None:
        parts.append(
            "prune=True is about to delete semantic_suggestions.csv, which could not be "
            "read in full and can hold review decisions."
        )
    parts += [
        f"prune=True is about to delete {name}, saved by an earlier call because of its "
        "review decisions." for name in saved
    ]
    if has_review_record:
        parts.append(
            "prune=True is about to delete review/, which holds an ingested "
            "semantic review record."
        )
    parts.append(
        "Copy it first if you want to keep the record of what was accepted and why."
    )
    warnings.warn(" ".join(parts), UserWarning, stacklevel=2)


def _commit_package_write(
    target: Path,
    writes: "Mapping[Path, bytes]",
    managed_paths=None,
    keep=(),
    prune: bool = False,
) -> Path:
    """The single destructive step of a package write.

    Mirrors ``.ms_commit_package_write()``. ``writes`` is the complete,
    already-rendered write set (bytes keyed by absolute target path), so
    nothing user-input-dependent can abort past this point.

    Non-prune: install through ``sdp_methods._atomic_write_set()`` — every
    replacement is fully staged as a same-directory sibling before any current
    file moves, each replaced file is renamed aside first, and a failure
    mid-install restores the originals — then unlink the managed paths this
    call did not rewrite (orphaned data resources, legacy root-level metadata
    shadows, a stale ``codes.csv``). An abort anywhere leaves the previous
    package intact.

    ``_atomic_write_set()`` is reused rather than reimplemented here for the
    same reason R reuses ``.ms_sdp_extension_atomic_write_set()``: it already
    carries the staged-sibling install, the symlink and directory-at-path
    refusals, the umask-default mode restore (``atomic_io.apply_default_file_mode``,
    PARITY.md row 24) and the backup-detach rollback fix. A second transactional
    writer would be a second thing to keep hardened, and the two would drift.

    Prune: ``_replace_dir_entries()``, which has the same guarantee.
    """
    managed_paths = list(managed_paths or [])
    # Containment before anything destructive: refuse to delete or replace
    # through a symbolic link.
    _assert_managed_paths_contained(target, managed_paths)

    if prune:
        _warn_pruning_recorded_decisions(target, writes)
        return _replace_dir_entries(target, writes)

    _install(target, writes)
    left = []
    for candidate in managed_paths:
        if candidate in writes:
            continue
        # A table that was at ``data/a.csv`` and is now written to
        # ``data/A.csv`` is not stale where the file system takes the two
        # for one file.
        if candidate.exists() and any(
            _same_file(target, path, candidate) for path in [*writes, *keep]
        ):
            continue
        # No recursive removal: if a managed path ever resolves to a
        # directory this is a no-op rather than a recursive wipe.
        if candidate.is_symlink() or (candidate.exists() and candidate.is_file()):
            try:
                candidate.unlink()
            except OSError:
                left.append(candidate.relative_to(target).as_posix())
    if left:
        warnings.warn(
            f"The package is written, but {'this old file' if len(left) == 1 else 'these old files'} "
            f"could not be removed: {', '.join(left)}.",
            UserWarning,
            stacklevel=3,
        )

    return target


def _install(root: Path, writes: "Mapping[Path, bytes]") -> None:
    # ``metadata/`` and ``data/`` unconditionally, matching what the writer
    # body created before this step existed: a package with every resource
    # skipped still gets an empty ``data/``.
    for directory in [root / "metadata", root / "data"] + [
        path.parent for path in writes
    ]:
        directory.mkdir(parents=True, exist_ok=True)

    _atomic_write_set({str(path): payload for path, payload in writes.items()})


def _replace_dir_entries(target: Path, writes: "Mapping[Path, bytes]") -> Path:
    """Put ``writes`` in the place of everything in the folder ``target``.

    Mirrors ``.ms_replace_dir_entries()`` (hub item B-496). The new package is first
    written to a folder of its own, where a full disk, or a path that this disk
    cannot hold, changes nothing. Then each old entry moves out, and each new one
    moves in. Those are renames, and a failure moves them all back. Nothing is
    deleted before the new package is in place.
    """

    def move(entry: str, source: Path, to: Path) -> None:
        try:
            _move_entry(entry, source, to)
        except OSError as error:
            # An old entry that another program has deleted since is no failure.
            if source != target or entry in os.listdir(source):
                raise SdpExtensionError(
                    f"Could not move {entry}, so prune=True deleted nothing: {error}. Close "
                    "the programs that use it and make sure that you can change it, or write "
                    "the package to a new folder."
                ) from error

    @contextlib.contextmanager
    def staging():
        try:
            yield
        except (OSError, SdpExtensionError) as error:
            raise SdpExtensionError(
                f"The new files could not be written, so prune=True deleted nothing: {error}"
            ) from error

    names = {path.relative_to(target): data for path, data in writes.items()}
    # The working folder of Python can be in the package, and then it moves too.
    target = target.resolve()
    before = os.listdir(target)
    with staging():
        work = Path(tempfile.mkdtemp(prefix=".sdp-prune-", dir=target))
    new, old = work / "new", work / "old"
    staged: list[str] = []
    done = False
    try:
        with staging():
            new.mkdir()
            old.mkdir()
            _install(new, {new / name: data for name, data in names.items()})
        staged = os.listdir(new)
        for entry in before:
            move(entry, target, old)
        for entry in staged:
            move(entry, new, target)
        done = True
    finally:
        if not done and old.is_dir():
            # The new entries first, because the old ones have the same names.
            for entry in set(staged) - set(os.listdir(new)):
                with contextlib.suppress(OSError):
                    _move_entry(entry, target, new)
            for entry in os.listdir(old):
                with contextlib.suppress(OSError):
                    _move_entry(entry, old, target)
        if done or not old.is_dir() or not os.listdir(old):
            _delete_folder(work)
            if work.exists():
                warnings.warn(
                    f"Could not delete the folder {work}. The package does not need it.",
                    UserWarning,
                    stacklevel=4,
                )
        else:
            warnings.warn(
                "Not every file of the old package could be moved back. The others are in "
                f"{old}.",
                UserWarning,
                stacklevel=4,
            )
    return target


def _move_entry(entry: str, source: Path, to: Path) -> None:
    os.replace(source / entry, to / entry)


def _delete_folder(folder: Path) -> None:
    """Delete ``folder`` with everything in it, read-only folders too.

    Mirrors ``.ms_delete_folder()``. What a link points to can be outside the
    package, so its mode stays.
    """
    shutil.rmtree(folder, ignore_errors=True)
    if not folder.exists():
        return
    for parent, folders, files in os.walk(folder):
        # A file that is read-only stops the deletion on Windows only. Elsewhere its
        # mode can belong to a hard link outside the package.
        for name in folders + (files if os.name == "nt" else []):
            path = os.path.join(parent, name)
            if not os.path.islink(path):
                with contextlib.suppress(OSError):
                    os.chmod(path, stat.S_IRWXU)
    shutil.rmtree(folder, ignore_errors=True)


def _spell_folders(target: Path, file_names, on_disk: bool = True) -> list[str]:
    """``file_names`` with the name that each folder has on disk.

    Mirrors ``.ms_spell_folders()`` (hub item B-496). A folder that is not there yet
    gets the name it has in an earlier one of ``file_names``. This matters only where
    the file system takes the two names for one folder: with another name in
    ``tables.csv``, a copy of the package cannot be read on Linux. ``data`` stays,
    because the writer and the readers use that name.
    """
    seen: list[str] = []
    spelled = []
    for file_name in file_names:
        parts = file_name.split("/")
        for end, part in enumerate(parts[:-1]):
            folder = "/".join(parts[: end + 1])
            if part in ("", ".") or PurePosixPath(folder).as_posix() == "data":
                continue
            parent = target.joinpath(*parts[:end])
            there = os.listdir(parent) if on_disk and parent.is_dir() else []
            if part in there:
                continue
            known = ["/".join([*parts[:end], name]) for name in there] + seen
            match = next(
                (name for name in known if _same_file(target, target / name, target / folder)),
                None,
            )
            if match is None:
                seen.append(folder)
            else:
                parts[end] = match.split("/")[-1]
        spelled.append("/".join(parts))
    return spelled


def _same_file(target: Path, first: Path, second: Path) -> bool:
    """Whether two paths inside the package at ``target`` name one file.

    Mirrors ``.ms_same_file()``. macOS and Windows ignore case by default, so
    ``data/A.csv`` is ``data/a.csv`` there, and macOS also ignores how an accent
    is stored. Only the file system knows, so two paths that differ in nothing
    else are tried in a temporary folder, and not with ``os.path.samefile()``:
    some mounts give the two spellings two inode numbers. If that fails, the
    answer is True, so that nothing is lost on a guess.
    """
    if first == second:
        return True

    def folded(path: Path) -> str:
        return unicodedata.normalize("NFC", str(path)).casefold()

    if folded(first) != folded(second):
        return False
    try:
        with tempfile.TemporaryDirectory(prefix=".sdp-same-file-", dir=target) as probe:
            tried = Path(probe) / first.relative_to(target)
            tried.parent.mkdir(parents=True, exist_ok=True)
            tried.touch()
            return (Path(probe) / second.relative_to(target)).exists()
    except OSError:
        return True


def _would_replace(path: Path, data: bytes) -> bool:
    return path.is_file() and not (
        path.stat().st_size == len(data) and path.read_bytes() == data
    )


def _trimmed_id(value):
    """An id as a reader of its CSV gives it; anything but text is left alone."""
    return value.strip(READR_TRIM_CHARS) if isinstance(value, str) else value


def _force_data_path(file_name, resource_name: str, format: str) -> str:
    if not _has_value(file_name):
        file_name = f"data/{resource_name}.{format}"
    normalized = re.sub(r"^(?:\./)+", "", str(file_name).replace("\\", "/").strip())
    if re.match(r"^(?:[A-Za-z]:)?/", normalized):
        raise ValueError("Resource file_name must be a relative package path.")
    if ".." in normalized.split("/"):
        raise ValueError("Resource file_name must not contain '..' path segments.")
    if normalized.split("/")[-1] in ("", "."):
        raise ValueError("Resource file_name must name a file.")
    if normalized.startswith("data/"):
        return normalized
    return f"data/{Path(normalized).name}"


def _is_semantic_code_candidate(column_name: str, series: pd.Series) -> bool:
    if not (
        pd.api.types.is_object_dtype(series)
        or pd.api.types.is_string_dtype(series)
        or isinstance(series.dtype, pd.CategoricalDtype)
    ):
        return False
    if is_text_like_field_name(column_name):
        return False
    values = series.dropna().astype(str).str.strip()
    values = values[values != ""]
    if values.empty:
        return False
    unique = values.drop_duplicates()
    if len(unique) > 30:
        return False
    if len(unique) / len(values) <= 0.5:
        return True
    code_like = unique.map(
        lambda value: len(value) <= 24
        and (
            re.search(r"\s", value) is None
            or re.fullmatch(r"[A-Za-z0-9_./-]+", value) is not None
        )
    ).all()
    return len(unique) <= 5 and bool(code_like)


def _metadata_resource_entries(include_codes: bool) -> list[dict]:
    """The metadata resource entries, derived from the loaded SDP bundle.

    Mirrors ``.ms_sdp_metadata_resource_entries()``. Until the 0.2.0 rung
    these were three literal tuples in this file carrying no ``schema`` and no
    ``description``, so a descriptor written here declared metadata resources
    with no schema while ``sdp_methods`` declared its extension resources with
    one. metasalmon 0.2.1 closed the same gap from the other side, deriving
    every per-resource schema URL from the bundle: profile, rules, and
    per-resource schemas now all come from one validated document.
    """
    return sdp_metadata_resource_entries(include_codes=include_codes)


_NAMED_LICENSES = {
    "Open Government Licence - Canada": {
        "name": "OGL-Canada-2.0",
        "title": "Open Government Licence - Canada",
        "path": "https://open.canada.ca/en/open-government-licence-canada",
    },
    "CC-BY-4.0": {
        "name": "CC-BY-4.0",
        "title": "Creative Commons Attribution 4.0 International",
        "path": "https://creativecommons.org/licenses/by/4.0/",
    },
    "MIT": {
        "name": "MIT",
        "title": "MIT License",
        "path": "https://opensource.org/license/mit",
    },
}

# What ``_license_descriptor()`` can write, for a person who typed another.
_WRITABLE_LICENSES = (
    "CC-BY-4.0, MIT, Open Government Licence - Canada, or the URL of the license text"
)

_DOT_SEGMENT_RE = re.compile(r"(^|/)\.\.?(/|$)")


def _is_canonical_rights_url(value: str) -> bool:
    """Mirror metasalmon v0.1.7's ``httr2`` round-trip test for a rights URL.

    R accepts a custom licence only when ``url_parse()`` yields an ``http``/
    ``https`` scheme with a hostname *and* ``url_build()`` reproduces the input
    byte for byte — that is, the value is already in canonical form. This is a
    behavioural mirror, not a transliteration: Python has no curl URL parser,
    so the same rule is expressed as the conditions curl's normalization would
    otherwise change. Verified to give R's verdict on all 21 probe values in
    ``tests/test_package_io.py::test_licence_descriptors_match_era_r`` --
    13 accepted (userinfo, port, query, fragment, mixed-case host, padded
    input, trailing slash, the three named licences) and 8 rejected
    (uppercase scheme, missing path, dot segments, embedded space, empty
    host, non-http scheme, free text, empty).

    **Known boundary, measured not assumed:** percent-encoding is *not* among
    the agreeing cases. curl decodes an encoded separator and uppercases hex
    digits, so R rejects ``%2F`` and lowercase ``%c3%a9`` while these
    conditions accept both; ``%20`` and uppercase ``%C3%A9`` agree. The four
    probes are pinned in
    ``test_percent_encoded_rights_urls_are_a_documented_divergence`` so the
    boundary cannot move silently. No SDP licence field has carried a
    percent-encoded path, which is why the divergence is documented rather
    than closed by vendoring curl's normalizer (PARITY.md row 26).
    """
    if not value or any(character.isspace() for character in value):
        return False
    parts = urllib.parse.urlsplit(value)
    if parts.scheme not in ("http", "https"):
        return False
    # curl lowercases the scheme, so an uppercase one never round-trips.
    if not value.startswith(parts.scheme + "://"):
        return False
    if not parts.netloc or not parts.hostname:
        return False
    # curl always emits a path, and resolves "." / ".." away.
    if not parts.path or _DOT_SEGMENT_RE.search(parts.path):
        return False
    return urllib.parse.urlunsplit(parts) == value


def _license_descriptor(license_value) -> dict:
    """Mirror ``.ms_license_descriptor`` (metasalmon v0.1.7).

    0.1.7 added the final branch: a custom HTTP(S) rights URL stays a URL
    licence descriptor instead of being rejected as an unknown licence.
    """
    # R: trimws(as.character(license[[1]])) -- the named lookup is exact, so it
    # runs on the raw text, and only the URL branch sees the trimmed value.
    raw = "" if license_value is None or pd.isna(license_value) else str(license_value)
    named = _NAMED_LICENSES.get(raw)
    if named is not None:
        return dict(named)
    text = raw.strip(READR_TRIM_CHARS)
    if _is_canonical_rights_url(text):
        return {"path": text}
    raise ValueError(
        f"Unknown SDP publication license: {raw!r}. In dataset.csv, use "
        f"{_WRITABLE_LICENSES}."
    )


# ---------------------------------------------------------------------------
# The descriptor builders, shared by the full rebuild and the surgical patch
# ---------------------------------------------------------------------------
#
# ``datapackage.json`` duplicates metadata that lives canonically in the CSVs,
# so there are two producers of the same JSON: :func:`write_salmon_datapackage`,
# which builds the whole descriptor, and the review write-back and field setters
# in :mod:`metasalmonpy.metadata_write` / :mod:`metasalmonpy.sdp_field_setters`,
# which change a few cells and must leave the descriptor in the state a rebuild
# would have produced. Two producers of one shape is the defect class
# ``AGENTS.md`` calls "one value, one rendering": they look correct separately
# and disagree.
#
# So the three builders below are the ONE spelling, and both producers call
# them, as does the check that compares a descriptor with its CSVs
# (``sdp_rule_checks._check_descriptor_agreement()``). The writer calls them on
# the frames it is about to write; the setters call them on the frames they just
# read and edited. That makes "the patch
# produces the shape a rebuild would" true by construction rather than by a test
# that has to imagine every field. Mirrors ``R/metadata-write.R``, which
# extracted the same three for the same reason; this package had them inline
# here until the S5 port.


def _descriptor_field_keys() -> "dict[str, str]":
    """Which descriptor field key mirrors a dictionary column.

    The ORDER is the writer's emission order, not alphabetical and not the
    schema's: a key that was absent and is now filled has to land where a
    rebuild would have put it.
    """
    return {
        "unit_iri": "unit_iri",
        "term_iri": "term_iri",
        "term_type": "term_type",
        "property_iri": "property_iri",
        "entity_iri": "entity_iri",
        "constraint_iri": "constraint_iri",
        "statistical_modifier_iri": "statistical_modifier_iri",
    }


def _descriptor_required_flag(value) -> bool:
    """Mirror R's ``isTRUE()``: only a genuine true emits the constraints block.

    ``bool(...)`` alone read a missing ``required`` as true -- ``iterrows()``
    hands a boolean-dtype NA back as a truthy float nan -- so every blank
    ``required`` claimed the column was required (found by the S10 chunk D
    descriptor byte differential; the shipped example's RUN_TYPE and
    ESTIMATE_STAGE rows hit it). ``required`` is the CSV's text where the writer
    and the setters call this, and the parsed boolean where the validator does,
    so a string is parsed the same way the reader parses it.
    """
    if value is None or (not isinstance(value, (list, dict)) and pd.isna(value)):
        return False
    if isinstance(value, str):
        return value.strip().upper() in {"TRUE", "T", "YES", "1"}
    try:
        return bool(value) is True
    except (TypeError, ValueError):
        return False


def _descriptor_field_entry(row) -> dict:
    """One ``schema.fields[]`` entry, built from one dictionary row.

    Key order and emission rules mirror the R field builder exactly. Three
    differences were found by driving both writers over the same package at the
    0.2.0 rung, and all three were accidental: the title was suppressed when it
    equalled the column name (R emits it whenever ``column_label`` is
    non-blank), ``constraints`` was emitted with ``required: false`` (R emits
    the block only for a required column), and a single-column primary key was
    written as a one-element array (R writes the scalar).
    """
    field = {
        "name": _clean(row.get("column_name")),
        # A blank column_label stays as an explicit null, exactly as R's
        # builder leaves the NA in place and jsonlite renders it — popping the
        # key made the two descriptors differ on any unlabeled column (S10
        # chunk D byte differential).
        "title": _clean(row.get("column_label")),
        "type": _clean(row.get("value_type")),
        "description": _clean(row.get("column_description")),
    }
    if _descriptor_required_flag(row.get("required")):
        field["constraints"] = {"required": True}
    for source_key, descriptor_key in _descriptor_field_keys().items():
        value = row.get(source_key)
        if value is not None and not pd.isna(value) and value != "":
            field[descriptor_key] = _clean(value)
    return field


def _descriptor_apply_resource_meta(resource: dict, table_info) -> dict:
    """The ``tables.csv``-derived keys of one data resource entry.

    Each is dropped first and re-added in the writer's order, so a resource that
    gains a title it did not have ends up with the key order a rebuild would
    emit rather than whichever order the edits happened in.
    """
    resource.pop("title", None)
    resource.pop("description", None)
    if isinstance(resource.get("schema"), dict):
        resource["schema"].pop("primaryKey", None)

    if _meta_scalar_present(table_info.get("table_label")):
        resource["title"] = _clean(table_info.get("table_label"))
    if _meta_scalar_present(table_info.get("description")):
        resource["description"] = _clean(table_info.get("description"))
    if _meta_scalar_present(table_info.get("primary_key")):
        primary_key = [
            value.strip(READR_TRIM_CHARS)
            for value in str(table_info.get("primary_key")).split(",")
            if value.strip(READR_TRIM_CHARS)
        ]
        if primary_key:
            # A one-column key is a JSON string, a composite key a JSON array.
            # This is not incidental: smn-data-pkg's strict publication
            # validator derives the expected value with
            # ``descriptor_primary_key()``, which returns ``parts[0]`` for a
            # single column, and reports "primaryKey must be 'pop_id'; found
            # ['pop_id']" for the array form. Frictionless v1, which SDP targets
            # via its top-level ``profile`` key, permits either shape, so only
            # the SDP validator settles it.
            if not isinstance(resource.get("schema"), dict):
                resource["schema"] = {}
            resource["schema"]["primaryKey"] = (
                primary_key[0] if len(primary_key) == 1 else primary_key
            )
    return resource


def _descriptor_apply_dataset_meta(datapackage: dict, dataset_meta) -> dict:
    """The ``dataset.csv``-derived keys of the descriptor.

    ``title``/``description`` are assigned unconditionally, and deliberately as
    an explicit null for an absent value: dropping the key would make an
    unfilled title differ from what a rebuild emits.
    """
    datapackage["title"] = _clean(dataset_meta.get("title"))
    datapackage["description"] = _clean(dataset_meta.get("description"))
    datapackage.pop("contributors", None)
    datapackage.pop("licenses", None)
    datapackage.pop("temporal", None)

    if _meta_scalar_present(dataset_meta.get("creator")):
        datapackage["contributors"] = [
            {"title": _clean(dataset_meta.get("creator")), "role": "creator"}
        ]
    # The contact contributor was simply missing from this package until the
    # 0.2.0 rung; R has emitted it since 0.1.x, so a Python-written descriptor
    # silently dropped the dataset contact.
    if _meta_scalar_present(dataset_meta.get("contact_name")):
        contact = {
            "title": _clean(dataset_meta.get("contact_name")),
            "role": "contact",
        }
        if _meta_scalar_present(dataset_meta.get("contact_email")):
            contact["email"] = _clean(dataset_meta.get("contact_email"))
        if _meta_scalar_present(dataset_meta.get("contact_org")):
            contact["organization"] = _clean(dataset_meta.get("contact_org"))
        datapackage["contributors"] = (
            datapackage.get("contributors", []) + [contact]
        )
    if _meta_scalar_present(dataset_meta.get("license")):
        # R gates on ``.ms_is_review_placeholder()`` — the three placeholder
        # spellings — not on the broader review-value test: a bare ``REVIEW:``
        # licence reaches the descriptor and aborts there, in both
        # implementations.
        if not is_review_placeholder(dataset_meta.get("license")):
            datapackage["licenses"] = [
                _license_descriptor(dataset_meta.get("license"))
            ]
    # ``_meta_scalar_present`` rather than ``pd.notna``: an empty
    # ``temporal_start`` is not missing to pandas, so a descriptor carried
    # ``"temporal": {"start": "", "end": ""}``. R has always tested both.
    if _meta_scalar_present(dataset_meta.get("temporal_start")):
        datapackage["temporal"] = {
            "start": _descriptor_temporal_text(dataset_meta.get("temporal_start"))
        }
        if _meta_scalar_present(dataset_meta.get("temporal_end")):
            datapackage["temporal"]["end"] = _descriptor_temporal_text(
                dataset_meta.get("temporal_end")
            )
    return datapackage


def _load_descriptor(path: Path) -> Optional[dict]:
    """``datapackage.json`` as an object, or ``None`` where it is not one."""
    try:
        descriptor = _parse_descriptor(path)
    except (OSError, ValueError):
        return None
    return descriptor if isinstance(descriptor, dict) else None


def _metadata_text(value) -> Optional[str]:
    """A JSON scalar as metasalmon spells it in a CSV; ``None`` for a null."""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float):
        return format_number_token(value)
    return None if value is None or pd.isna(value) else str(value)


def _descriptor_text(value) -> Optional[str]:
    """One rendering for a value of the descriptor or of the CSV it repeats.

    The CSV reader trims a cell and the descriptor does not, and an absent value
    is a JSON null on one side and an empty cell on the other. ``None`` is a list
    or an object where text belongs.
    """
    if isinstance(value, (list, dict)):
        return None if value else ""
    return scalar_text(_metadata_text(value))


def _descriptor_same(actual, expected) -> bool:
    if _descriptor_text(actual) == _descriptor_text(expected):
        return True
    # Up to 0.6.3 a JSON number or boolean had Python's own spelling in the CSV:
    # ``2019.0``, ``True``. *Retires when* no package written by 0.6.3 or earlier
    # has to pass strict validation unchanged.
    return isinstance(actual, (bool, float)) and str(actual) == _descriptor_text(expected)


# The top-level descriptor keys that belong to a rebuild. ``creator`` and
# ``license`` are the two ``read_salmon_datapackage()`` still reads as
# ``dataset.csv`` cells from a descriptor that predates ``contributors`` and
# ``licenses``.
_DESCRIPTOR_REBUILT_KEYS = frozenset(
    (
        "profile", "name", "id", "title", "description", "sdp", "resources",
        "contributors", "licenses", "temporal", "creator", "license",
    )
)


def _descriptor_is_data_table(resource: dict) -> bool:
    """A resource that is a data table, which ``tables.csv`` alone declares."""
    path = _descriptor_text(resource.get("path")) or ""
    return resource.get("profile") == "tabular-data-resource" and not path.startswith(
        "metadata/"
    )


def _descriptor_keep_unowned(datapackage: dict, target: Path, dataset_meta) -> dict:
    """Complete a rebuilt descriptor with what an in-place rewrite leaves standing.

    ``write_salmon_datapackage()`` replaces only the files it owns, so the
    observation-structure files survive it, and a descriptor that stopped
    declaring them is one validation refuses. They are declared from what is on
    disk rather than copied from the previous descriptor, so a descriptor that
    lost them, or cannot be parsed, is repaired by the same rewrite.

    The rest is the top-level keys a person added, except one that names a
    ``dataset.csv`` column with a value: the CSV is canonical, so an older copy
    must not outlive it. They describe one dataset, so a package written over
    another dataset's does not take them, and the writer says so. An added
    RESOURCE is not kept. The SDP profile requires every resource to be a table
    with a schema, so keeping a document there would write a descriptor the
    profile refuses; the writer says what it left out instead.

    Called before ``_descriptor_apply_dataset_meta()``, which appends its keys, so
    that a setter's patch and a rebuild put the added keys in one place.
    """
    from .observation_structures import (
        _OBSERVATION_DESCRIPTOR_METADATA,
        _observation_paths,
        _observation_resources,
    )

    if all(path.exists() for path in _observation_paths(target).values()):
        datapackage["resources"] += _observation_resources()
        datapackage["sdp"]["metadata"].update(_OBSERVATION_DESCRIPTOR_METADATA)

    previous_path = target / "datapackage.json"
    if not previous_path.exists():
        return datapackage
    previous = _load_descriptor(previous_path)
    if previous is None:
        warnings.warn(
            "The old datapackage.json could not be read as a JSON object, so "
            "anything added to it by hand is not in the new one.",
            UserWarning,
            stacklevel=3,
        )
        return datapackage

    written = {resource["path"] for resource in datapackage["resources"]}
    left_out = [
        next(
            (
                text
                for text in (
                    ", ".join(_nonempty_text_values(resource.get(key)))
                    for key in ("path", "name")
                )
                if text
            ),
            "(no path)",
        )
        for resource in _descriptor_objects(previous.get("resources"))
        if resource.get("profile") != "tabular-data-resource"
        and _descriptor_text(resource.get("path")) not in written
    ]
    if left_out:
        one = len(left_out) == 1
        warnings.warn(
            f"The new datapackage.json leaves out {len(left_out)} "
            f"entr{'y' if one else 'ies'} of resources that "
            f"{'is not a table' if one else 'are not tables'}: "
            + "; ".join(left_out)
            + ". The SDP profile accepts only tables there. Describe a document "
            "under a top-level key of its own, such as sources, which a rewrite "
            "keeps.",
            UserWarning,
            stacklevel=3,
        )

    stated = {key for key, value in dataset_meta.items() if _meta_scalar_present(value)}
    added = [
        key for key in previous if key not in _DESCRIPTOR_REBUILT_KEYS and key not in stated
    ]
    if (
        added
        and previous.get("id") is not None
        and not _descriptor_same(previous["id"], datapackage["id"])
    ):
        warnings.warn(
            "The old datapackage.json describes another dataset, so the new one "
            "leaves out what was added to it by hand: " + ", ".join(added) + ".",
            UserWarning,
            stacklevel=3,
        )
        return datapackage
    datapackage.update({key: previous[key] for key in added})
    return datapackage


def _descriptor_sync_fields(descriptor, dictionary, changed) -> object:
    """Update each resource's schema fields from the updated dictionary.

    Only touches the IRI keys, and only for columns the review changed, so a
    descriptor a user hand-edited elsewhere survives untouched.
    """
    if (
        not isinstance(descriptor, dict)
        or not isinstance(descriptor.get("resources"), list)
        or changed is None
        or len(changed) == 0
    ):
        return descriptor
    keys = _descriptor_field_keys()
    changed_pairs = {
        (str(row["table_id"]), str(row["column_name"]))
        for _, row in changed.iterrows()
    }

    for resource in descriptor["resources"]:
        if not isinstance(resource, dict):
            continue
        resource_name = str(resource.get("name") or "")
        schema = resource.get("schema")
        if not isinstance(schema, dict) or not isinstance(
            schema.get("fields"), list
        ):
            continue
        for field in schema["fields"]:
            if not isinstance(field, dict):
                continue
            column = str(field.get("name") or "")
            if (resource_name, column) not in changed_pairs:
                continue
            matches = dictionary["table_id"].map(
                lambda value: str(value) if value is not None else ""
            ) == resource_name
            matches &= dictionary["column_name"].map(
                lambda value: str(value) if value is not None else ""
            ) == column
            hits = list(dictionary.index[matches])
            if len(hits) != 1:
                continue
            dict_row = dictionary.loc[hits[0]]
            for source_key, descriptor_key in keys.items():
                if source_key not in dictionary.columns:
                    continue
                value = dict_row[source_key]
                text = (
                    ""
                    if value is None or pd.isna(value)
                    else str(value).strip()
                )
                # Present when non-empty, absent when empty — exactly the
                # emission rule the writer applies.
                if text:
                    field[descriptor_key] = text
                else:
                    field.pop(descriptor_key, None)
    return descriptor


def _fill_review_placeholders(
    dataset_meta: pd.DataFrame,
    table_meta: pd.DataFrame,
    dictionary: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Fill blank metadata with metasalmon's exact placeholder prose.

    Coverage and prose were converged on current metasalmon by a byte
    differential of ``write_salmon_datapackage()`` output over identical
    blank input (S10 chunk D), retiring PARITY.md row 48. The three fill
    helpers live in ``metadata.py`` because the ``infer_*`` functions apply
    them too, exactly as metasalmon's do.
    """
    return (
        fill_review_placeholders_dataset_meta(dataset_meta),
        fill_review_placeholders_table_meta(table_meta),
        fill_review_placeholders_dictionary(dictionary),
    )


def write_salmon_datapackage(
    resources: Mapping[str, pd.DataFrame],
    dataset_meta: pd.DataFrame,
    table_meta: pd.DataFrame,
    dict_df: pd.DataFrame,
    codes: Optional[pd.DataFrame] = None,
    path: str = ".",
    format: str = "csv",
    overwrite: bool = False,
    write_datapackage: bool = True,
    prune: bool = False,
) -> Path:
    """
    Write the canonical Salmon Data Package layout.

    Metadata is written under ``metadata/``, table resources under ``data/``,
    and the Frictionless descriptor at the package root.

    ``overwrite=True`` updates the package in place. Since the 0.2.0 rung it
    **replaces only the files this writer owns** — the ``metadata/`` SDP CSVs,
    the ``data/`` resources declared in ``tables.csv`` (including any a
    previous write declared and this one does not), ``datapackage.json``, and
    the ownership sentinel. A table that ``table_meta`` lists and ``resources``
    has no data for keeps its own file, and the writer stops where its
    ``file_name`` is another one. It also stops, and changes no file, where a table
    that ``resources`` has data for has more than one row in ``table_meta``: one id is
    one table with one file. ``a`` and ``a`` with a space after it are one id.
    Everything else is preserved: reviewed SSSOM mappings and measurement
    decompositions under ``metadata/semantic/``, EML and EDH XML,
    ``eml-mapping.yml``, review notes, ``publication/`` artifacts, and the
    reproducibility manifest. A read → edit → write loop used to delete all of
    them.

    Replacement is only allowed for a directory recognised as a package: one
    holding the ``.sdp-package`` ownership sentinel, which metasalmon writes
    too, or its SDP metadata. An older ``.metasalmonpy-package`` sentinel on
    its own is not recognised, and a rewrite leaves one where it is unless
    ``prune=True`` deletes it.

    The new ``datapackage.json`` still declares the observation structures under
    ``metadata/structure/``, and keeps the top-level keys you added to the old one
    (such as ``sources``), unless ``dataset_meta`` has a value in a column of that
    name. Keys added to the descriptor of another dataset are left out with a
    warning. So is a ``resources`` entry you added that is not a table, because
    the SDP profile accepts only tables there.

    A data file that :func:`read_salmon_datapackage` did not read stays on disk, and a
    warning names it where the new ``tables.csv`` does not list it (hub item B-585). That
    is the file of a ``tables.csv`` row with no ``table_id``, of a resource with no
    ``name`` in ``datapackage.json``, or of a row at whose ``file_name`` the reader finds
    no file. The caller did not get its rows, so a ``table_meta`` without the row does not
    ask for the file to be removed. No table is written over such a file either, unless
    the caller gives its path as the ``file_name``.

    ``prune=True`` deletes every entry in the directory that this call does not
    write, after the new package is in place. It requires ``overwrite=True``. It stops
    where the old ``tables.csv`` cannot be read and data files would go, and names them.
    It stops too, and changes no file, before it deletes a data file that the reader did
    not read for one of those three reasons.

    macOS and Windows take ``data/Sub`` and ``data/sub`` for one folder. There a
    folder under ``data/`` keeps the name that it has on disk, and ``tables.csv``
    gets that name, with a message, so that the package can also be read on Linux.
    With ``prune=True`` no old folder stays, so the first table in ``resources``
    with the folder gives its name.

    **``overwrite`` is about destroying something, so an empty directory does
    not need it.** An existing directory with nothing in it is written into
    with ``overwrite=False``; "nothing in it" means ``list(path.iterdir())`` is
    empty, so a dot-file, a stale ownership sentinel, or an empty ``data/``
    subdirectory each make the directory non-empty and the ``overwrite`` gate
    applies as before. Emptiness is never recursive. metasalmon adopted this
    order on hub Q15 (2026-08-24) — see PARITY.md row 54; it had been the one
    behaviour neither package's tests pinned.

    A date and time is written to the whole second. Where that cuts a fraction of a
    second, one warning names each table and its columns.

    **The write is transactional over the files it owns.** The full write set —
    data resources, metadata CSVs, ``datapackage.json`` and the ownership
    sentinel — is rendered to bytes before anything on disk is touched, then
    installed through a staged-sibling write set that rolls the originals back
    if any install fails. An abort at any point therefore leaves the caller's
    previous package byte-intact and readable. Before this, the managed paths
    were unlinked *first* and the replacements written afterwards, so any
    exception in between destroyed the package (hub backlog #96's ordering
    half; metasalmon PR #77).

    ``prune=True`` keeps this guarantee, because it deletes the old files only when
    the new package is in place. If Python itself is killed while it swaps the two,
    the old files are in the folder ``old``, inside a folder of the package whose name
    starts with ``.sdp-prune-``. An interrupt during the deletion at the end leaves
    that folder too, and the package does not need it.
    """
    if format != "csv":
        raise ValueError("Only CSV format is supported. Use format='csv'.")

    if not isinstance(dataset_meta, pd.DataFrame) or len(dataset_meta) != 1:
        raise ValueError("dataset_meta must be a single-row DataFrame.")
    if not isinstance(table_meta, pd.DataFrame) or len(table_meta) == 0:
        raise ValueError("table_meta must be a non-empty DataFrame.")
    if not isinstance(resources, Mapping) or len(resources) == 0:
        raise ValueError("resources must be a named mapping of DataFrames.")
    if any(not isinstance(v, pd.DataFrame) for v in resources.values()):
        raise ValueError("All resources must be pandas DataFrames.")

    dict_valid = normalize_dictionary(validate_dictionary(dict_df, require_iris=False))
    # Writer inputs follow the selected schema, rather than the reader's static
    # return contract. Adding a bundled optional column here would turn an
    # absent caller field into a preserved extra at the final alignment (B-252).
    # Dictionary validation retains its own optional semantic-column contract,
    # which also supplies constraint_iri in R under a schema that omits it.
    from .sdp_field_setters import _in_declared_order

    dataset_meta = _in_declared_order(dataset_meta, "dataset.csv")
    table_meta = _in_declared_order(table_meta, "tables.csv")
    codes = None if codes is None else _in_declared_order(codes, "codes.csv")
    # Before the placeholders: the reader compares the rows as the file has them, so a
    # blank field is not to count here as the text that is put in it.
    _refuse_repeated_table_ids(table_meta, resources)
    dataset_meta, table_meta, dict_valid = _fill_review_placeholders(
        dataset_meta,
        table_meta,
        dict_valid,
    )
    # A column of numbers or of categories cannot take the text of a new path.
    table_meta["file_name"] = table_meta["file_name"].astype(object)
    # Whose path the caller did not give: ``file_name`` is blank or outside ``data/``.
    path_not_given = set()
    texts_not_given: dict = {}
    for resource_name in resources:
        table_rows = table_meta["table_id"] == resource_name
        if not table_rows.any():
            continue
        given = table_meta.loc[table_rows, "file_name"].iloc[0]
        file_name = _force_data_path(given, resource_name, format)
        table_meta.loc[table_rows, "file_name"] = file_name
        # As a path of this system: on Linux and macOS ``data\b.csv`` names no file in
        # ``data/``, so the caller did not name ``data/b.csv`` with it (B-585).
        if not _has_value(given) or Path(str(given).strip()) != Path(file_name):
            path_not_given.add(resource_name)
            texts_not_given[resource_name] = given

    target = Path(path)

    # Containment BEFORE reading anything. ``_package_managed_paths()`` parses
    # the previous ``tables.csv``, so a ``metadata/`` or ``metadata/tables.csv``
    # replaced by a symlink would be read before the guard ran. The metadata
    # paths are known without reading, so they are checked first — including
    # the legacy root-level shadows, which ``_metadata_path()`` still accepts
    # and ``_previous_declared_data_paths()`` will therefore read.
    _assert_managed_paths_contained(
        target,
        [target / "metadata" / name for name in METADATA_CSV_NAMES]
        + [target / name for name in METADATA_CSV_NAMES]
        + [target / "datapackage.json", target / PACKAGE_SENTINEL],
    )
    given_names = {
        name: table_meta.loc[table_meta["table_id"] == name, "file_name"].iloc[0]
        for name in resources
        if (table_meta["table_id"] == name).any()
    }
    resolved_file_names = list(given_names.values())
    managed_paths = _package_managed_paths(target, resolved_file_names)
    previous_tables = _previous_tables(target)
    previous = list(dict.fromkeys(name for _, name in previous_tables))
    # The files that ``tables.csv`` lists, with the id of the table.
    listed = [
        (table_id, _listed_file(target, name, previous_tables))
        for table_id, name in previous_tables
    ]

    # Non-destructive preflight only. Nothing on disk is deleted or replaced
    # until every input-dependent computation below has succeeded: the old
    # ordering unlinked the managed paths here and wrote replacements
    # afterwards, so ANY abort in between — a typed metadata column, a broken
    # schema bundle, a serialization error — destroyed the caller's package
    # (hub backlog #96). The entire write set is rendered to bytes first and
    # every deletion and replacement happens in one place,
    # ``_commit_package_write()``, at the end.
    _check_package_write_dir(target, overwrite=overwrite, prune=prune)
    # Before a data file is read below, as ``_commit_package_write()`` does before
    # it writes one: never through a link that leads outside the package.
    _assert_managed_paths_contained(target, managed_paths)

    # Tables that this call lists and has no data for keep their files (B-493).
    table_ids = _ids_as_written(table_meta["table_id"])
    has_data = table_meta["table_id"].isin(list(resources))
    keep, kept_rows = [], []
    # New tables with no data and no file.
    empty_tables = []
    listed_ids = {"", *(table_id for table_id, _ in listed)}
    file_names = table_meta["file_name"].copy()
    for row, table_id in enumerate(table_ids):
        if prune or has_data.iloc[row]:
            continue
        file_names.iloc[row] = _kept_file(target, table_ids, file_names, row, previous_tables)
        files = [
            target / name for _, name in _named_paths([table_id], [file_names.iloc[row]])
        ]
        keep += [(table_id, file) for file in files]
        keep += [(at, file) for at, file in listed if at == table_id]
        if files and files[0].is_file():
            # Not where the call writes the data of another table to a file of both.
            shared, _ = _other_owners(
                target, table_ids, file_names, row, previous_tables, files[0]
            )
            with_data = {other for other, has in zip(table_ids, has_data) if has}
            if table_id and not with_data.intersection(shared):
                kept_rows.append(row)
        elif table_id not in listed_ids:
            empty_tables.append(table_id)

    # The folders as they are on disk (B-496). ``prune=True`` leaves none of them. First
    # the tables with data, whose folders this call makes, then the others.
    given = resolved_file_names + [
        name
        for name, has in zip(file_names, has_data)
        if not has and isinstance(name, str) and _named_paths([""], [name])
    ]
    spelled = dict(zip(given, _spell_folders(target, given, on_disk=not prune)))
    resolved_file_names = [spelled[name] for name in resolved_file_names]
    table_meta["file_name"] = file_names.map(lambda name: spelled.get(name, name))

    orphaned = [
        name
        for name in previous
        if (target / name).exists()
        and not any(
            _same_file(target, target / new, target / name) for new in resolved_file_names
        )
    ]

    # A file whose rows the reader does not hold stays on disk, unless this call writes
    # it (B-585). That is the file of a row with no id, and also one of a row with an id
    # whose file the reader does not find, or whose rows a later row with the same id
    # replaced: the caller did not get its rows, so a ``table_meta`` without the row does
    # not ask for the file to be removed. ``unlisted`` is those that no row of the new
    # ``tables.csv`` lists.
    on_disk = None if prune else _reader_files(target)
    unread, unlisted = [], []
    if on_disk is not None:
        for file, _, _ in on_disk["unread"]:
            if not any(
                _same_file(target, file, other)
                for other in unread + [target / name for name in resolved_file_names]
            ):
                unread.append(file)
        rows = [
            _listed_file(target, name, previous_tables)
            for _, name in _named_paths(
                [""] * len(table_meta), table_meta["file_name"].where(~has_data, None)
            )
        ]
        unlisted = [
            file.relative_to(target).as_posix()
            for file in unread
            if not any(_same_file(target, file, row) for row in rows)
        ]

    # A new id for a table, with no data and another path, looks like one table that is
    # gone and one that is new. The rows would be deleted.
    kept_or_written = (
        [file for _, file in keep] + unread + [target / name for name in resolved_file_names]
    )
    gone = [
        (table_id, file)
        for table_id, file in listed
        if table_id not in {"", *table_ids}
        and file.is_file()
        and not any(_same_file(target, other, file) for other in kept_or_written)
    ]
    if empty_tables and gone:
        gone_id, gone_file = gone[0][0], gone[0][1].relative_to(target).as_posix()
        raise ValueError(
            f"This call has no data and no file for the new table {empty_tables[0]!r}, and it "
            f"would delete {gone_file}, the file of table {gone_id!r}, which table_meta no "
            f"longer lists. If this is one table with a new id, give {gone_file} as its "
            "file_name, or give its data with the new id. If not, take table "
            f"{empty_tables[0]!r} out of table_meta until you have its data. No file was "
            "changed."
        )

    dataset_id = dataset_meta["dataset_id"].iloc[0]
    # What ``datapackage.json`` repeats, as the CSVs spell it.
    dataset_written = _metadata_as_written(dataset_meta).iloc[0]
    tables_written = _metadata_as_written(table_meta)
    dictionary_written = _metadata_as_written(dict_valid)

    if prune:
        by_table = dict(zip(given_names, resolved_file_names))
        _stop_pruning_unread_files(
            target,
            given=[name for table, name in by_table.items() if table not in path_not_given],
        )
        _stop_pruning_files_not_read(
            target,
            given=[name for table, name in by_table.items() if table not in path_not_given],
            chosen=[name for table, name in by_table.items() if table in path_not_given],
        )

    # Keyed by absolute target path.
    writes: Dict[Path, bytes] = {}
    written_by: Dict[Path, object] = {}
    # The time columns of each table that lose a part of a second in the file.
    cut_seconds = []
    resource_entries = []
    # The row of ``tables.csv`` and the path of each table in ``datapackage.json``.
    described = []
    for resource_name, resource_df in resources.items():
        table_info = tables_written[table_meta["table_id"] == resource_name]
        if table_info.empty:
            warnings.warn(
                f"No table metadata found for resource {resource_name!r}; "
                "skipping it.",
                UserWarning,
                stacklevel=2,
            )
            continue
        file_name = (
            table_info["file_name"].iloc[0]
            if "file_name" in table_info
            else f"{resource_name}.{format}"
        )
        file_name = _force_data_path(file_name, resource_name, format)
        # Rendered to bytes now, installed later by ``_commit_package_write()``.
        data = _resource_csv_bytes(resource_df)
        file_path = target / file_name
        first_path = next(
            (path for path in written_by if _same_file(target, path, file_path)), file_path
        )
        first = written_by.setdefault(first_path, resource_name)
        writes.setdefault(file_path, data)
        if writes[first_path] != data:
            # As text: on Windows two paths that differ only in case are equal. As the
            # caller gave them: here the two have one spelling of a folder.
            first_name = PurePosixPath(given_names[first]).as_posix()
            second_name = PurePosixPath(given_names[resource_name]).as_posix()
            one_file = "" if first_name == second_name else (
                f"This file system takes {first_name} and {second_name} for one file, or "
                f"the writer could not test that in {target}. "
            )
            raise ValueError(
                f"Tables {first!r} and {resource_name!r} would both be written to "
                f"{second_name}, so the data of one would be lost. {one_file}The writer puts a "
                "file_name outside data/ into data/ without its folder. Give each "
                "table its own file_name under data/, such as data/2019/sites.csv. "
                "No file was changed."
            )
        owner = [table_id for table_id, path in keep if _same_file(target, path, file_path)]
        own_id = _ids_as_written(table_info["table_id"])[0]
        if (
            owner
            and _would_replace(file_path, data)
            and not any(
                table_id == own_id and _same_file(target, path, file_path)
                for table_id, path in listed
            )
        ):
            raise ValueError(
                f"Table {resource_name!r} would be written to {file_name}, and that is the "
                f"file of table {owner[0]!r}, which this call lists and has no data "
                f"for. Give table {resource_name!r} another file_name under data/, or give "
                f"the data of table {owner[0]!r} too, with a path of its own. No file "
                "was changed."
            )
        # A file that the person put there is not this package's to replace, unless
        # the caller names it, or asks with ``prune=True`` to delete what is there. A
        # file that ``tables.csv`` lists is not this call's to replace either, where the
        # reader does not hold its rows (B-585, the case of metasalmon's B-588).
        if resource_name in path_not_given and not prune and _would_replace(file_path, data):
            text = texts_not_given[resource_name]
            why = (
                f"The writer made this path from the file_name {text}, which is not the "
                "path of that file on this system."
                if _has_value(text) and "\\" in str(text)
                else "The writer chose this path, because the file_name of the table is "
                "blank or outside data/."
            )
            if not any(_same_file(target, listed_path, file_path) for _, listed_path in listed):
                raise ValueError(
                    f"Table {resource_name!r} would be written to {file_name}, and that would "
                    "replace a file there. The tables.csv on disk does not list that file, or "
                    f"cannot be read. {why} Give the table a file_name under data/ "
                    "that is free, or move the other file. No file was changed."
                )
            if not _is_held(target, file_path, on_disk["held"]):
                raise ValueError(
                    f"Table {resource_name!r} would be written to {file_name}, and that would "
                    "replace a file there. The tables.csv on disk lists that file, and "
                    "read_salmon_datapackage() does not give its rows, so this call did not "
                    f"have them. {why} Give the table a file_name under data/ that is free, "
                    f"or move the other file. To replace the file, give {file_name} as the "
                    "file_name. No file was changed."
                )

        described.append((table_info.iloc[0], table_info["table_id"].iloc[0], file_name))
        cut = cut_seconds_columns(resource_df)
        if cut:
            cut_seconds.append(f"Table {resource_name!r}: {', '.join(map(str, cut))}.")

    # A table that keeps its file is described too.
    kept = [(table_ids[row], table_meta["file_name"].iloc[row]) for row in kept_rows]
    for row, (table_id, file_name) in zip(kept_rows, kept):
        described.append((tables_written.iloc[row], table_id, file_name))
    for table_row, table_id, file_name in described:
        # Without the spaces that a reader trims from the ids, so that this write
        # and a rewrite of the package list the same columns.
        table_dict = dictionary_written[
            (
                dictionary_written["dataset_id"].map(_trimmed_id)
                == _trimmed_id(dataset_written["dataset_id"])
            )
            & (dictionary_written["table_id"].map(_trimmed_id) == _trimmed_id(table_id))
        ]
        # ``_descriptor_field_entry()`` and ``_descriptor_apply_resource_meta()``
        # are the shared builders the setters also call, so a surgical patch
        # produces the shape this rebuild does by construction.
        fields = [
            _descriptor_field_entry(row) for _, row in table_dict.iterrows()
        ]

        resource_entry = _descriptor_apply_resource_meta(
            {
                "name": table_id,
                "path": file_name,
                "profile": "tabular-data-resource",
                "schema": {"fields": fields},
            },
            table_row,
        )
        resource_entries.append(resource_entry)

    # Every URI written here comes from the one loaded, self-consistent bundle,
    # so the descriptor can never declare a profile the bundle disagrees with.
    sdp_bundle = load_sdp_schema(quiet=True)
    declared_spec_version = (
        str(dataset_meta["spec_version"].iloc[0]).strip()
        if "spec_version" in dataset_meta and _meta_scalar_present(dataset_meta["spec_version"].iloc[0])
        else ""
    )
    if declared_spec_version and declared_spec_version != sdp_bundle["version"]:
        if _sdp_same_minor_version(declared_spec_version, sdp_bundle["version"]):
            # A patch release keeps the profile, so this is a note, not a
            # problem: every package written before a patch re-vendor would
            # otherwise warn (Brett, 2026-09-27). metasalmon informs with
            # ``cli::cli_inform()`` here; this package prints its informational
            # messages, so the note is seen by default and is not a warning.
            print(
                f"metadata/dataset.csv declares {declared_spec_version!r}; the "
                f"loaded SDP schema is {sdp_bundle['version']!r}, a patch release "
                "of the same profile. The package will carry both values; clear "
                "spec_version to adopt the loaded schema version."
            )
        else:
            warnings.warn(
                f"metadata/dataset.csv declares {declared_spec_version!r} but the loaded "
                f"SDP schema is {sdp_bundle['version']!r}. The package will carry both "
                "values; clear spec_version to adopt the loaded schema version.",
                UserWarning,
                stacklevel=2,
            )

    datapackage = {
        "profile": sdp_bundle["profile_uri"],
        "name": re.sub(r"[^a-z0-9._-]+", "-", str(dataset_id).lower()).strip("-"),
        "id": _clean(dataset_written["dataset_id"]),
        "title": _clean(dataset_written.get("title")),
        "description": _clean(dataset_written.get("description")),
        "sdp": {
            "specVersion": sdp_bundle["version"],
            "profile": sdp_bundle["profile_uri"],
            "rules": sdp_bundle["rules_uri"],
            "metadata": {
                "dataset": "metadata/dataset.csv",
                "tables": "metadata/tables.csv",
                "columnDictionary": "metadata/column_dictionary.csv",
                "codes": "metadata/codes.csv" if codes is not None else None,
            },
        },
        "resources": _metadata_resource_entries(codes is not None) + resource_entries,
    }

    if write_datapackage and not prune:
        datapackage = _descriptor_keep_unowned(datapackage, target, dataset_written)
    # Optional metadata, through the shared builder the setters also call.
    datapackage = _descriptor_apply_dataset_meta(datapackage, dataset_written)

    # Render canonical SDP metadata after any file_name defaults were resolved.
    metadata_dir = target / "metadata"
    # Each file in the order of the schema the settings select, as the
    # setters write it and as metasalmon's writers align through
    # `.ms_dataset_meta_cols()` and its siblings, which read the session
    # schema. The earlier alignment also prevents bundled-only fields from
    # being synthesized before this final serialization.
    writes[metadata_dir / "dataset.csv"] = _metadata_csv_bytes(
        _in_declared_order(dataset_meta, "dataset.csv")
    )
    writes[metadata_dir / "tables.csv"] = _metadata_csv_bytes(
        _in_declared_order(table_meta, "tables.csv")
    )
    writes[metadata_dir / "column_dictionary.csv"] = _metadata_csv_bytes(
        _in_declared_order(dict_valid, "column_dictionary.csv")
    )
    if codes is not None:
        writes[metadata_dir / "codes.csv"] = _metadata_csv_bytes(
            _in_declared_order(codes, "codes.csv")
        )

    if write_datapackage:
        writes[target / "datapackage.json"] = _datapackage_json_bytes(datapackage)
    writes[target / PACKAGE_SENTINEL] = _package_ownership_bytes()

    # The single destructive step: everything above this line is pure
    # computation over the caller's inputs, everything below it is filesystem
    # installation of already-final bytes.
    installed = _commit_package_write(
        target,
        writes,
        managed_paths=managed_paths,
        keep=[path for _, path in keep] + unread,
        prune=prune,
    )
    # A relative path from a folder that ``prune`` has deleted leads nowhere.
    if not target.is_dir():
        target = installed

    # Reported only once the replacement is actually installed: before the fix
    # this warned about deletions the caller might never receive a package for.
    # ``_commit_package_write()`` names one that it could not remove.
    orphaned = [name for name in orphaned if not (target / name).exists()]
    if not prune and orphaned:
        warnings.warn(
            "Removed data resource(s) no longer declared in tables.csv: "
            + ", ".join(sorted(orphaned)),
            UserWarning,
            stacklevel=2,
        )
    if unlisted:
        one = len(unlisted) == 1
        warnings.warn(
            f"{len(unlisted)} data file{' stays' if one else 's stay'} on disk, and the new "
            f"tables.csv does not list {'it' if one else 'them'}: {', '.join(unlisted)}. "
            f"read_salmon_datapackage() does not give the rows of {'this file' if one else 'these files'}, "
            f"so this call did not have them. To read {'it' if one else 'such a file'}, add a row "
            "with a table_id of its own and this file_name to tables.csv, then read the package "
            "again.",
            UserWarning,
            stacklevel=2,
        )
    for given, name in spelled.items():
        if given != name:
            print(
                f"This file system takes {given} and {name} for one file, so tables.csv has "
                f"{name}, as the folder is spelled on disk. To use another name, give it in the "
                "file_name of every table in the folder, and rename the folder if it is there "
                "already."
            )
    if cut_seconds:
        warnings.warn(
            "Some times have a fraction of a second, and their seconds are written without "
            f"the fraction. {' '.join(cut_seconds)} A time of 10:00:10.75 is written as "
            "10:00:10: the fraction is cut, and the seconds are not rounded. To keep the "
            "fraction, give it in a column of its own, as text or as a number.",
            UserWarning,
            stacklevel=2,
        )
    for table_id, file_name in kept:
        print(f"This call has no data for table {table_id!r}, so {file_name} stays as before.")

    return target


def create_salmon_datapackage(
    resources: Mapping[str, pd.DataFrame],
    dataset_meta: pd.DataFrame,
    table_meta: pd.DataFrame,
    dict_df: pd.DataFrame,
    codes: Optional[pd.DataFrame] = None,
    path: str = ".",
    format: str = "csv",
    overwrite: bool = False,
) -> Path:
    """Compatibility alias for :func:`write_salmon_datapackage`."""
    warnings.warn(
        "create_salmon_datapackage() is deprecated; use "
        "write_salmon_datapackage() for manual writes or create_sdp() "
        "for the one-shot workflow.",
        DeprecationWarning,
        stacklevel=2,
    )
    return write_salmon_datapackage(
        resources=resources,
        dataset_meta=dataset_meta,
        table_meta=table_meta,
        dict_df=dict_df,
        codes=codes,
        path=path,
        format=format,
        overwrite=overwrite,
    )


# The shapes a descriptor is read in when a package has no metadata CSVs. It is
# then the only copy of the metadata, so a part of any other shape is a
# ``ValueError`` that names the part.
_JSON_SCALAR = (str, int, float)
_JSON_VALUE = (str, int, float, list, dict)


def _descriptor_object(value, part: str) -> dict:
    """An array reads as an object with no keys, as R reads one."""
    if value is None or isinstance(value, list):
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"datapackage.json has {part} that is not a JSON object.")
    return value


def _descriptor_entries(value, part: str) -> list[dict]:
    if value is None:
        return []
    if isinstance(value, dict):
        value = list(value.values())
    if not isinstance(value, list):
        raise ValueError(f"datapackage.json has {part} that is not a JSON array.")
    return [_descriptor_object(entry, f"an entry of {part}") for entry in value]


def _descriptor_cell(*places, allowed=_JSON_VALUE):
    """The first value among ``(object, key)`` places, for a metadata cell."""
    for holder, key in places:
        value = holder.get(key)
        if value is None:
            continue
        if value in ([], {}) or not isinstance(value, allowed):
            raise ValueError(
                f"datapackage.json has a {key} that is not text: {json.dumps(value)}."
            )
        if isinstance(value, (list, dict)):
            return ", ".join(_nonempty_text_values(value))
        return value
    return None


def _refuse_tables_with_no_id_or_file(tables: pd.DataFrame, source: str) -> None:
    """Stop where ``tables.csv`` has rows and no ``table_id`` or no ``file_name`` column.

    Mirrors the stop of metasalmon's ``read_salmon_datapackage()`` (metasalmonpy issue
    #168). The reader finds each table by these two columns. Without one of them it gave
    no tables and said nothing, which looks like a package with no tables. A typing error
    in the header does it, and so does a file that a spreadsheet program saved with
    semicolons for commas, whose header is one name.
    """
    missing = [name for name in ("table_id", "file_name") if name not in tables.columns]
    if tables.empty or not missing:
        return
    semicolons = any(";" in str(name) for name in tables.columns)
    raise ValueError(
        f"{source} has {' and '.join(f'no {name}' for name in missing)} column, so the "
        "tables of the package cannot be read. Each row of the file needs the table_id of "
        "its table and the file_name of its data file. "
        + (
            "The header has semicolons, which some spreadsheet programs write for commas. "
            f"Save {source} with commas between its values"
            if semicolons else f"Add what is missing to the header of {source}"
        )
        + ", then read the package again."
    )


def read_salmon_datapackage(path: str) -> Dict[str, object]:
    """
    Read a Salmon Data Package from canonical CSV metadata when available.

    ``resources`` has one table for each ``table_id``. Where two rows of ``tables.csv``
    have one id, the file of the later row is the one that is returned, and a warning
    names the id and the file whose rows are left out.

    In a data file with one column, each line below the header is a row, so an empty line
    is a row with a missing value. In a file with more columns an empty line is no row.

    A file that is not UTF-8 stops the read with :class:`InvalidUTF8Error`, which names
    the file and the first such cell. Save the file as UTF-8, then read the package again.

    In a CSV file with a row that has more cells than the header, the cells that have no
    column are left out where all of them are empty, such as after a comma at the end of
    each row, and one warning names the file and the rows. Where one has a value, the read stops, and the error names the file, the row
    and the value.

    A ``tables.csv`` that has rows and no ``table_id`` or no ``file_name`` column stops the
    read, and the error names the column (metasalmonpy issue #168).

    A row of ``tables.csv`` with a ``file_name`` and no ``table_id`` gives no table, and
    one warning names the files of such rows (hub item B-585). So does a resource with a
    ``path`` and no ``name``, where the tables come from ``datapackage.json``.

    A damaged CSV file stops the read, and the error names the file and the line: one with
    a NUL byte, which a file in UTF-16 has, one with a quote that does not close, and a
    packed file, such as a ``.csv.gz``, that is cut short. A metadata CSV with no header
    line stops it too. A row with fewer cells than the header has missing values, and one
    warning names the file and the rows (hub item B-664; :func:`read_sdp_csv` has the rules).
    """
    target = Path(path)
    if not target.exists():
        raise FileNotFoundError(f"Directory {target} does not exist.")

    dataset_path = _metadata_path(target, "dataset.csv")
    tables_path = _metadata_path(target, "tables.csv")
    dict_path = _metadata_path(target, "column_dictionary.csv")
    codes_path = _metadata_path(target, "codes.csv")
    json_path = target / "datapackage.json"

    if dataset_path.exists() and tables_path.exists() and dict_path.exists():
        dataset_meta = normalize_dataset_meta(_read_metadata_csv(dataset_path))
        tables_source = tables_path.relative_to(target).as_posix()
        tables_as_read = _read_metadata_csv(tables_path)
        _refuse_tables_with_no_id_or_file(tables_as_read, tables_source)
        table_meta = normalize_table_meta(tables_as_read)
        dictionary = normalize_dictionary(_read_metadata_csv(dict_path))
        dictionary["required"] = parse_logical(dictionary["required"])
    else:
        tables_source = "datapackage.json"
        if not json_path.exists():
            raise FileNotFoundError(
                f"No Salmon Data Package metadata found in {target}; expected canonical CSV metadata or datapackage.json."
            )

        datapackage = _parse_descriptor(json_path)
        if not isinstance(datapackage, dict):
            raise ValueError("datapackage.json is not a JSON object.")

        dataset_id = _descriptor_cell(
            (datapackage, "id"), (datapackage, "name"), allowed=_JSON_SCALAR
        )
        people: Dict[str, dict] = {"creator": {}, "contact": {}}
        for one in _descriptor_entries(datapackage.get("contributors"), "contributors"):
            role = _descriptor_text(one.get("role"))
            if not people.get(role, True):
                people[role] = one
        creator, contact = people["creator"], people["contact"]
        rights = datapackage.get("licenses")
        rights = rights[:1] if isinstance(rights, list) else rights
        rights = _descriptor_entries(rights, "licenses")[:1]
        temporal = _descriptor_object(datapackage.get("temporal"), "temporal")
        dataset_meta = normalize_dataset_meta(
            pd.DataFrame(
                {
                    "dataset_id": [dataset_id],
                    "title": [_descriptor_cell((datapackage, "title"))],
                    "description": [_descriptor_cell((datapackage, "description"))],
                    "creator": [
                        _descriptor_cell(
                            (creator, "title"), (creator, "name"), (datapackage, "creator")
                        )
                    ],
                    "contact_name": [_descriptor_cell((contact, "title"), (contact, "name"))],
                    "contact_email": [_descriptor_cell((contact, "email"))],
                    "license": [
                        _descriptor_cell(
                            *((one, key) for one in rights for key in ("name", "title", "path")),
                            (datapackage, "license"),
                        )
                    ],
                    "temporal_start": [_descriptor_cell((temporal, "start"))],
                    "temporal_end": [_descriptor_cell((temporal, "end"))],
                }
            )
        )

        table_rows = []
        dict_rows = []
        for resource in _descriptor_entries(datapackage.get("resources"), "resources"):
            resource_path = _descriptor_cell((resource, "path"), allowed=str)
            if (resource_path or "").startswith("metadata/"):
                continue
            resource_name = _descriptor_cell((resource, "name"), allowed=_JSON_SCALAR)
            schema = _descriptor_object(resource.get("schema"), "schema")
            table_rows.append(
                {
                    "dataset_id": dataset_id,
                    "table_id": resource_name,
                    "file_name": resource_path,
                    "table_label": _descriptor_cell((resource, "title"), (resource, "name")),
                    "description": _descriptor_cell((resource, "description")),
                    "observation_unit": None,
                    "observation_unit_iri": None,
                    "primary_key": ",".join(_nonempty_text_values(schema.get("primaryKey"))),
                }
            )

            for field in _descriptor_entries(schema.get("fields"), "fields"):
                required = _descriptor_object(field.get("constraints"), "constraints").get(
                    "required"
                )
                # Older descriptor-first packages carry the semantic bindings
                # under per-field ``custom`` keys; current writers emit bare
                # keys. R coalesces custom-first at every field
                # (``.ms_read_salmon_datapackage``), so this reader does too.
                custom = _descriptor_object(field.get("custom"), "custom")

                def text(*keys):
                    return _descriptor_cell(
                        *((custom if ":" in key else field, key) for key in keys),
                        allowed=str,
                    )

                value_type = text("type")
                dict_rows.append(
                    {
                        "dataset_id": dataset_id,
                        "table_id": resource_name,
                        "column_name": text("name"),
                        "column_label": text("title", "name"),
                        "column_description": text("description"),
                        "column_role": text("sdp:columnRole", "column_role"),
                        "value_type": "string" if value_type is None else value_type,
                        "unit_label": text("sdp:unitLabel", "unit_label"),
                        "unit_iri": text("sdp:unitIri", "unit_iri"),
                        "term_iri": text("sdp:termIri", "term_iri"),
                        "term_type": text("sdp:termType", "term_type"),
                        "required": None if required is None else required is True,
                        "property_iri": text("iAdopt:propertyIri", "property_iri"),
                        "entity_iri": text("iAdopt:entityIri", "entity_iri"),
                        "constraint_iri": text("iAdopt:constraintIri", "constraint_iri"),
                        # The legacy iAdopt:methodIri key is deliberately NOT
                        # read here: migrate_sdp_methods() reads old
                        # descriptors directly, so a descriptor-only sdp-0.2.0
                        # package keeps its method binding until migration
                        # relocates it to tables.csv.
                        "statistical_modifier_iri": text(
                            "iAdopt:statisticalModifierIri", "statistical_modifier_iri"
                        ),
                    }
                )

        table_meta = normalize_table_meta(pd.DataFrame(table_rows))
        dictionary = normalize_dictionary(pd.DataFrame(dict_rows))
        dictionary["required"] = parse_logical(dictionary["required"])

    codes = None
    if codes_path.exists():
        codes = normalize_codes(_read_metadata_csv(codes_path))

    resources = {}
    # The file that each row gave to its resource: as the row names it, and on disk.
    read_from: list = [None] * len(table_meta)
    read_file: list = [None] * len(table_meta)
    # The files of the rows with no id. A resource has the id of its table as its name,
    # so such a row gives none, and the caller is told (B-585).
    no_id = []
    reading = _rows_as_read(target, table_meta["table_id"], table_meta["file_name"])
    for at, (_, row) in enumerate(table_meta.iterrows()):
        resource_name = row.get("table_id")
        file_name = row.get("file_name")
        if reading[at] == "no file":
            continue
        if reading[at] == "no id":
            no_id.append(str(file_name))
            continue
        # Joined as text, as in R: ``target / "/etc/passwd"`` is ``/etc/passwd``,
        # and a ``Path`` drops the slash that ends one.
        file_path = f"{target}/{_read_name(target, file_name)}"
        # A folder is not a table, and validation reports it as one not loaded.
        if reading[at] != "missing":
            table_dict = dictionary[dictionary["table_id"] == resource_name]
            resources[str(resource_name)] = _read_resource_csv(
                Path(file_path), table_dict, str(resource_name)
            )
            read_from[at] = str(file_name)
            read_file[at] = os.path.realpath(file_path)
        else:
            # Mirrors R's read warning; the validator reports the missing
            # resource as a typed issue on top of this.
            warnings.warn(
                f"Resource file '{file_path}' not found, skipping",
                UserWarning,
                stacklevel=2,
            )
    if no_id:
        one = len(no_id) == 1
        entry, path, name = (
            ("resource", "path", "name") if tables_source == "datapackage.json"
            else ("row", "file_name", "table_id")
        )
        warnings.warn(
            f"{tables_source} has {len(no_id)} {entry}{'' if one else 's'} with a {path} and no "
            f"{name}, so {_in_a_list(no_id)} {'was' if one else 'were'} not read. Give each of "
            f"these {entry}s a {name} in {tables_source}, then read the package again.",
            UserWarning,
            stacklevel=2,
        )
    _warn_repeated_table_ids(table_meta, read_from, read_file, source=tables_source)

    return {
        "dataset": dataset_meta,
        "tables": table_meta,
        "dictionary": dictionary,
        "codes": codes,
        "resources": resources,
    }


def _one_line_per_row(file_path: Path, rows: int) -> bool:
    """Whether the file has a header and ``rows`` rows on one line each.

    Mirrors ``.ms_one_line_per_row()``. Then no line is left to be empty, and
    :func:`_one_column_rows` need not read the file again. ``True`` only where the bytes
    leave no doubt: a value with a line break in quotes gives more lines than rows, and a
    packed file does not have the lines of the table.
    """
    if file_path.suffix.lower() in _PACKED_SUFFIXES:
        return False
    data = file_path.read_bytes()
    return (
        data.endswith(b"\n")
        and data.count(b"\n") == rows + 1
        and re.search(rb"\r[^\n]", data) is None
    )


def _one_column_rows(first: pd.DataFrame, file_path: Path) -> pd.DataFrame:
    """The rows of a table with one column, with the blank ones that pandas skips.

    Mirrors ``.ms_one_column_rows()`` (hub item B-541). A row with a missing value in
    such a table is an empty line in a file that metasalmon wrote, and pandas skips empty
    lines. ``first`` is the usual read of the file. An empty line at the end is a row as
    well, because metasalmon writes exactly that for a missing value in the last row. A
    file with more columns is not read again.
    """
    if (
        len(first.columns) != 1
        or _one_line_per_row(file_path, len(first))
    ):
        return first
    try:
        again = read_sdp_csv(file_path, header=None, names=[0], skip_blank_lines=False)
    except pd.errors.ParserError:
        return first

    def filled(values) -> list:
        return [value for value in values if value.strip(READR_TRIM_CHARS)]

    values = list(again[0])
    # The header is the first line that is not blank, and a line above it is no row.
    header_at = next(
        (at for at, value in enumerate(values) if value.strip(READR_TRIM_CHARS)), None
    )
    if header_at is None:
        return first
    rows, kept = values[header_at + 1:], list(first.iloc[:, 0])
    # The two reads do not agree where the header itself is blank: the place of the
    # header is not known then, and the first read stands.
    if filled(rows) != filled(kept) or len(rows) == len(kept):
        return first
    return pd.DataFrame({first.columns[0]: rows}, dtype=first.dtypes.iloc[0])


def _read_resource_csv(
    file_path: Path, table_dict: pd.DataFrame, table_id: str = ""
) -> pd.DataFrame:
    """Read a data resource with the types its dictionary declares.

    Mirrors ``.ms_read_resource_csv()`` (metasalmon 0.2.0). **The dictionary is
    the sole type authority**: a column the dictionary does not declare stays
    character rather than being guessed, which is what makes the write → read
    round trip lossless.

    One text read, then in-memory conversion — rather than a typed read plus a
    re-read when something looks wrong. That keeps the original token available
    for every fidelity check, and it is one pass over the file instead of two.

    Data resources go through the same reader as every other SDP CSV. A bare
    ``pd.read_csv()`` applied pandas' full default NA vocabulary ("null",
    "N/A", "nan", "<NA>", "None", "-1.#IND", …) and skipped readr's
    ``trim_ws``, so a gear code of "null" was destroyed on read and a padded
    header survived into the parsed frame. The literal ``"NA"`` stays data here
    by PARITY.md row 21 — which is also why a literal ``NA`` in a *declared
    numeric* column is reported as a value-type mismatch here and was silently
    missing under era R, whose reader still took ``na = c("", "NA")``. That
    matches metasalmon 0.2.4 onward, and is the one behaviour this reader does
    not share with the 0.2.0 release it mirrors.
    """
    try:
        raw = _one_column_rows(read_sdp_csv(file_path), file_path)
    except pd.errors.EmptyDataError:
        # A file with no header is a table with no columns, as in R. Validation
        # names the columns it lacks.
        raw = pd.DataFrame()
    declared_types = {}
    if (
        isinstance(table_dict, pd.DataFrame)
        and len(table_dict) > 0
        and {"column_name", "value_type"}.issubset(table_dict.columns)
    ):
        names = [str(value).strip() for value in table_dict["column_name"]]
        types = [str(value).strip() for value in table_dict["value_type"]]
        lookup = {}
        for name, value_type in zip(names, types):
            lookup.setdefault(name, value_type)
        for column in raw.columns:
            if column in lookup:
                declared_types[column] = lookup[column]

    parsed = raw.copy()
    mismatches = []
    for column, value_type in declared_types.items():
        if value_type not in VALUE_TYPES or value_type == "string":
            continue
        outcome = convert_declared_tokens(list(raw[column]), value_type)
        if outcome.reason is None:
            parsed[column] = typed_series(outcome.values, value_type)
            continue
        # The declared type is not satisfied: keep the exact token so the
        # code-value check still sees it, and report the declaration as wrong.
        mismatches.append(
            value_type_mismatch_record(table_id, column, value_type, outcome)
        )

    if mismatches:
        parsed.attrs["ms_value_type_mismatches"] = mismatches
    return parsed


def _prefill_legacy_code_terms(
    codes: Optional[pd.DataFrame],
    dictionary: Optional[pd.DataFrame],
    required_words: Sequence[str],
    crosswalk: pd.DataFrame,
) -> Optional[pd.DataFrame]:
    """Shared engine for the legacy NuSEDS code-term prefills.

    A codes.csv row gets its ``term_iri`` filled from ``crosswalk`` when
    (a) its column's name — or its dictionary name/label/description —
    contains every word in ``required_words``, (b) the row has no explicit
    ``term_iri``, and (c) the code value has a crosswalk row with a
    non-missing ontology term. Explicit values always win; crosswalk rows
    that map to missing (recorded non-mappings, e.g. ``NO SURVEY THIS YEAR``)
    never fill anything. Mirrors metasalmon's ``.ms_prefill_legacy_code_terms``.
    """
    codes = normalize_codes(codes)
    if codes is None or codes.empty:
        return codes

    def normalize_text(value) -> Optional[str]:
        if pd.isna(value):
            return None
        text = str(value).strip()
        return text.lower() if text else None

    def expand_gcdfo_term(value) -> Optional[str]:
        if pd.isna(value):
            return None
        text = str(value).strip()
        if not text:
            return None
        if text.startswith("gcdfo:"):
            return "https://w3id.org/gcdfo/salmon#" + text[len("gcdfo:"):]
        return text

    def column_flag(column_name, column_label=None, column_description=None) -> bool:
        parts = [
            "" if pd.isna(value) else str(value)
            for value in (column_name, column_label, column_description)
        ]
        text = normalize_text(re.sub(r"[^0-9a-zA-Z]+", " ", " ".join(parts)))
        if text is None:
            return False
        return all(
            re.search(rf"\b{re.escape(str(word))}\b", text)
            for word in required_words
        )

    target_rows = codes["column_name"].apply(column_flag)
    if dictionary is not None and len(dictionary) > 0:
        dictionary = normalize_dictionary(dictionary)
        flag_lookup = {}
        for _, dict_row in dictionary.iterrows():
            key = "\r".join(
                "" if pd.isna(dict_row.get(column)) else str(dict_row.get(column))
                for column in ("dataset_id", "table_id", "column_name")
            )
            flag_lookup[key] = column_flag(
                dict_row.get("column_name"),
                dict_row.get("column_label"),
                dict_row.get("column_description"),
            )
        code_keys = codes.apply(
            lambda row: "\r".join(
                "" if pd.isna(row.get(column)) else str(row.get(column))
                for column in ("dataset_id", "table_id", "column_name")
            ),
            axis=1,
        )
        target_rows = target_rows | code_keys.map(
            lambda key: flag_lookup.get(key, False)
        )

    crosswalk_lookup = {
        normalize_text(value): expand_gcdfo_term(term)
        for value, term in zip(
            crosswalk["nuseds_value"], crosswalk["ontology_term"]
        )
    }
    mapped_terms = codes["code_value"].map(
        lambda value: crosswalk_lookup.get(normalize_text(value))
    )
    existing = codes["term_iri"].map(
        lambda value: "" if pd.isna(value) else str(value).strip()
    )
    fill_rows = (
        target_rows
        & (existing == "")
        & mapped_terms.map(lambda term: term is not None and term != "")
    )
    if fill_rows.any():
        codes = codes.copy()
        codes.loc[fill_rows, "term_iri"] = mapped_terms[fill_rows]
    return codes


def _prefill_legacy_estimate_method_code_terms(codes, dictionary=None):
    return _prefill_legacy_code_terms(
        codes,
        dictionary,
        required_words=("estimate", "method"),
        crosswalk=nuseds_estimate_method_crosswalk(),
    )


def _prefill_legacy_estimate_classification_code_terms(codes, dictionary=None):
    return _prefill_legacy_code_terms(
        codes,
        dictionary,
        required_words=("estimate", "classification"),
        crosswalk=nuseds_estimate_classification_crosswalk(),
    )


# "enumeration" alone, not ("enumeration", "method"): NuSEDS names the column
# ENUMERATION_METHODS (plural), and the engine's \b word test would never
# match "methods" with the singular. The single word is specific enough —
# crosswalk keys ("Fence", "Bank Walk", ...) gate what actually fills.
def _prefill_legacy_enumeration_method_code_terms(codes, dictionary=None):
    return _prefill_legacy_code_terms(
        codes,
        dictionary,
        required_words=("enumeration",),
        crosswalk=nuseds_enumeration_method_crosswalk(),
    )


#: The provenance a crosswalk-filled code slot's candidates carry
#: (``prefill_origin``), the one value ``review_semantics()`` recognises.
CROSSWALK_PREFILL_ORIGIN = "nuseds_crosswalk"
_CROSSWALK_CODE_KEYS = ("dataset_id", "table_id", "column_name", "code_value")


def _crosswalk_code_keys(rows: Optional[pd.DataFrame]) -> list:
    """``.ms_crosswalk_code_keys()``: one key per row from the four code cells.

    The cells are rendered as text, a missing one as the empty string, and
    joined with a carriage return, as the prefill engine keys its columns.
    """
    if rows is None or len(rows) == 0:
        return []
    columns = []
    for name in _CROSSWALK_CODE_KEYS:
        if name in rows.columns:
            columns.append(["" if pd.isna(value) else str(value) for value in rows[name]])
        else:
            columns.append([""] * len(rows))
    return ["\r".join(parts) for parts in zip(*columns)]


def _crosswalk_code_prefills(
    before: Optional[pd.DataFrame], after: Optional[pd.DataFrame]
) -> pd.DataFrame:
    """``.ms_crosswalk_code_prefills()``: the code rows this call filled from a crosswalk.

    A NuSEDS prefill has provenance only when this call changed a blank code
    IRI, so the rows are found by comparing ``term_iri`` before and after the
    three prefills, position by position. The four code keys are the
    write-back address semantic suggestions use; keeping the prefill IRI
    beside them lets the review show alternatives without changing the final
    value already written into ``codes.csv``. Mirrors metasalmon's B-120.
    """
    empty = pd.DataFrame(columns=[*_CROSSWALK_CODE_KEYS, "prefill_iri"], dtype="object")
    if before is None or after is None or len(after) == 0 or len(before) != len(after):
        return empty
    if "term_iri" not in before.columns or "term_iri" not in after.columns:
        return empty
    old = ["" if pd.isna(value) else str(value).strip(READR_TRIM_CHARS) for value in before["term_iri"]]
    new = ["" if pd.isna(value) else str(value).strip(READR_TRIM_CHARS) for value in after["term_iri"]]
    filled = [not was and bool(now) for was, now in zip(old, new)]
    if not any(filled):
        return empty
    out = pd.DataFrame(
        {
            name: [after[name].iloc[position] if name in after.columns else None for position, keep in enumerate(filled) if keep]
            for name in _CROSSWALK_CODE_KEYS
        },
        dtype="object",
    )
    out["prefill_iri"] = [value for value, keep in zip(new, filled) if keep]
    return out


def _mark_crosswalk_suggestions(
    suggestions: Optional[pd.DataFrame], prefills: Optional[pd.DataFrame]
) -> Optional[pd.DataFrame]:
    """``.ms_mark_crosswalk_suggestions()``: the prefilled code slots' candidates stamped.

    Only candidates for rows this package itself filled get ``prefill_origin``
    (:data:`CROSSWALK_PREFILL_ORIGIN`) and ``prefill_iri``. The two columns
    travel in ``semantic_suggestions.csv``, outside the frozen target and
    assessment rows, so a later review can tell a crosswalk prefill from a
    caller's equally final IRI. Every other row carries a missing value in
    both, and a frame with no code slot or no matching row is returned as it
    came.
    """
    if suggestions is None or len(suggestions) == 0 or prefills is None or len(prefills) == 0:
        return suggestions
    if "target_sdp_file" not in suggestions.columns or "target_sdp_field" not in suggestions.columns:
        return suggestions
    code_slot = [
        (not pd.isna(file_name) and str(file_name) == "codes.csv")
        and (not pd.isna(field) and str(field) == "term_iri")
        for file_name, field in zip(suggestions["target_sdp_file"], suggestions["target_sdp_field"])
    ]
    if not any(code_slot):
        return suggestions
    positions = {}
    for position, key in enumerate(_crosswalk_code_keys(prefills)):
        positions.setdefault(key, position)
    matched = [
        positions.get(key) if is_code_slot else None
        for key, is_code_slot in zip(_crosswalk_code_keys(suggestions), code_slot)
    ]
    if all(position is None for position in matched):
        return suggestions
    stamped = suggestions.copy()
    stamped["prefill_origin"] = pd.Series(
        [pd.NA if position is None else CROSSWALK_PREFILL_ORIGIN for position in matched],
        index=stamped.index,
        dtype="object",
    )
    stamped["prefill_iri"] = pd.Series(
        [pd.NA if position is None else prefills["prefill_iri"].iloc[position] for position in matched],
        index=stamped.index,
        dtype="object",
    )
    return stamped


def _select_semantic_seed_codes(
    codes: Optional[pd.DataFrame],
    resource_map: Mapping,
    scope: str,
    dataset_id,
) -> Optional[pd.DataFrame]:
    """The ``codes.csv`` rows whose values get a semantic target under ``scope``.

    ``"none"`` seeds no code; ``"all"`` seeds every code; ``"factor"`` seeds the
    codes of the columns that look like a code list
    (:func:`_is_semantic_code_candidate`). The counterpart of metasalmon's
    ``.ms_select_semantic_seed_codes()``. Moved out of
    :func:`infer_salmon_datapackage_artifacts` unchanged for hub item B-327,
    because the review-packet exporter recovers a package's blank slots by
    running the discovery ``create_sdp()`` ran, under the same scope.
    """
    if scope == "none":
        return None
    if scope != "factor" or codes is None:
        return codes
    categorical_keys = []
    for resource_name, resource_df in resource_map.items():
        for column in resource_df.columns:
            if _is_semantic_code_candidate(
                str(column),
                resource_df[column],
            ):
                categorical_keys.append((dataset_id, resource_name, column))
    if categorical_keys:
        allowed = pd.MultiIndex.from_tuples(
            categorical_keys,
            names=["dataset_id", "table_id", "column_name"],
        )
        code_keys = pd.MultiIndex.from_frame(
            codes[["dataset_id", "table_id", "column_name"]]
        )
        return codes.loc[code_keys.isin(allowed)].copy()
    return codes.iloc[0:0].copy()


@deprecated_llm_entry_point("infer_salmon_datapackage_artifacts")
def infer_salmon_datapackage_artifacts(
    resources,
    dataset_id: str = "dataset-1",
    table_id: str = "table-1",
    guess_types: bool = True,
    seed_semantics: bool = True,
    semantic_sources: Optional[Sequence[str]] = None,
    semantic_max_per_role: int = 1,
    seed_verbose: bool = True,
    seed_codes: Optional[pd.DataFrame] = None,
    seed_table_meta: Optional[pd.DataFrame] = None,
    seed_dataset_meta: Optional[pd.DataFrame] = None,
    semantic_code_scope: str = "factor",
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
) -> Dict[str, object]:
    """
    Infer the in-memory artifacts needed to write a Salmon Data Package.

    This is the inspect-before-write entry point behind :func:`create_sdp`.
    It normalizes one DataFrame or a named resource mapping, infers dataset,
    table, dictionary, and code metadata, and optionally attaches deterministic
    or opt-in LLM semantic review output.

    Parameters
    ----------
    resources
        A DataFrame or named mapping of DataFrames.
    seed_semantics
        Retrieve semantic candidates when ``True``.
    semantic_sources
        ``None`` uses role-aware source defaults. Explicit values form a strict
        retrieval allowlist.
    llm_assess
        Enable LLM review. It has no effect when ``seed_semantics=False``.
    llm_context_files
        Local context paths used only when both semantic seeding and LLM review
        are enabled.

    Returns
    -------
    dict
        Resource and metadata DataFrames plus ``semantic_suggestions`` and
        ``semantic_llm_assessments`` when available.
    """
    if semantic_code_scope not in {"factor", "all", "none"}:
        raise ValueError(
            "semantic_code_scope must be 'factor', 'all', or 'none'."
        )
    resource_map = ensure_resource_mapping(resources, table_id=table_id)
    dict_df = infer_dictionary(
        resource_map,
        guess_types=guess_types,
        dataset_id=dataset_id,
        table_id=table_id,
        seed_semantics=False,
        semantic_sources=semantic_sources,
        semantic_max_per_role=semantic_max_per_role,
        seed_verbose=seed_verbose,
    )
    table_meta = normalize_table_meta(seed_table_meta) if seed_table_meta is not None else infer_table_metadata_from_resources(resource_map, dataset_id)
    codes = normalize_codes(seed_codes) if seed_codes is not None else infer_codes_from_resources(resource_map, dataset_id)
    # The legacy NuSEDS crosswalk prefills run exactly where metasalmon runs
    # them (.ms_infer_resource_artifact_context, package mode): after the codes
    # are settled and before semantic seeding, so a crosswalk-filled term_iri
    # both lands in codes.csv and suppresses a redundant code-level search.
    # Hub backlog #101/#102 and PARITY row 47: until S10 chunk B, NO crosswalk
    # was wired into this path at all — not even the estimate one R has wired
    # since the crosswalks landed.
    codes_before_prefill = None if codes is None else codes.copy()
    codes = _prefill_legacy_estimate_method_code_terms(codes, dictionary=dict_df)
    codes = _prefill_legacy_estimate_classification_code_terms(codes, dictionary=dict_df)
    codes = _prefill_legacy_enumeration_method_code_terms(codes, dictionary=dict_df)
    # Which blank code IRIs this call filled from a crosswalk (hub B-426, the
    # mirror of metasalmon's B-120). A filled row keeps its final IRI in
    # codes.csv, and its candidates below are stamped with the provenance that
    # keeps it in the review queue until a decision or a manual edit.
    crosswalk_prefills = _crosswalk_code_prefills(codes_before_prefill, codes)
    dataset_meta = (
        normalize_dataset_meta(seed_dataset_meta)
        if seed_dataset_meta is not None
        else infer_dataset_metadata_from_resources(resource_map, dataset_id)
    )

    semantic_suggestions = None
    semantic_llm_assessments = None
    if seed_semantics:
        if seed_verbose:
            print("Seeding semantic suggestions during infer_salmon_datapackage_artifacts().")
        from .semantics import suggest_semantics

        semantic_codes = _select_semantic_seed_codes(
            codes, resource_map, semantic_code_scope, dataset_id
        )
        if (
            semantic_codes is not None
            and len(semantic_codes)
            and len(crosswalk_prefills)
        ):
            # Only the temporary discovery input is blanked, so a crosswalk
            # prefill still gets a ranked shortlist. The package's codes keep
            # their final crosswalk IRIs; an explicit seed_codes term was never
            # blank, so it never enters this set.
            prefilled = set(_crosswalk_code_keys(crosswalk_prefills))
            blank = [key in prefilled for key in _crosswalk_code_keys(semantic_codes)]
            semantic_codes = semantic_codes.copy()
            semantic_codes.loc[blank, "term_iri"] = pd.NA

        dict_df = suggest_semantics(
            resource_map,
            dict_df,
            sources=semantic_sources,
            max_per_role=semantic_max_per_role,
            include_dwc=False,
            codes=semantic_codes,
            table_meta=table_meta,
            dataset_meta=dataset_meta,
            llm_assess=llm_assess,
            llm_provider=llm_provider,
            llm_model=llm_model,
            llm_api_key=llm_api_key,
            llm_base_url=llm_base_url,
            llm_reasoning_effort=llm_reasoning_effort,
            llm_top_n=llm_top_n,
            llm_context_files=llm_context_files,
            llm_context_text=llm_context_text,
            llm_timeout_seconds=llm_timeout_seconds,
            llm_request_fn=llm_request_fn,
        )
        semantic_suggestions = _mark_crosswalk_suggestions(
            dict_df.attrs.get("semantic_suggestions"), crosswalk_prefills
        )
        dict_df.attrs["semantic_suggestions"] = semantic_suggestions
        semantic_llm_assessments = dict_df.attrs.get(
            "semantic_llm_assessments"
        )
    elif llm_assess:
        warnings.warn(
            "LLM review options are ignored when seed_semantics=False.",
            UserWarning,
            # 3, not 2: the LLM deprecation scope (semantic_review_deprecation) wraps
            # this entry point, so its caller is one frame further out (hub B-327).
            stacklevel=3,
        )

    return {
        "resources": resource_map,
        "dataset_id": dataset_id,
        "dict": dict_df,
        "table_meta": table_meta,
        "codes": codes,
        "dataset_meta": dataset_meta,
        "semantic_suggestions": semantic_suggestions,
        "semantic_llm_assessments": semantic_llm_assessments,
    }


def _write_review_readme(package_path: Path, has_suggestions: bool) -> None:
    """The checklist ``create_sdp()`` writes into every package.

    Until the S5 port this told users to open the CSVs, which is the path the
    whole stream exists to replace: a spreadsheet edit leaves no record of *why*
    a term was chosen. It now hands over the Python calls in order, each of
    which prints the call for the next step. The spreadsheet path is still
    supported and still described -- as the fallback, with the reason it is the
    fallback.
    """
    if has_suggestions:
        steps = [
            "Decide the semantic IRIs:  review = review_semantics(pkg_path)",
            "   Print `review` to see each unfilled slot with its ranked "
            "candidates and their definitions. Each candidate prints the exact "
            "accept_suggestion() call that takes it -- paste the one you want. "
            'If none fits, paste the printed reject_suggestion(..., reason="...") '
            "call; the reason is recorded in the package.",
            "Write those decisions into the package:  "
            "apply_sdp_semantics(pkg_path, review)",
        ]
    else:
        steps = [
            "No semantic_suggestions.csv was written for this package, so there "
            "is no shortlist to review. Set an IRI you already know with "
            'set_sdp_column(pkg_path, "<column>", term_iri="..."), or request a '
            "new term rather than forcing a bad match.",
        ]
    steps.extend(
        [
            "Fill in the free text and any remaining gaps:  "
            "review_metadata(pkg_path)",
            "   It lists every field that still blocks validation -- "
            "placeholders, blank required fields, and required IRIs no "
            "candidate was ever found for -- and prints the set_sdp_*() call "
            "that fills each one. Replace the <...> in the printed call with "
            "the real value and paste it.",
            "Validate:  validate_salmon_datapackage(pkg_path, require_iris=True). "
            "It passes only once every placeholder and REVIEW: marker is gone.",
            "Rebuild EDH XML from the finalized package with "
            "write_edh_xml_from_sdp(pkg_path), if you need it.",
        ]
    )
    lines = [
        "SALMON DATA PACKAGE REVIEW",
        "",
        "Do this review in Python. Every step below prints the exact call for",
        "the next one, so pasting those calls into a script leaves a record of",
        "what you decided and why -- which is the one thing editing the CSVs in",
        "a spreadsheet cannot give you.",
        "",
        'Throughout, pkg_path is the folder this file is in:  pkg_path = "..."',
        "",
    ]
    number = 0
    for step in steps:
        if step.startswith("   "):
            # A continuation of the step above it, so it keeps no number.
            lines.append(step)
            continue
        number += 1
        lines.append(f"{number}. {step}")
    lines.extend(
        [
            "",
            "The authoritative files are metadata/column_dictionary.csv and",
            "metadata/tables.csv; semantic_suggestions.csv is the evidence",
            "trail, including the decision and reason once you apply them.",
            "",
            "Editing metadata/*.csv in a spreadsheet still works and is still",
            "supported. It is the fallback, not the recommended path: a",
            "spreadsheet edit leaves no record of why a term was chosen. If you",
            "do use one, save the files back as CSV, then rewrite the package",
            "before validating it, so that datapackage.json agrees with them:",
            "  pkg = read_salmon_datapackage(pkg_path)",
            '  write_salmon_datapackage(pkg["resources"], pkg["dataset"],',
            '                           pkg["tables"], pkg["dictionary"],',
            '                           codes=pkg["codes"], path=pkg_path,',
            "                           overwrite=True)",
            "",
            "Share the complete package directory or a zip of that directory.",
        ]
    )
    # Rendered to bytes before anything on disk is touched, then installed by
    # staged-sibling rename (hub queue B-179, the mirror of metasalmon's B-111).
    # A re-run of ``create_sdp()`` cannot reproduce a copy of this file that a
    # user annotated, so an abort mid-rewrite used to destroy the one file here
    # a user may have edited.
    atomic_write(
        _text_file_bytes("\n".join(lines) + "\n"),
        package_path / "README-review.txt",
    )


def _mark_review_iri(value):
    if not _has_value(value):
        return value
    text = str(value)
    return text if _is_review_iri(text) else f"REVIEW:{text}"


def _auto_apply_package_suggestions(artifacts: dict, llm_assess: bool) -> None:
    suggestions = artifacts.get("semantic_suggestions")
    if not isinstance(suggestions, pd.DataFrame) or suggestions.empty:
        return
    from .semantics import (
        _table_suggestion_is_compatible,
        apply_semantic_suggestions,
    )

    strategy = "llm" if llm_assess else "top"

    # WHICH ROLES `create_sdp()` MAY PREFILL, and it is not one list.
    #
    # Deterministic ("top") path: every role, with no role filter at all. The
    # gate is per-suggestion rather than per-role -- `_filter_auto_apply_
    # suggestions()` runs `_measurement_suggestion_is_compatible()`, which for
    # `constraint_iri` and `statistical_modifier_iri` demands that the
    # COLUMN'S OWN name, label or description name the qualifier or the
    # aggregation. A `mean_wild_spawner_count` column earns both; a bare
    # `count` column earns neither, whatever the retrieval returns.
    #
    # LLM path: the four core roles only. A reviewed accept is not a licence to
    # auto-apply the two roles that change what the variable IS -- a mean
    # weight and a maximum weight are different variables, which is why
    # sdp-0.3.0 moved the modifier into the dictionary.
    #
    # This is metasalmon's split, adopted here on Brett's Q16 ruling
    # (2026-08-24, "Yeah lets go the R way") -- PARITY.md row 57, which the
    # ruling retires. R reaches it through two different filter helpers
    # (`.ms_filter_auto_apply_suggestions()` for "top",
    # `.ms_prepare_llm_auto_apply_suggestions()` with
    # `.ms_create_sdp_llm_auto_apply_roles()` for "llm"); the shape differs,
    # the role sets do not. Row 57 described R as calling
    # `apply_semantic_suggestions()` with "no role restriction", which is true
    # of the deterministic path only -- porting that unconditionally would have
    # widened the LLM path past R and re-opened the divergence in the other
    # direction.
    auto_roles = ["variable", "property", "entity", "unit"] if llm_assess else None
    before = artifacts["dict"].copy()
    applied = apply_semantic_suggestions(
        artifacts["dict"],
        suggestions=suggestions,
        strategy=strategy,
        roles=auto_roles,
        overwrite=False,
        verbose=False,
    )
    # Every slot the prefill can fill is marked, which is the property Brett's
    # Q16 ruling turned on: a deterministic prefill has to be REVIEW-visible,
    # or it is an unreviewed IRI in a slot the user never asked about. A port
    # that filled `constraint_iri` without marking it would have taken the
    # behaviour and dropped the reason for it.
    #
    # `constraint_iri` and `statistical_modifier_iri` join the four core roles
    # here rather than being marked separately: the predicate below is
    # "this apply filled a slot that was empty", which is exactly what
    # `.ms_mark_reviewed_dictionary_iris()` marks in R (it re-checks the
    # applied value against the suggestion IRI, equivalent here because "top"
    # is single-winner per role -- the multi-constraint semicolon join in
    # `apply_semantic_suggestions()` is reviewed/LLM-only, and the LLM path
    # does not reach these two roles at all).
    role_fields = {
        "variable": "term_iri",
        "property": "property_iri",
        "entity": "entity_iri",
        "unit": "unit_iri",
        "constraint": "constraint_iri",
        "statistical_modifier": "statistical_modifier_iri",
    }
    for field in role_fields.values():
        was_missing = before[field].apply(lambda value: not _has_value(value))
        is_filled = applied[field].apply(_has_value)
        applied.loc[was_missing & is_filled, field] = applied.loc[
            was_missing & is_filled, field
        ].map(_mark_review_iri)
    artifacts["dict"] = applied

    selected = suggestions.copy()
    if llm_assess:
        if {"llm_selected", "llm_decision"} <= set(selected.columns):
            selected = selected[
                selected["llm_selected"].fillna(False).astype(bool)
                & (selected["llm_decision"] == "accept")
            ]
        else:
            selected = selected.iloc[0:0]
    table_contract = {
        "target_scope",
        "target_sdp_file",
        "target_sdp_field",
        "dictionary_role",
    }
    if table_contract <= set(selected.columns):
        table_rows = selected[
            (selected["target_scope"] == "table")
            & (selected["target_sdp_file"] == "tables.csv")
            & (selected["target_sdp_field"] == "observation_unit_iri")
            & (selected["dictionary_role"] == "entity")
        ]
    else:
        table_rows = selected.iloc[0:0]
    for _, suggestion in table_rows.iterrows():
        mask = (
            artifacts["table_meta"]["dataset_id"].astype(str)
            == str(suggestion.get("dataset_id"))
        ) & (
            artifacts["table_meta"]["table_id"].astype(str)
            == str(suggestion.get("table_id"))
        )
        missing = artifacts["table_meta"]["observation_unit_iri"].apply(
            lambda value: not _has_value(value)
        )
        compatible = artifacts["table_meta"].apply(
            lambda table_row: _table_suggestion_is_compatible(
                suggestion,
                table_row,
            ),
            axis=1,
        )
        rows = mask & missing & compatible
        if rows.any() and _has_value(suggestion.get("iri")):
            artifacts["table_meta"].loc[
                rows, "observation_unit_iri"
            ] = _mark_review_iri(suggestion["iri"])
            if "label" in suggestion and _has_value(suggestion.get("label")):
                label_missing = artifacts["table_meta"][
                    "observation_unit"
                ].apply(lambda value: not _has_value(value) or _is_review_value(value))
                artifacts["table_meta"].loc[
                    rows & label_missing, "observation_unit"
                ] = suggestion["label"]


@deprecated_llm_entry_point("create_sdp")
def create_sdp(
    resources,
    path: Optional[str] = None,
    dataset_id: str = "dataset-1",
    table_id: str = "table_1",
    guess_types: bool = True,
    seed_semantics: bool = True,
    semantic_sources: Optional[Sequence[str]] = None,
    semantic_max_per_role: int = 1,
    seed_verbose: bool = True,
    seed_codes: Optional[pd.DataFrame] = None,
    seed_table_meta: Optional[pd.DataFrame] = None,
    seed_dataset_meta: Optional[pd.DataFrame] = None,
    semantic_code_scope: str = "factor",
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
    check_updates: bool = False,
    format: str = "csv",
    overwrite: bool = False,
    include_edh_xml: bool = False,
    prune: bool = False,
) -> Path:
    """
    Create a review-ready Salmon Data Package in one call.

    The function infers package artifacts, optionally seeds semantic
    suggestions, writes the canonical ``data/`` and ``metadata/`` layout, and
    adds a review checklist. Inferred IRIs retain the ``REVIEW:`` marker.

    LLM assessment is strictly opt-in through ``llm_assess=True``. Supplying
    context without enabling assessment warns and makes no provider request.
    ``overwrite=True`` replaces only directories recognized as owned package
    directories, and since the 0.2.0 rung it replaces only the files the writer
    owns within them: reviewed sidecars in an existing package survive a
    rewrite. Pass ``prune=True`` (which requires ``overwrite=True``) to delete
    everything else, after the new package is in place. That stops where the old
    ``tables.csv`` cannot be read and data files would go. See
    :func:`write_salmon_datapackage`.

    A ``semantic_suggestions.csv`` that records review decisions is not lost with
    ``overwrite=True``, and a warning says where it is. Without new suggestions it stays as
    it is. With new ones, a copy of it is saved as ``semantic_suggestions-reviewed.csv``
    (or ``-reviewed-2.csv``, and so on). ``prune=True`` deletes it, after a warning.

    The temporal coverage written to ``metadata/dataset.csv``
    (``temporal_start`` and ``temporal_end``) is inferred from the columns
    whose name suggests a date or a time, leaving out administrative dates
    such as ``process_date``. A date or datetime column contributes its dates.
    A text column contributes the values spelled ``2001-05-06``,
    ``05/06/2001`` (month first), ``2001/05/06``, ``06-May-2001`` or
    ``06-May-01``, with or without a time after the date; a day-first
    ``25/12/2001`` is not read, because ``03/04/2001`` could not be told from a
    month-first date. A table with no date to read falls back on its year
    columns: 1 January of the earliest year to 31 December of the latest. A
    year column has a name that says year (``year``, ``brood_year``,
    ``RETURN_YR``), values that are all whole numbers from 1800 to 2500, and
    the role ``temporal``. Any other column of numbers contributes nothing.
    Correct the two fields with :func:`set_sdp_dataset`.

    Returns
    -------
    pathlib.Path
        Path to the created package directory.
    """
    if llm_context_files is not None:
        from .llm_review import validate_context_files

        validate_context_files(llm_context_files)
    if (llm_context_files is not None or llm_context_text is not None) and not llm_assess:
        warnings.warn(
            "LLM context is ignored unless llm_assess=True.",
            UserWarning,
            # 3, not 2: the LLM deprecation scope (semantic_review_deprecation) wraps
            # this entry point, so its caller is one frame further out (hub B-327).
            stacklevel=3,
        )
    if path is None or not str(path).strip():
        safe_id = re.sub(r"[^A-Za-z0-9._-]+", "-", dataset_id).strip("-")
        path = str(Path.cwd() / f"{safe_id}-sdp")
    if check_updates:
        from .version_check import check_for_updates

        check_for_updates(quiet=False)

    artifacts = infer_salmon_datapackage_artifacts(
        resources=resources,
        dataset_id=dataset_id,
        table_id=table_id,
        guess_types=guess_types,
        seed_semantics=seed_semantics,
        semantic_sources=semantic_sources,
        semantic_max_per_role=semantic_max_per_role,
        seed_verbose=seed_verbose,
        seed_codes=seed_codes,
        seed_table_meta=seed_table_meta,
        seed_dataset_meta=seed_dataset_meta,
        semantic_code_scope=semantic_code_scope,
        llm_assess=llm_assess,
        llm_provider=llm_provider,
        llm_model=llm_model,
        llm_api_key=llm_api_key,
        llm_base_url=llm_base_url,
        llm_reasoning_effort=llm_reasoning_effort,
        llm_top_n=llm_top_n,
        llm_context_files=llm_context_files,
        llm_context_text=llm_context_text,
        llm_timeout_seconds=llm_timeout_seconds,
        llm_request_fn=llm_request_fn,
    )
    _auto_apply_package_suggestions(artifacts, llm_assess=llm_assess)
    pkg_path = write_salmon_datapackage(
        resources=artifacts["resources"],
        dataset_meta=artifacts["dataset_meta"],
        table_meta=artifacts["table_meta"],
        dict_df=artifacts["dict"],
        codes=artifacts["codes"],
        path=path,
        format=format,
        overwrite=overwrite,
        prune=prune,
    )

    # ``create_sdp()`` writes these itself, after the generic writer has run,
    # so they are deliberately absent from the writer's managed paths — that is
    # what preserves a reviewed copy on a rewrite. They still need the same
    # containment check. Without it, a ``metadata/`` that is a symbolic link
    # would carry the EDH install outside the package, and a symlinked sidecar
    # would be replaced silently where it should be refused.
    #
    # Each of the three is rendered to bytes and then installed by
    # ``atomic_io.atomic_write()``, so an abort during a render leaves the
    # previous file byte-intact (hub queue B-179, the mirror of metasalmon's
    # B-111). That is one ``os.replace`` of a same-directory stage. The writer
    # never opens the destination, so an external hard link to a sidecar keeps
    # its own inode and content, which is the protection the deleted
    # ``_replace_create_output()`` existed for. They are three separate
    # transactions rather than one set, for the reasons the R half gives. They
    # are independent files written at different points in this function. The
    # harm the fix removes is a DESTROYED file, not a partly updated group. And
    # the suggestions branch can delete rather than write, which a write set
    # cannot express. Pinned by tests/test_create_sdp_sidecar_atomicity.py.
    _assert_managed_paths_contained(
        pkg_path,
        [
            pkg_path / "README-review.txt",
            pkg_path / "semantic_suggestions.csv",
            pkg_path / "metadata" / "metadata-edh-hnap.xml",
        ],
    )

    suggestions = artifacts.get("semantic_suggestions")
    suggestions_path = pkg_path / "semantic_suggestions.csv"
    has_suggestions = isinstance(suggestions, pd.DataFrame) and not suggestions.empty
    # ``create_sdp()`` owns this file, so it replaces its own stale copy; the generic
    # writer's managed-path inventory deliberately does not know about it.
    has_suggestions = _install_suggestions(
        suggestions_path, _suggestions_csv_bytes(suggestions) if has_suggestions else None
    )
    _write_review_readme(
        pkg_path,
        has_suggestions=has_suggestions,
    )

    if include_edh_xml:
        from .edh_xml import _edh_hnap_xml_bytes

        output = pkg_path / "metadata" / "metadata-edh-hnap.xml"
        # The whole package is read, and the XML rendered, BEFORE anything on
        # disk is touched. So a read or parse failure anywhere in the package
        # leaves the previous XML in place, as a failure in the builder does.
        # Before B-179 this read ran after the old file had been unlinked,
        # which made this the widest window of the three and wider than R's,
        # since R builds from the in-memory artifacts. The read is kept rather
        # than replaced by those artifacts, because the builder must go on
        # seeing the frame it has always seen. The frame before the write is
        # not the same thing. Measured: a caller-seeded ``temporal_end``
        # Timestamp renders as ``2002-06-30 00:00:00`` from memory and as
        # ``2002-06-30`` from the written package. Switching frames would
        # change what the XML says, and this fix must not do that.
        package = read_salmon_datapackage(pkg_path)
        payload = _edh_hnap_xml_bytes(package["dataset"])
        # The builder created this directory itself when it wrote here
        # directly. The render now goes to a scratch file, so the directory has
        # to exist before the install.
        output.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(payload, output)
        if _collect_review_issues(package):
            warnings.warn(
                "Created EDH XML is a draft because package metadata still "
                "contains unresolved review values. Review the package and "
                "run write_edh_xml_from_sdp() to rebuild it.",
                UserWarning,
                # 3, not 2: the LLM deprecation scope (semantic_review_deprecation) wraps
                # this entry point, so its caller is one frame further out (hub B-327).
                stacklevel=3,
            )
    return pkg_path


def create_salmon_datapackage_from_data(
    resources,
    path: str,
    dataset_id: str = "dataset-1",
    table_id: str = "table-1",
    guess_types: bool = True,
    seed_semantics: bool = True,
    semantic_sources: Optional[Sequence[str]] = (
        "smn",
        "gcdfo",
        "ols",
        "nvs",
    ),
    semantic_max_per_role: int = 1,
    seed_verbose: bool = True,
    seed_codes: Optional[pd.DataFrame] = None,
    seed_table_meta: Optional[pd.DataFrame] = None,
    seed_dataset_meta: Optional[pd.DataFrame] = None,
    format: str = "csv",
    overwrite: bool = False,
    include_edh_xml: bool = False,
    edh_profile: str = "dfo_edh_hnap",
    edh_xml_path: Optional[str] = None,
    **kwargs,
) -> Path:
    """Deprecated one-shot wrapper with its legacy call contract preserved."""
    warnings.warn(
        "create_salmon_datapackage_from_data() is deprecated; use create_sdp().",
        DeprecationWarning,
        stacklevel=2,
    )
    package_path = create_sdp(
        resources=resources,
        path=path,
        dataset_id=dataset_id,
        table_id=table_id,
        guess_types=guess_types,
        seed_semantics=seed_semantics,
        semantic_sources=semantic_sources,
        semantic_max_per_role=semantic_max_per_role,
        seed_verbose=seed_verbose,
        seed_codes=seed_codes,
        seed_table_meta=seed_table_meta,
        seed_dataset_meta=seed_dataset_meta,
        format=format,
        overwrite=overwrite,
        include_edh_xml=False,
        **kwargs,
    )
    if include_edh_xml:
        from .edh_xml import edh_build_iso19139_xml

        default_name = (
            "metadata-edh-hnap.xml"
            if edh_profile == "dfo_edh_hnap"
            else "metadata-iso19139.xml"
        )
        output = (
            Path(edh_xml_path)
            if edh_xml_path is not None
            else package_path / default_name
        )
        package = read_salmon_datapackage(package_path)
        edh_build_iso19139_xml(
            package["dataset"],
            output_path=output,
            profile=edh_profile,
        )
    return package_path


def _validation_row_context(frame: pd.DataFrame, position: int, id_fields) -> str:
    """Mirror ``.ms_validation_row_context``: ``row N (field=value, ...)``."""
    bits = []
    for field in id_fields:
        if field not in frame.columns:
            continue
        value = scalar_text(frame[field].iloc[position])
        if value:
            bits.append(f"{field}={value}")
    if not bits:
        return f"row {position + 1}"
    return f"row {position + 1} ({', '.join(bits)})"


def _collect_review_placeholder_issues(
    frame: object, source_name: str, id_fields=()
) -> list[str]:
    """Mirror ``.ms_collect_review_placeholder_issues``: strict-mode messages
    for every unresolved ``MISSING METADATA:`` / ``MISSING DESCRIPTION:`` /
    ``REVIEW REQUIRED:`` placeholder left in one metadata file."""
    if not isinstance(frame, pd.DataFrame) or len(frame) == 0:
        return []
    messages = []
    for field in frame.columns:
        for position in range(len(frame)):
            value = frame[field].iloc[position]
            if pd.isna(value) or not is_review_placeholder(value):
                continue
            context = _validation_row_context(frame, position, id_fields)
            messages.append(
                f"{source_name} {context} field {field} still contains an "
                f"unresolved review placeholder ({value}). Replace it before "
                "final validation."
            )
    return messages


def _collect_missing_table_observation_unit_iri_issues(
    table_meta: object, source_name: str = "metadata/tables.csv"
) -> list[str]:
    """Mirror ``.ms_collect_missing_table_observation_unit_iri_issues``."""
    if not isinstance(table_meta, pd.DataFrame) or len(table_meta) == 0:
        return []

    # A ``tables.csv`` without the column is blank in every row, which is the
    # rule :func:`_collect_blank_required_metadata_fields` applies to the
    # schema-required fields. This used to return nothing for an absent
    # column, so strict validation refused a blank IRI and passed a file that
    # never declared the field (Codex review of metasalmon #111; ported here
    # as hub B-124).
    declared = "observation_unit_iri" in table_meta.columns
    messages = []
    for position in range(len(table_meta)):
        if declared and scalar_text(
            table_meta["observation_unit_iri"].iloc[position]
        ):
            continue
        context = _validation_row_context(
            table_meta, position, ("table_id", "file_name")
        )
        messages.append(
            f"{source_name} {context} field observation_unit_iri is blank. "
            "Final validation requires a resolved table observation-unit IRI."
        )
    return messages


def _package_metadata_frames(
    package: Dict[str, object]
) -> Dict[str, Dict[str, object]]:
    """The four metadata frames a loaded package carries, keyed by file name.

    Mirrors ``.ms_package_metadata_frames()``: each entry carries the issue
    category, the source name validation messages use, and the fields that
    identify a row in that file. One spelling, shared by the metasalmon #49
    collectors, so a message and its issue row cannot name different files.
    """
    return {
        "dataset.csv": {
            "frame": package.get("dataset"),
            "issue_type": "dataset",
            "source": "metadata/dataset.csv",
            "id_fields": ("dataset_id",),
        },
        "tables.csv": {
            "frame": package.get("tables"),
            "issue_type": "tables",
            "source": "metadata/tables.csv",
            "id_fields": ("table_id", "file_name"),
        },
        "column_dictionary.csv": {
            "frame": package.get("dictionary"),
            "issue_type": "dictionary",
            "source": "metadata/column_dictionary.csv",
            "id_fields": ("table_id", "column_name"),
        },
        "codes.csv": {
            "frame": package.get("codes"),
            "issue_type": "codes",
            "source": "metadata/codes.csv",
            "id_fields": ("table_id", "column_name", "code_value"),
        },
    }


BLANK_REQUIRED_COLUMNS = (
    "file",
    "issue_type",
    "field",
    "table_id",
    "column_name",
    "message",
)


def _blank_required_row_text(frame: pd.DataFrame, field: str, position: int):
    """One identifying cell of a blank-required row, or ``None``."""
    if field not in frame.columns:
        return None
    text = scalar_text(frame[field].iloc[position])
    return text if text else None


def _collect_blank_required_metadata_fields(
    package: Dict[str, object], keys: bool = False
) -> pd.DataFrame:
    """Rows whose schema-required fields are blank (metasalmon #49).

    Mirrors ``.ms_collect_blank_required_metadata_fields()``. ``keys=True``
    scans the fields that address a row (``METADATA_KEY_FIELDS``);
    ``False`` scans the other ``constraints.required`` fields -- the same set
    :func:`~metasalmonpy.sdp_field_setters.review_metadata` reports, read from
    the same schema parse, so the two cannot disagree about which fields
    block. Blank means missing or whitespace: a ``MISSING ...:`` placeholder is
    not blank and has its own collector, so no field is reported twice. Rows
    come back in schema order, then file order; nothing here sorts.

    The schema read is the one ``review_metadata()`` reads
    (``_schema_source()``). Under the shipped schema settings that is the
    bundled copy, so no network is reached for it. Under a schema the settings
    select it is that schema, as the writers read it (hub B-215).
    """
    # Deferred so that ``package_io`` keeps no module-level dependency on
    # ``sdp_field_setters``; that module already reaches back into this one
    # the same way.
    from .sdp_field_setters import (
        METADATA_KEY_FIELDS,
        METADATA_SCHEMA_TABLES,
        _schema_source,
    )
    from .sdp_schema import sdp_schema_required_field_names

    found: list[dict] = []
    for file_name, spec in _package_metadata_frames(package).items():
        frame = spec["frame"]
        if not isinstance(frame, pd.DataFrame) or len(frame) == 0:
            continue

        key_fields = set(METADATA_KEY_FIELDS.get(file_name, ()))
        required = sdp_schema_required_field_names(
            METADATA_SCHEMA_TABLES[file_name], source=_schema_source()
        )
        if keys:
            fields = [name for name in required if name in key_fields]
        else:
            fields = [name for name in required if name not in key_fields]
        for field in fields:
            # A column the file does not have is blank in every row. The
            # canonical reader adds a missing column as NA for the dictionary
            # and codes and reads dataset.csv and tables.csv as written, so
            # scanning only the columns present reported an absent required
            # column in two files and passed it in the other two (Codex review
            # of metasalmon #111). One rule for all four, and the same rule
            # ``review_metadata()`` applies by aligning each frame before it
            # scans.
            declared = field in frame.columns
            for position in range(len(frame)):
                if declared and scalar_text(frame[field].iloc[position]):
                    continue
                context = _validation_row_context(
                    frame, position, spec["id_fields"]
                )
                found.append(
                    {
                        "file": file_name,
                        "issue_type": spec["issue_type"],
                        "field": field,
                        "table_id": _blank_required_row_text(
                            frame, "table_id", position
                        ),
                        "column_name": _blank_required_row_text(
                            frame, "column_name", position
                        ),
                        "message": (
                            f"{spec['source']} {context} field {field} is "
                            "required by the SDP schema and blank. "
                            + (
                                "A row without its key cannot be addressed."
                                if keys
                                else "Fill it before final validation."
                            )
                        ),
                    }
                )
    return pd.DataFrame(found, columns=list(BLANK_REQUIRED_COLUMNS))


def _validate_optional_sdp_semantic_artifacts(path: Union[str, Path]) -> bool:
    """Mirror ``.ms_validate_optional_sdp_semantic_artifacts`` (metasalmon #49).

    The optional artifacts under ``metadata/semantic/``: SSSOM mapping sets and
    ordered measurement decompositions. Each has had its own validator since it
    shipped, and until #49 only the KNB publication and archive paths called
    them -- so ``validate_salmon_datapackage()`` reported success over a
    manifest whose SHA-256 no longer matched its bytes. Presence is detected as
    those two paths detect it, by the managed file names and never by scanning
    the directory, so an editor backup or an unapproved draft there stays local
    and unread. A dangling symlink counts as present, as it does for
    observation structures: a package that points at an artifact it cannot read
    is refused, not passed.
    """
    from .measurement_decompositions import (
        SDP_DECOMPOSITION_CSV_PATH,
        SDP_DECOMPOSITION_MANIFEST_PATH,
        validate_sdp_measurement_decompositions,
    )
    from .sdp_methods import _is_symlink
    from .sssom import validate_sdp_sssom

    root = Path(path)

    def present(relative: str) -> bool:
        candidate = root / relative
        return candidate.exists() or _is_symlink(candidate)

    if present("metadata/semantic/mapping-sets.json"):
        validate_sdp_sssom(root)
    if present(SDP_DECOMPOSITION_MANIFEST_PATH) or present(
        SDP_DECOMPOSITION_CSV_PATH
    ):
        validate_sdp_measurement_decompositions(root)
    return True


def _collect_review_iri_issues(frame: object, source_name: str) -> list[str]:
    """Mirror ``.ms_collect_review_iri_issues``: REVIEW-prefixed values left
    in any ``*_iri`` column of one metadata file."""
    if not isinstance(frame, pd.DataFrame) or len(frame) == 0:
        return []
    messages = []
    for field in frame.columns:
        if not str(field).endswith("_iri"):
            continue
        for position in range(len(frame)):
            value = frame[field].iloc[position]
            if pd.isna(value) or not _is_review_iri(value):
                continue
            messages.append(
                f"{source_name} row {position + 1} field {field} still "
                f"contains a REVIEW-prefixed IRI ({value}). Remove the REVIEW "
                "prefix only after final manual validation."
            )
    return messages


def _collect_absolute_iri_issues(
    frame: object, source_name: str, excluded_fields=()
) -> list[str]:
    """Strict metadata shape checks; existing marker/placement owners stay put."""
    if not isinstance(frame, pd.DataFrame) or len(frame) == 0:
        return []
    messages = []
    for field in frame.columns:
        if not str(field).endswith("_iri") or field in excluded_fields:
            continue
        for position, value in enumerate(frame[field]):
            if pd.isna(value):
                continue
            text = str(value)
            if not text or _is_review_iri(text):
                continue
            if not _absolute_iri_shape(text):
                messages.append(
                    f"{source_name} row {position + 1} field {field} is not an "
                    f"absolute IRI: {_quoted_cell(text)}."
                )
    return messages


def _collect_review_issues(package: Dict[str, object]) -> list[str]:
    """Every unresolved review signal across the package's metadata frames.

    Placeholders, blank table observation-unit IRIs, and REVIEW-prefixed
    IRIs, with R's message texts. The EDH XML gates build on this;
    ``validate_salmon_datapackage()``'s strict path composes the same
    collectors itself so its issue set stays R-shaped.
    """
    dataset = package.get("dataset")
    tables = package.get("tables")
    dictionary = package.get("dictionary")
    codes = package.get("codes")
    return (
        _collect_review_placeholder_issues(
            dataset, "metadata/dataset.csv", ("dataset_id",)
        )
        + _collect_review_placeholder_issues(
            tables, "metadata/tables.csv", ("table_id", "file_name")
        )
        + _collect_missing_table_observation_unit_iri_issues(tables)
        + _collect_review_placeholder_issues(
            dictionary,
            "metadata/column_dictionary.csv",
            ("table_id", "column_name"),
        )
        + _collect_review_placeholder_issues(
            codes, "metadata/codes.csv", ("table_id", "column_name", "code_value")
        )
        + _collect_review_iri_issues(dataset, "metadata/dataset.csv")
        + _collect_review_iri_issues(tables, "metadata/tables.csv")
        + _collect_review_iri_issues(dictionary, "metadata/column_dictionary.csv")
        + _collect_review_iri_issues(codes, "metadata/codes.csv")
    )


def _collect_placement_iri_issues(
    meta: object,
    source_name: str,
    id_fields,
    fields=("method_iri", "protocol_iri"),
) -> list[str]:
    """Mirror ``.ms_collect_placement_iri_issues``.

    sdp-0.3.0 moved methods and protocols onto ``tables.csv`` and
    ``dataset.csv``, so those fields need the same absolute-IRI check the
    dictionary's IRI columns get. Without it a table could claim
    ``methods/weir-count`` and validate cleanly: the base schema accepts any
    string, and the observation-structure validator that does check IRI shape
    only runs when the optional structure sidecars exist.
    """
    from .sdp_methods import _is_absolute_iri, _is_blank as _placement_blank

    if not isinstance(meta, pd.DataFrame) or len(meta) == 0:
        return []
    messages = []
    for field in fields:
        if field not in meta.columns:
            continue
        for position in range(len(meta)):
            value = meta[field].iloc[position]
            if _placement_blank(value):
                continue
            # ``REVIEW:`` markers have their own dedicated reporting path.
            if _is_review_iri(value):
                continue
            if not _is_absolute_iri(value):
                context = _validation_row_context(meta, position, id_fields)
                messages.append(
                    f"{source_name} {context} field {field} is not an "
                    f"absolute IRI: {_quoted_cell(value)}."
                )
    return messages


# The five columns of R's issue tibble, in R's order. Until S10 chunk D only
# the ``columns`` category was populated here and every other finding raised
# at the first structural problem with an untyped string (PARITY.md row 41 /
# hub backlog #91); ``_collect_package_validation_issues`` below now
# accumulates all eight typed categories and the validator aborts once,
# exactly as ``.ms_collect_package_validation_issues()`` does.
_ISSUE_COLUMNS = ["issue_type", "table_id", "column_name", "value", "message"]


def _trimmed_unique(values) -> list[str]:
    """R's ``trimmed_unique()``: trim, drop NA/blank, unique preserving order."""
    out: list[str] = []
    for value in values:
        if pd.isna(value):
            continue
        text = str(value).strip(READR_TRIM_CHARS)
        if text and text not in out:
            out.append(text)
    return out


def _drop_blank(values) -> list[str]:
    """R's ``drop_blank()``: the ``trimmed_unique`` tail for canonical tokens."""
    out: list[str] = []
    for value in values:
        if value is None or (isinstance(value, float) and value != value):
            continue
        if value != "" and value not in out:
            out.append(value)
    return out


def _detect_wide_columns(column_names) -> list[str]:
    """Mirror ``.ms_detect_wide_columns()`` — thresholds exact.

    Column names that look like data values rather than variable names: bare
    year-like names, or a shared stem with numeric suffixes, across **three
    or more** columns (so an ordinary ``x2``/``x3`` pair is not flagged).
    Feeds a warning, never an issue: the SDP may accept untidy data, it must
    simply stop implying it checked (metasalmon 0.2.6).
    """
    names: list[str] = []
    for name in column_names:
        if pd.isna(name):
            continue
        text = str(name).strip(READR_TRIM_CHARS)
        if text:
            names.append(text)
    if len(names) < 3:
        return []

    year_like = [name for name in names if re.match(r"^[Xx]?(19|20)[0-9]{2}$", name)]
    if len(year_like) >= 3:
        return sorted(year_like)

    # A shared stem with numeric tails: count_1998, count_1999, count_2000.
    stems = [re.sub(r"[_.-]?[0-9]+$", "", name) for name in names]
    numeric_tail = [stem != name for stem, name in zip(stems, names)]
    if not any(numeric_tail):
        return []
    tally: dict[str, int] = {}
    for stem, tail in zip(stems, numeric_tail):
        if tail:
            tally[stem] = tally.get(stem, 0) + 1
    repeated = {stem for stem, count in tally.items() if count >= 3}
    if not repeated:
        return []
    return sorted(
        name
        for name, stem, tail in zip(names, stems, numeric_tail)
        if tail and stem in repeated
    )


def _collect_unresolved_placeholders(package: Dict[str, object]) -> list[str]:
    """Mirror ``.ms_collect_unresolved_placeholders()``.

    Metadata fields still holding a ``MISSING METADATA:`` / ``MISSING
    DESCRIPTION:`` / ``REVIEW REQUIRED:`` marker, reported as
    ``file$column`` so a user can go straight to the cell.
    """
    found: list[str] = []
    for file_name, key in (
        ("dataset.csv", "dataset"),
        ("tables.csv", "tables"),
        ("column_dictionary.csv", "dictionary"),
        # The strict path scans codes for the same markers, so omitting it
        # here would leave part of the default-mode behaviour silently
        # conditional on ``require_iris``.
        ("codes.csv", "codes"),
    ):
        frame = package.get(key)
        if not isinstance(frame, pd.DataFrame) or len(frame) == 0:
            continue
        for column in frame.columns:
            if any(is_review_placeholder(value) for value in frame[column]):
                entry = f"{file_name}${column}"
                if entry not in found:
                    found.append(entry)
    return sorted(found)


def _nonempty_text_values(value) -> list[str]:
    """R's ``.ms_nonempty_text_values()``: flatten, trim, drop blanks, unique."""
    flat: list = []

    def _flatten(item):
        if isinstance(item, (list, tuple, set, pd.Series)):
            for element in item:
                _flatten(element)
        elif isinstance(item, dict):
            for element in item.values():
                _flatten(element)
        else:
            flat.append(item)

    _flatten(value)
    out: list[str] = []
    for item in flat:
        if item is None or pd.isna(item):
            continue
        text = str(item).strip(READR_TRIM_CHARS)
        if text and text not in out:
            out.append(text)
    return out


def _collect_composite_hint_values(
    dataset_meta,
    table_meta,
    datapackage_path,
    hint_fields,
    optional_hint_fields=(),
) -> list[dict]:
    """Mirror ``.ms_collect_composite_hint_values()``: (source, field, value)
    triples from dataset.csv, tables.csv, and the descriptor (top level and
    per resource), de-duplicated preserving first occurrence."""
    all_fields = list(dict.fromkeys(list(hint_fields) + list(optional_hint_fields)))
    rows: list[dict] = []

    def add(source, field, values):
        for value in values:
            entry = {"source": source, "field": field, "value": value}
            if entry not in rows:
                rows.append(entry)

    def collect_from_frame(frame, source_label):
        if not isinstance(frame, pd.DataFrame) or len(frame) == 0:
            return
        for field in [column for column in frame.columns if column in all_fields]:
            add(source_label, field, _nonempty_text_values(frame[field]))

    collect_from_frame(dataset_meta, "dataset.csv")
    collect_from_frame(table_meta, "tables.csv")

    if datapackage_path:
        # A missing file reads as ``None`` too.
        datapackage = _load_descriptor(Path(datapackage_path))
        if datapackage is not None:
            for field in all_fields:
                if datapackage.get(field) is not None:
                    add(
                        "datapackage",
                        field,
                        _nonempty_text_values(datapackage[field]),
                    )
            for resource in _descriptor_objects(datapackage.get("resources")):
                resource_name = resource.get("name") or "<unnamed_resource>"
                for field in all_fields:
                    if resource.get(field) is not None:
                        add(
                            f"datapackage_resource:{resource_name}",
                            field,
                            _nonempty_text_values(resource[field]),
                        )
    return rows


def _values_indicate_composite_intent(values) -> bool:
    """R's ``.ms_values_indicate_composite_intent()``: substring, any case."""
    return any("composite" in str(value).lower() for value in values)


def _column_has_populated_values(series: pd.Series) -> bool:
    """Mirror ``.ms_column_has_populated_values()``."""
    values = series.dropna()
    if len(values) == 0:
        return False
    if (
        pd.api.types.is_object_dtype(values)
        or pd.api.types.is_string_dtype(values)
        or isinstance(values.dtype, pd.CategoricalDtype)
    ):
        return any(str(value).strip(READR_TRIM_CHARS) for value in values)
    return True


def _detect_wsp_composite_signal(resources) -> dict:
    """Mirror ``.ms_detect_wsp_composite_signal()``."""
    required_columns = ["SPN_ABD_WILD", "SPN_TREND_WILD", "RAPID_STATUS"]
    resources = resources or {}
    matches = [name for name in resources if str(name).lower() == "cu_timeseries"]
    if not matches:
        return {
            "cu_timeseries_present": False,
            "required_columns": required_columns,
            "populated_columns": [],
            "any_populated": False,
        }
    frame = resources[matches[0]]
    present = [column for column in required_columns if column in frame.columns]
    populated = [
        column for column in present if _column_has_populated_values(frame[column])
    ]
    return {
        "cu_timeseries_present": True,
        "required_columns": required_columns,
        "populated_columns": populated,
        "any_populated": len(populated) > 0,
    }


def _collect_package_validation_issues(
    package: Dict[str, object],
    path: Optional[Union[str, Path]] = None,
    require_iris: bool = False,
) -> pd.DataFrame:
    """Mirror ``.ms_collect_package_validation_issues()`` — the typed,
    accumulate-then-report collector behind ``validate_salmon_datapackage()``.

    Every finding is tagged with one of R's eight ``issue_type`` values —
    ``dataset``, ``tables``, ``dictionary``, ``codes``, ``resource``,
    ``columns``, ``primary_key``, ``composite_intent`` — and all findings are
    collected before the caller aborts once (hub backlog #91 / PARITY.md
    row 41). Issue messages are byte-identical to R's, verified by
    differential fixtures in ``tests/test_validation_hardening.py``.

    Two warnings fire during collection, mirroring metasalmon 0.2.6's tidy
    checks: unresolved metadata placeholders (default mode only — the strict
    path reports them as errors instead) and column names that look like
    data values (a warning in both modes, never an issue).
    """
    issues: list[dict] = []

    def add_issue(issue_type, message, table_id=None, column_name=None, value=None):
        issues.append(
            {
                "issue_type": issue_type,
                "table_id": table_id,
                "column_name": column_name,
                "value": value,
                "message": message,
            }
        )

    dataset = package.get("dataset")
    tables = package.get("tables")
    dictionary = package.get("dictionary")
    codes = package.get("codes")
    resources = package.get("resources") or {}

    dataset_rows = len(dataset) if isinstance(dataset, pd.DataFrame) else 0
    if dataset_rows != 1:
        add_issue(
            "dataset",
            f"dataset.csv should contain exactly one row; found {dataset_rows}.",
        )
    if not isinstance(tables, pd.DataFrame) or len(tables) == 0:
        add_issue("tables", "No rows found in tables.csv.")

    # Tidy check 3 (metasalmon 0.2.6): surface ``MISSING METADATA:`` markers
    # in the *default* mode. The strict path already reports these as errors,
    # so this adds only the missing half — an ordinary call previously
    # returned zero issues and said nothing, letting a package look clean
    # while stating in its own metadata that its metadata is missing. No
    # issue is raised here; the strict path stays the single error channel.
    if not require_iris:
        placeholder_fields = _collect_unresolved_placeholders(package)
        if placeholder_fields:
            count = len(placeholder_fields)
            warnings.warn(
                f"{count} metadata field{'' if count == 1 else 's'} still "
                f"hold{'s' if count == 1 else ''} a placeholder: "
                + ", ".join(placeholder_fields[:6])
                + ". Replace them before publication; require_iris=True "
                "reports these as errors.",
                UserWarning,
                stacklevel=3,
            )

    # metasalmon #49 (hub B-124): schema-required metadata fields. A blank
    # *key* field is structural in every mode -- the row cannot be addressed,
    # and the per-table loop below skipped a tables.csv row with no
    # ``table_id`` rather than naming it. A blank *non-key* required field is
    # the same state as a ``MISSING ...:`` placeholder minus the marker, so it
    # takes the placeholder channel above: a warning here, an error under
    # ``require_iris=True``, and a freshly created package stays valid until
    # the user asks for the strict answer.
    blank_keys = _collect_blank_required_metadata_fields(package, keys=True)
    for position in range(len(blank_keys)):
        add_issue(
            blank_keys["issue_type"].iloc[position],
            blank_keys["message"].iloc[position],
            table_id=blank_keys["table_id"].iloc[position],
            column_name=blank_keys["column_name"].iloc[position],
        )
    if not require_iris:
        blank_required = _collect_blank_required_metadata_fields(package)
        if len(blank_required) > 0:
            count = len(blank_required)
            # C collation, as R's `sort(method = "radix")` here: this text is
            # asserted by a test and compared against R's, so it must not
            # depend on a locale. Python's `sorted()` on `str` is already
            # code-point order.
            field_refs = sorted(
                {
                    f"{file}${field}"
                    for file, field in zip(
                        blank_required["file"], blank_required["field"]
                    )
                }
            )
            warnings.warn(
                f"{count} schema-required metadata field"
                f"{'' if count == 1 else 's'} {'is' if count == 1 else 'are'} "
                "blank: " + ", ".join(field_refs[:6]) + ". Fill "
                f"{'it' if count == 1 else 'them'} before publication; "
                "require_iris=True reports "
                f"{'it' if count == 1 else 'these'} as "
                f"{'an error' if count == 1 else 'errors'}.",
                UserWarning,
                stacklevel=3,
            )
    if not isinstance(dictionary, pd.DataFrame) or len(dictionary) == 0:
        add_issue("dictionary", "No rows found in column_dictionary.csv.")

    if isinstance(tables, pd.DataFrame) and "table_id" in tables.columns:
        seen: list = []
        dup_tables: list[str] = []
        for value in tables["table_id"]:
            key = None if pd.isna(value) else str(value)
            if key in seen:
                if (
                    key is not None
                    and key.strip(READR_TRIM_CHARS)
                    and key not in dup_tables
                ):
                    dup_tables.append(key)
            else:
                seen.append(key)
        if dup_tables:
            add_issue(
                "tables",
                "Duplicate table_id values in tables.csv: "
                + ", ".join(dup_tables)
                + ".",
            )

    table_ids = (
        _trimmed_unique(tables["table_id"])
        if isinstance(tables, pd.DataFrame) and "table_id" in tables.columns
        else []
    )
    dict_table_ids = (
        _trimmed_unique(dictionary["table_id"])
        if isinstance(dictionary, pd.DataFrame) and "table_id" in dictionary.columns
        else []
    )
    extra_dict_tables = [t for t in dict_table_ids if t not in table_ids]
    if extra_dict_tables:
        add_issue(
            "dictionary",
            "column_dictionary.csv references table_id values not present in "
            "tables.csv: " + ", ".join(extra_dict_tables) + ".",
        )

    if isinstance(codes, pd.DataFrame) and len(codes) > 0:
        code_table_ids = _trimmed_unique(codes["table_id"])
        extra_code_tables = [t for t in code_table_ids if t not in table_ids]
        if extra_code_tables:
            add_issue(
                "codes",
                "codes.csv references table_id values not present in "
                "tables.csv: " + ", ".join(extra_code_tables) + ".",
            )

    # The ``sdp.rules.yaml`` rules about the package's files. The checks below
    # this line are metasalmonpy's own, and skip a table those rules already
    # refused.
    issues.extend(
        _run_sdp_rule_checks("package", {"package": package, "path": path})
    )

    n_table_rows = len(tables) if isinstance(tables, pd.DataFrame) else 0
    for position in range(n_table_rows):
        table_id = (
            scalar_text(tables["table_id"].iloc[position])
            if "table_id" in tables.columns
            else ""
        )
        if table_id not in resources:
            continue

        table_dict = (
            dictionary[dictionary["table_id"] == table_id]
            if isinstance(dictionary, pd.DataFrame)
            and "table_id" in dictionary.columns
            else pd.DataFrame(columns=["column_name", "value_type"])
        )
        dict_cols = (
            _trimmed_unique(table_dict["column_name"])
            if "column_name" in table_dict.columns
            else []
        )
        if not dict_cols:
            continue

        data_df = resources[table_id]
        data_cols = [str(column) for column in data_df.columns]

        # Tidy check 1 (metasalmon 0.2.6): a declared primary key must
        # actually identify a row. The field was declared in tables.csv and
        # read by nothing that tested it, so a table could claim a key and
        # ship duplicates. Skipped, as in R, when the table_id row is not
        # unique — the duplicate-table_id issue already covers that state.
        matching = tables[tables["table_id"] == table_id]
        if len(matching) == 1 and "primary_key" in matching.columns:
            key_text = scalar_text(matching["primary_key"].iloc[0])
            key_cols = [
                part.strip(READR_TRIM_CHARS) for part in re.split(r"[,;|]", key_text)
            ]
            key_cols = [part for part in key_cols if part]
            present = list(
                dict.fromkeys(part for part in key_cols if part in data_cols)
            )
            if key_cols and len(present) == len(key_cols):
                # A missing component is as fatal as a duplicate: the row has
                # no identity at all. Checked separately because the key join
                # renders a missing value as text, which is unlikely to
                # collide and so would pass the duplicate test while
                # identifying nothing.
                missing_key = []
                for column in present:
                    for value in data_df[column]:
                        if pd.isna(value) or not str(value).strip(READR_TRIM_CHARS):
                            missing_key.append(column)
                            break
                if missing_key:
                    n_missing = len(missing_key)
                    add_issue(
                        "tables",
                        f"Table '{table_id}' declares primary key "
                        f"'{', '.join(key_cols)}' but "
                        f"column{'' if n_missing == 1 else 's'} "
                        f"{', '.join(missing_key)} "
                        f"contain{'s' if n_missing == 1 else ''} missing values.",
                        table_id=table_id,
                    )

                key_values = [
                    "\r".join(str(data_df[column].iloc[i]) for column in present)
                    for i in range(len(data_df))
                ]
                seen_keys: set = set()
                duplicated_keys: list[str] = []
                for value in key_values:
                    if value in seen_keys:
                        if value not in duplicated_keys:
                            duplicated_keys.append(value)
                    else:
                        seen_keys.add(value)
                if duplicated_keys:
                    n_dup = len(duplicated_keys)
                    add_issue(
                        "tables",
                        f"Table '{table_id}' declares primary key "
                        f"'{', '.join(key_cols)}' but {n_dup} "
                        f"row{'' if n_dup == 1 else 's'} "
                        f"repeat{'s' if n_dup == 1 else ''} it.",
                        table_id=table_id,
                    )

        # Tidy check 2 (metasalmon 0.2.6): column names that look like
        # values. A warning, never an issue — the SDP accepts untidy data,
        # it just stops implying it checked. R points at
        # tidyr::pivot_longer(); the pandas counterpart is melt().
        wide_cols = _detect_wide_columns(data_cols)
        if wide_cols:
            n_wide = len(wide_cols)
            warnings.warn(
                f"Table '{table_id}' may not be tidy: {n_wide} column "
                f"name{'' if n_wide == 1 else 's'} "
                f"look{'s' if n_wide == 1 else ''} like data values: "
                + ", ".join(wide_cols[:6])
                + ". Tidy data puts each variable in a column and each "
                "observation in a row. Consider pandas.melt() before "
                "packaging.",
                UserWarning,
                stacklevel=3,
            )

        # Values that do not satisfy their declared ``value_type``. The
        # reader keeps the raw token rather than NA-ing it, so the code-value
        # check below still sees the offending value; this reports the
        # declaration mismatch itself.
        for mismatch in data_df.attrs.get("ms_value_type_mismatches", []):
            examples = ", ".join(str(example) for example in mismatch["examples"])
            count = mismatch["count"]
            add_issue(
                "columns",
                f"Table '{table_id}' column '{mismatch['column']}' declares "
                f"value_type '{mismatch['declared']}' but {count} "
                f"value{'' if count == 1 else 's'} did not satisfy it "
                f"({mismatch['reason']}): {examples}.",
                table_id=table_id,
                column_name=mismatch["column"],
                value=examples,
            )

        # Tidy check 4 (metasalmon #49, hub B-124): a column the dictionary
        # declares ``required`` must not ship missing values. The flag was
        # inferred, written, parsed back to boolean and exported as
        # Frictionless ``constraints.required``, and read by nothing that
        # compared it to the data. Only columns present in the data are
        # checked; an absent one is already reported above. Blank means
        # missing or whitespace, exactly as the primary-key check reads it.
        if "required" in table_dict.columns:
            required_flags = parse_logical(table_dict["required"])
        else:
            required_flags = pd.Series(
                [pd.NA] * len(table_dict), dtype="boolean"
            )
        required_cols = []
        for name, flag in zip(table_dict["column_name"], required_flags):
            if pd.isna(flag) or not bool(flag):
                continue
            required_cols.append(str(name).strip(READR_TRIM_CHARS))
        for column_name in dict.fromkeys(required_cols):
            if column_name not in data_cols:
                continue
            column = data_df[column_name]
            missing_n = sum(
                1
                for value in column
                if pd.isna(value) or not str(value).strip(READR_TRIM_CHARS)
            )
            if missing_n > 0:
                add_issue(
                    "columns",
                    f"Table '{table_id}' column '{column_name}' is declared "
                    f"required in column_dictionary.csv but {missing_n} "
                    f"row{' is' if missing_n == 1 else 's are'} missing a "
                    "value.",
                    table_id=table_id,
                    column_name=column_name,
                )

        primary_key = (
            scalar_text(matching["primary_key"].iloc[0])
            if "primary_key" in matching.columns and len(matching)
            else ""
        )
        if primary_key:
            pk_cols = [
                part.strip(READR_TRIM_CHARS) for part in primary_key.split(",")
            ]
            pk_cols = [part for part in pk_cols if part]
            missing_pk = list(
                dict.fromkeys(part for part in pk_cols if part not in data_cols)
            )
            if missing_pk:
                add_issue(
                    "primary_key",
                    f"Table '{table_id}' primary_key references columns not "
                    "present in data: " + ", ".join(missing_pk) + ".",
                    table_id=table_id,
                    column_name=", ".join(missing_pk),
                )

        if isinstance(codes, pd.DataFrame) and len(codes) > 0:
            table_codes = codes[codes["table_id"] == table_id]
            code_columns = _trimmed_unique(table_codes["column_name"])

            for column_name in code_columns:
                if column_name not in dict_cols:
                    add_issue(
                        "codes",
                        f"codes.csv references table '{table_id}' column "
                        f"'{column_name}', but that column is not in "
                        "column_dictionary.csv.",
                        table_id=table_id,
                        column_name=column_name,
                    )

                if column_name not in data_cols:
                    add_issue(
                        "codes",
                        f"codes.csv references table '{table_id}' column "
                        f"'{column_name}', but that column is not present in "
                        "data.",
                        table_id=table_id,
                        column_name=column_name,
                    )
                    continue

                # Canonicalize both sides through the declared type. The data
                # column is a parsed vector and ``code_value`` is always raw
                # CSV text, so comparing raw text of each made a package fail
                # against its own codes.
                dict_names = [
                    str(value).strip(READR_TRIM_CHARS)
                    for value in table_dict["column_name"]
                ]
                column_value_type = (
                    table_dict["value_type"].iloc[dict_names.index(column_name)]
                    if column_name in dict_names
                    else None
                )
                raw_code_values = list(
                    table_codes["code_value"][
                        table_codes["column_name"] == column_name
                    ]
                )
                # The data resource is fidelity-checked when it is read, but
                # code values are raw text that never passes through that
                # path. Without the same check, a code token carrying more
                # precision than its declared type can hold canonicalizes
                # onto a different data value and the comparison silently
                # succeeds.
                code_outcome = convert_declared_tokens(
                    raw_code_values, column_value_type
                )
                if code_outcome.reason is not None:
                    offenders = list(
                        dict.fromkeys(
                            str(offender) for offender in code_outcome.offenders
                        )
                    )[:3]
                    n_bad = len(code_outcome.offenders)
                    add_issue(
                        "codes",
                        f"Table '{table_id}' column '{column_name}' declares "
                        f"value_type '{column_value_type}' but {n_bad} "
                        f"codes.csv value{'' if n_bad == 1 else 's'} did not "
                        f"satisfy it ({code_outcome.reason}): "
                        + ", ".join(offenders)
                        + ".",
                        table_id=table_id,
                        column_name=column_name,
                    )
                data_values = _drop_blank(
                    canonical_value_tokens(
                        list(data_df[column_name]), column_value_type
                    )
                )
                code_values = _drop_blank(
                    canonical_value_tokens(raw_code_values, column_value_type)
                )
                missing_code_values = [
                    value for value in data_values if value not in code_values
                ]
                if missing_code_values:
                    add_issue(
                        "codes",
                        f"Table '{table_id}' column '{column_name}' has data "
                        "values not listed in codes.csv: "
                        + ", ".join(missing_code_values)
                        + ".",
                        table_id=table_id,
                        column_name=column_name,
                        value=", ".join(missing_code_values),
                    )

    composite_hints = _collect_composite_hint_values(
        dataset_meta=dataset,
        table_meta=tables,
        datapackage_path=(
            Path(path) / "datapackage.json" if path is not None else None
        ),
        hint_fields=("route", "route_key", "upload_route", "data_level"),
        optional_hint_fields=("source_name",),
    )
    if _values_indicate_composite_intent(
        [hint["value"] for hint in composite_hints]
    ):
        wsp_signal = _detect_wsp_composite_signal(resources)
        if not wsp_signal["any_populated"]:
            hint_fields_detected = ", ".join(
                dict.fromkeys(hint["field"] for hint in composite_hints)
            )
            hint_values_detected = ", ".join(
                dict.fromkeys(hint["value"] for hint in composite_hints)
            )
            required = ", ".join(wsp_signal["required_columns"])
            add_issue(
                "composite_intent",
                "Explicit composite route intent detected in "
                f"{hint_fields_detected} ({hint_values_detected}), but no "
                "populated WSP composite signal columns were found in "
                f"cu_timeseries. Populate at least one of: {required}.",
                table_id="cu_timeseries",
                column_name=required,
                value=hint_values_detected,
            )

    from .sdp_rule_checks import _finding_rule_ids

    frame = pd.DataFrame(issues, columns=_ISSUE_COLUMNS)
    # Beside the frame, whose five columns are R's.
    frame.attrs["sdp_rule_ids"] = _finding_rule_ids(issues)
    return frame


def _abort_package_validation_issues(issues: pd.DataFrame) -> None:
    """Mirror ``.ms_abort_package_validation_issues()``.

    One abort naming the total, previewing up to ten messages, and carrying the
    ids of the SDP rules behind it as ``.sdp_rule_ids``, as R's condition does,
    and — a Python-side affordance R's cli abort cannot offer — the full typed
    frame as ``.issues``.
    """
    from .sdp_rule_checks import _rule_id_lines

    rule_ids = issues.attrs.get("sdp_rule_ids", [])
    total = len(issues)
    preview_n = min(10, total)
    lines = [
        f"Salmon Data Package validation failed with {total} structural "
        f"issue{'' if total == 1 else 's'}."
    ]
    lines.extend(str(message) for message in issues["message"].iloc[:preview_n])
    if total > preview_n:
        remaining = total - preview_n
        lines.append(f"{remaining} more issue{'' if remaining == 1 else 's'} not shown.")
    lines.extend(_rule_id_lines(rule_ids))
    error = ValueError("\n".join(lines))
    error.issues = issues
    error.sdp_rule_ids = rule_ids
    raise error


def validate_salmon_datapackage(
    path: Union[str, Path],
    require_iris: bool = False,
) -> Dict[str, object]:
    """Validate package structure, ID alignment, and semantic review state.

    Reads a package from disk and checks, in order: that ``dataset.csv``,
    ``tables.csv``, ``column_dictionary.csv`` and ``codes.csv`` stay aligned
    with each other and with the data files, and that no schema-required key
    field is blank; that a declared primary key identifies each row and that a
    column the dictionary declares ``required`` has no missing values; that
    coded values appear in ``codes.csv`` when present; that the optional
    observation-structure, SSSOM mapping-set and measurement-decomposition
    artifacts validate when present; and then runs :func:`validate_dictionary`
    plus :func:`~metasalmonpy.validation.validate_semantics`. It checks every rule
    the Salmon Data Package specification declares in ``sdp.rules.yaml``, and an
    error from one carries the rule's id in its ``sdp_rule_ids`` attribute. Under
    ``require_iris=True`` it additionally refuses malformed absolute-IRI
    shapes in the six dictionary semantic fields and table ``*_iri`` fields,
    ``REVIEW:`` markers,
    unresolved ``MISSING ...:`` placeholders, blank schema-required metadata
    fields, blank table ``observation_unit_iri`` values (a column a metadata
    file does not have counts as blank in every row) and an ``smn`` or ``gcdfo``
    IRI that names no term; in the default mode those are reported as warnings.

    Mirrors ``validate_salmon_datapackage()`` in metasalmon: every structural
    finding is collected into one typed issue frame (eight ``issue_type``
    categories, five columns) and reported in a single raise whose ``.issues``
    attribute carries the frame — never one untyped error at the first
    problem (hub backlog #91 / PARITY.md row 41, converged at S10 chunk D).
    The returned ``issues`` frame is therefore empty whenever the call
    returns, exactly as in R.

    **Rules that read a published vocabulary.** A table's ``method_iri``, and the
    ``term_iri`` of each code in a ``sosa:usedProcedure`` column, must reach a
    resource typed ``sosa:Procedure`` by zero or more ``skos:broader`` steps in
    the published ``smn`` or ``gcdfo`` vocabulary. A ``protocol_iri`` in either
    vocabulary must do the same, and a ``statistical_modifier_iri`` in either must
    reach an ``iop:StatisticalModifier``. Validation reads those vocabularies from
    w3id.org, once per session and only when a package names such a term. If one
    cannot be read, the next validation tries again; if a search already
    downloaded ``gcdfo`` in the session, validation uses that copy, with a warning.
    A connection that gets no answer is given up after ten seconds, but a host is
    tried at each of its IP addresses, so a network that drops packets can hold a
    validation up for a minute or more.

    An IRI its vocabulary does not declare, and one that reaches nothing of the
    right type, are errors. An IRI that could not be checked, because its
    vocabulary could not be read or is neither of the two, is a warning, and an
    error under ``require_iris=True``. The exception is a ``protocol_iri`` or a
    ``statistical_modifier_iri`` outside the two: it is reported as not checked
    and accepted in both modes.

    A ``method_iri`` value in ``column_dictionary.csv``, where sdp-0.2.0 recorded
    a method, is an error: nothing reads it there. ``migrate_sdp_methods()`` moves
    it.

    **Terms that smn and gcdfo do not have.** ``https://w3id.org/smn/<name>`` and
    ``https://w3id.org/gcdfo/salmon#<name>`` answer for any name, so an address
    that answers does not show that a term exists. Validation therefore compares
    every selected semantic IRI of the package with a list of the terms of the two
    vocabularies that metasalmonpy ships, and makes no request to do it. The IRIs
    are the ones :func:`verify_sdp_semantic_iris` requests: the ``*_iri`` fields of
    the metadata CSVs, the accepted rows of the reviewed-selections ledger and the
    IRIs of the reviewed SSSOM mapping sets. A short name (CURIE) in a mapping set,
    such as ``smn:Stock``, is compared too, although
    :func:`verify_sdp_semantic_iris` does not request it. Validation reads it as the
    address that the ``curie_map`` of its set, or a built-in prefix of SSSOM, gives
    it, and the message shows both.

    An ``smn`` or ``gcdfo`` IRI that names no term in the list is a warning, and an
    error under ``require_iris=True``. The message names the cell, the IRI and the
    version of the vocabulary that the list was built from. Another spelling of a
    real term is treated the same, such as ``http://`` for ``https://``, another
    letter case, ``gcdfo#ConservationUnit`` for ``gcdfo/salmon#ConservationUnit``
    or the CURIE ``smn:Stock`` in a metadata CSV, and its message gives the exact IRI
    to write. A term that its vocabulary has deprecated or removed is a warning in
    both modes, because it was a term when the package was written.

    Where the ``curie_map`` of a mapping set gives a prefix the wrong address of a
    vocabulary's terms, validation reports the prefix once, with the address to write,
    and not each short name. Such an address is another spelling
    (``http://w3id.org/smn/``), the address without its last character
    (``https://w3id.org/smn``), or the address with a name and a ``#`` after it. That
    is a warning, and an error under ``require_iris=True``. A ``predicate_id`` in the
    SKOS namespace that is not a property of SKOS, such as ``skos:totallySameMatch``,
    is a warning in both modes.

    The fields that a published vocabulary decides (above) are the exception: a
    table's ``method_iri``, the ``term_iri`` of a code in a ``sosa:usedProcedure``
    column, and a ``protocol_iri`` or a ``statistical_modifier_iri`` in either
    vocabulary. An IRI there that the vocabulary, when it can be read, does not
    declare is an error in both modes, whether the term is invented or retired.
    That message ends with what the list says: the version of the list, that the
    term is retired, or the exact IRI to write.

    Not compared: the address of an ontology itself, of a version of it (three
    numbers, such as ``https://w3id.org/smn/0.0.5``) or of a path below its
    namespace (such as ``https://w3id.org/smn/modules/01-entity-systematics``), and
    a row of an SSSOM mapping set with the ``predicate_modifier`` ``Not``. The
    reviewed-selections ledger and ``metadata/semantic_vocabulary.csv`` are not
    compared when they cannot be read, and a warning says so. A ledger also cannot be
    read where the package has an EML mapping sidecar, which can name the ledger, and
    PyYAML is not installed: install ``metasalmonpy[eml]``.

    The list is a snapshot. ``data/shared-vocabulary-terms.json`` in the installed
    package names the version of each vocabulary, the files it was built from and
    their SHA-256 values. A term that a vocabulary gains later is refused until
    metasalmonpy ships a new list. :func:`find_terms` reads both vocabularies as
    they are published on the day, so it can offer such a term before the list has
    it.

    **Editing the metadata CSVs by hand.** ``datapackage.json`` repeats part of
    the CSV metadata. When the two disagree, validation warns, and
    ``require_iris=True`` refuses the package. The CSVs are canonical: read the
    package with :func:`read_salmon_datapackage` and write it back to the same
    path with :func:`write_salmon_datapackage` and ``overwrite=True``. That keeps
    the declared observation structures and every file the writer does not own.
    A field entry of ``datapackage.json`` can also have a key that the
    specification does not permit there, such as ``note``. Validation reports it in
    the same way. The rewrite leaves out such a key, and also a ``unit_label`` or a
    ``column_role`` that you added to the entry: the dictionary has both.
    """
    from .sdp_rule_checks import (
        _finding_rule_ids,
        _report_sdp_rule_findings,
        _report_unchecked_sdp_rules,
        _rule_hint_lines,
        _rule_id_lines,
    )
    from .shared_vocabulary_terms import _shared_term_findings
    from .vocabulary_graph import _VocabularyReader

    target = Path(path)
    package = read_salmon_datapackage(target)
    _report_unchecked_sdp_rules(require_iris)
    dataset = package["dataset"]
    tables = package["tables"]
    dictionary = package["dictionary"]
    codes = package["codes"]

    dataset_ids = {
        str(value)
        for frame in (dataset, tables, dictionary, codes)
        if isinstance(frame, pd.DataFrame) and "dataset_id" in frame
        for value in frame["dataset_id"].dropna()
        if str(value).strip()
    }
    if len(dataset_ids) > 1:
        raise ValueError(
            f"Dataset IDs are not aligned across package metadata: "
            f"{sorted(dataset_ids)}"
        )

    issues = _collect_package_validation_issues(
        package, path=target, require_iris=require_iris
    )
    if len(issues) > 0:
        _abort_package_validation_issues(issues)

    # SDP procedure and observation-structure resources are optional. Their
    # absence preserves the historic validation path exactly; when present,
    # validate the canonical files and their data-level bindings before the
    # semantic checks, as metasalmon does.
    from .observation_structures import validate_optional_sdp_observation_metadata

    validate_optional_sdp_observation_metadata(target)
    _validate_optional_sdp_semantic_artifacts(target)

    if require_iris:
        final_review_issues = (
            _collect_review_placeholder_issues(
                dataset, "metadata/dataset.csv", ("dataset_id",)
            )
            + _collect_review_placeholder_issues(
                tables, "metadata/tables.csv", ("table_id", "file_name")
            )
            + _collect_missing_table_observation_unit_iri_issues(tables)
            + _collect_review_placeholder_issues(
                dictionary,
                "metadata/column_dictionary.csv",
                ("table_id", "column_name"),
            )
            + _collect_review_placeholder_issues(
                codes,
                "metadata/codes.csv",
                ("table_id", "column_name", "code_value"),
            )
            # metasalmon #49 (hub B-124): a blank schema-required field is the
            # placeholder state minus the marker, so it is refused here and
            # only here; keys are structural in the collector above.
            + list(
                _collect_blank_required_metadata_fields(package)["message"]
            )
        )
    else:
        final_review_issues = []

    normalized = validate_dictionary(
        dictionary,
        require_iris=require_iris,
    )
    package["dictionary"] = normalized
    from .validation import validate_semantics

    semantic_validation = validate_semantics(
        normalized,
        require_iris=require_iris,
    )

    # The dictionary retains its fixed-field validator. The other three
    # metadata files share the EDH *_iri marker sweep, as landed R B177 does.
    # Keep these findings visible as warnings in the default mode as well.
    metadata_review_issues = (
        _collect_review_iri_issues(dataset, source_name="metadata/dataset.csv")
        + _collect_review_iri_issues(tables, source_name="metadata/tables.csv")
        + _collect_review_iri_issues(codes, source_name="metadata/codes.csv")
    )
    rule_findings = _run_sdp_rule_checks(
        "metadata",
        {"package": package, "path": target, "reader": _VocabularyReader()},
    )
    # Unconditional: a method or protocol placement that is not an absolute
    # IRI is malformed in every validation mode, not only under
    # ``require_iris``. It is reported with the semantic issues, which the
    # result returns.
    malformed = [one for one in rule_findings if one["outcome"] == "malformed"]
    rule_findings = [one for one in rule_findings if one["outcome"] != "malformed"]
    placement_issues = [one["message"] for one in malformed]
    # An smn or gcdfo IRI that names no term (hub item B-462). The term list that
    # ships with the package answers, so this makes no request. It is reported
    # with the semantic issues in every mode, as a REVIEW: marker is, and strict
    # validation refuses it. A retired term is reported and not refused HERE. In a
    # field that a rule above holds to the published vocabulary (a method, a
    # protocol, a statistical modifier, the code of a procedure column), a term
    # that the vocabulary no longer declares is already in ``rule_findings`` as
    # absent, refused in every mode, with what the list says at the end of its
    # message; ``_shared_term_findings()`` does not report that cell again.
    term_findings = _shared_term_findings(target, package, rule_findings)
    appended_semantic_issues = (
        metadata_review_issues
        + placement_issues
        + [one["message"] for one in term_findings]
    )
    if appended_semantic_issues:
        issue_frame = pd.DataFrame({"message": appended_semantic_issues})
        existing = semantic_validation.get("issues")
        if isinstance(existing, pd.DataFrame) and len(existing) > 0:
            issue_frame = pd.concat([existing, issue_frame], ignore_index=True)
        semantic_validation["issues"] = issue_frame

    if require_iris:
        # A malformed placement IRI is worse than an unreviewed one: strict
        # validation must block it, exactly as it blocks a REVIEW: marker.
        final_review_issues = (
            final_review_issues + metadata_review_issues + placement_issues
            # Unconditional table placements already have owners. Excluding
            # them here prevents duplicate shape reports; the dictionary's
            # six semantic fields are handled by validate_dictionary above.
            + _collect_absolute_iri_issues(
                tables, "metadata/tables.csv", excluded_fields=("method_iri", "protocol_iri")
            )
            # B230 sweeps dataset/codes for markers too. Q63-excluded values
            # retain the same strict shape owner; protocol already has an
            # unconditional dataset placement owner, and codes has none.
            + _collect_absolute_iri_issues(
                dataset, "metadata/dataset.csv", excluded_fields=("protocol_iri",)
            )
            + _collect_absolute_iri_issues(codes, "metadata/codes.csv")
        )
        refused = [one for one in rule_findings if one["level"] != "warning"]
        final_review_issues += [one["message"] for one in refused]
        final_review_issues += [
            one["message"] for one in term_findings if one["level"] == "strict"
        ]
    _report_sdp_rule_findings(rule_findings, require_iris)
    if require_iris:
        if final_review_issues:
            rule_ids = _finding_rule_ids(malformed + refused)
            total = len(final_review_issues)
            preview = list(dict.fromkeys(final_review_issues))[:10]
            lines = [
                f"Final validation failed with {total} unresolved review "
                f"issue{'' if total == 1 else 's'}."
            ]
            lines.extend(preview)
            lines.append(
                "Resolve placeholder metadata, blank schema-required fields, "
                "blank table observation-unit IRIs, malformed metadata IRIs, any "
                "REVIEW-prefixed IRIs, every smn or gcdfo IRI that names no term, "
                "and every SDP rule finding before strict validation."
            )
            if total > len(preview):
                remaining = total - len(preview)
                lines.append(
                    f"{remaining} more unresolved review "
                    f"issue{'' if remaining == 1 else 's'} not shown."
                )
            lines.extend(_rule_hint_lines(rule_ids) + _rule_id_lines(rule_ids))
            error = ValueError("\n".join(lines))
            error.sdp_rule_ids = rule_ids
            raise error

    sem_issues = semantic_validation.get("issues")
    if isinstance(sem_issues, pd.DataFrame) and len(sem_issues) > 0:
        total = len(sem_issues)
        preview = list(
            dict.fromkeys(str(message) for message in sem_issues["message"])
        )[:3]
        lines = [
            f"Package structure is valid, but validate_semantics() reported "
            f"{total} semantic issue{'' if total == 1 else 's'}."
        ]
        lines.extend("- " + message for message in preview)
        if total > len(preview):
            remaining = total - len(preview)
            lines.append(
                f"{remaining} more semantic issue{'' if remaining == 1 else 's'} "
                "returned in the result."
            )
        warnings.warn("\n".join(lines), UserWarning, stacklevel=2)

    return {
        "package": package,
        "semantic_validation": semantic_validation,
        "issues": issues,
    }


__all__ = [
    "create_sdp",
    "create_salmon_datapackage",
    "create_salmon_datapackage_from_data",
    "infer_salmon_datapackage_artifacts",
    "read_salmon_datapackage",
    "validate_salmon_datapackage",
    "write_salmon_datapackage",
]
