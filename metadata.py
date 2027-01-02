from __future__ import annotations

import bz2
import csv
import datetime as _dt
import gzip
import io
import lzma
import math
import re
import warnings
import zipfile
import zlib
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Optional, Union

import numpy as np
import pandas as pd

from .resource_types import _DATE_RE, parse_datetime_token
from .sdp_schema import sdp_profile_version


# R's ``trimws()`` strips exactly these characters, so a cell of only these is
# blank. U+00A0 and U+3000 are deliberately absent: neither ``trimws()`` nor
# readr treats them as whitespace, so neither may this package.
READR_TRIM_CHARS = " \t\r\n"

# What readr's ``trim_ws = TRUE`` strips from a field when it reads a CSV. A line
# feed is not one of them: ``"x\n"`` in quotes keeps its line break (measured with
# readr 2.2.0; hub item B-521).
_READR_FIELD_TRIM_CHARS = " \t\r"

# Q-63 (2026-09-25): ASCII case, spaces and tabs only. Cell and decoded XML
# value consumers use match(), requiring the marker at the value's start.
_REVIEW_IRI_RE = re.compile(r"[ \t]*[Rr][Ee][Vv][Ii][Ee][Ww][ \t]*:[ \t]*")


def _review_iri_text(value) -> str:
    """Render one marker input without trimming a character from it."""
    if isinstance(value, pd.Series):
        value = value.iloc[0] if len(value) else None
    elif isinstance(value, (list, tuple)):
        value = value[0] if len(value) else None
    if value is None or (not isinstance(value, (list, dict)) and pd.isna(value)):
        return ""
    return str(value)


def _is_review_iri(value) -> bool:
    """Recognize the ruled marker on the raw scalar, before other trimming."""
    return _REVIEW_IRI_RE.match(_review_iri_text(value)) is not None


def _strip_review_iri(value) -> str:
    """Remove one marker and adjacent ASCII spaces/tabs; preserve everything else."""
    text = _review_iri_text(value)
    marker = _REVIEW_IRI_RE.match(text)
    return text[marker.end():] if marker else text


def _contains_review_iri(text: str, iri_values=()) -> bool:
    """Keep the literal XML guard and inspect original IRI-bearing values.

    XML serialization writes a tab in an attribute as a character reference
    (``&#09;``), so matching only its bytes would miss an admitted marker.
    Preserve the existing case-sensitive ``REVIEW:`` serialized check: an
    unanchored case-insensitive scan also matches narrative ``Peer review:``
    and ``preview:``. The consumer selects its emitted IRI fields: free text
    beginning ``Review:`` is also ordinary narrative. Inspect selected raw
    values with the anchored predicate, without reparsing or entity decoding.
    """
    if "REVIEW:" in text:
        return True
    return any(_is_review_iri(value) for value in iri_values)

# metasalmon's POSIX-class validators use TRE without ``perl = TRUE``, which is
# Unicode-aware in a UTF-8 locale. Its shared absolute-IRI predicate now also
# explicitly rejects the same 15 non-ASCII whitespace members under C (B-137,
# metasalmon PR 230), retaining TRE's ASCII/POSIX component. The exact classes
# below were enumerated by
# running ``grepl()`` over every codepoint up to U+2FFFF under metasalmon
# v0.1.7's R 4.5.2. Approximating either class with Python's ``\s``/``\S`` is
# wrong in BOTH directions and must never be done:
#
# * Python's ``\s`` is *wider* — it treats U+0085, U+00A0, U+2007, U+202F and
#   U+001C-001F as whitespace where TRE does not, so ``[^\s]+`` rejects values
#   R accepts.
# * Python's ``\s`` is also *narrower* — it does not include U+1680, U+205F or
#   U+3000 in the ASCII-only ``re.ASCII`` mode some call sites reach for.
#
# Where metasalmon *does* pass ``perl = TRUE`` (``measurement-decompositions.R``
# line 57) PCRE resolves ``[[:space:]]`` as plain ASCII ``\t-\r`` plus space —
# verified by the same enumeration — so an ASCII class is correct there and
# these constants must NOT be applied to it.
#
# Retirement condition: keep these constants while their effective membership
# matches the corresponding R validators, including explicit supplements. A
# change of engine or spelling alone does not retire them. If R changes that
# membership, re-enumerate the replacement against that release, not by guessing.
#
# R ``[[:space:]]`` -- note the deliberate gaps: U+2007, U+00A0, U+0085 and
# U+202F are NOT whitespace to TRE.
R_SPACE_CLASS = (
    "\t-\r\x20\u1680\u2000-\u2006\u2008-\u200a"
    "\u2028\u2029\u205f\u3000"
)

_ABSOLUTE_IRI_SHAPE_RE = re.compile(
    rf"[A-Za-z][A-Za-z0-9+.\-]*:[^{R_SPACE_CLASS}]+"
)


def _absolute_iri_shape(value: str) -> bool:
    """R's ``.ms_absolute_iri_shape``; callers own blanks and REVIEW markers.

    This is only scheme/colon/non-whitespace shape, not resolution, scheme
    selection or HTTP authority validation. Use TRE's enumerated whitespace
    rather than Python's broader ``\\s``. Fullmatch also rejects a final LF,
    which Python's ``$`` anchor can otherwise leave outside the match.
    """
    return _ABSOLUTE_IRI_SHAPE_RE.fullmatch(value) is not None

# R ``[[:cntrl:]]`` -- C0 and C1 controls plus the Unicode line/paragraph
# separators.
R_CNTRL_CLASS = "\x00-\x1f\x7f-\x9f\u2028\u2029"


def _trim_cell(value):
    return value.strip(_READR_FIELD_TRIM_CHARS) if isinstance(value, str) else value


def _quoted_cell(value) -> str:
    """A cell's text in quotes, with a line break in it shown as ``\\n``."""
    return "'" + str(value).replace("\r", "\\r").replace("\n", "\\n") + "'"


def csv_na_token() -> str:
    """The one missing-value token, used by every canonical read and write.

    Mirrors ``.ms_csv_na_token()`` (metasalmon 0.2.4). It exists as a function
    rather than a literal because the contract is only sound if both sides
    agree, and the sides live in different files: readr's own defaults do not
    agree with each other — it *writes* a missing value as the two characters
    ``NA`` and *reads* ``c("", "NA")`` as missing — so a value that is
    literally the string ``"NA"``, a real fisheries gear code, was written
    indistinguishably from a missing value and destroyed at write time, where
    no reader could recover it.

    The residual ambiguity is deliberate and shared with R: an empty string
    and a missing value share the empty field. CSV cannot distinguish them
    without quoting conventions readers disagree about, and the dictionary
    already treats blank as absent.

    One representation note that is this package's own (PARITY.md row 21):
    R's readers map the token to ``NA_character_``, while ``read_sdp_csv``
    keeps it as the empty string. Same token set, different in-memory
    spelling — which is why the reader passes ``na_values=[]`` rather than
    ``na_values=[csv_na_token()]``: mapping the token to ``NaN`` would change
    the representation row 21 records, not the bytes on disk this token
    governs.
    """
    return ""


class InvalidUTF8Error(UnicodeError):
    """A file of a package has text that is not valid UTF-8 (hub item B-544).

    The message names the file, says where the text is, and says to save the file as
    UTF-8. ``UnicodeError`` is a ``ValueError``, as the bare ``UnicodeDecodeError``
    was that came before, so a caller that catches either still does. Mirrors
    metasalmon's condition class ``metasalmon_invalid_utf8``.
    """

    def __init__(self, path, place: str = "", is_csv: bool = True) -> None:
        # The arguments and not the message, so that a copy or a pickle of the error,
        # such as one from a worker process, is the same error.
        super().__init__(path, place, is_csv)

    def __str__(self) -> str:
        path, place, is_csv = self.args
        return (
            f"{path} has text that is not valid UTF-8, so it cannot be read. "
            + (f"{place} A byte that is not UTF-8 is shown as its code, such as <e8>. "
               if place else "")
            + "The file is probably in another encoding, such as Windows-1252. "
            "Save the file as UTF-8, then try again."
            + (' In Excel, that is the file type "CSV UTF-8 (Comma delimited)".'
               if is_csv else "")
        )


# What pandas unpacks before it reads a file, which it knows by the name.
_PACKED_SUFFIXES = {".gz", ".bz2", ".zip", ".xz", ".zst", ".tar"}


def _shown_bytes(text: str) -> str:
    """80 characters of ``text``, with ``<e8>`` for a byte that is not UTF-8.

    Where there is such a byte, the part that is shown has the first one.
    """
    byte = re.search("[\udc80-\udcff]", text)
    start = max(0, byte.start() - 40) if byte else 0
    return re.sub("[\udc80-\udcff]", lambda byte: f"<{ord(byte[0]) - 0xDC00:02x}>",
                  text[start:start + 80])


def _hide_cell_returns(data: bytes) -> tuple[bytes, str]:
    """Hide each carriage return in a cell from a CSV parser (hub item B-673).

    pandas and the ``csv`` module take a carriage return outside quotes for the end of a
    row, also in a file whose lines end with a line feed. So ``S1,x\\ry,1`` was two rows.
    Here each one becomes a character that the file does not have. The result is the bytes
    and that character, which :func:`_show_cell_returns` turns back. The character is ""
    where nothing is hidden: no such carriage return, or a file whose first line ends with
    one, as on an old Mac. One or more of them before a line feed are part of the line end.
    """
    if data.count(b"\r") == data.count(b"\r\n"):
        return data, ""
    header = re.match(rb'(?:[^"\r\n]+|"[^"]*")*(\r*\n)?', data)
    if header[1] is None:
        return data, ""
    mark = next(
        chr(code) for code in range(0xE000, 0xF900) if chr(code).encode() not in data
    )
    hidden = re.sub(
        rb"\r+\n?",
        lambda found: found[0] if found[0].endswith(b"\n") else mark.encode() * len(found[0]),
        data,
    )
    return hidden, mark


def _show_cell_returns(value, mark: str):
    """Turn back what :func:`_hide_cell_returns` hid in one value, or in each of a tuple."""
    if isinstance(value, tuple):
        return tuple(_show_cell_returns(one, mark) for one in value)
    return value.replace(mark, "\r") if mark and isinstance(value, str) else value


