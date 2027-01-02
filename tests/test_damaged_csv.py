"""The reader of a package reads a damaged or packed CSV file right, or stops and names it.

The metasalmonpy half of metasalmon's ``test-damaged-csv.R`` (hub item B-664, the other
half of B-663). Each test of a fault here failed in 0.6.4: rows or values were lost or
changed with no message, or the stop named no file. The last tests read good files, which
the repairs must not refuse and must not warn for.
"""

import bz2
import gzip
import json
import lzma
import warnings
import zipfile
from pathlib import Path

import pytest

pd = pytest.importorskip("pandas")

import metasalmonpy as ms
from metasalmonpy.metadata import read_sdp_csv

DATA = Path(ms.__file__).parent / "data"
CONFORMANCE = Path(__file__).resolve().parent / "data" / "sdp-conformance"


def call(function, *args, **kwargs):
    """The answer or the error of a call, and the text of its warnings."""
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        try:
            answer = function(*args, **kwargs)
        except Exception as error:  # noqa: BLE001 - the tests look at it
            answer = error
    return answer, [str(one.message) for one in caught]


def stopped(function, *args) -> str:
    """The message of a stop for a damaged file, which comes with no warning."""
    error, said = call(function, *args)
    assert isinstance(error, pd.errors.ParserError) and isinstance(error, ValueError), repr(error)
    assert said == []
    return str(error)


@pytest.fixture
def package(tmp_path) -> Path:
    """A package of one table, ``c``, with the text columns ``site``, ``note`` and ``count``."""
    root = tmp_path / "package"
    table = pd.DataFrame({"site": ["A", "B", "C"], "note": ["x", "y", "z"], "count": ["p", "q", "r"]})
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        ms.create_sdp({"c": table}, path=str(root), dataset_id="d", seed_semantics=False)
    return root


def rows_of(root: Path) -> list:
    answer, said = call(ms.read_salmon_datapackage, str(root))
    assert not isinstance(answer, Exception), answer
    assert said == []
    return answer["resources"]["c"].astype(str).values.tolist()


def packed_as(root: Path, suffix: str, data: bytes) -> Path:
    """Make ``data`` the file of table ``c``, packed as the suffix says."""
    packed = root / "data" / f"c.csv{suffix}"
    if suffix == ".zip":
        with zipfile.ZipFile(packed, "w", zipfile.ZIP_DEFLATED) as pack:
            pack.writestr("c.csv", data)
    else:
        packer = {"": bytes, ".gz": gzip.compress, ".bz2": bz2.compress, ".xz": lzma.compress}
        packed.write_bytes(packer[suffix](data))
    if suffix:
        (root / "data" / "c.csv").unlink(missing_ok=True)
        tables = root / "metadata" / "tables.csv"
        listed = tables.read_text(encoding="utf-8")
        if f"data/c.csv{suffix}" not in listed:
            tables.write_text(listed.replace("data/c.csv", f"data/c.csv{suffix}"), encoding="utf-8")
    return packed


# --- a row with fewer cells than the header ---------------------------------------------


def test_a_row_with_fewer_cells_than_the_header_gets_a_warning_with_the_file_and_the_row(package):
    path = package / "data" / "c.csv"
    path.write_bytes(b"site,note,count\nA,x,5\nB,y\n\nC\nD,w,8\n")
    answer, said = call(ms.read_salmon_datapackage, str(package))
    # The cells that are not there are missing values, as before.
    assert answer["resources"]["c"]["site"].tolist() == ["A", "B", "C", "D"]
    assert answer["resources"]["c"]["note"].tolist() == ["x", "y", "", "w"]
    assert len(said) == 1
    assert said[0].startswith(f"{path} has 2 rows with fewer cells than the header.")
    assert "read as missing values" in said[0]
    assert "The header has 3 cells." in said[0]
    assert "counted from the first row below the header: 2, 3." in said[0]