def _csv_rows(path, data: Optional[bytes] = None) -> list[list[str]]:
    """The cells of each row of a CSV file, with the header first, to find one for a message.

    It is empty where the cells cannot be told apart, such as in a file that pandas
    unpacks. The rows are counted as the reader counts them: a line that is empty, or has
    only spaces or tabs, is a row only below the header of a file with one column. A byte
    that is not UTF-8 is a surrogate escape. ``data`` is the file where ``path`` is only
    its name.
    """
    if data is None:
        if Path(path).suffix.lower() in _PACKED_SUFFIXES:
            return []
        data = Path(path).read_bytes()
    data, mark = _hide_cell_returns(data)
    text = data.decode("utf-8-sig", errors="surrogateescape")
    lines = list(io.StringIO(text.replace("\0", ""), newline=""))
    reader, rows, start = csv.reader(lines, skipinitialspace=True), [], 0
    # The csv module stops at a cell of 131,072 characters, and a polygon can be longer.
    limit = csv.field_size_limit(2**31 - 1)
    try:
        for row in reader:
            blank = not "".join(lines[start:reader.line_num]).strip(" \t\r\n")
            start = reader.line_num
            if not blank or (rows and len(rows[0]) == 1):
                rows.append([_show_cell_returns(cell, mark) for cell in row])
    except csv.Error:
        return []
    finally:
        csv.field_size_limit(limit)
    return rows


def _invalid_utf8_cells(path, data: Optional[bytes] = None) -> list[tuple[str, str]]:
    """The column and the place of each CSV cell with text that is not UTF-8.

    It is empty where the cells cannot be told apart (see :func:`_csv_rows`). ``data``
    is the bytes that the table is read from, the third part of :func:`_csv_text`, so
    that a cell here is a cell of the table. The bytes of the file can have a tab before
    a quote that opens a cell, and then a comma in that cell was one cell more here: a
    byte after it was found in a column with no name.
    """
    packed = Path(path).suffix.lower() in _PACKED_SUFFIXES
    rows, cells = ([] if packed else _csv_rows(path, data)), []
    header = rows[0] if rows else []
    for number, row in enumerate(rows):
        for at, cell in enumerate(row):
            if not re.search("[\udc80-\udcff]", cell):
                continue
            shown = _quoted_cell(_shown_bytes(cell))
            name = _trim_cell(header[at]) if at < len(header) else ""
            if number == 0:
                place = f"The name of column {at + 1} is {shown}."
            else:
                column = _quoted_cell(name)[1:-1] or at + 1
                place = f"Column {column}, row {number} below the header, has {shown}."
            cells.append((name, place))
    return cells


# What this reader unpacks itself, by the end of the name of the file, as pandas does,
# and the name of each kind of pack.
_UNPACKERS = {
    ".gz": ("gzip", gzip.decompress),
    ".bz2": ("bzip2", bz2.decompress),
    ".xz": ("xz", lzma.decompress),
    ".zip": ("ZIP", None),
}
# A pack that only pandas opens, by its path: a tar archive, and Zstandard.
_PACKS_OF_PANDAS = (".tar", ".tar.gz", ".tar.bz2", ".tar.xz", ".zst")


def _damaged_csv(path, fault: str, place: str, repair: str) -> pd.errors.ParserError:
    """The stop for a CSV file that cannot be read right. It names the file first."""
    return pd.errors.ParserError(f"{path} {fault}, so it cannot be read{place} {repair}")


def _csv_bytes(path) -> Optional[bytes]:
    """The bytes of a CSV file, without the pack of a packed file (hub item B-664).

    So a packed file is read by the rules of a plain one. pandas knows a pack by the end
    of the name of the file, and so does this. ``None`` for a pack that only pandas
    opens. A pack that is cut short or damaged stops the read: pandas gave an error
    that named no file.
    """
    name = str(path).lower()
    if name.endswith(_PACKS_OF_PANDAS):
        return None
    data = Path(path).read_bytes()
    kind, unpack = next(
        (found for suffix, found in _UNPACKERS.items() if name.endswith(suffix)), ("", None)
    )
    if not kind or not data:
        return data
    try:
        if unpack is not None:
            return unpack(data)
        with zipfile.ZipFile(io.BytesIO(data)) as pack:
            inside = pack.namelist()
            if len(inside) == 1:
                return pack.read(inside[0])
    except (EOFError, OSError, ValueError, RuntimeError, lzma.LZMAError, zlib.error,
            zipfile.BadZipFile) as error:
        raise pd.errors.ParserError(
            f"{path} cannot be unpacked, so it cannot be read: its name says that it is a "
            f"{kind} file, and its content is cut short, is damaged or is not packed "
            f"({type(error).__name__}: {error}). Copy or download the whole file again, or "
            "unpack it and pack it again, then try again. A file that is not packed needs "
            "a name that does not end as the name of a pack does."
        ) from None
    raise _damaged_csv(
        path, f"has {len(inside)} files in it", ":", "A packed CSV file has one file. "
        "Unpack the file, and give the package the one CSV file that has the table.",
    )


def _line_name(text: bytes, at: int) -> str:
    """How a message names the line of a file that has the byte at the place ``at``."""
    # Not in the f-string: before Python 3.12 an expression there can have no backslash.
    line_ends = re.findall(rb"\r+\n|\r|\n", text[:at])
    return f"Line {len(line_ends) + 1} of the file"


def _refuse_nul_bytes(path, data: bytes) -> None:
    """Stop for a NUL byte (hub item B-664): pandas kept it in the text of its value.

    A file in UTF-16 has one beside each ASCII character, and with no byte order mark
    it was read as text with those bytes in each name and each value. A file that
    starts with the mark of UTF-16 is not UTF-8, and :func:`read_sdp_csv` says so,
    also for a caller that uses only some of the columns.
    """
    at = data.find(b"\0")
    if at < 0 or data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return
    raise _damaged_csv(
        path, "has a NUL byte", ": a NUL byte is not text.",
        f"{_line_name(data, at)} has the first NUL byte. A file in UTF-16 has such bytes. "
        "Save the file as UTF-8, or take the NUL bytes out, then try again.",
    )


def _has_utf16_mark(path, data: Optional[bytes]) -> bool:
    """Whether a CSV file starts with the byte order mark of UTF-16.

    ``data`` is the first part of :func:`_csv_text`: the bytes of the file, or ``None``
    where pandas reads the file from its path.
    """
    if data is None:
        if Path(path).suffix.lower() in _PACKED_SUFFIXES:
            return False
        with open(path, "rb") as file:
            data = file.read(2)
    return data.startswith((b"\xff\xfe", b"\xfe\xff"))


_COMMA, _FEED, _RETURN, _QUOTE, _SPACE, _TAB = b',\n\r" \t'


def _csv_quotes(text: bytes) -> tuple:
    """Which quotes of CSV text open and close a cell (hub item B-664).

    Mirrors ``.ms_csv_quotes()`` of metasalmon, with white space trimmed. This is the
    one rule of the reader for quotes:

    - A cell is in quotes where its first byte is a quote, or only spaces and tabs are
      before that quote. In such a cell two quotes are one quote of the value, and a
      single quote closes the cell: after it only spaces and tabs come before the comma,
      the line break or the end of the file.
    - A quote in any other cell is text, such as the inch mark of ``5" pipe``.

    ``text`` is the bytes of a file with no byte order mark, as :func:`_hide_cell_returns`
    gives them, so each carriage return in it is a line break.

    The answer is the places of the quotes that open and close a cell, in turn; the
    places of the spaces and tabs before a quote that opens a cell, as the first and the
    place after the last of each run; and ``None``, or the reason and the place of the
    first quote that the rule has no cell for. The reason is "open" for a quote that
    opens a cell that no quote closes. It is "inner" for a quote in a cell in quotes
    that is not written twice and has text after it, where a comma or a line break is
    between it and the quote that opens the cell: no rule says which of them are text.
    Where none is between them, pandas reads the rest of the cell as text with no
    quotes, so ``"x" y"`` is ``x y"``. metasalmon stops for that too (PARITY.md row 75).

    The rule looks at runs of quotes with nothing between them. A run of an odd number
    opens or closes a cell. A run of an even number does not: in a cell it is quotes of
    the value, and at the start of a cell it is a whole cell. Where the odd runs open
    and close in turn, each at an edge of a cell, no loop is needed. Only a file where
    that fails, such as one with an inch mark, goes through its runs one at a time.
    """
    nothing = np.empty(0, dtype=np.int64)
    if b'"' not in text:
        return nothing, (nothing, nothing), None
    cells = np.frombuffer(text, dtype=np.uint8)
    # The byte at each place. A place before the first byte or after the last one is an
    # edge of a cell, as a comma is.
    # Each edge is an array of bytes too: with a list, the three made an array of eight
    # bytes for each byte of the file.
    edge = np.array([_COMMA], dtype=np.uint8)
    padded = np.concatenate((edge, cells, edge, edge))
    runs_of_blanks: list = []

    def past_blank(at, step: int):
        """Each place, or the first place past the spaces and tabs that it is in."""
        kind = padded[at + 1]
        inside = np.flatnonzero((kind == _SPACE) | (kind == _TAB))
        if inside.size:
            if not runs_of_blanks:
                blank = np.flatnonzero((cells == _SPACE) | (cells == _TAB))
                apart = np.diff(blank) != 1
                runs_of_blanks.extend(
                    (blank[np.concatenate(([True], apart))], blank[np.concatenate((apart, [True]))])
                )
            starts, ends = runs_of_blanks
            run = np.searchsorted(starts, at[inside], side="right") - 1
            at = at.copy()
            at[inside] = starts[run] - 1 if step < 0 else ends[run] + 1
        return at

    def is_edge(at):
        kind = padded[at + 1]
        return (kind == _COMMA) | (kind == _FEED) | (kind == _RETURN)

    # The first and the last quote of each run, and whether the run is odd.
    quotes = np.flatnonzero(cells == _QUOTE)
    first = quotes[padded[quotes] != _QUOTE]
    final = quotes[padded[quotes + 2] != _QUOTE]
    odd = (final - first) % 2 == 0
    # The fast way, which looks only at what is before a run that opens a cell and after
    # one that closes a cell. ``whole`` is the even runs that are not in a cell.
    turns = np.flatnonzero(odd)
    whole = nothing if turns.size == odd.size else np.flatnonzero(~odd & (np.cumsum(odd) % 2 == 0))
    opens = np.concatenate((turns[0::2], whole))
    closes = np.concatenate((turns[1::2], whole))
    before = past_blank(first[opens] - 1, -1)
    damage = None
    if turns.size % 2 or not is_edge(before).all() or not is_edge(past_blank(final[closes] + 1, 1)).all():
        # One run at a time. ``opened`` is the run that opened the cell that the loop is
        # in, or -1.
        every = np.arange(odd.size)
        before = past_blank(first - 1, -1)
        starts, ends = is_edge(before).tolist(), is_edge(past_blank(final + 1, 1)).tolist()
        opens, closes, opened = [], [], -1
        for run, is_odd in enumerate(odd.tolist()):
            opening = opened < 0 and starts[run]
            if opening:
                opens.append(run)
                opened = run
            # An odd number of quotes after the one that opens a cell is quotes of the
            # value, and then one that closes the cell.
            if opened >= 0 and is_odd != opening:
                if not ends[run] and re.search(rb"[,\r\n]", text[first[opened]:final[run]]):
                    damage = ("inner", int(final[run]))
                    break
                closes.append(run)
                opened = -1
        else:
            if opened >= 0:
                damage = ("open", int(first[opened]))
                closes.append(opened)
        opens, closes = every[opens], every[closes]
        before = before[opens]
    moved = before + 1 < first[opens]
    edges = np.sort(np.concatenate((first[opens], final[closes])))
    return edges, (before[moved] + 1, first[opens][moved]), damage


def _refuse_damaged_quotes(path, text: bytes, damage) -> None:
    """Stop for a quote that the rule of :func:`_csv_quotes` has no cell for."""
    if damage is None:
        return
    reason, at = damage
    line = _line_name(text, at)
    repair = (
        "Put a value that has a double quote in double quotes, and write each quote inside "
        "it twice, then try again."
    )
    if reason == "open":
        raise _damaged_csv(
            path, "has a double quote that does not close",
            ": the rest of the file after that quote would be one value.",
            f"{line} has that quote. It opens a value, and no quote after it closes the "
            f"value. {repair}",
        )
    raise _damaged_csv(
        path, "has a value in double quotes with a quote that is not written twice",
        ": no rule says where that value ends, and a comma or a line break is in it.",
        f"{line} has that quote. It is in a value in quotes, and text is after it in the "
        "value. Or an earlier quote does not close, and this one is the first that shows "
        f"it. {repair}",
    )


def _without(text: bytes, runs: tuple) -> bytes:
    """``text`` without the bytes of each of ``runs``, a pair of starts and ends."""
    starts, ends = runs
    if not len(starts):
        return text
    change = np.zeros(len(text) + 1, dtype=np.int8)
    np.add.at(change, starts, 1)
    np.add.at(change, ends, -1)
    return np.frombuffer(text, dtype=np.uint8)[np.cumsum(change[:-1]) == 0].tobytes()


def _rows_of_other_widths(text: bytes, edges) -> tuple:
    """The rows of CSV text with fewer and with more cells than its header.

    The answer is the number of cells of the header, and the numbers of the rows of
    each of the two kinds, counted from the first row below the header. ``edges`` is
    that of :func:`_csv_quotes` for ``text``, so a comma or a line break in a value in
    quotes is none here. The rows are counted as the reader counts them: a line that is
    empty, or has only spaces or tabs, is a row only below a header of one cell.
    """
    cells = np.frombuffer(text, dtype=np.uint8)
    nothing = np.empty(0, dtype=np.int64)

    def outside(at):
        return at if not edges.size else at[np.searchsorted(edges, at) % 2 == 0]

    # A carriage return directly before a line feed is a part of that line end.
    returns = np.flatnonzero(cells == _RETURN)
    if returns.size:
        last = returns == cells.size - 1
        returns = returns[last | (cells[np.minimum(returns + 1, cells.size - 1)] != _FEED)]
    breaks = outside(np.sort(np.concatenate((np.flatnonzero(cells == _FEED), returns))))
    commas = outside(np.flatnonzero(cells == _COMMA))
    width = np.bincount(np.searchsorted(breaks, commas), minlength=breaks.size + 1) + 1
    starts, ends = np.concatenate(([0], breaks + 1)), np.concatenate((breaks, [cells.size]))
    if ends[-1] == starts[-1]:
        # Nothing is after the last line end, so no line is there.
        width, starts, ends = width[:-1], starts[:-1], ends[:-1]

    def is_blank(line: int) -> bool:
        return width[line] == 1 and not text[starts[line]:ends[line]].strip(b" \t\r")

    header = next((line for line in range(width.size) if not is_blank(line)), None)
    if header is None:
        return 0, nothing, nothing
    columns = int(width[header])
    is_row = np.arange(width.size) > header
    if columns > 1:
        for line in np.flatnonzero(is_row & (width == 1)).tolist():
            is_row[line] = not is_blank(line)
    number = np.cumsum(is_row)
    return columns, number[is_row & (width < columns)], number[is_row & (width > columns)]


def _row_numbers(rows) -> str:
    """The first five of the row numbers ``rows``, as a message lists them."""
    return ", ".join(str(row) for row in rows[:5]) + (", and more" if len(rows) > 5 else "")


def _warn_short_rows(path, columns: int, rows) -> None:
    """One warning for the rows with fewer cells than the header (hub item B-664).

    Mirrors ``.ms_warn_csv_short_rows()``. Their missing cells are missing values, which
    is right for a file whose writer left out the commas at the end of a row.
    """
    if not len(rows):
        return
    warnings.warn(
        f"{path} has {len(rows)} row{'s' if len(rows) > 1 else ''} with fewer cells than "
        "the header. The cells that are not there are read as missing values. The header "
        f"has {columns} cells. The numbers of the rows, counted from the first row below "
        f"the header: {_row_numbers(rows)}.",
        UserWarning,
        stacklevel=4,
    )


def _warn_blank_cells_left_out(path, columns: int, rows) -> None:
    """One warning for the rows whose cells with no column are blank, and are left out.

    Mirrors the second warning of ``.ms_csv_extra_cells()`` (metasalmonpy issue #167). A
    comma at the end of each row makes such cells, and is harmless. So does a comma in a
    value with no quotes, before cells that are blank, and then each value after it is
    in the wrong column. The file does not say which of the two it is, so the read goes
    on, and the message says where to look.
    """
    warnings.warn(
        f"{path} has {len(rows)} row{'s' if len(rows) != 1 else ''} with more cells than "
        "the header. The cells with no column are blank, and they are left out. The header "
        f"has {columns} cell{'s' if columns != 1 else ''}. The numbers of the rows, counted "
        f"from the first row below the header: {_row_numbers(rows)}. Where a value of such "
        "a row has a comma and no double quotes, the values after it are in the wrong "
        "columns: put that value in double quotes. Else take the commas at the end of the "
        "row out.",
        UserWarning,
        stacklevel=4,
    )


# The arguments with which pandas leaves out the cells after the last column of the
# header, in every row and with no message.
EXTRA_CELLS_LEFT_OUT = {"index_col": False, "usecols": lambda name: True}


def _refuse_values_with_no_column(path, data: Optional[bytes] = None) -> None:
    """Stop where a row of a CSV file has a value after the last column of the header.

    A caller knows that a row is too long. So where the cells cannot be told apart, or
    no row is too long here, this stops as well.
    """
    rows, place = _csv_rows(path, data), None
    width = len(rows[0]) if rows else 0
    for number, row in enumerate(rows):
        value = next((cell for cell in row[width:] if _trim_cell(cell)), None)
        if value is not None:
            place = (
                f"Row {number} below the header has {len(row)} cells, the header has "
                f"{width}, and the value {_quoted_cell(_shown_bytes(value))} has no column."
            )
            break
    if place is None:
        if any(len(row) > width for row in rows):
            return
        place = (
            "The row is not known, because the cells of this file could not be told apart. "
            "A comma at the end of a row is enough, and the repair is then to remove it."
        )
    raise pd.errors.ParserError(
        f"{path} has a row with more cells than the header, so it cannot be read: its "
        f"values could be in the wrong columns. {place} Put a value that has a comma in "
        "double quotes, or give each value a column in the header, then try again."
    )


# The arguments of ``pd.read_csv()`` with which a read has the cells of a read with none.
# With another one, such as ``sep`` or ``index_col``, the caller has rules of its own.
_SAME_CELLS = {"usecols", "encoding_errors", "header", "names", "skip_blank_lines"}


def _csv_text(path, ruled: bool) -> tuple:
    """The bytes of a CSV file as pandas gets them, and what the reader knows of them.

    The answer has four parts. The first is the bytes for pandas, or ``None`` where
    pandas reads the file from its path. The second is the character that
    :func:`_hide_cell_returns` put in them. The third is the bytes for
    :func:`_csv_rows`, or ``None``. The last is the text and the quotes that
    :func:`_rows_of_other_widths` counts the cells with, or ``None``.

    With ``ruled``, this is the reader of hub item B-664: the file is unpacked, a NUL
    byte and a quote that no cell has stop the read (:func:`_csv_quotes`), and the
    spaces and tabs before a quote that opens a cell are left out where one of them is
    a tab. pandas opens a cell in quotes only at its first byte, or after spaces, so a
    tab before the quote kept the quotes in the value, and a comma in it then ended the
    cell.
    """
    if not ruled:
        if Path(path).suffix.lower() in _PACKED_SUFFIXES:
            return None, "", None, None
        data, mark = _hide_cell_returns(Path(path).read_bytes())
        return (data if mark else None), mark, None, None
    data = _csv_bytes(path)
    if data is None:
        return None, "", None, None
    _refuse_nul_bytes(path, data)
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        # UTF-16 with its mark: pandas says that it is not UTF-8, and the reader names it.
        return data, "", data, None
    bom = b"\xef\xbb\xbf" if data.startswith(b"\xef\xbb\xbf") else b""
    text, mark = _hide_cell_returns(data[len(bom):])
    edges, (starts, ends), damage = _csv_quotes(text)
    _refuse_damaged_quotes(path, text, damage)
    # pandas skips the spaces before a quote by itself, so only a run with a tab goes:
    # a file with none is read from the bytes that it has.
    tabs = np.flatnonzero(np.frombuffer(text, dtype=np.uint8) == _TAB) if len(starts) else starts
    with_tab = np.searchsorted(tabs, ends) > np.searchsorted(tabs, starts)
    for_pandas = bom + _without(text, (starts[with_tab], ends[with_tab]))
    plain = for_pandas.replace(mark.encode(), b"\r") if mark else for_pandas
    return for_pandas, mark, plain, (text, edges)