def test_the_warning_for_short_rows_names_five_rows_and_says_that_there_are_more(tmp_path):
    path = tmp_path / "x.csv"
    path.write_bytes(b"a,b\n" + b"1\n" * 7 + b"1,2\n")
    frame, said = call(read_sdp_csv, path)
    assert len(frame) == 8 and len(said) == 1
    assert said[0].startswith(f"{path} has 7 rows with fewer cells than the header.")
    assert said[0].endswith("below the header: 1, 2, 3, 4, 5, and more.")


def test_a_short_row_in_a_metadata_file_gets_the_warning_too(package):
    path = package / "metadata" / "codes.csv"
    path.write_bytes(b"dataset_id,table_id,column_name,code_value,code_label\nd,c,site,A\n")
    answer, said = call(ms.read_salmon_datapackage, str(package))
    assert answer["codes"]["code_value"].tolist() == ["A"]
    assert len(said) == 1
    assert said[0].startswith(f"{path} has 1 row with fewer cells than the header.")
    assert "below the header: 1." in said[0]


# --- blank cells with no column (metasalmonpy issue #167) -------------------------------

WRONG_COLUMNS = (
    "Where a value of such a row has a comma and no double quotes, the values after it are "
    "in the wrong columns: put that value in double quotes."
)


def test_a_comma_with_no_quotes_before_a_blank_last_cell_gets_a_warning(tmp_path):
    root = tmp_path / "package"
    counts = pd.DataFrame({"stream": ["A", "B"], "count": [1, 2]})
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        ms.create_sdp({"catch": counts}, path=str(root), dataset_id="demo", seed_semantics=False)
    tables = root / "metadata" / "tables.csv"
    good = tables.read_text(encoding="utf-8")
    described = pd.read_csv(tables, dtype=str, keep_default_na=False)["description"].iloc[0]
    assert described and good.count(described) == 1 and good.rstrip("\n").endswith(",")
    tables.write_text(good.replace(described, "Counts by stream, and year"), encoding="utf-8")

    answer, said = call(ms.read_salmon_datapackage, str(root))
    # The values are where they were in 0.6.4: the file does not say which comma is wrong.
    assert answer["tables"]["description"].iloc[0] == "Counts by stream"
    assert answer["tables"]["observation_unit"].iloc[0] == "and year"
    assert len(said) == 1
    assert said[0].startswith(
        f"{tables} has 1 row with more cells than the header. The cells with no column are "
        "blank, and they are left out."
    )
    assert "counted from the first row below the header: 1." in said[0]
    assert WRONG_COLUMNS in said[0]


@pytest.mark.parametrize("suffix", ["", ".gz"])
def test_a_comma_at_the_end_of_each_row_gets_one_warning_with_the_file_and_the_rows(package, suffix):
    rows = b"".join(b"S%d,x,%d,\n" % (at, at) for at in range(8))
    path = packed_as(package, suffix, b"site,note,count\nA,x,5\n" + rows + b"B,y,6\n\nC,z,7,,\n")
    answer, said = call(ms.read_salmon_datapackage, str(package))
    assert answer["resources"]["c"]["count"].tolist() == ["5", *map(str, range(8)), "6", "7"]
    assert len(said) == 1
    assert said[0].startswith(f"{path} has 9 rows with more cells than the header.")
    assert "The header has 3 cells." in said[0]
    assert "below the header: 2, 3, 4, 5, 6, and more." in said[0]
    assert "Else take the commas at the end of the row out." in said[0]


def test_a_value_with_no_column_still_stops_the_read_with_no_warning(package):
    path = package / "data" / "c.csv"
    path.write_bytes(b"site,note,count\nA,x,5,\nB,y,6,w\n")
    said = stopped(ms.read_salmon_datapackage, str(package))
    assert said.startswith(f"{path} has a row with more cells than the header")
    assert "Row 2 below the header has 4 cells" in said