def _read_cells(path, data, mark: str, plain, **options) -> tuple:
    """``pd.read_csv()``, with each value under its own column (hub item B-650).

    Where the first row has more cells than the header, such as with a comma at the end
    of each row, pandas takes the first cells of each row as its name, and every value
    moves to the left. Where a later row has more, pandas stops, and does not name the
    file. Here the cells with no column are left out where all of them are empty, and
    the read stops where one has a value. A caller that gives ``index_col`` has a rule
    of its own for such a row.

    ``data``, ``mark`` and ``plain`` are the first three parts of :func:`_csv_text`. The
    answer is the table, and whether cells with no column were left out.
    """

    def read(**options) -> pd.DataFrame:
        # The caller names a column as the file does.
        for key in {"index_col", "usecols"}.intersection(options) if mark else ():
            given = options[key]
            if callable(given):
                options[key] = lambda name, given=given: given(_show_cell_returns(name, mark))
            elif isinstance(given, str):
                options[key] = given.replace("\r", mark)
            elif pd.api.types.is_list_like(given):
                options[key] = [
                    name.replace("\r", mark) if isinstance(name, str) else name for name in given
                ]
        frame = pd.read_csv(path if data is None else io.BytesIO(data), **options)
        if mark:
            frame.columns = [_show_cell_returns(name, mark) for name in frame.columns]
            frame = frame.apply(lambda column: column.map(lambda cell: _show_cell_returns(cell, mark)))
            if not isinstance(frame.index, pd.RangeIndex):
                names = [_show_cell_returns(name, mark) for name in frame.index.names]
                frame.index = frame.index.map(lambda name: _show_cell_returns(name, mark))
                frame.index.names = names
        return frame

    if "index_col" in options:
        return read(**options), False
    try:
        # Where pandas before 3 reads a file in parts, it does not see that the first row
        # of a part is too long. Retires when: this package needs pandas 3.
        frame = read(**{"low_memory": False, **options})
        if frame.empty or isinstance(frame.index, pd.RangeIndex):
            return frame, False
    except pd.errors.ParserError as error:
        if "fields in line" not in str(error):
            raise
    _refuse_values_with_no_column(path, plain)
    return read(**{**EXTRA_CELLS_LEFT_OUT, **options}), True


def decode_utf8(data: bytes, path) -> str:
    """The text of a file that is not a CSV, without a byte-order mark."""
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("utf-8-sig", errors="surrogateescape")
    at = re.search("[\udc80-\udcff]", text).start()
    line = text[text.rfind("\n", 0, at) + 1:].split("\n")[0].strip()
    place = f"Line {text.count(chr(10), 0, at) + 1} has {_quoted_cell(_shown_bytes(line))}."
    raise InvalidUTF8Error(path, place, is_csv=False)


def read_sdp_csv(
    path: Union[str, Path], utf8_columns: Optional[Sequence[str]] = None, **kwargs
) -> pd.DataFrame:
    """Read an SDP CSV exactly the way metasalmon's ``readr::read_csv`` does.

    Every metadata, dictionary, and vocabulary reader in this package goes
    through this one function, because the three behaviours it encodes are
    individually easy to get wrong and were previously inconsistent between
    modules:

    * **All-character columns**, mirroring R's
      ``col_types = cols(.default = col_character())``.
    * **``trim_ws = TRUE``** — spaces, tabs and carriage returns are stripped
      from every header and every field, inside quotes as well as outside,
      *before* the missing-value token is matched. A line feed inside quotes
      stays, so an IRI with one is not the IRI. ``pandas`` does none of this, so
      ``a, b`` (a space after the comma) parsed as ``" b"`` here while R read
      ``"b"``.
    * **The empty field is the only missing token** — ``csv_na_token()``,
      the same single authority the writers render missing values through.
      metasalmon 0.2.4 established that ``"NA"`` is a real fisheries gear
      code, so a literal ``NA`` round-trips as the string it is rather than
      being destroyed at read time.

    ``skipinitialspace`` is what lets pandas see ``  "quoted, value"  `` as
    one quoted field the way readr's tokenizer does; the explicit strip
    afterwards finishes the job for tabs and trailing whitespace.

    A file that is not UTF-8 stops the read with :class:`InvalidUTF8Error`. With
    ``utf8_columns``, only such text in one of those columns does, and elsewhere it is
    read as the replacement character U+FFFD. That is for a file of which the caller
    uses those columns only. A file that starts with the byte order mark of UTF-16
    stops the read with any ``utf8_columns``, because no column of it is text.

    A row with more cells than the header stops the read where one of the cells with no
    column has a value. Where all are empty, such as after a comma at the end of each
    row, they are left out, and one warning names the file and the rows (metasalmonpy
    issue #167). A carriage return in a cell with no quotes is part of the
    cell where the lines of the file end with a line feed (hub item B-673). With ``**EXTRA_CELLS_LEFT_OUT``, such a value is left out
    too, and the caller must say so where it matters.

    A damaged file stops the read with ``pandas.errors.ParserError``, and the message
    names the file (hub item B-664): a NUL byte, which a file in UTF-16 has, a quote
    that does not close, and a packed file that is cut short. So does a value in quotes
    with a quote that is not written twice, where a comma or a line break is in it. A
    file with no header line stops it with ``pandas.errors.EmptyDataError``. A row with
    fewer cells than the header has missing values, and one warning names the file and
    the rows. A file whose name ends with ``.gz``, ``.bz2``, ``.xz`` or ``.zip`` is
    unpacked and then read by the same rules. A caller that gives pandas an argument
    that changes what a cell is, such as ``sep`` or ``index_col``, has none of this.
    """
    options = dict(
        dtype=str, keep_default_na=False, na_values=[], skipinitialspace=True, **kwargs
    )
    *source, counted = _csv_text(path, ruled=not set(kwargs) - _SAME_CELLS)
    try:
        try:
            frame, left_out = _read_cells(path, *source, **options)
        except UnicodeDecodeError:
            cells = _invalid_utf8_cells(path, source[2])
            stops = [
                place for column, place in cells
                if utf8_columns is None or column in utf8_columns
            ]
            if not stops and _has_utf16_mark(path, source[0]):
                # No column of such a file is text, whatever the caller uses. With only
                # ASCII text, the mark in the name of the first column is the one place
                # that is not UTF-8, and each name and value has NUL bytes.
                stops = [place for _, place in cells]
            if stops or not cells:
                raise InvalidUTF8Error(path, stops[0] if stops else "") from None
            frame, left_out = _read_cells(path, *source, encoding_errors="replace", **options)
    except pd.errors.EmptyDataError:
        # The class of pandas, whose message named no file.
        raise pd.errors.EmptyDataError(
            f"{path} has no header line, so it cannot be read: the file is empty, or it "
            "has only blank lines. Take the file from a backup, or write it again from "
            "its source, then try again."
        ) from None
    if counted is not None and not {"header", "names"}.intersection(kwargs):
        columns, short, long = _rows_of_other_widths(*counted)
        _warn_short_rows(path, columns, short)
        if left_out:
            _warn_blank_cells_left_out(path, columns, long)
    frame.columns = [_trim_cell(column) for column in frame.columns]
    if not frame.empty:
        frame = frame.apply(lambda column: column.map(_trim_cell))
    return frame


# The SDP profile version this package writes and defaults a blank
# ``spec_version`` to. metasalmon reads it from its vendored
# ``inst/extdata/schema/sdp.rules.yaml`` via ``.ms_sdp_profile_version()``.
#
# The 0.1.8 milestone landed that bundle here (from the upstream ``sdp-0.2.0``
# tag), so this is now the same read rather than a standalone constant — the
# retirement condition recorded against the constant at 0.1.7. A profile bump
# is a bundle swap; nothing in Python source states the version.
def __getattr__(name):
    """Resolve ``SDP_PROFILE_VERSION`` from the loaded bundle, at access time.

    It was a module constant evaluated at import until the 0.2.0 rung. The
    schema bundle is now loaded remote-first (``sdp_schema.load_sdp_schema``),
    and an import-time read would have turned every ``import metasalmonpy``
    into a network call — and pinned the answer before a caller could choose a
    source. The loader caches per process, so repeated access is free.
    """
    if name == "SDP_PROFILE_VERSION":
        return sdp_profile_version()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

DATASET_META_COLUMNS = [
    "dataset_id",
    "title",
    "description",
    "creator",
    "contact_name",
    "contact_email",
    "license",
    "contact_org",
    "contact_position",
    "temporal_start",
    "temporal_end",
    "spatial_extent",
    "dataset_type",
    "source_citation",
    "update_frequency",
    "topic_categories",
    "keywords",
    "security_classification",
    "provenance_note",
    "created",
    "modified",
    "spec_version",
    # sdp-0.3.0 placement fields: a dataset-wide protocol citation.
    "protocol_iri",
    "protocol_citation",
]

TABLE_META_COLUMNS = [
    "dataset_id",
    "table_id",
    "file_name",
    "table_label",
    "description",
    "observation_unit",
    "observation_unit_iri",
    "primary_key",
    # sdp-0.3.0 placement fields: a table-constant procedure and its protocol
    # live on tables.csv (a method describes how a value was produced; it was
    # never part of what the value *is*, so it left the column dictionary).
    "protocol_iri",
    "protocol_citation",
    "method_iri",
]

DICTIONARY_COLUMNS = [
    "dataset_id",
    "table_id",
    "column_name",
    "column_label",
    "column_description",
    "column_role",
    "value_type",
    "required",
    "unit_label",
    "unit_iri",
    "term_iri",
    "term_type",
    "property_iri",
    "entity_iri",
    "constraint_iri",
    # sdp-0.3.0: a statistical modifier (I-ADOPT StatisticalModifier) is part
    # of variable identity — a *mean* weight and a *maximum* weight are
    # different variables — so it belongs in the dictionary. ``method_iri``
    # never did, and moved to ``tables.csv`` / the data (see TABLE_META_COLUMNS).
    "statistical_modifier_iri",
]

CODES_COLUMNS = [
    "dataset_id",
    "table_id",
    "column_name",
    "code_value",
    "code_label",
    "code_description",
    "vocabulary_iri",
    "term_iri",
    "term_type",
]


def align_columns(df: Optional[pd.DataFrame], columns: list[str]) -> Optional[pd.DataFrame]:
    if df is None:
        return None
    out = pd.DataFrame(df).copy()
    for col in columns:
        if col not in out.columns:
            out[col] = pd.NA
    return out[columns + [col for col in out.columns if col not in columns]]


def normalize_dataset_meta(dataset_meta: pd.DataFrame) -> pd.DataFrame:
    return align_columns(dataset_meta, DATASET_META_COLUMNS)  # type: ignore[return-value]


def normalize_table_meta(table_meta: pd.DataFrame) -> pd.DataFrame:
    return align_columns(table_meta, TABLE_META_COLUMNS)  # type: ignore[return-value]


def normalize_dictionary(dict_df: pd.DataFrame) -> pd.DataFrame:
    out = align_columns(dict_df, DICTIONARY_COLUMNS)
    if out is None:
        return pd.DataFrame(columns=DICTIONARY_COLUMNS)
    if "required" in out.columns:
        out["required"] = parse_logical(out["required"])
    return out


def normalize_codes(codes: Optional[pd.DataFrame]) -> Optional[pd.DataFrame]:
    return align_columns(codes, CODES_COLUMNS)


def parse_logical(values) -> pd.Series:
    if isinstance(values, pd.Series) and pd.api.types.is_bool_dtype(values):
        return values.copy()

    def one(value):
        if pd.isna(value):
            return pd.NA
        if isinstance(value, bool):
            return value
        token = str(value).strip().upper()
        if not token:
            return pd.NA
        if token == "TRUE":
            return True
        if token == "FALSE":
            return False
        return pd.NA

    return pd.Series(
        [one(v) for v in values],
        index=getattr(values, "index", None),
        dtype="boolean",
    )


# --- review placeholders and identifier titles ------------------------------
#
# In metasalmon these helpers live in ``R/dictionary-helpers.R``
# (``.ms_fill_review_placeholders_*``, ``.ms_titleize_identifier``); they sit
# here rather than in ``dictionary.py`` because the ``infer_*`` functions in
# this module apply them, and ``dictionary.py`` imports this module.


_TEXT_LIKE_FIELD_NAME = re.compile(
    r"comment|note|remark|description|details?|memo|narrative|summary|"
    r"reason|explanation|text",
    flags=re.I,
)


def is_text_like_field_name(name) -> bool:
    """Whether a column's name says that it holds free text, as metasalmon decides it."""
    return bool(_TEXT_LIKE_FIELD_NAME.search(scalar_text(name)))


def scalar_text(value) -> str:
    """Mirror ``.ms_scalar_text()``: first element as trimmed text, NA -> ""."""
    if isinstance(value, (pd.Series, list, tuple)):
        value = value[0] if len(value) else None
    if value is None or (not isinstance(value, (list, dict)) and pd.isna(value)):
        return ""
    return str(value).strip(READR_TRIM_CHARS)


# ``.ms_is_review_placeholder()``: the three placeholder spellings the fill
# helpers write. Deliberately narrower than "anything starting MISSING" — a
# bare ``REVIEW:`` IRI marker has its own dedicated reporting paths
# (``validate_dictionary`` and ``_collect_review_iri_issues``).
_REVIEW_PLACEHOLDER_RE = re.compile(
    r"^\s*(MISSING METADATA|MISSING DESCRIPTION|REVIEW REQUIRED)\s*:",
    re.IGNORECASE,
)


def is_review_placeholder(value) -> bool:
    """Mirror ``.ms_is_review_placeholder()``."""
    text = scalar_text(value)
    return bool(text) and _REVIEW_PLACEHOLDER_RE.match(text) is not None


def _humanize_identifier(value) -> str:
    """Mirror ``.ms_humanize_identifier()``: separators to single spaces."""
    text = re.sub(r"[-_]+", " ", str(value))
    text = re.sub(r"\s+", " ", text)
    return text.strip(READR_TRIM_CHARS)


# ``tools::toTitleCase`` ported verbatim (R 4.5.2): the same word lists, the
# same token split (each delimiter is its own token), the same keep rules.
# The fill helpers write its output into ``metadata/dataset.csv`` and
# ``metadata/tables.csv``, so quirks like ``"under_over" -> "under over"``
# (both words are in the keep-as-is list) are part of the byte contract and
# pinned by tests against R-measured output — do not "fix" them here.
_TITLE_ALONE = frozenset({
    "2D", "3D", "AIC", "BayesX", "GoF", "HTML", "LaTeX", "MonetDB", "OpenBUGS",
    "TeX", "U.S.", "U.S.A.", "WinBUGS", "aka", "et", "al.", "ggplot2", "i.e.",
    "jar", "jars", "ncdf", "netCDF", "rgl", "rpart", "xls", "xlsx",
    # R's ``either`` list: words kept exactly as supplied.
    "all", "above", "after", "along", "also", "among", "any", "both", "can",
    "few", "it", "less", "log", "many", "may", "more", "over", "some", "their",
    "then", "this", "under", "until", "using", "von", "when", "where", "which",
    "will", "without", "yet", "you", "your",
})
_TITLE_LOWER_PATTERN = (
    r"^(a|an|and|are|as|at|be|but|by|en|for|if|in|is|nor|not|of|on|or|per|so"
    r"|the|to|v[.]?|via|vs[.]?|from|into|than|that|with)$"
)
_TITLE_LOWER_RE = re.compile(_TITLE_LOWER_PATTERN, re.IGNORECASE)
_TITLE_LOWER_CASE_SENSITIVE_RE = re.compile(_TITLE_LOWER_PATTERN)
_TITLE_DELIMITERS = ' -/"()\n\t'


def _split_title_tokens(text: str) -> list[str]:
    """R's ``C_splitString(x, " -/\\"()\\n\\t")``: delimiters are 1-char tokens."""
    tokens: list[str] = []
    current = ""
    for character in text:
        if character in _TITLE_DELIMITERS:
            if current:
                tokens.append(current)
                current = ""
            tokens.append(character)
        else:
            current += character
    if current:
        tokens.append(current)
    return tokens


def _title_case_word(word: str) -> str:
    first = word[:1]
    if len(word) >= 3 and first in ("'", '"'):
        return first + word[1:2].upper() + word[2:].lower()
    return first.upper() + word[1:].lower()


def _to_title_case(text) -> str:
    if text is None or pd.isna(text):
        return text
    tokens = _split_title_tokens(str(text))
    n = len(tokens)
    alone = [
        token in _TITLE_ALONE or re.match(r"^'.*'$", token) is not None
        for token in tokens
    ]
    havecaps = [
        re.match(r"^[^\W\d_].*[A-Z]", token) is not None for token in tokens
    ]
    lower = [bool(_TITLE_LOWER_RE.match(token)) for token in tokens]
    if lower:
        lower[0] = False
    # A word after ``foo: `` or ``foo- `` stays capitalized — unless the dash
    # stands alone and the word is one of the lowercase set (case-sensitive
    # here, exactly as in R).
    for index in range(n):
        if (
            re.search(r"[-:]$", tokens[index])
            and index + 2 < n
            and tokens[index + 1] == " "
            and re.match(r"^['0-9A-Za-z]", tokens[index + 2])
            and not (
                tokens[index] == "-"
                and _TITLE_LOWER_CASE_SENSITIVE_RE.match(tokens[index + 2])
            )
        ):
            lower[index + 2] = False
    for index in range(n - 1):
        if tokens[index] == '"':
            lower[index + 1] = False
    tokens = [
        token.lower() if flag else token for token, flag in zip(tokens, lower)
    ]
    out = []
    for token, is_alone, has_caps, is_lower in zip(tokens, alone, havecaps, lower):
        keep = has_caps or is_lower or len(token) == 1 or is_alone
        out.append(token if keep else _title_case_word(token))
    return "".join(out)


def titleize_identifier(value) -> str:
    """Mirror ``.ms_titleize_identifier()``: humanize, then title-case."""
    humanized = _humanize_identifier(value)
    if not humanized:
        return humanized
    return _to_title_case(humanized)


def _blank_mask(series: pd.Series) -> pd.Series:
    """R's ``is.na(x) | trimws(x) == ""`` over one metadata column."""
    return pd.Series(
        [
            pd.isna(value) or not str(value).strip(READR_TRIM_CHARS)
            for value in series
        ],
        index=series.index,
    )


def fill_review_placeholders_dataset_meta(dataset_meta: pd.DataFrame) -> pd.DataFrame:
    """Mirror ``.ms_fill_review_placeholders_dataset_meta()`` exactly.

    Prose and coverage were converged on current metasalmon by differential
    run (S10 chunk D), retiring PARITY.md row 48: R fills ``creator``,
    ``contact_name`` and ``contact_email`` with ``MISSING METADATA:``
    guidance, titleizes a blank ``title`` from ``dataset_id``, and writes
    dataset-specific ``MISSING DESCRIPTION:`` prose.

    A blank ``license`` gets no placeholder, in either implementation. The SDP
    specification makes it recommended rather than required (smn-data-pkg pull
    request 12; Brett, 2026-09-26: most datasets assign none), and only the
    rights holder can grant one, so a blank licence is itself the statement
    that none was granted. Every prompt here fills a field the schema requires.
    """
    out = dataset_meta.copy()

    if "title" in out.columns:
        blank = _blank_mask(out["title"])
        if blank.any():
            out.loc[blank, "title"] = [
                titleize_identifier(value) for value in out.loc[blank, "dataset_id"]
            ]

    if "description" in out.columns:
        blank = _blank_mask(out["description"])
        if blank.any():
            out.loc[blank, "description"] = [
                "MISSING DESCRIPTION: describe the contents and purpose of "
                f"dataset '{value}'."
                for value in out.loc[blank, "dataset_id"]
            ]

    for column, placeholder in (
        ("creator", "MISSING METADATA: add creator, team, or originating program."),
        ("contact_name", "MISSING METADATA: add primary contact name or team."),
        ("contact_email", "MISSING METADATA: add primary contact email."),
    ):
        if column in out.columns:
            blank = _blank_mask(out[column])
            if blank.any():
                out.loc[blank, column] = placeholder

    if "spec_version" in out.columns:
        blank = _blank_mask(out["spec_version"])
        if blank.any():
            out.loc[blank, "spec_version"] = sdp_profile_version()

    return out