def test_a_row_with_too_few_cells_and_one_with_too_many_get_a_warning_each(tmp_path):
    path = tmp_path / "x.csv"
    path.write_bytes(b"a,b\n1\n1,2,\n")
    frame, said = call(read_sdp_csv, path)
    assert frame.values.tolist() == [["1", ""], ["1", "2"]]
    assert sorted(one.split(" the header")[0] for one in said) == [
        f"{path} has 1 row with fewer cells than", f"{path} has 1 row with more cells than",
    ]


def test_a_caller_with_a_rule_of_its_own_for_long_rows_gets_no_warning(tmp_path):
    from metasalmonpy.metadata import EXTRA_CELLS_LEFT_OUT

    path = tmp_path / "x.csv"
    path.write_bytes(b"a,b\n1,2,\n3\n")
    frame, said = call(lambda: read_sdp_csv(path, **EXTRA_CELLS_LEFT_OUT))
    assert frame.values.tolist() == [["1", "2"], ["3", ""]] and said == []


# --- a NUL byte, and UTF-16 with no byte order mark -------------------------------------


def test_a_nul_byte_stops_the_read_and_the_message_names_the_file_and_the_line(package):
    path = package / "data" / "c.csv"
    path.write_bytes(b"site,note,count\nA,x,5\nB,y\0z,6\n")
    said = stopped(ms.read_salmon_datapackage, str(package))
    assert said.startswith(f"{path} has a NUL byte, so it cannot be read")
    assert "Line 3 of the file has the first NUL byte." in said
    assert "take the NUL bytes out" in said


def test_utf_16_with_no_byte_order_mark_stops_the_read_and_the_message_names_the_file(package):
    for relative in ("data/c.csv", "metadata/dataset.csv"):
        path = package / relative
        good = path.read_bytes()
        path.write_bytes(good.decode("utf-8").encode("utf-16-le"))
        said = stopped(ms.read_salmon_datapackage, str(package))
        assert said.startswith(f"{path} has a NUL byte, so it cannot be read")
        assert "A file in UTF-16 has such bytes. Save the file as UTF-8" in said
        path.write_bytes(good)


# --- a quote that does not close --------------------------------------------------------


@pytest.mark.parametrize(("data", "line"), [
    (b'site,note,count\nA,x,5\nB,"y,6\nC,z,7\n', 3),
    # In the header, with no line end.
    (b'site,note,"count', 1),
    # After a space, and after an empty line, which is a line of the file.
    (b'site,note,count\n\nA, "x,5\n', 3),
    # Quotes that are written twice do not close the value.
    (b'site,note,count\r\nA,"x ""y"", z,5\r\n', 2),
])
def test_a_quote_that_does_not_close_stops_the_read_and_names_the_file_and_the_line(
    package, data, line
):
    path = package / "data" / "c.csv"
    path.write_bytes(data)
    said = stopped(ms.read_salmon_datapackage, str(package))
    assert said.startswith(f"{path} has a double quote that does not close, so it cannot be read")
    assert f"Line {line} of the file has that quote." in said
    assert "write each quote inside it twice" in said


def test_a_quote_that_does_not_close_in_a_metadata_file_names_that_file(package):
    path = package / "metadata" / "column_dictionary.csv"
    path.write_bytes(path.read_bytes().replace(b"d,c,site,", b'd,c,"site,', 1))
    said = stopped(ms.read_salmon_datapackage, str(package))
    assert said.startswith(f"{path} has a double quote that does not close")


# --- a quote after a space or a tab -----------------------------------------------------