def fill_review_placeholders_table_meta(table_meta: pd.DataFrame) -> pd.DataFrame:
    """Mirror ``.ms_fill_review_placeholders_table_meta()`` exactly."""
    out = table_meta.copy()

    if "table_label" in out.columns:
        blank = _blank_mask(out["table_label"])
        if blank.any():
            out.loc[blank, "table_label"] = [
                titleize_identifier(value) for value in out.loc[blank, "table_id"]
            ]

    if "description" in out.columns:
        blank = _blank_mask(out["description"])
        if blank.any():
            out.loc[blank, "description"] = [
                f"MISSING DESCRIPTION: describe what each row in table '{value}' "
                "represents."
                for value in out.loc[blank, "table_id"]
            ]

    if "observation_unit" in out.columns:
        blank = _blank_mask(out["observation_unit"])
        if blank.any():
            out.loc[blank, "observation_unit"] = [
                f"MISSING METADATA: describe the observation unit for table "
                f"'{value}'."
                for value in out.loc[blank, "table_id"]
            ]

    return out


def fill_review_placeholders_dictionary(dictionary: pd.DataFrame) -> pd.DataFrame:
    """Mirror ``.ms_fill_review_placeholders_dictionary()`` exactly."""
    out = dictionary.copy()

    if "column_description" in out.columns:
        blank = _blank_mask(out["column_description"])
        if blank.any():
            out.loc[blank, "column_description"] = [
                f"MISSING DESCRIPTION: define what '{column}' means in table "
                f"'{table}'."
                for column, table in zip(
                    out.loc[blank, "column_name"], out.loc[blank, "table_id"]
                )
            ]

    return out


def ensure_resource_mapping(resources, table_id: str = "table-1") -> dict[str, pd.DataFrame]:
    if isinstance(resources, pd.DataFrame):
        return {table_id: resources.copy()}
    if not isinstance(resources, Mapping):
        raise TypeError("resources must be a pandas DataFrame or a named mapping of DataFrames.")
    if len(resources) == 0:
        raise ValueError("resources cannot be empty.")
    if any(not str(name) for name in resources.keys()):
        raise ValueError("resources names must be non-empty table IDs.")
    out: dict[str, pd.DataFrame] = {}
    for name, value in resources.items():
        if not isinstance(value, pd.DataFrame):
            raise TypeError("All resources must be pandas DataFrames.")
        out[str(name)] = value.copy()
    if len(out) != len(resources):
        raise ValueError("resources names must be unique.")
    return out


def _is_usable_primary_key(series: pd.Series) -> bool:
    """Mirror metasalmon v0.1.7's primary-key candidate filter.

    0.1.7 stopped naming the first ID-shaped column as the primary key and
    started requiring the column to be able to *be* one: no missing value, no
    blank-after-trim value, and no duplicate. A declared primary key that the
    data contradicts fails the package's own validation on the next read.
    """
    values = pd.Series(series)
    if values.isna().any():
        return False
    text_values = [str(value) for value in values]
    if any(not value.strip() for value in text_values):
        return False
    return len(set(text_values)) == len(text_values)


def infer_table_metadata_from_resources(resources: Mapping[str, pd.DataFrame], dataset_id: str = "dataset-1") -> pd.DataFrame:
    rows = []
    for table_id, df in resources.items():
        id_cols = [
            col
            for col in df.columns
            if re.search(r"(^|_)id$|_id$|^id_", str(col).lower())
            and _is_usable_primary_key(df[col])
        ]
        rows.append(
            {
                "dataset_id": dataset_id,
                "table_id": table_id,
                # R: ``file.path("data", paste0(tab_id, ".csv"))`` and a
                # titleized label; the returned frame is placeholder-filled,
                # so ``description``/``observation_unit`` come back as
                # ``MISSING ...:`` prose exactly as metasalmon returns them
                # (S10 chunk D differential; previously bare NA / table_id).
                "file_name": f"data/{table_id}.csv",
                "table_label": titleize_identifier(table_id),
                "description": pd.NA,
                "observation_unit": pd.NA,
                "observation_unit_iri": pd.NA,
                "primary_key": id_cols[0] if id_cols else pd.NA,
            }
        )
    # The inferred frame does not explicitly carry method_iri or other optional
    # fields the minimal rows lack. Add only what the selected schema declares,
    # as R's inference does; preserving existing extras remains the writer's
    # separate responsibility (B-252). Deferred to avoid the module import cycle.
    from .sdp_field_setters import _in_declared_order

    return fill_review_placeholders_table_meta(
        _in_declared_order(pd.DataFrame(rows), "tables.csv")
    )


#: The most distinct values a column may have and still get a seeded code list.
#:
#: This was an inline ``30`` in :func:`infer_codes_from_resources` and is now
#: named because a second consumer reads it. Mirrors ``.ms_code_list_limit()``.
#: The value is the seeder's original limit, unchanged, because the
#: ``code_value`` bytes of shipped packages depend on it.
CODE_LIST_LIMIT = 30


def _code_list_applies(column) -> bool:
    """R's guard on a code list: ``inherits(x, "character") || inherits(x, "factor")``.

    So a code list applies to a Categorical, a string column, or an ``object``
    column whose values are text. A numeric, logical or date column keeps its
    values and its dtype and is not reported, as in R. Matching its values
    against the text of ``codes.csv`` would blank every one of them. The text
    test reads the values rather than the dtype because the ``date`` value type
    leaves an ``object`` column of ``datetime.date``, which R holds as a
    ``Date``.

    It has two consumers. One is the codes step of
    ``dictionary.apply_salmon_dictionary()`` (hub B-241). The other is
    :func:`code_list_values`, the seeder's predicate, which tested the dtype
    alone until hub B-188 and also passes a column that mixes text with other
    values (:func:`_holds_text_among_other_values`).

    A column name the data repeats gives a DataFrame, which is let through;
    the codes step says what becomes of it.
    """
    if not isinstance(column, pd.Series):
        return True
    if isinstance(column.dtype, pd.CategoricalDtype):
        return True
    if pd.api.types.is_string_dtype(column.dtype) or pd.api.types.is_object_dtype(column.dtype):
        return pd.api.types.infer_dtype(column, skipna=True) in ("string", "empty")
    return False


def _holds_text_among_other_values(column) -> bool:
    """Whether an ``object`` column mixes text with values of other types.

    R has no mixed vector. ``c("A", 1)`` is the character vector
    ``c("A", "1")``, so a column holding any text is character there, R's
    guard passes it, and its seeder lists every value. A column with no text,
    such as ``c(1, TRUE)``, is numeric and lists nothing. Measured under R 4.3.3
    against ``.ms_code_list_values()`` (Codex, second review of metasalmonpy
    pull request 44). :func:`_code_list_applies` passes text alone, and the
    seeder reads this as well so that its other consumer, the codes step of
    ``apply_salmon_dictionary()``, is not changed.
    """
    if not isinstance(column, pd.Series) or not pd.api.types.is_object_dtype(column.dtype):
        return False
    if pd.api.types.infer_dtype(column, skipna=True) not in ("mixed", "mixed-integer"):
        return False
    return any(isinstance(value, str) for value in column.dropna())


def _readr_reads_as_date_time(text: str) -> bool:
    """Whether ``readr::parse_datetime()`` accepts one present token.

    :func:`~metasalmonpy.resource_types.parse_datetime_token` mirrors that
    parser. Until hub B-388 it returned only a ``datetime``, whose years run
    from 1 to 9999 where R's run further, so a token whose offset carries it
    past either end, such as ``0001-01-01T00:00:00+01``, raised
    ``OverflowError`` here and aborted ``create_sdp()`` (Codex, second review
    of metasalmonpy pull request 44). The overflow comes only from applying a
    parsed offset to valid fields, and readr reads such a token as
    ``POSIXct``: measured under R 4.3.3 and readr 2.2.0 for that token,
    ``0001-01-01T00:30:00+01`` and ``9999-12-31T23:00:00-02``. So it counts as
    a date-time.

    *Retires when:* nothing reaches the ``except``, which has held since
    B-388: the parser returns such a token's instant as a
    ``numpy.datetime64`` instead of raising. Deleting the ``except`` is left
    to a change of its own.
    """
    try:
        return parse_datetime_token(text) is not None
    except OverflowError:
        return True


def _readr_date_type(texts) -> Optional[str]:
    """The ``date`` / ``datetime`` kind of readr's column guess, or ``None``.

    readr, R's documented reader, guesses one type for each column, and R's
    seeder never selects a ``Date`` or ``POSIXct`` column. ``pandas.read_csv``
    guesses no dates, so the same column reaches this package as text, and this
    stands in for readr's guess (hub B-188). Blank text is missing to readr and
    is skipped. The ``Date`` guess goes by shape alone, the shape
    ``resource_types._DATE_RE`` holds, so ``2001-02-30`` counts. The
    ``POSIXct`` guess accepts what ``readr::parse_datetime()`` accepts, bare
    dates included, so it reads ``resource_types.parse_datetime_token()``, this
    package's one mirror of that parser. Measured under R 4.3.3, readr 2.2.0 and
    vroom 1.7.1, and pinned token by token in
    ``tests/test_codes_target_categorical.py``.

    The role and value-type inferrers share this guess with the seeder
    (B-349). Date shape wins before the datetime parser, as it did in B-188;
    this matters because that parser also accepts bare ISO dates. A time of
    day, which readr reads as ``hms``, is not covered.
    """
    present = [str(text).strip(READR_TRIM_CHARS) for text in texts]
    present = [text for text in present if text]
    if not present:
        return None
    if all(_DATE_RE.match(text) for text in present):
        return "date"
    if all(_readr_reads_as_date_time(text) for text in present):
        return "datetime"
    return None


def _text_reads_as_dates(texts) -> bool:
    """Whether readr guesses a date kind; keep B-188's boolean seeder hook."""
    return _readr_date_type(texts) is not None


def code_list_values(series, code_limit: int = CODE_LIST_LIMIT) -> list:
    """The code list one column would seed, or ``[]`` when it has none.

    **One decision, two consumers** (metasalmon backlog #95, ruled Q29 on
    2026-09-05; hub queue B-125). :func:`infer_codes_from_resources` seeds one
    ``codes.csv`` row per distinct value of every column this returns values
    for, and the specification's ``codes_required_for_categorical_columns``
    rule binds a code list to ``column_role = "categorical"``:
    ``scripts/validate_package.py`` in ``smn-data-pkg`` rejects every code row
    whose column is anything else. :func:`~metasalmonpy.dictionary.infer_column_role`
    therefore reads this SAME predicate instead of re-deriving "enumerable" on
    its own. The ruling put the correction in role inference with the seeder
    downstream of it, so the seeder's criterion is the definition and this
    helper is its only home: the two cannot drift unless one of them stops
    calling it.

    Values come back exactly as the seeder has always written them -- the
    ``str()`` of the non-missing cells, in first-occurrence order, **untrimmed**
    -- because the ``code_value`` bytes of shipped packages depend on them.
    ``_character_values()`` in ``dictionary.py`` trims and is deliberately not
    reused here.

    Blank text is not one of the values. The data file is read back with a blank
    cell as missing, so no data value could match its code row, and the
    specification's ``code_value_required_without_vocabulary_iri`` rule refuses
    the row (hub B-463).

    Mirrors ``.ms_code_list_values()``. R's guard is
    ``inherits(col, "factor") || inherits(col, "character")``, which
    :func:`_code_list_applies` and :func:`_holds_text_among_other_values` read,
    so a Categorical, a string column or an ``object`` column holding text
    passes, and an ``object`` column of ``datetime.date``, which R holds as a
    ``Date``, does not. That guard alone
    is not R's behaviour, because R's seeder receives what ``readr::read_csv()``
    typed. A column of ISO dates reaches R as a ``Date`` and is never selected,
    and ``pandas.read_csv`` hands the same column over as text. So text that
    readr would read as a date or a date-time lists nothing either (hub B-188,
    :func:`_text_reads_as_dates`). Until then this read the dtype alone, and
    ``START_DTT`` and ``END_DTT`` on the bundled sample were seeded while typed
    ``temporal``.
    """
    values = pd.Series(series) if not isinstance(series, pd.Series) else series
    if not (_code_list_applies(values) or _holds_text_among_other_values(values)):
        return []
    distinct = [
        value
        for value in values.dropna().astype(str).unique()
        if value.strip(READR_TRIM_CHARS)
    ]
    if len(distinct) == 0 or len(distinct) > code_limit:
        return []
    if not isinstance(values.dtype, pd.CategoricalDtype) and _text_reads_as_dates(distinct):
        return []
    return distinct


def values_form_code_list(series, code_limit: int = CODE_LIST_LIMIT) -> bool:
    """Whether :func:`code_list_values` would return anything.

    Mirrors ``.ms_values_form_code_list()``. This is the predicate
    :func:`~metasalmonpy.dictionary.infer_column_role` reads.
    """
    return len(code_list_values(series, code_limit=code_limit)) > 0


def infer_codes_from_resources(resources: Mapping[str, pd.DataFrame], dataset_id: str = "dataset-1") -> pd.DataFrame:
    rows = []
    for table_id, df in resources.items():
        for col in df.columns:
            # The one code-list decision this package makes; ``infer_column_role()``
            # reads the same helper so the dictionary row it types and the code
            # rows seeded here cannot disagree (metasalmon backlog #95).
            values = code_list_values(df[col])
            if len(values) == 0:
                continue
            for value in values:
                rows.append(
                    {
                        "dataset_id": dataset_id,
                        "table_id": table_id,
                        "column_name": col,
                        "code_value": value,
                        "code_label": value,
                        "code_description": pd.NA,
                        "vocabulary_iri": pd.NA,
                        "term_iri": pd.NA,
                        "term_type": pd.NA,
                    }
                )
    out = normalize_codes(pd.DataFrame(rows))
    return out if out is not None else pd.DataFrame(columns=CODES_COLUMNS)


# The spellings of a calendar date that temporal coverage reads from text, the
# same five that metasalmon's ``infer_dataset_metadata_from_resources()`` reads.
# Each is matched at the start of the value, so a time of day may follow, and
# each has a year of four digits or of exactly two: ``25/12/2001`` is no
# year-month-day date, and read as one it gave the year 25.
_MONTH_ABBREVIATIONS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_TEXT_DATE_SPELLINGS = (
    (re.compile(r"(?P<y>\d{4})-(?P<m>\d{1,2})-(?P<d>\d{1,2})(?!\d)", re.ASCII), False),
    (re.compile(r"(?P<m>\d{1,2})/(?P<d>\d{1,2})/(?P<y>\d{4})(?!\d)", re.ASCII), False),
    (re.compile(r"(?P<y>\d{4})/(?P<m>\d{1,2})/(?P<d>\d{1,2})(?!\d)", re.ASCII), False),
    (re.compile(r"(?P<d>\d{1,2})-(?P<b>[A-Za-z]{3})-(?P<y>\d{4})(?!\d)", re.ASCII), False),
    (re.compile(r"(?P<d>\d{1,2})-(?P<b>[A-Za-z]{3})-(?P<y>\d{2})(?!\d)", re.ASCII), True),
)


def _text_date(text: str):
    """The calendar date a text value starts with, or ``None``.

    What follows the date, a time or a zone, is not read. A value that names
    no real calendar day gives ``None``, as does a day-first ``25/12/2001``:
    ``03/04/2001`` could not be told from a month-first date.
    """
    # The leading whitespace metasalmon's twin strips; a trailing part is
    # never read, so only the start matters.
    text = text.lstrip(" \t\r\n")
    for pattern, two_digit_year in _TEXT_DATE_SPELLINGS:
        found = pattern.match(text)
        if not found:
            continue
        parts = found.groupdict()
        year = int(parts["y"])
        if two_digit_year:
            # As ``%y`` reads it in R and in C: 69 to 99 are in the 1900s.
            year += 1900 if year >= 69 else 2000
        if "b" in parts:
            abbreviation = parts["b"].lower()
            if abbreviation not in _MONTH_ABBREVIATIONS:
                return None
            month = _MONTH_ABBREVIATIONS.index(abbreviation) + 1
        else:
            month = int(parts["m"])
        try:
            return _dt.date(year, month, int(parts["d"]))
        except ValueError:
            return None
    return None


def _parse_dates(series: pd.Series) -> list:
    """The calendar dates of one column, for temporal coverage.

    A date or date-time column gives its dates. A text column gives the dates
    of the values that are spelled as one of :data:`_TEXT_DATE_SPELLINGS`. A
    number is not a date: until hub item B-606 a number column whose name held
    ``survey``, ``time`` or ``year`` was read as text, so a count of 1200 made
    the coverage start in the year 1200, a time of day gave the day of the
    run, and a negative number stopped ``create_sdp()`` with ``year -110 is
    out of range``. metasalmon reads the same values (B-607). A column of year
    numbers is read by :func:`_year_column_dates`, for a table with no date.
    """
    present = pd.Series(series).dropna()
    dtype = present.dtype
    if pd.api.types.is_datetime64_any_dtype(dtype):
        # A calendar date has a year from 1 to 9999, and a coarse-unit column
        # can hold others, which ``.dt.date`` refuses.
        present = present[present.dt.year.between(1, 9999)]
        return list(present.dt.date)
    if pd.api.types.is_bool_dtype(dtype) or pd.api.types.is_numeric_dtype(dtype):
        return []
    dates = []
    for value in present:
        if isinstance(value, _dt.datetime):
            dates.append(value.date())
        elif isinstance(value, _dt.date):
            dates.append(value)
        elif isinstance(value, str):
            found = _text_date(value)
            if found is not None:
                dates.append(found)
    return dates


def _year_column_dates(name, series: pd.Series) -> list:
    """The first and last day of the years in a column of year numbers.

    Brett ruled on 2026-12-30 that a column of year numbers can set the start
    and the end of the temporal coverage (hub item B-615). A year column meets
    three tests, the same three in metasalmon:

    * its name says year: a word of it is ``year``, ``years``, ``yr`` or
      ``yrs``, or ends in ``year``, as in ``brood_year``, ``RETURN_YR`` and
      ``broodyear``. ``yearly_catch`` does not say year;
    * every present value is year-shaped, a whole number from 1800 to 2500;
    * ``infer_column_role()`` types it ``temporal``, which leaves out an
      identifier such as ``year_id``.

    The earliest year gives its 1 January and the latest its 31 December,
    because a year of data runs to the end of that year. An administrative
    column such as ``process_year`` gives nothing, as an administrative date
    gives nothing.
    """
    # Deferred: ``dictionary`` imports this module.
    from .dictionary import (
        _name_tokens,
        _name_words,
        _values_look_yearish,
        infer_column_role,
    )

    if _is_administrative_date_column(name):
        return []
    words = _name_words(_name_tokens(name))
    if not any(word in ("year", "years", "yr", "yrs") or word.endswith("year") for word in words):
        return []
    series = pd.Series(series)
    if pd.api.types.is_datetime64_any_dtype(series.dtype):
        return []
    if not _values_look_yearish(series) or infer_column_role(str(name), series) != "temporal":
        return []
    years = [int(float(str(value).strip())) for value in series.dropna() if str(value).strip()]
    return [_dt.date(min(years), 1, 1), _dt.date(max(years), 12, 31)]