@pytest.mark.parametrize(("data", "line"), [
    # Two rows were one row, with the note 'x\nB, y'.
    (b'site,note,count\nA, "x,5\nB, "y,6\nC,z,7\n', 3),
    # Two cells were one cell, 'x, y', and the count was in the wrong column.
    (b'site,note,count\nA, "x, "y\nC,z,7\n', 2),
])
def test_two_cells_with_a_space_and_an_open_quote_do_not_join_rows_or_cells(package, data, line):
    path = package / "data" / "c.csv"
    path.write_bytes(data)
    said = stopped(ms.read_salmon_datapackage, str(package))
    assert said.startswith(
        f"{path} has a value in double quotes with a quote that is not written twice, "
        "so it cannot be read"
    )
    assert f"Line {line} of the file has that quote." in said
    assert "write each quote inside it twice" in said


def test_a_quote_that_is_not_written_twice_is_read_where_it_hides_no_comma_and_no_line_break(
    package,
):
    # PARITY.md row 75 (d): the rule of pandas stays for these, and metasalmon stops.
    path = package / "data" / "c.csv"
    path.write_bytes(b'site,note,count\nA,"x" y",5\nB,"b" "c",6\nC,5" pipe,7\n')
    assert rows_of(package) == [["A", 'x y"', "5"], ["B", 'b "c"', "6"], ["C", '5" pipe', "7"]]


def test_a_tab_before_a_quote_does_not_move_values(package):
    path = package / "data" / "c.csv"
    # The quotes were part of the value, so its comma ended the cell: the note was '"x'
    # and the count was 'y"', with no message.
    path.write_bytes(b'site,note,count\nA,\t"x, y",\nB, \t "y" \t,6\n\t"C"\t,z,7\n')
    answer, said = call(ms.read_salmon_datapackage, str(package))
    assert answer["resources"]["c"].astype(str).values.tolist() == [
        ["A", "x, y", ""], ["B", "y", "6"], ["C", "z", "7"],
    ]
    assert said == []


def test_a_byte_that_is_not_utf_8_is_named_in_its_column_after_a_tab_before_a_quote(tmp_path):
    # The cell with the byte was found in the bytes of the file, which have the tab, and
    # the table was read from bytes that do not. So the comma in the quotes made one cell
    # more, the byte was in a column with no name, and a caller that uses only some of the
    # columns read it as U+FFFD in a column that it uses.
    path = tmp_path / "semantic_suggestions.csv"
    path.write_bytes(b'iri,label,decision_reason\nhttps://example.org/t,\t"x,y",caf\xe9\n')
    place = "Column decision_reason, row 1 below the header, has 'caf<e9>'."
    for columns in (None, ("iri", "decision_reason")):
        error, said = call(lambda: read_sdp_csv(path, utf8_columns=columns))
        assert isinstance(error, ms.InvalidUTF8Error), repr(error)
        assert place in str(error) and said == []
    # In a column that the caller does not use, it stops nothing.
    frame, said = call(lambda: read_sdp_csv(path, utf8_columns=("iri", "label")))
    assert frame.values.tolist() == [["https://example.org/t", "x,y", "caf\ufffd"]] and said == []


@pytest.mark.parametrize("encoding", ["utf-16", "utf-16-le", "utf-16-be"])
def test_utf_16_with_a_byte_order_mark_stops_a_read_of_some_columns_too(tmp_path, encoding):
    # As Notepad saves "Unicode", and as PowerShell 5 writes a file. The text is ASCII,
    # so the only bytes that are not UTF-8 are the mark, in the name of the first column.
    # A caller that does not use that column got a table with no column that it knows.
    from metasalmonpy.metadata import EXTRA_CELLS_LEFT_OUT

    text = "label,iri,decision_reason\nTerm,https://example.org/t,it fits\n"
    mark = {"utf-16": b"", "utf-16-le": b"\xff\xfe", "utf-16-be": b"\xfe\xff"}[encoding]
    path = tmp_path / "semantic_suggestions.csv"
    path.write_bytes(mark + text.encode(encoding))
    for options in ({}, {"utf8_columns": ("iri", "decision_reason")}, {"utf8_columns": ()},
                    {"utf8_columns": (), **EXTRA_CELLS_LEFT_OUT}):
        error, said = call(lambda: read_sdp_csv(path, **options))
        assert isinstance(error, ms.InvalidUTF8Error), (options, repr(error))
        assert str(error).startswith(f"{path} has text that is not valid UTF-8, so it cannot be read.")
        assert "Save the file as UTF-8, then try again." in str(error) and said == []


# --- a packed file ----------------------------------------------------------------------


@pytest.mark.parametrize("suffix", [".gz", ".bz2", ".xz", ".zip"])
def test_a_packed_file_is_read_as_a_plain_file(package, suffix):
    # A carriage return in a cell with no quotes split its row (B-673 repaired a plain file).
    packed_as(package, suffix, b"site,note,count\nA,x\ry,5\nB,z,6\n")
    assert rows_of(package) == [["A", "x\ry", "5"], ["B", "z", "6"]]
    # A comma at the end of each row stopped the read (B-650 repaired a plain file).
    path = packed_as(package, suffix, b"site,note,count\nA,x,5,\nB,z,6,\n")
    answer, _ = call(ms.read_salmon_datapackage, str(package))
    assert answer["resources"]["c"].astype(str).values.tolist() == [["A", "x", "5"], ["B", "z", "6"]]
    # A value with no column still stops it, and the row is now known.
    path = packed_as(package, suffix, b"site,note,count\nA,x,5\nB,z,6,w\n")
    said = stopped(ms.read_salmon_datapackage, str(package))
    assert said.startswith(f"{path} has a row with more cells than the header")
    assert "Row 2 below the header has 4 cells" in said and "the value 'w' has no column" in said


@pytest.mark.parametrize("suffix", [".gz", ".bz2", ".xz", ".zip"])
def test_a_packed_file_that_is_cut_short_stops_the_read_and_the_message_names_the_file(
    package, suffix
):
    rows = b"site,note,count\n" + b"".join(b"S%d,x,%d\n" % (at, at * 7919) for at in range(5000))
    path = packed_as(package, suffix, rows)
    whole = path.read_bytes()
    assert len(rows_of(package)) == 5000
    for kept in (len(whole) // 2, len(whole) - 3):
        path.write_bytes(whole[:kept])
        said = stopped(ms.read_salmon_datapackage, str(package))
        assert said.startswith(f"{path} cannot be unpacked, so it cannot be read")
        assert "Copy or download the whole file again" in said


def test_a_file_that_is_not_packed_and_has_the_name_of_a_pack_is_named(package):
    path = packed_as(package, ".gz", b"")
    path.write_bytes(b"site,note,count\nA,x,5\n")
    said = stopped(ms.read_salmon_datapackage, str(package))
    assert said.startswith(f"{path} cannot be unpacked, so it cannot be read")
    assert "its name says that it is a gzip file" in said


def test_a_zip_file_needs_one_file(package):
    # PARITY.md row 75 (c): metasalmon reads the first file of two.
    path = packed_as(package, ".zip", b"site,note,count\nA,x,5\n")
    with zipfile.ZipFile(path, "a") as pack:
        pack.writestr("other.csv", "a\n1\n")
    said = stopped(ms.read_salmon_datapackage, str(package))
    assert said.startswith(f"{path} has 2 files in it, so it cannot be read")


# --- an empty metadata file -------------------------------------------------------------


@pytest.mark.parametrize("name", ["dataset.csv", "tables.csv", "column_dictionary.csv", "codes.csv"])
@pytest.mark.parametrize("data", [b"", b"\n \n"])
def test_an_empty_metadata_file_stops_the_read_and_the_message_names_the_file(package, name, data):
    path = package / "metadata" / name
    path.write_bytes(data)
    error, said = call(ms.read_salmon_datapackage, str(package))
    # The class that pandas gives a file with no header, which a caller of 0.6.4 could catch.
    assert isinstance(error, pd.errors.EmptyDataError) and isinstance(error, ValueError)
    assert str(error).startswith(f"{path} has no header line, so it cannot be read")
    assert said == []


def test_an_empty_data_file_is_still_a_table_with_no_columns(package):
    (package / "data" / "c.csv").write_bytes(b"")
    answer, said = call(ms.read_salmon_datapackage, str(package))
    assert answer["resources"]["c"].shape == (0, 0) and said == []


# --- a tables.csv with no table_id or no file_name column (metasalmonpy issue #168) ------


def tables_with(root: Path, change) -> Path:
    tables = root / "metadata" / "tables.csv"
    tables.write_text(change(tables.read_text(encoding="utf-8")), encoding="utf-8")
    return tables


@pytest.mark.parametrize(("change", "missing", "hint"), [
    # A typing error in the header. The reader gave no tables, and said nothing.
    (lambda text: text.replace("file_name", "filename", 1), "no file_name column", None),
    (lambda text: text.replace("table_id", "table", 1), "no table_id column", None),
    # What Excel writes in some countries.
    (lambda text: text.replace(",", ";"), "no table_id and no file_name column", "semicolons"),
])
def test_a_tables_csv_with_no_file_name_column_stops_the_read(package, change, missing, hint):
    tables_with(package, change)
    error, said = call(ms.read_salmon_datapackage, str(package))
    assert isinstance(error, ValueError), repr(error)
    assert str(error).startswith(
        f"metadata/tables.csv has {missing}, so the tables of the package cannot be read."
    )
    assert "Each row of the file needs the table_id of its table and the file_name of its data file." in str(error)
    assert "then read the package again" in str(error)
    assert (hint is None) or hint in str(error)
    assert said == []
    # Validation stopped before, and still does.
    assert isinstance(call(ms.validate_salmon_datapackage, str(package))[0], ValueError)


def test_a_tables_csv_with_no_rows_and_no_file_name_column_is_a_package_with_no_tables(package):
    # As in metasalmon: a file with no rows lists no table, so no column is missing for one.
    tables_with(package, lambda text: text.splitlines()[0].replace("file_name", "filename") + "\n")
    answer, said = call(ms.read_salmon_datapackage, str(package))
    assert answer["resources"] == {} and said == []


def test_a_tables_csv_with_its_two_columns_and_no_other_is_read(package):
    (package / "metadata" / "tables.csv").write_text("file_name,table_id\ndata/c.csv,c\n", encoding="utf-8")
    assert rows_of(package) == [["A", "x", "p"], ["B", "y", "q"], ["C", "z", "r"]]


# --- good files: no stop and no warning -------------------------------------------------

GOOD = {
    "a comma in quotes": (b'site,note,count\nA,"x, y",5\nB,z,6\n', [["A", "x, y", "5"], ["B", "z", "6"]]),
    "a line break in quotes": (
        b'site,note,count\nA,"x\ny",5\nB,"z\r\nw",6\n', [["A", "x\ny", "5"], ["B", "z\r\nw", "6"]],
    ),
    "a line break in a quoted header name is one name": (
        b'site,note,"count"\nA,"x\n\ny",5\n', [["A", "x\n\ny", "5"]],
    ),
    "CRLF": (b"site,note,count\r\nA,x,5\r\nB,z,6\r\n", [["A", "x", "5"], ["B", "z", "6"]]),
    "CRLF and quotes": (
        b'"site","note","count"\r\n"A","x, ""y""",5\r\n"B","",6\r\n',
        [["A", 'x, "y"', "5"], ["B", "", "6"]],
    ),
    "a byte order mark": (b"\xef\xbb\xbfsite,note,count\nA,x,5\n", [["A", "x", "5"]]),
    "a byte order mark before a quote": (
        b'\xef\xbb\xbf"site","note","count"\n"A","x",5\n', [["A", "x", "5"]],
    ),
    "empty cells at the end of a row": (
        b"site,note,count\nA,,\nB,z,\n,,\n", [["A", "", ""], ["B", "z", ""], ["", "", ""]],
    ),
    "no line end on the last line": (b"site,note,count\nA,x,5\nB,z,6", [["A", "x", "5"], ["B", "z", "6"]]),
    "empty lines": (b"\nsite,note,count\n\nA,x,5\n  \nB,z,6\n\n\n", [["A", "x", "5"], ["B", "z", "6"]]),
    "old Mac line ends": (b"site,note,count\rA,x,5\rB,z,6\r", [["A", "x", "5"], ["B", "z", "6"]]),
    "a quote in a value with no quotes": (
        b'site,note,count\nA,5" pipe,5\nB,say "z",6\n', [["A", '5" pipe', "5"], ["B", 'say "z"', "6"]],
    ),
    "spaces beside quotes": (
        b'site, "note" ,count\nA, "x, y" ,5\n "B" ,z,6\n', [["A", "x, y", "5"], ["B", "z", "6"]],
    ),
    "quotes that are written twice": (
        b'site,note,count\nA,"""x""",5\nB,"",6\nC,"""",7\n',
        [["A", '"x"', "5"], ["B", "", "6"], ["C", '"', "7"]],
    ),
    "text that is not ASCII": (
        "site,note,count\nRivière,“x”,5\n".encode("utf-8"), [["Rivière", "“x”", "5"]],
    ),
}


@pytest.mark.parametrize("suffix", ["", ".gz"])
@pytest.mark.parametrize("kind", GOOD)
def test_a_good_file_is_read_with_no_stop_and_no_warning(package, kind, suffix):
    data, rows = GOOD[kind]
    packed_as(package, suffix, data)
    assert rows_of(package) == rows


def test_the_example_data_of_the_package_is_read_with_no_warning(tmp_path):
    frames = {}
    for name in ("dataset.csv", "tables.csv", "column_dictionary.csv", "codes.csv",
                 "nuseds-fraser-coho-sample.csv"):
        frames[name], said = call(read_sdp_csv, DATA / name)
        assert not isinstance(frames[name], Exception) and said == [], (name, frames[name], said)
    root = tmp_path / "example"
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        ms.write_salmon_datapackage(
            resources={"nuseds_fraser_coho": frames["nuseds-fraser-coho-sample.csv"]},
            dataset_meta=frames["dataset.csv"], table_meta=frames["tables.csv"],
            dict_df=frames["column_dictionary.csv"], codes=frames["codes.csv"],
            path=str(root), overwrite=True,
        )
    answer, said = call(ms.read_salmon_datapackage, str(root))
    assert len(answer["resources"]["nuseds_fraser_coho"]) == 30 and said == []
    # The same package with each CSV file packed, and with CRLF line ends and a mark.
    for path in sorted((root / "data").glob("*.csv")):
        path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes().replace(b"\n", b"\r\n"))
    again, said = call(ms.read_salmon_datapackage, str(root))
    assert said == []
    assert again["resources"]["nuseds_fraser_coho"].equals(answer["resources"]["nuseds_fraser_coho"])


def test_each_package_of_the_conformance_set_is_read_with_no_new_stop_and_no_warning(tmp_path):
    conformance = json.loads((CONFORMANCE / "sdp-conformance.json").read_text(encoding="utf-8"))
    cases = [None] + conformance["cases"]
    for case in cases:
        files = dict(conformance["good"]["files"])
        if case is not None:
            files.update(case["changed_files"])
        root = tmp_path / (case["id"] if case else "good")
        for relative, lines in files.items():
            if lines is not None:
                (root / relative).parent.mkdir(parents=True, exist_ok=True)
                (root / relative).write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
        answer, said = call(ms.read_salmon_datapackage, str(root))
        # The set has packages that validation refuses. None has a CSV file that is damaged.
        assert not isinstance(answer, (pd.errors.ParserError, pd.errors.EmptyDataError)), (root, answer)
        damaged = [one for one in said if "cells than the header" in one]
        assert damaged == [], (root, damaged)