# The words that make a date column administrative: it records when a row was
# processed, entered, created, modified, loaded or checked, not when the thing
# it describes was observed. Hub item B-441, the mirror of metasalmon's B-440
# (``.ms_is_administrative_date_column()``), with the same word lists.
_ADMIN_DATE_WORDS = frozenset(
    {
        "process", "processed", "processing",
        "create", "created", "creation",
        "modify", "modified", "modification", "mod",
        "update", "updated",
        "edit", "edited",
        "load", "loaded",
        "import", "imported",
        "insert", "inserted",
        "upload", "uploaded",
        "submit", "submitted", "submission",
        "receive", "received", "receipt",
        "qc", "verify", "verified", "verification",
        "audit", "audited",
        "export", "exported",
    }
)
_ENTRY_DATE_WORDS = frozenset({"entry", "entered"})
# What may stand beside an entry word without qualifying it: the date part
# itself, and the "data" of "data entry".
_ENTRY_DATE_FILLER_WORDS = frozenset(
    {"date", "time", "timestamp", "datetime", "dt", "dtt", "on", "at", "day", "data", "last"}
)


def _strip_date_affix(token: str) -> str:
    """The token without a glued date part, so ``datecreated`` reads ``created``."""
    token = re.sub(r"^last", "", token, count=1)
    token = re.sub(r"^(date|time|dt)", "", token, count=1)
    return re.sub(r"(date|timestamp|time|dtt|dt|on|at)$", "", token, count=1)


def _is_administrative_date_column(name) -> bool:
    """Whether a column name is an administrative date, not an observation date.

    Temporal coverage reads observation dates only (hub item B-441, mirroring
    metasalmon's B-440). Glued and camel-cased spellings count too:
    ``DateCreated``, ``processdate``, ``lastmodified``, ``CREATED_DTT``.

    ``entry`` and ``entered`` are administrative only on their own or as "data
    entry", because ``river_entry_date`` and ``fw_entry_date`` are when fish
    entered fresh water, which is an observation.
    """
    if name is None:
        return False
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", str(name))
    tokens = [token for token in re.split(r"[^a-z0-9]+", spaced.lower()) if token]
    if not tokens:
        return False
    cores = [_strip_date_affix(token) for token in tokens]

    if any(token in _ADMIN_DATE_WORDS or core in _ADMIN_DATE_WORDS for token, core in zip(tokens, cores)):
        return True
    is_entry = [
        token in _ENTRY_DATE_WORDS or core in _ENTRY_DATE_WORDS
        for token, core in zip(tokens, cores)
    ]
    if not any(is_entry):
        return False
    # Any other word qualifies the entry (`river`, `fw`), so it is a date
    # something was observed entering, not a data-entry date.
    return all(
        entry or token in _ENTRY_DATE_FILLER_WORDS or core == ""
        for entry, token, core in zip(is_entry, tokens, cores)
    )


def _longitude_sign_is_suspect(lons, lats) -> bool:
    """Whether every coordinate lies in the mirror of the North American salmon range.

    Longitudes that are all positive there are the shape a dropped minus sign
    takes: British Columbia lakes read as lon=122..137, lat=48..60 land in Asia.
    The same numbers are right for data from Japan or the Russian Far East, so
    the sign is never flipped; the extent gets a review note the user must
    resolve (hub item B-441, mirroring metasalmon's B-440 and its
    ``.ms_longitude_sign_is_suspect()``). The longitude floor of 50 keeps Europe
    east of Greenwich (Norway, the Baltic) out of the window.

    Retires when: the spatial extent is inferred from coordinates that declare
    their own sign convention (a geometry with a coordinate reference system,
    or an explicit hemisphere column), so a bare positive number is no longer
    the only evidence of where the data are.
    """
    return bool(
        lons
        and lats
        and min(lons) >= 50
        and max(lons) <= 180
        and min(lats) >= 30
        and max(lats) <= 75
    )


def _extent_coordinate(value) -> str:
    """Match glue's scalar R double in an extent (default scipen = 0)."""
    number = float(value)
    if number == 0:
        return "0"
    if math.isinf(number):
        return "Inf" if number > 0 else "-Inf"
    # R's formatReal counts significant digits on the scaled, rounded value,
    # then prints the *original* double at that precision. A blanket '.15g'
    # differs near ties and can choose the wider notation (e.g. 0.0001).
    magnitude = np.longdouble(abs(number))
    shift = math.floor(math.log10(abs(number))) - 14
    ten = np.longdouble(10)
    if -22 <= shift < 0:
        scaled = magnitude * ten ** -shift
    elif shift <= -308:
        scaled = (magnitude * ten ** 303) / ten ** (shift + 303)
    else:
        scaled = magnitude / ten ** shift
    if scaled < 1e14:
        scaled *= 10
        shift -= 1
    digits = str(int(np.rint(scaled)))
    precision = len(digits.rstrip("0"))
    exponent = shift + len(digits) - 1
    fixed = format(number, f".{max(0, precision - exponent - 1)}f")
    scientific = format(number, f".{precision - 1}e")
    return fixed if len(fixed) <= len(scientific) else scientific


def infer_dataset_metadata_from_resources(resources: Mapping[str, pd.DataFrame], dataset_id: str = "dataset-1") -> pd.DataFrame:
    dates = []
    lat_values = []
    lon_values = []
    keywords = []

    for df in resources.values():
        names = [str(col) for col in df.columns]
        keywords.extend(re.sub(r"_", " ", name).strip() for name in names)
        table_dates = []
        for col in names:
            lower = col.lower()
            # Temporal coverage is when the data were observed, so a date that
            # records when a row was processed, entered or edited is left out:
            # a `process_date` from 2017 put `temporal_end` eighteen years
            # after a 1977-1999 survey stopped (hub item B-441, mirroring
            # metasalmon's B-440). With only such dates there is no coverage to
            # infer, and the fields stay blank for the user.
            if re.search(
                r"date|time|timestamp|dtt|obsdate|survey|year", lower
            ) and not _is_administrative_date_column(col):
                table_dates.extend(_parse_dates(df[col]))
            if re.search(r"(^|_)lat(itude)?($|_)", lower):
                lat_values.extend(pd.to_numeric(df[col], errors="coerce").dropna().tolist())
            if re.search(r"(^|_)lon|(^|_)long(itude)?($|_)", lower):
                lon_values.extend(pd.to_numeric(df[col], errors="coerce").dropna().tolist())
        if not table_dates:
            # A table with no date to read falls back on its year columns
            # (B-615). Dates come first where there are any: they say when the
            # observations were made, and a year column beside them may be a
            # brood year or a return year that reaches outside them.
            for col in names:
                table_dates.extend(_year_column_dates(col, df[col]))
        dates.extend(table_dates)

    temporal_start = min(dates).isoformat() if dates else pd.NA
    temporal_end = max(dates).isoformat() if dates else pd.NA
    spatial_extent = (
        f"lon={_extent_coordinate(min(lon_values))}..{_extent_coordinate(max(lon_values))}, "
        f"lat={_extent_coordinate(min(lat_values))}..{_extent_coordinate(max(lat_values))}"
        if lat_values and lon_values
        else pd.NA
    )
    # A `REVIEW REQUIRED:` note, not a warning, so it stays in dataset.csv
    # where strict validation, review_metadata() and the setters already find
    # every unresolved placeholder. The inferred extent stays in the note,
    # unflipped. The words are metasalmon's.
    if _longitude_sign_is_suspect(lon_values, lat_values):
        spatial_extent = (
            f"REVIEW REQUIRED: every longitude is positive ({spatial_extent}), "
            "which places the data in the eastern hemisphere. Western-hemisphere "
            "longitudes are negative, so check the sign in the source data, then "
            "replace this note with the confirmed extent."
        )
    unique_keywords = []
    seen = set()
    for keyword in keywords:
        key = keyword.lower()
        if key and key not in seen:
            unique_keywords.append(keyword)
            seen.add(key)

    # The returned frame is placeholder-filled, exactly as metasalmon's
    # ``infer_dataset_metadata_from_resources()`` returns it (S10 chunk D
    # differential): titleized ``title``, ``MISSING ...:`` prose for
    # description/creator/contacts/license, and the profile ``spec_version``.
    return fill_review_placeholders_dataset_meta(
        normalize_dataset_meta(
            pd.DataFrame(
                {
                    "dataset_id": [dataset_id],
                    "title": [pd.NA],
                    "description": [pd.NA],
                    "creator": [pd.NA],
                    "contact_name": [pd.NA],
                    "contact_email": [pd.NA],
                    "license": [pd.NA],
                    "contact_org": [pd.NA],
                    "contact_position": [pd.NA],
                    "temporal_start": [temporal_start],
                    "temporal_end": [temporal_end],
                    "spatial_extent": [spatial_extent],
                    "dataset_type": [pd.NA],
                    "source_citation": [pd.NA],
                    "update_frequency": [pd.NA],
                    "topic_categories": [pd.NA],
                    "keywords": ["; ".join(unique_keywords[:8])],
                    "security_classification": [pd.NA],
                    "provenance_note": [pd.NA],
                    "created": [pd.NA],
                    "modified": [pd.NA],
                    "spec_version": [pd.NA],
                }
            )
        )
    )


__all__ = [
    "CODES_COLUMNS",
    "DATASET_META_COLUMNS",
    "DICTIONARY_COLUMNS",
    "READR_TRIM_CHARS",
    "R_CNTRL_CLASS",
    "R_SPACE_CLASS",
    "SDP_PROFILE_VERSION",
    "TABLE_META_COLUMNS",
    "align_columns",
    "csv_na_token",
    "ensure_resource_mapping",
    "fill_review_placeholders_dataset_meta",
    "fill_review_placeholders_dictionary",
    "fill_review_placeholders_table_meta",
    "infer_codes_from_resources",
    "infer_dataset_metadata_from_resources",
    "infer_table_metadata_from_resources",
    "is_review_placeholder",
    "normalize_codes",
    "normalize_dataset_meta",
    "normalize_dictionary",
    "normalize_table_meta",
    "parse_logical",
    "InvalidUTF8Error",
    "read_sdp_csv",
    "scalar_text",
    "titleize_identifier",
]
