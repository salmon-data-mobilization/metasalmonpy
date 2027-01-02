"""A read and a rewrite of a package keep its rows, or stop or warn and say why.

The metasalmonpy half of metasalmon's ``test-package-row-safety.R``. Each test here is one
way that rows, or a part of a value, were lost in silence in 0.6.3, or a stop that named no
file (hub items B-539, B-541, B-544, B-547, B-650 and B-673).
"""

import copy
import csv
import datetime as dt
import gzip
import json
import pickle
import shutil
import warnings
from pathlib import Path

import pytest

pd = pytest.importorskip("pandas")
import numpy as np

import metasalmonpy as ms
from metasalmonpy.eml import _read_raw_csv_tokens
from metasalmonpy.metadata import read_sdp_csv
from metasalmonpy.package_io import _one_column_rows, _one_line_per_row, _read_resource_csv
from test_sdp_methods_migration import add_legacy_descriptor_state, make_migration_test_sdp

TABLES = "metadata/tables.csv"


def call(function, *args, **kwargs):
    """The answer or the error of a call, and the text of its warnings."""
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        try:
            answer = function(*args, **kwargs)
        except Exception as error:  # noqa: BLE001 - the tests look at it
            answer = error
    return answer, [str(one.message) for one in caught]


def create(root: Path, tables: dict):
    answer, said = call(ms.create_sdp, tables, path=str(root), dataset_id="d", seed_semantics=False)
    assert not isinstance(answer, Exception), answer
    return said


def read(root: Path):
    return call(ms.read_salmon_datapackage, str(root))


def rewrite(package: dict, root: Path, prune: bool = False, **changed):
    parts = {**package, **changed}
    return call(
        ms.write_salmon_datapackage, parts["resources"], parts["dataset"], parts["tables"],
        parts["dictionary"], codes=parts["codes"], path=str(root), overwrite=True,
        prune=prune,
    )


def edit(root: Path, relative: str, change) -> None:
    frame = change(read_sdp_csv(root / relative))
    frame.to_csv(root / relative, index=False, lineterminator="\n")


def files(root: Path) -> dict:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*")) if path.is_file()
    }


@pytest.fixture
def two_tables(tmp_path) -> Path:
    """A package of the tables ``a`` and ``b``, with one row each."""
    root = tmp_path / "package"
    create(root, {"a": pd.DataFrame({"n": [1]}), "b": pd.DataFrame({"n": [2]})})
    return root


# --- one table_id in two rows (B-539) -------------------------------------------------

BACKUP_FIRST = (
    "metasalmon or metasalmonpy 0.6.3, or an earlier release, can leave equal rows like "
    "these after it lost a data file, so compare the package with a backup before you "
    "delete a row."
)
LOST_A_FILE = "left a package like this after they lost a data file"


def test_two_rows_with_one_table_id_do_not_lose_a_file(two_tables):
    def copied(rows):
        rows.loc[1, "table_id"] = "a"  # A copied row whose id was not changed.
        return rows

    edit(two_tables, TABLES, copied)
    before = files(two_tables)

    # The reader returns what it did, and now says what the resource holds.
    package, said = read(two_tables)
    assert len(said) == 1
    assert said[0].startswith("metadata/tables.csv has 2 rows with the table_id 'a'")
    assert "holds the rows of data/b.csv, and not those of data/a.csv." in said[0]
    assert list(package["resources"]) == ["a"]
    assert package["resources"]["a"]["n"].tolist() == [2]

    # The rewrite put the rows of data/b.csv in data/a.csv, and removed data/b.csv.
    error, _ = rewrite(package, two_tables)
    assert isinstance(error, ValueError)
    assert "table_meta has 2 rows with the table_id 'a'" in str(error)
    assert "the data of one row would be lost" in str(error)
    assert "data/a.csv and data/b.csv" in str(error)
    assert str(error).endswith("No file was changed.")
    assert files(two_tables) == before

    # A new folder is not made either.
    new = two_tables.parent / "new"
    assert isinstance(rewrite(package, new)[0], ValueError) and not new.exists()

    # Validation still refuses with its own message, and the warning comes once.
    error, said = call(ms.validate_salmon_datapackage, two_tables)
    assert isinstance(error, ValueError) and "table_id" in str(error)
    assert sum("rows with the table_id" in one for one in said) == 1


def test_ids_that_differ_only_by_a_space_are_one_id_to_the_writer(two_tables):
    package, _ = read(two_tables)
    before = files(two_tables)
    tables = package["tables"].assign(table_id=["a", "a "])
    error, _ = rewrite(package, two_tables, tables=tables)
    assert "2 rows with the table_id 'a'" in str(error)
    # The same with data for both, and with the data for the second row only.
    for resources in ({"a": pd.DataFrame({"n": [1]}), "a ": pd.DataFrame({"n": [2]})},
                      {"a ": pd.DataFrame({"n": [2]})}):
        error, _ = rewrite(package, two_tables, tables=tables, resources=resources)
        assert "2 rows with the table_id 'a'" in str(error)

    # The text that the writer puts in a blank description has the id in it, with and
    # without the space, and that is no difference between the rows.
    copies = package["tables"].iloc[[0, 0, 1]].assign(table_id=["a", "a ", "b"])
    copies["description"] = [None, None, "b"]
    error, _ = rewrite(package, two_tables, tables=copies)
    assert "so they are copies of one row" in str(error)

    # Numbers are one id where the file has one text for them.
    numbers = package["tables"].assign(table_id=[1, 1])
    error, _ = rewrite(
        package, two_tables, tables=numbers, resources={1: pd.DataFrame({"n": [1]})}
    )
    assert "2 rows with the table_id '1'" in str(error)
    assert files(two_tables) == before


def test_the_writer_says_what_rows_with_one_table_id_are_to_each_other(two_tables):
    package, _ = read(two_tables)
    (two_tables / "a.csv").write_text("n\n9\n")
    before = files(two_tables)

    def stopped(names, change=lambda rows: rows) -> str:
        rows = package["tables"].iloc[[0] * len(names) + [1]].reset_index(drop=True)
        rows["file_name"] = [*names, "data/b.csv"]
        error, _ = rewrite(package, two_tables, tables=change(rows))
        assert isinstance(error, ValueError)
        assert f"{len(names)} rows with the table_id 'a'" in str(error)
        assert str(error).endswith("No file was changed.")
        assert files(two_tables) == before
        return str(error)

    # Two files: the data of one of them would be lost. Two names that the writer would
    # put at one place in data/ are two files all the same.
    for other in ("data/other.csv", "a.csv", "exports/a.csv"):
        said = stopped(["data/a.csv", other])
        assert "so the data of one row would be lost" in said
        assert f"these rows: data/a.csv and {other}." in said
        assert "Give each row its own table_id" in said and "copies" not in said
    # Three rows, two files: each file is named once.
    said = stopped(["data/a.csv", "./data/a.csv", "data/other.csv"])
    assert "these rows: data/a.csv and data/other.csv." in said

    # One file, and rows that are equal in every other column: copies.
    for names in (["data/a.csv", "data/a.csv"], ["data/a.csv", "./data/a.csv"],
                  ["data/a.csv", "data//a.csv", "data/a.csv"], ["data/a.csv", "data\\a.csv"]):
        said = stopped(names)
        assert ("These rows all name one file, data/a.csv, and they are equal in every other "
                "column, so they are copies of one row.") in said
        assert BACKUP_FIRST + " Keep one of these rows, and delete the rest." in said
        assert "would be lost" not in said and LOST_A_FILE not in said
    # A missing value and an empty text are one empty cell in the file.
    assert "copies of one row" in stopped(
        ["data/a.csv"] * 2, lambda rows: rows.assign(primary_key=[None, "", ""])
    )

    # One file, and rows that differ: two tables, and no row to delete.
    said = stopped(["data/a.csv"] * 2, lambda rows: rows.assign(
        table_label=["A", "Sites", "B"], description=["x", "One row for each site.", "y"]
    ))
    assert "they differ in table_label and description, so they are not copies" in said
    assert LOST_A_FILE in said
    assert "Compare the package with a backup before you delete a row." in said
    assert "keep one row for data/a.csv, and give each other table a table_id" in said
    assert "delete the rest" not in said and "would be lost" not in said

    # The rows are compared as they are given, as the reader compares them, and not with
    # the text that the writer puts in a blank description.
    assert package["tables"]["description"][0].startswith("MISSING DESCRIPTION: ")
    said = stopped(["data/a.csv"] * 2, lambda rows: rows.assign(
        description=[None, *rows["description"][1:]]
    ))
    assert "they differ in description, so they are not copies" in said

    # One file and a row with none: no file can be lost, and the rows are no copies.
    for blank in (None, float("nan"), "", "  "):
        said = stopped(["data/a.csv", blank])
        assert "data/a.csv and (no file_name)." in said
        assert "Give each row its own table_id" in said
        assert not any(text in said for text in ("would be lost", "copies", "0.6.3"))


def test_the_reader_says_what_a_repeated_id_holds_in_each_case(two_tables):
    (two_tables / "a.csv").write_text("n\n9\n")
    as_made = (two_tables / TABLES).read_bytes()

    def warned(names, copy=True):
        (two_tables / TABLES).write_bytes(as_made)
        edit(two_tables, TABLES, lambda rows: (
            rows.iloc[[0] * len(names)] if copy else rows
        ).assign(table_id="a", file_name=names))
        package, said = read(two_tables)
        assert list(package["resources"]) == ["a"]
        return said, package["resources"]["a"]["n"].tolist()

    # Copies. Two spellings of one path are one file, as they are to the writer.
    for names in (["data/a.csv", "data/a.csv"], ["./data/a.csv", "data/a.csv"]):
        said, _ = warned(names)
        assert len(said) == 1
        assert "holds the rows of data/a.csv. All of these rows name that file" in said[0]
        assert BACKUP_FIRST + " Keep one of them in metadata/tables.csv" in said[0]
        assert "not those of" not in said[0] and LOST_A_FILE not in said[0]
    # The rows of two tables, as 0.6.3 left them after it lost a data file.
    said, _ = warned(["data/a.csv", "data/a.csv"], copy=False)
    assert "they differ in table_label" in said[0] and LOST_A_FILE in said[0]
    assert "keep one row for data/a.csv in metadata/tables.csv" in said[0]
    assert "delete the rest" not in said[0]
    # Two files that are both there, with names that the writer would put at one place.
    said, values = warned(["data/a.csv", "a.csv"])
    assert values == [9] and len(said) == 1
    assert "holds the rows of a.csv, and not those of data/a.csv." in said[0]
    assert "Give each row its own table_id in metadata/tables.csv" in said[0]
    # Three rows, two files: the file that is left out is named once.
    said, _ = warned(["data/a.csv", "./data/a.csv", "data/b.csv"])
    assert "holds the rows of data/b.csv, and not those of data/a.csv." in said[0]
    # One row with no file, and one whose file is not there.
    said, _ = warned(["data/b.csv", ""])
    assert len(said) == 1 and "holds the rows of data/b.csv. Give each row" in said[0]
    said, _ = warned(["data/b.csv", "data/none.csv"])
    assert len(said) == 2 and "not found, skipping" in said[0]
    assert "holds the rows of data/b.csv. Give each row" in said[1]

    # Two ids that are repeated give two warnings, and a package with none gives none.
    (two_tables / TABLES).write_bytes(as_made)
    assert read(two_tables)[1] == []
    edit(two_tables, TABLES, lambda rows: rows.iloc[[0, 0, 1, 1]])
    said = read(two_tables)[1]
    assert ["'a'" in said[0], "'b'" in said[1], len(said)] == [True, True, 2]


def test_a_repeated_name_in_a_descriptor_is_named_there(two_tables):
    descriptor = json.loads((two_tables / "datapackage.json").read_text(encoding="utf-8"))
    for resource in descriptor["resources"]:
        if resource["name"] == "b":
            resource["name"] = "a"
    (two_tables / "datapackage.json").write_text(json.dumps(descriptor), encoding="utf-8")
    for path in (two_tables / "metadata").glob("*.csv"):
        path.unlink()
    package, said = read(two_tables)
    assert package["resources"]["a"]["n"].tolist() == [2]
    assert len(said) == 1 and said[0].startswith("datapackage.json has 2 rows with the table_id 'a'")


def test_a_repeated_id_that_the_call_has_no_data_for_is_written_as_before(tmp_path):
    root = tmp_path / "package"
    create(root, {name: pd.DataFrame({"n": [1]}) for name in "abc"})
    edit(root, TABLES, lambda rows: rows.assign(table_id=["a", "a", "c"]))
    package, _ = read(root)
    before = files(root)
    answer, _ = rewrite(package, root, resources={"c": pd.DataFrame({"n": [30]})})
    assert answer == root
    after = files(root)
    assert after["data/c.csv"] == b"n\n30\n"
    for name in ("data/a.csv", "data/b.csv", TABLES):
        assert after[name] == before[name]


# --- a file with one column (B-541) ---------------------------------------------------


def test_a_data_file_with_one_column_keeps_its_blank_rows(tmp_path):
    root = tmp_path / "package"
    create(root, {
        "text": pd.DataFrame({"site": ["A", "B"]}),
        "number": pd.DataFrame({"count": [1.5, 3.0]}),
        "nothing": pd.DataFrame({"note": ["x"]}),
        "no_rows": pd.DataFrame({"note": ["x"]}),
    })
    # The bytes that metasalmon writes for these tables.
    written = {"text": "site\nA\n\nB\n\nC\n\n", "number": "count\n1.5\n\n3\n\n",
               "nothing": "note\n\n\n\n", "no_rows": "note\n"}
    for name, text in written.items():
        (root / f"data/{name}.csv").write_bytes(text.encode())
    package, said = read(root)
    assert said == []
    held = package["resources"]
    assert held["text"]["site"].tolist() == ["A", "", "B", "", "C", ""]
    assert held["number"]["count"].isna().tolist() == [False, True, False, True]
    assert held["number"]["count"].dtype == "float64"
    assert held["nothing"]["note"].tolist() == ["", "", ""]
    assert len(held["no_rows"]) == 0

    # A rewrite, and another read, keep the rows.
    assert rewrite(package, root)[0] == root
    again = read(root)[0]["resources"]
    for name, frame in held.items():
        pd.testing.assert_frame_equal(again[name], frame)


@pytest.mark.parametrize(("data", "name", "values"), [
    # A blank line above the header is no row, and the header stays the header.
    (b"\n\nsite\nA\n\nB\n", "site", ["A", "", "B"]),
    (b"  \nsite\nA\n", "site", ["A"]),
    # A value with the text of the header is a value.
    (b"site\nsite\n\nsite\n", "site", ["site", "", "site"]),
    # A header in quotes, with a comma or a line break in it.
    (b'"site, name"\nA\n\nB\n', "site, name", ["A", "", "B"]),
    (b'"site\nname"\nA\n\nB\n', "site\nname", ["A", "", "B"]),
    # A byte-order mark, and the line ends of Windows and of old Macs.
    (b"\xef\xbb\xbfsite\nA\n\nB\n", "site", ["A", "", "B"]),
    (b"site\r\nA\r\n\r\nB\r\n\r\n", "site", ["A", "", "B", ""]),
    (b"site\rA\r\rB\r", "site", ["A", "", "B"]),
    # Spaces around a value are trimmed as before, and a line of spaces is a row.
    (b" site \n A \n   \nB\n", "site", ["A", "", "B"]),
    # A value in quotes that holds an empty line is one value.
    (b'site\n"A\n\nA2"\n\nB\n', "site", ["A\n\nA2", "", "B"]),
    (b'site\n"A\n\nA2"\nB\n', "site", ["A\n\nA2", "B"]),
    (b'site\n"\n"\n\nB\n', "site", ["\n", "", "B"]),
    # An empty line at the end is a row, and the line end of the last row is none.
    (b"site\nA\n", "site", ["A"]),
    (b"site\nA", "site", ["A"]),
    (b"site\nA\n\n", "site", ["A", ""]),
    (b"site\nA\n\nB", "site", ["A", "", "B"]),
    # A missing value as metasalmonpy writes it, alone and beside an empty line.
    (b'site\n""\nB\n', "site", ["", "B"]),
    (b'site\n""\n\nB\n', "site", ["", "", "B"]),
    # A header only.
    (b"site\n", "site", []),
    (b"site", "site", []),
    # A header that is blank has no place that the reader can know: as before.
    (b'""\nA\n\nB\n', "Unnamed: 0", ["A", "B"]),
    (b'""\nA\n\n\nB\n', "Unnamed: 0", ["A", "B"]),
    # Rows with a comma at the end: the value stays, and so does the empty line (B-650).
    (b"a\n1,\n\n3,\n", "a", ["1", "", "3"]),
    (b"a\n1\n\n3,,\n", "a", ["1", "", "3"]),
])
def test_a_file_with_one_column_has_one_row_for_each_line(tmp_path, data, name, values):
    path = tmp_path / "x.csv"
    path.write_bytes(data)
    frame = _read_resource_csv(path, None)
    assert list(frame.columns) == [name]
    assert frame[name].tolist() == values


def test_a_file_with_more_columns_or_no_text_is_read_as_before(tmp_path):
    path = tmp_path / "x.csv"
    path.write_bytes(b"a,b\n1,2\n\n3,4\n\n")
    assert _read_resource_csv(path, None).values.tolist() == [["1", "2"], ["3", "4"]]
    for data in (b"", b"\n\n"):
        path.write_bytes(data)
        assert _read_resource_csv(path, None).shape == (0, 0)


def test_a_file_with_one_column_and_no_empty_line_is_read_once(tmp_path, monkeypatch):
    path = tmp_path / "x.csv"

    def one_line_per_row(data, rows):
        path.write_bytes(data)
        return _one_line_per_row(path, rows)

    for data, rows in ((b"site\nA\nB\n", 2), (b"site\r\nA\r\nB\r\n", 2), (b"site\n", 0)):
        assert one_line_per_row(data, rows)
        first = read_sdp_csv(path)
        with monkeypatch.context() as patched:
            patched.setattr("metasalmonpy.package_io.read_sdp_csv", None)
            assert _one_column_rows(first, path) is first
    # An empty line, or a file whose bytes leave a doubt.
    for data, rows in ((b"site\nA\n\nB\n", 2), (b"\nsite\nA\nB\n", 2), (b"site\nA\n\nB", 2),
                       (b"site\rA\rB\r", 2), (b"site\nA\rB\n\n", 2), (b'site\n"A\nA2"\n', 1),
                       (b"", 0)):
        assert not one_line_per_row(data, rows)

    # pandas unpacks a file by its name, and its bytes are not its lines.
    import gzip

    packed = tmp_path / "x.csv.gz"
    packed.write_bytes(gzip.compress(b"site\nA\n\nB\n"))
    assert not _one_line_per_row(packed, 2)
    assert _read_resource_csv(packed, None)["site"].tolist() == ["A", "", "B"]


@pytest.mark.parametrize("data", [
    b"site\nA\n\nB\n\n", b"\n\nsite\nA\n\nB\n", b"note\n\n\n", b"site\nA\n", b"site\n",
    b'site\n""\n\nB\n', b"a,b\n1,2\n\n3,4\n\n", b"\xef\xbb\xbfsite\r\nA\r\n\r\n",
])
def test_the_eml_export_counts_the_same_rows(tmp_path, data):
    # It compares the raw text with the rows of the package, and stops where the two
    # do not have the same number of rows.
    path = tmp_path / "x.csv"
    path.write_bytes(data)
    raw, parsed = _read_raw_csv_tokens(str(path), "t"), _read_resource_csv(path, None)
    assert list(raw.columns) == list(parsed.columns)
    assert raw.values.tolist() == parsed.values.tolist()


# --- text that is not UTF-8 (B-544) ---------------------------------------------------


def as_windows_1252(path: Path) -> None:
    """The file as Excel saves it with the file type "CSV (Comma delimited)"."""
    path.write_bytes(path.read_text(encoding="utf-8").encode("cp1252"))


def refused(function, *args, **kwargs) -> str:
    error, said = call(function, *args, **kwargs)
    assert isinstance(error, ms.InvalidUTF8Error), repr(error)
    # What a caller of 0.6.3 could catch, except the class of the codec itself.
    assert isinstance(error, ValueError) and isinstance(error, UnicodeError)
    assert said == []
    return str(error)


@pytest.mark.parametrize(("name", "field"), [
    ("dataset.csv", "title"), ("tables.csv", "description"),
    ("column_dictionary.csv", "column_label"), ("codes.csv", "code_label"),
])
def test_a_metadata_csv_that_is_not_utf_8_is_named_with_the_cell(tmp_path, name, field):
    root = tmp_path / "package"
    create(root, {"a": pd.DataFrame({"n": [1.0], "kind": pd.Categorical(["wild"])})})
    path = root / "metadata" / name
    edit(root, f"metadata/{name}", lambda rows: rows.assign(
        **{field: ["Rivière aux saumons", *rows[field][1:]]}
    ))
    as_windows_1252(path)
    before = files(root)
    calls = [(ms.read_salmon_datapackage, str(root)), (ms.validate_salmon_datapackage, str(root)),
             (ms.review_metadata, str(root))]
    for function, *args in calls:
        said = refused(function, *args)
        assert said.startswith(f"{path} has text that is not valid UTF-8")
        assert f"Column {field}, row 1 below the header, has 'Rivi<e8>re aux saumons'." in said
        assert "Save the file as UTF-8" in said and "CSV UTF-8 (Comma delimited)" in said
    assert files(root) == before


def test_a_data_file_that_is_not_utf_8_is_named_with_the_cell(two_tables):
    path = two_tables / "data" / "b.csv"
    for data, place in (
        ("n,site\n1,A\n\n2,Rivière\n", "Column site, row 2 below the header, has 'Rivi<e8>re'."),
        ("site\nA\nRivière\n", "Column site, row 2 below the header, has 'Rivi<e8>re'."),
        ("n,année\n1,2\n", "The name of column 2 is 'ann<e9>e'."),
        ("n,année\n1,é\n", "The name of column 2 is 'ann<e9>e'."),
        ("n\n1,2,é\n", "Column 3, row 1 below the header, has '<e9>'."),
        ('n,"a\nb"\n1,"x\né"\n', "Column a\\nb, row 1 below the header, has 'x\\n<e9>'."),
        # A line of only spaces or tabs is no row, above the header and below it.
        ("  \nn,site\n1,A\n \t \n2,Rivière\n",
         "Column site, row 2 below the header, has 'Rivi<e8>re'."),
        # In a file with one column it is a row (B-541).
        ("\nsite\nA\n\n  \nRivière\n",
         "Column site, row 4 below the header, has 'Rivi<e8>re'."),
        # The part of a long text that has the byte.
        ("n\n" + "x" * 300 + "é" + "y" * 300 + "\n",
         f"Column n, row 1 below the header, has '{'x' * 40}<e9>{'y' * 39}'."),
    ):
        path.write_bytes(data.encode("cp1252"))
        said = refused(ms.read_salmon_datapackage, str(two_tables))
        assert said.startswith(f"{path} has text that is not valid UTF-8")
        assert place in said and "Save the file as UTF-8" in said
    # A file whose cells cannot be told apart is named too.
    path.write_bytes("n,site\n1,é".encode("utf-16"))
    assert str(path) in refused(ms.read_salmon_datapackage, str(two_tables))
    packed = two_tables / "data" / "b.csv.gz"
    import gzip

    packed.write_bytes(gzip.compress("n\né\n".encode("cp1252")))
    edit(two_tables, TABLES, lambda rows: rows.assign(file_name=["data/a.csv", "data/b.csv.gz"]))
    said = refused(ms.read_salmon_datapackage, str(two_tables))
    assert str(packed) in said and "below the header" not in said


def _descriptor_only(root: Path) -> Path:
    path = root / "datapackage.json"
    descriptor = json.loads(path.read_text(encoding="utf-8"))
    descriptor["title"] = "Rivière"
    path.write_bytes(json.dumps(descriptor, indent=2, ensure_ascii=False).encode("cp1252"))
    return path


def test_a_descriptor_that_is_not_utf_8_is_named(two_tables, tmp_path):
    path = _descriptor_only(two_tables)
    # A function that writes the descriptor again stops on it.
    before = files(two_tables)
    said = refused(ms.set_sdp_dataset, two_tables, description="New", quiet=True)
    assert str(path) in said and "Save the file as UTF-8" in said and "Excel" not in said
    assert files(two_tables) == before
    # A rewrite makes it from the metadata, as before.
    package, _ = read(two_tables)
    assert rewrite(package, two_tables)[0] == two_tables
    json.loads(path.read_text(encoding="utf-8"))

    # With no metadata CSVs it is what the reader reads.
    path = _descriptor_only(two_tables)
    for one in (two_tables / "metadata").glob("*.csv"):
        one.unlink()
    for function in (ms.read_salmon_datapackage, ms.validate_salmon_datapackage):
        said = refused(function, str(two_tables))
        assert said.startswith(f"{path} has text that is not valid UTF-8")
        assert "Line 5 has " in said and "Rivi<e8>re" in said

    # A migration keeps its own class of error, with this text.
    old = make_migration_test_sdp(tmp_path / "old")
    add_legacy_descriptor_state(old)
    path = _descriptor_only(old)
    error, _ = call(ms.migrate_sdp_methods, str(old))
    assert type(error).__name__ == "SdpExtensionError"
    assert "Could not parse datapackage.json: " in str(error)
    assert "Save the file as UTF-8" in str(error)


SUGGESTION = {
    "dataset_id": "d", "table_id": "a", "column_name": "n", "code_value": "",
    "target_sdp_file": "column_dictionary.csv", "target_sdp_field": "term_iri",
    "target_row_key": "d/a/n", "label": "A term", "iri": "https://example.org/t",
    "decision": "rejected", "decision_reason": "none of these fits",
}


def _with_suggestions(root: Path, **cells) -> Path:
    path = root / "semantic_suggestions.csv"
    rows = [{**SUGGESTION, **cells}, {**SUGGESTION, "column_name": "elsewhere"}]
    pd.DataFrame(rows).to_csv(path, index=False, lineterminator="\n")
    as_windows_1252(path)
    return path


@pytest.fixture
def with_a_gap(two_tables) -> Path:
    edit(two_tables, "metadata/column_dictionary.csv", lambda rows: rows.assign(
        column_role="measurement", term_iri=""
    ))
    return two_tables


@pytest.mark.parametrize("cells", [{}, {"label": "Rivière"}, {"iri": "https://example.org/é"},
                                   {"label": "Rivière", "decision_reason": "none of these fits"}])
def test_a_byte_in_a_label_does_not_stop_review_metadata(with_a_gap, cells):
    _with_suggestions(with_a_gap, **cells)
    review, said = call(ms.review_metadata, with_a_gap)
    assert not isinstance(review, Exception), review
    notes = review.rows.set_index(["table_id", "column_name", "field"])["note"]
    assert notes["a", "n", "term_iri"] == "you rejected every candidate here: none of these fits"
    assert not any("UTF-8" in one for one in said)


@pytest.mark.parametrize("field", ["table_id", "decision", "decision_reason"])
def test_a_byte_that_review_metadata_needs_stops_it_and_is_named(with_a_gap, field):
    # Beside one in a label, which is not the one to name.
    path = _with_suggestions(with_a_gap, **{"label": "Rivière", field: "Rivière"})
    before = files(with_a_gap)
    said = refused(ms.review_metadata, with_a_gap)
    assert said.startswith(f"{path} has text that is not valid UTF-8")
    assert f"Column {field}, row 1 below the header, has 'Rivi<e8>re'." in said
    assert "Save the file as UTF-8" in said
    # The functions that take every column of the file name it too.
    for function in (ms.semantic_suggestions, ms.review_semantics):
        assert str(path) in refused(function, with_a_gap)
    assert files(with_a_gap) == before


def test_a_decisions_file_in_utf_16_stops_review_metadata(with_a_gap):
    # UTF-16 with a byte order mark and only ASCII text: the only bytes that are not UTF-8
    # are the mark, in the name of the first column, which review_metadata() does not
    # use. It read the file as one with no decision, and the recorded reason was not shown.
    path = _with_suggestions(with_a_gap, decision_reason="none of these fits")
    path.write_bytes(path.read_bytes().decode("ascii").encode("utf-16"))
    before = files(with_a_gap)
    said = refused(ms.review_metadata, with_a_gap)
    assert said.startswith(f"{path} has text that is not valid UTF-8")
    assert "Save the file as UTF-8" in said
    assert files(with_a_gap) == before


def test_a_prune_names_the_decisions_of_a_file_that_is_not_utf_8(with_a_gap):
    path = _with_suggestions(with_a_gap, label="Rivière")
    package, _ = read(with_a_gap)
    said = rewrite(package, with_a_gap, prune=True)[1]
    assert any("about to delete semantic_suggestions.csv, which records 2 review decisions" in one
               for one in said)
    assert not path.exists()


def test_a_prune_names_the_decisions_of_a_file_with_a_row_that_is_too_long(with_a_gap):
    # Such a file stops the usual read, which is no reason to delete it without a word.
    path = _with_suggestions(with_a_gap)
    path.write_bytes(path.read_bytes().rstrip(b"\n") + b",lost\n")
    assert str(path) in too_long(ms.semantic_suggestions, with_a_gap)
    package, _ = read(with_a_gap)
    said = rewrite(package, with_a_gap, prune=True)[1]
    assert any("about to delete semantic_suggestions.csv, which records 2 review decisions" in one
               for one in said)


def test_a_copy_of_the_error_is_the_same_error():
    error = ms.InvalidUTF8Error("x.csv", "Column a, row 1 below the header, has '<e8>'.")
    for one in (copy.copy(error), pickle.loads(pickle.dumps(error))):
        assert type(one) is ms.InvalidUTF8Error and str(one) == str(error)
    assert str(error).count("not valid UTF-8") == 1


# --- the fraction of a second (B-547) -------------------------------------------------

SECOND = pd.Timestamp("2024-05-01 10:00:10")
CUT = "Some times have a fraction of a second"


def times(*nanoseconds, unit="ns", start=SECOND):
    return pd.Series([
        pd.NaT if one is None else start + pd.Timedelta(one, "ns") for one in nanoseconds
    ]).astype(f"datetime64[{unit}]")


def made(root: Path, tables: dict):
    said = create(root, tables)
    assert not any("nanosecond" in one for one in said)
    return [one for one in said if CUT in one]


def test_one_warning_names_each_table_and_column_that_loses_a_fraction(tmp_path):
    half = 500_000_000
    said = made(tmp_path / "package", {
        "t": pd.DataFrame({"seen": times(half // 2, half + half // 2),
                           "left": times(10**9, 2 * 10**9 + half), "whole": times(0, 10**9)}),
        "u": pd.DataFrame({"day": [dt.date(2024, 5, 1)] * 2, "at": times(None, half)}),
        "v": pd.DataFrame({"at": times(0, 10**9)}),
    })
    assert len(said) == 1
    assert "Table 't': seen, left. Table 'u': at. A time" in said[0]
    assert "'v'" not in said[0]
    assert "in a column of its own, as text or as a number" in said[0]
    # The bytes are as before: the fraction is cut, and the seconds are not rounded.
    assert (tmp_path / "package/data/t.csv").read_text().splitlines()[1:] == [
        "2024-05-01T10:00:10Z,2024-05-01T10:00:11Z,2024-05-01T10:00:10Z",
        "2024-05-01T10:00:10Z,2024-05-01T10:00:12Z,2024-05-01T10:00:11Z",
    ]


UTC = dt.timezone.utc
QUARTER = dt.datetime(2024, 5, 1, 10, 0, 10, 250000)
WRITTEN = "2024-05-01T10:00:10Z"


@pytest.mark.parametrize(("column", "written", "warns"), [
    # Each unit that pandas has for a time, with and without a time zone.
    (times(250_000_000), WRITTEN, True),
    (times(250_000_000, unit="us"), WRITTEN, True),
    (times(250_000_000, unit="ms"), WRITTEN, True),
    (times(0, unit="s"), WRITTEN, False),
    (times(250_000_000).dt.tz_localize("UTC"), WRITTEN, True),
    (times(250_000_000).dt.tz_localize("Etc/GMT-2"), "2024-05-01T08:00:10Z", True),
    (times(0).dt.tz_localize("Etc/GMT-2"), "2024-05-01T08:00:10Z", False),
    # A column of objects, also where it holds other values.
    (pd.Series([QUARTER], dtype=object), WRITTEN, True),
    (pd.Series([QUARTER.replace(tzinfo=UTC)], dtype=object), WRITTEN, True),
    (pd.Series([pd.Timestamp(QUARTER)], dtype=object), WRITTEN, True),
    (pd.Series([SECOND + pd.Timedelta(1500, "ns")], dtype=object), WRITTEN, True),
    (pd.Series([QUARTER, "x", None, pd.NaT], dtype=object), WRITTEN, True),
    (pd.Series([QUARTER.replace(microsecond=0)], dtype=object), WRITTEN, False),
    # Up to a millionth above a whole second is that second.
    (times(1000), WRITTEN, False),
    (times(900), WRITTEN, False),
    (times(2000), WRITTEN, True),
    (times(500_000), WRITTEN, True),
    # Just below a whole second is written as the second before, before 1970 too.
    (times(999_999_750), WRITTEN, True),
    (times(-500_000_000, start=pd.Timestamp(0)), "1969-12-31T23:59:59Z", True),
    (pd.Series([dt.datetime(999, 6, 5, 13, 45, 30, 500000)], dtype="datetime64[us]"),
     "0999-06-05T13:45:30Z", True),
    # What pandas writes itself keeps the fraction, so nothing is lost. The number of
    # zeros after it is for pandas to choose.
    (pd.Series([np.datetime64(QUARTER)], dtype=object), "2024-05-01T10:00:10.250", False),
    (pd.Series([QUARTER], dtype="category"), "2024-05-01 10:00:10.250", False),
    (pd.Series([QUARTER.time()], dtype=object), "10:00:10.250", False),
])
def test_the_warning_comes_where_the_file_has_no_fraction(tmp_path, column, written, warns):
    said = made(tmp_path / "package", {"t": pd.DataFrame({"id": range(len(column)), "at": column})})
    first = (tmp_path / "package/data/t.csv").read_text().splitlines()[1]
    assert first.rstrip("0") == f"0,{written}".rstrip("0")
    assert len(said) == warns
    assert not warns or "Table 't': at." in said[0]


def test_a_rewrite_that_loses_the_fraction_of_a_file_warns(tmp_path):
    root = tmp_path / "package"
    create(root, {"t": pd.DataFrame({"at": times(0)})})
    path = root / "data" / "t.csv"
    path.write_text("at\n2024-05-01T10:00:10.250Z\n")
    package, said = read(root)
    assert said == [] and package["resources"]["t"]["at"].dt.microsecond.tolist() == [250000]
    _, said = rewrite(package, root)
    assert [CUT in one for one in said].count(True) == 1
    assert path.read_text() == f"at\n{WRITTEN}\n"


# --- a row with more cells than the header (B-650) ------------------------------------


def too_long(function, *args) -> str:
    """The message of the stop. Its class is the one that pandas gives a long later row."""
    error, said = call(function, *args)
    assert isinstance(error, pd.errors.ParserError) and isinstance(error, ValueError), repr(error)
    assert said == []
    return str(error)


@pytest.fixture
def two_columns(tmp_path) -> Path:
    root = tmp_path / "package"
    create(root, {
        "a": pd.DataFrame({"site": ["A", "B", "C"], "count": [5, 6, 7]}),
        "b": pd.DataFrame({"site": ["A", "B"], "note": ["x", ""]}),
    })
    return root


LEFT_OUT = "with more cells than the header. The cells with no column are blank, and they are left out."


@pytest.mark.parametrize("rows", [
    "A,5,\nB,6,\n",  # a comma at the end of each row
    "A,5,,\nB,6,,\n",
    "A,5,\nB,6\n",  # in the first row only
    "A,5,,\nB,6\n",
    "A,5\nB,6,\n",  # in a later row only
    "A,5\nB,6,,\n",
    "A,5,,\nB,6,\n",
    'A,5, \nB,6,""\n',  # a cell with only a space, and one in quotes
    "A,5,\t\nB,6,\n",
    "A,5,\nB,6,",  # no line end after the last row
    "A,5\r\nB,6,\r\n",
])
def test_empty_cells_with_no_column_are_left_out(tmp_path, rows):
    # Release 0.6.3 gave ``site`` the values 5 and 6 and ``count`` none, and said nothing.
    path = tmp_path / "x.csv"
    path.write_bytes(b"site,count\n" + rows.encode())
    frame, said = call(read_sdp_csv, path)
    # One warning says which rows have such cells (metasalmonpy issue #167).
    assert len(said) == 1 and said[0].startswith(f"{path} has ") and LEFT_OUT in said[0]
    assert list(frame.columns) == ["site", "count"]
    assert frame.values.tolist() == [["A", "5"], ["B", "6"]]
    assert isinstance(frame.index, pd.RangeIndex)


@pytest.mark.parametrize(("rows", "place"), [
    ("A,5,x\nB,6,y\n", "Row 1 below the header has 3 cells, the header has 2, and the value 'x'"),
    ("A,5,,x\nB,6,,y\n", "Row 1 below the header has 4 cells, the header has 2, and the value 'x'"),
    # The comma of a value that is not in quotes.
    ("River, east,5\n", "Row 1 below the header has 3 cells, the header has 2, and the value '5'"),
    # The first row says nothing about the later ones.
    ("A,5,\nB,6,y\n", "Row 2 below the header has 3 cells, the header has 2, and the value 'y'"),
    ("A,5\nB,6,y\nC,7\n", "Row 2 below the header has 3 cells, the header has 2, and the value 'y'"),
    ("A,5\nB,6,,y", "Row 2 below the header has 4 cells, the header has 2, and the value 'y'"),
    # An empty line is no row, and a line break in quotes begins none.
    ('"A\nB",5\n\nC,7,y\n', "Row 2 below the header has 3 cells, the header has 2, and the value 'y'"),
    # A long value is cut to its first 80 characters.
    (f"A,5,{'y' * 200}\n", f"the header has 2, and the value '{'y' * 80}'"),
])
def test_a_value_with_no_column_stops_the_read_and_is_named(tmp_path, rows, place):
    path = tmp_path / "x.csv"
    path.write_bytes(b"site,count\n" + rows.encode())
    said = too_long(read_sdp_csv, path)
    assert said.startswith(f"{path} has a row with more cells than the header")
    assert f"{place} has no column." in said


def test_a_value_with_no_column_that_is_not_utf8_is_shown_with_its_code(tmp_path):
    # A message with a surrogate escape cannot be printed.
    path = tmp_path / "x.csv"
    path.write_bytes("site,count\nA,5\nB,6, Québec\n".encode("windows-1252"))
    error, _ = call(read_sdp_csv, path, ())
    assert isinstance(error, ValueError) and "'Qu<e9>bec'" in str(error)
    assert str(error).encode("utf-8")


def test_the_second_read_of_a_file_that_is_not_utf8_moves_no_value(tmp_path):
    path = tmp_path / "x.csv"
    path.write_bytes("a,label,b\n1,Rivière,x,\n2,B,y,\n".encode("windows-1252"))
    frame, said = call(read_sdp_csv, path, ("a", "b"))
    assert len(said) == 1 and LEFT_OUT in said[0]
    assert frame.values.tolist() == [["1", "Rivi\ufffdre", "x"], ["2", "B", "y"]]


def test_a_row_that_is_too_long_is_found_where_pandas_begins_a_new_part(tmp_path):
    # pandas before 3 reads three columns in parts of 262,144 rows, and does not see that
    # the first row of a part is too long.
    path = tmp_path / "x.csv"
    path.write_text("a,b,c\n" + "1,2,3\n" * 262144 + "4,5,6,y\n" + "1,2,3\n" * 9, encoding="utf-8")
    assert "Row 262145 below the header has 4 cells" in too_long(read_sdp_csv, path)


def test_the_cells_of_a_file_with_a_very_long_value_are_looked_at(tmp_path):
    # The csv module stops at 131,072 characters by itself.
    path, polygon, limit = tmp_path / "x.csv", "1" * 131073, csv.field_size_limit()
    path.write_text(f"a,b\n1,{polygon},\n", encoding="utf-8")
    assert read_sdp_csv(path).values.tolist() == [["1", polygon]]
    path.write_text(f"a,b\n1,{polygon},y\n", encoding="utf-8")
    assert "Row 1 below the header has 3 cells" in too_long(read_sdp_csv, path)
    assert csv.field_size_limit() == limit


def test_the_columns_that_a_caller_asks_for_are_read_from_a_long_row(tmp_path):
    path = tmp_path / "x.csv"
    path.write_text("a,b\n1,2,\n", encoding="utf-8")
    assert read_sdp_csv(path, usecols=["a"]).to_dict("list") == {"a": ["1"]}


def test_a_packed_file_with_a_row_that_is_too_long_is_read_as_a_plain_file(tmp_path):
    # Until hub item B-664 its cells were not looked at, so an empty one stopped the read.
    path = tmp_path / "x.csv.gz"
    for rows in (b"A,5\nB,6\n", b"A,5,\nB,6,\n"):
        path.write_bytes(gzip.compress(b"site,count\n" + rows))
        frame, _ = call(read_sdp_csv, path)
        assert frame.values.tolist() == [["A", "5"], ["B", "6"]]
    path.write_bytes(gzip.compress(b"site,count\nA,5\nB,6,y\n"))
    said = too_long(read_sdp_csv, path)
    assert said.startswith(f"{path} has a row with more cells")
    assert "Row 2 below the header has 3 cells" in said and "the value 'y' has no column" in said


def test_another_fault_of_a_file_has_its_own_message(tmp_path):
    path = tmp_path / "x.csv"
    path.write_text('site,count\nA,5\n"B,6\n', encoding="utf-8")
    said = too_long(read_sdp_csv, path)
    assert "a double quote that does not close" in said and "more cells" not in said


@pytest.mark.parametrize("commas", [",", ",,"])
def test_a_comma_at_the_end_of_each_row_loses_no_column_of_a_package(two_columns, commas):
    before, _ = read(two_columns)
    for path in [*two_columns.glob("data/*.csv"), *two_columns.glob("metadata/*.csv")]:
        header, *rows = path.read_text(encoding="utf-8").splitlines()
        path.write_text("\n".join([header, *(row + commas for row in rows), ""]), encoding="utf-8")
    package, said = read(two_columns)
    # One warning for each file, and nothing else (metasalmonpy issue #167).
    changed = [*two_columns.glob("data/*.csv"), *two_columns.glob("metadata/*.csv")]
    assert sorted(one.split(" has ")[0] for one in said) == sorted(map(str, changed))
    assert all(LEFT_OUT in one for one in said)
    for part in ("dataset", "tables", "dictionary", "codes"):
        pd.testing.assert_frame_equal(package[part], before[part])
    assert list(package["resources"]) == list(before["resources"])

    # A rewrite, and another read, keep the values.
    assert rewrite(package, two_columns)[0] == two_columns
    for held in (package, read(two_columns)[0]):
        for name, frame in before["resources"].items():
            pd.testing.assert_frame_equal(held["resources"][name], frame)


@pytest.mark.parametrize("name", [
    "data/a.csv", "metadata/dataset.csv", TABLES, "metadata/column_dictionary.csv",
])
def test_a_package_file_with_a_value_that_has_no_column_is_named(two_columns, name):
    path = two_columns / name
    header, first, *rest = path.read_text(encoding="utf-8").splitlines()
    path.write_text("\n".join([header, first + ",lost", *rest, ""]), encoding="utf-8")
    before = files(two_columns)
    for function in (ms.read_salmon_datapackage, ms.validate_salmon_datapackage):
        said = too_long(function, str(two_columns))
        assert str(path) in said and "Row 1 below the header has" in said and "'lost'" in said
    assert files(two_columns) == before


# --- a carriage return in a cell with no quotes (B-673) -------------------------------


@pytest.mark.parametrize(("data", "rows"), [
    (b"site,note,n\nS1,x\ry,1\nS2,z,2\n", [["S1", "x\ry", "1"], ["S2", "z", "2"]]),
    (b"site,note,n\r\nS1,x\ry,1\r\nS2,z,2\r\n", [["S1", "x\ry", "1"], ["S2", "z", "2"]]),
    (b"\n\r\nsite,note,n\nS1,x\r\ry,1\n", [["S1", "x\r\ry", "1"]]),
    (b"\xef\xbb\xbfsite,note,n\nS1,x\ry,1", [["S1", "x\ry", "1"]]),
    # Beside one in quotes, beside a line break in quotes, and at the ends of a cell.
    (b'site,note,n\n"S\r1","x\ny",1\n\rS2\r,z\rz,2\n', [["S\r1", "x\ny", "1"], ["S2", "z\rz", "2"]]),
    (b"site,note,n\nS1,x\ry,1,\n", [["S1", "x\ry", "1"]]),
    # The character that hides it is one that the file does not have.
    ("site,note,n\nS1,\ue000\r\ue001,1\n".encode(), [["S1", "\ue000\r\ue001", "1"]]),
    # Carriage returns before a line feed are part of the line end.
    (b"site,note,n\r\r\nS1,x,1\r\r\n\r\r\nS2,z,2\r\r\n", [["S1", "x", "1"], ["S2", "z", "2"]]),
    # A file whose lines end with a carriage return only is read as before.
    (b'site,note,n\rS1,x,1\rS2,"z\nz",2\r', [["S1", "x", "1"], ["S2", "z\nz", "2"]]),
])
def test_a_carriage_return_in_a_cell_does_not_end_the_row(tmp_path, data, rows):
    path = tmp_path / "x.csv"
    path.write_bytes(data)
    frame, said = call(read_sdp_csv, path)
    # The row with a comma at its end gets the warning of metasalmonpy issue #167.
    assert [LEFT_OUT in one for one in said] == [True] * data.endswith(b",1,\n")
    assert list(frame.columns) == ["site", "note", "n"]
    assert frame.values.tolist() == rows


def test_a_header_with_a_carriage_return_in_quotes_does_not_end_there(tmp_path):
    path = tmp_path / "x.csv"
    path.write_bytes(b'"si\rte",note\nS1,x\ry\n')
    frame = read_sdp_csv(path)
    assert list(frame.columns) == ["si\rte", "note"] and frame.values.tolist() == [["S1", "x\ry"]]


def test_a_message_names_the_row_of_a_file_with_a_carriage_return_in_a_cell(tmp_path):
    path = tmp_path / "x.csv"
    path.write_bytes(b"site,count\nA\rB,5\nC,6,x\ry\n")
    said = too_long(read_sdp_csv, path)
    assert "Row 2 below the header has 3 cells, the header has 2, and the value 'x\\ry'" in said


def test_a_package_with_a_carriage_return_in_a_cell_keeps_its_rows(tmp_path):
    root, path = tmp_path / "package", tmp_path / "package/data/t.csv"
    create(root, {"t": pd.DataFrame({"site": ["S1", "S2"], "note": ["x y", "z"], "n": [1, 2]})})
    path.write_bytes(path.read_bytes().replace(b"x y", b"x\ry"))
    package, said = read(root)
    assert said == []
    assert package["resources"]["t"]["note"].tolist() == ["x\ry", "z"]
    assert package["resources"]["t"]["n"].tolist() == [1, 2]
    # The writer puts the cell in quotes, and the read after it gives the same table.
    assert rewrite(package, root)[0] == root
    assert b'"x\ry"' in path.read_bytes()
    pd.testing.assert_frame_equal(read(root)[0]["resources"]["t"], package["resources"]["t"])


def test_the_exact_text_of_a_data_file_has_the_same_rows(tmp_path):
    # write_eml_from_sdp() compares this with the table that was read.
    from metasalmonpy.eml import _read_raw_csv_tokens
    path = tmp_path / "x.csv"
    path.write_bytes(b"site,note\nS1,x\ry\nS2, z\n")
    assert _read_raw_csv_tokens(str(path), "t").values.tolist() == [["S1", "x\ry"], ["S2", " z"]]


@pytest.mark.parametrize("index", ["site", ["site", "note"], ["site", "note", "n\rb"]])
def test_a_carriage_return_in_a_row_name_is_the_one_of_the_file(tmp_path, index):
    path = tmp_path / "x.csv"
    path.write_bytes(b'site,note,"n\rb"\nS\r1,x\ry,1\nS2,z,2\n')
    frame = read_sdp_csv(path, index_col=index)
    expected = pd.DataFrame({"site": ["S\r1", "S2"], "note": ["x\ry", "z"], "n\rb": ["1", "2"]})
    assert frame.reset_index().values.tolist() == expected.values.tolist()
    assert list(frame.reset_index().columns) == list(expected.columns)
    for columns in (["n\rb"], lambda name: name == "n\rb"):
        assert read_sdp_csv(path, usecols=columns).to_dict("list") == {"n\rb": ["1", "2"]}


# --- a data file that the reader did not read (B-585) ---------------------------------
#
# The metasalmonpy half of metasalmon's B-542, B-588 and B-652. In each package here
# ``read_salmon_datapackage()`` does not give the rows of ``data/b.csv``, so a rewrite of
# what it gave must not delete that file, and must not write another table over it.


def no_id(rows):
    rows.loc[1, "table_id"] = ""
    return rows


def descriptor_resources(root: Path, change) -> None:
    path = root / "datapackage.json"
    descriptor = json.loads(path.read_text(encoding="utf-8"))
    descriptor["resources"] = change(descriptor["resources"])
    path.write_text(json.dumps(descriptor, indent=2), encoding="utf-8")


def without_resource_b(resources):
    return [one for one in resources if one.get("name") != "b"]


def resource_b_with_no_name(resources):
    return [{key: value for key, value in one.items() if key != "name" or value != "b"} for one in resources]


def dictionary_is_missing(root: Path, change) -> None:
    """So the reader takes the tables from ``datapackage.json``, and not from ``tables.csv``."""
    (root / "metadata" / "column_dictionary.csv").unlink()
    descriptor_resources(root, change)


def backslash(root: Path) -> None:
    tables = root / TABLES
    tables.write_bytes(tables.read_bytes().replace(b"data/b.csv", b"data\\b.csv"))


NOT_READ = {
    "a row with no table_id": lambda root: edit(root, TABLES, no_id),
    "tables.csv is not read, and its row has no table_id": lambda root: (
        edit(root, TABLES, no_id), dictionary_is_missing(root, without_resource_b),
    ),
    "tables.csv is not read, and its row has a table_id": lambda root: dictionary_is_missing(
        root, without_resource_b
    ),
    "a resource with no name": lambda root: dictionary_is_missing(root, resource_b_with_no_name),
    # As a program on Windows can write it. On Linux and macOS this names no file.
    "a file_name that the reader does not find": backslash,
}
STAYS = (
    "1 data file stays on disk, and the new tables.csv does not list it: data/b.csv. "
    "read_salmon_datapackage() does not give the rows of this file, so this call did not "
    "have them. To read it, add a row with a table_id of its own and this file_name to "
    "tables.csv, then read the package again."
)
needs_a_backslash_that_is_no_separator = pytest.mark.skipif(
    Path("data\\b.csv") == Path("data/b.csv"), reason="a backslash is a separator here"
)


def as_given(package: dict) -> dict:
    """The rows of the tables that the reader gave, and nothing of the others."""
    held = list(package["resources"])
    return {
        **package,
        "tables": package["tables"][package["tables"]["table_id"].isin(held)],
        "dictionary": package["dictionary"][package["dictionary"]["table_id"].isin(held)],
    }


@pytest.mark.parametrize(("kind", "said"), [
    ("a row with no table_id",
     "metadata/tables.csv has 1 row with a file_name and no table_id, so data/b.csv was not "
     "read. Give each of these rows a table_id in metadata/tables.csv, then read the package again."),
    ("a resource with no name",
     "datapackage.json has 1 resource with a path and no name, so data/b.csv was not read. "
     "Give each of these resources a name in datapackage.json, then read the package again."),
])
def test_the_reader_names_a_file_that_it_does_not_read_for_want_of_an_id(two_tables, kind, said):
    NOT_READ[kind](two_tables)
    package, warned = read(two_tables)
    assert list(package["resources"]) == ["a"]
    assert warned == [said]


def test_the_reader_names_each_file_with_no_table_id_in_one_warning(two_tables):
    edit(two_tables, TABLES, lambda rows: rows.assign(table_id=["", ""]))
    package, warned = read(two_tables)
    assert package["resources"] == {}
    assert warned == [
        "metadata/tables.csv has 2 rows with a file_name and no table_id, so data/a.csv and "
        "data/b.csv were not read. Give each of these rows a table_id in metadata/tables.csv, "
        "then read the package again."
    ]
    # A row with no table_id and no file_name, such as a spreadsheet leaves, names no file.
    edit(two_tables, TABLES, lambda rows: rows.assign(table_id=["a", ""], file_name=["data/a.csv", ""]))
    assert read(two_tables)[1] == []


@pytest.mark.parametrize("kind", NOT_READ)
@pytest.mark.parametrize("given", ["what was read", "the rows of the tables that were read", "create_sdp()"])
def test_a_rewrite_keeps_a_file_that_the_reader_did_not_read(two_tables, kind, given):
    if kind == "a file_name that the reader does not find" and Path("data\\b.csv") == Path("data/b.csv"):
        pytest.skip("a backslash is a separator here")
    NOT_READ[kind](two_tables)
    package, _ = read(two_tables)
    assert list(package["resources"]) == ["a"]
    before = files(two_tables)["data/b.csv"]
    if given == "create_sdp()":
        answer, said = call(
            ms.create_sdp, {"a": pd.DataFrame({"n": [1]})}, path=str(two_tables), dataset_id="d",
            seed_semantics=False, overwrite=True,
        )
    else:
        answer, said = rewrite(package if given == "what was read" else as_given(package), two_tables)
    assert not isinstance(answer, Exception), answer
    # Release 0.6.4 removed the file as one that tables.csv no longer declared.
    assert files(two_tables)["data/b.csv"] == before
    assert not any("Removed data resource" in one for one in said)
    # A row that is still in table_meta keeps its file, as before, and then the new
    # tables.csv lists the file, so nothing is said.
    listed = "b.csv" in (two_tables / TABLES).read_text(encoding="utf-8")
    assert [one for one in said if "on disk" in one] == ([] if listed else [STAYS])
    assert listed == (given == "what was read" and kind in (
        "a row with no table_id", "a resource with no name", "a file_name that the reader does not find",
    ))


PRUNE_STOPS = {
    "a row with no table_id": (
        "prune=True would delete 1 data file that tables.csv on disk lists in a row with no "
        "table_id: data/b.csv. read_salmon_datapackage() does not read such a file, so this "
        "call does not have its rows. To keep the rows, give the row a table_id in tables.csv, "
        "then read the package again. If you do not want the rows, delete the row from "
        "tables.csv, or delete the file. No file was changed."
    ),
    "tables.csv is not read, and its row has no table_id": (
        "prune=True would delete 1 data file that tables.csv on disk lists in a row with no "
        "table_id: data/b.csv. read_salmon_datapackage() takes the tables of this package "
        "from datapackage.json, because a metadata CSV is missing. So it does not read "
        "tables.csv, and this call does not have the rows of such a file. To keep the rows, "
        "list the file in datapackage.json as a resource with a name, then read the package "
        "again. If you do not want the rows, delete the row from tables.csv, or delete the "
        "file. No file was changed."
    ),
    "a resource with no name": (
        "prune=True would delete 1 data file that datapackage.json lists in a resource with no "
        "name: data/b.csv. read_salmon_datapackage() does not read such a file, so this call "
        "does not have its rows. To keep the rows, give the resource a name in "
        "datapackage.json, then read the package again. If you do not want the rows, delete "
        "the resource from datapackage.json, or delete the file. No file was changed."
    ),
    "a file_name that the reader does not find": (
        "prune=True would delete 1 data file that tables.csv on disk lists with a file_name "
        "at which read_salmon_datapackage() finds no file: data/b.csv. So this call does not "
        "have its rows. To keep the rows, write the file_name in tables.csv as the path of "
        "the file, with a slash after each folder, then read the package again. If you do not "
        "want the rows, delete the row from tables.csv, or delete the file. No file was changed."
    ),
}


@pytest.mark.parametrize("kind", PRUNE_STOPS)
def test_prune_stops_before_it_deletes_a_file_that_the_reader_did_not_read(two_tables, kind):
    if kind == "a file_name that the reader does not find" and Path("data\\b.csv") == Path("data/b.csv"):
        pytest.skip("a backslash is a separator here")
    NOT_READ[kind](two_tables)
    package, _ = read(two_tables)
    assert list(package["resources"]) == ["a"]
    before = files(two_tables)

    # The rewrite of what was read reported success, and data/b.csv was gone.
    for parts in (package, as_given(package)):
        error, _ = rewrite(parts, two_tables, prune=True)
        assert isinstance(error, ValueError) and str(error) == PRUNE_STOPS[kind]
        assert files(two_tables) == before
    # create_sdp() writes with the same code.
    error, _ = call(
        ms.create_sdp, {"a": pd.DataFrame({"n": [1]})}, path=str(two_tables), dataset_id="d",
        seed_semantics=False, overwrite=True, prune=True,
    )
    assert isinstance(error, ValueError) and str(error) == PRUNE_STOPS[kind]
    assert files(two_tables) == before

    # A call that writes the file itself, at a path that the caller gave, has its rows.
    in_place = two_tables.parent / "in-place"
    shutil.copytree(two_tables, in_place)
    own = as_given(package)
    row = own["tables"].assign(table_id="b", file_name="data/b.csv")
    columns = own["dictionary"].assign(table_id="b")
    answer, _ = rewrite(
        own, in_place, prune=True, tables=pd.concat([own["tables"], row], ignore_index=True),
        dictionary=pd.concat([own["dictionary"], columns], ignore_index=True),
        resources={**own["resources"], "b": pd.DataFrame({"n": [5]})},
    )
    assert not isinstance(answer, Exception), answer
    assert (in_place / "data" / "b.csv").read_text(encoding="utf-8").split() == ["n", "5"]

    # With the file deleted, as the message says, there is nothing to lose.
    (two_tables / "data" / "b.csv").unlink()
    answer, _ = rewrite(as_given(package), two_tables, prune=True)
    assert not isinstance(answer, Exception), answer
    assert sorted(path.name for path in (two_tables / "data").iterdir()) == ["a.csv"]


def test_prune_deletes_the_file_of_a_row_with_an_id_in_a_tables_csv_that_is_not_read(two_tables):
    # As in metasalmon: prune=True deletes what the call does not write, and it stops only
    # for a file whose row or resource has no id, or names no file to the reader.
    NOT_READ["tables.csv is not read, and its row has a table_id"](two_tables)
    package, _ = read(two_tables)
    answer, _ = rewrite(package, two_tables, prune=True)
    assert not isinstance(answer, Exception), answer
    assert sorted(path.name for path in (two_tables / "data").iterdir()) == ["a.csv"]


def with_a_new_table_b(root: Path, file_name) -> dict:
    """What was read of a package whose row of ``data/b.csv`` has no id, and a new table ``b``."""
    NOT_READ["a row with no table_id"](root)
    package = as_given(read(root)[0])
    row = package["tables"].assign(table_id="b", file_name=file_name)
    return {
        **package,
        "tables": pd.concat([package["tables"], row], ignore_index=True),
        "dictionary": pd.concat(
            [package["dictionary"], package["dictionary"].assign(table_id="b")], ignore_index=True
        ),
        "resources": {**package["resources"], "b": pd.DataFrame({"n": [99]})},
    }


@pytest.mark.parametrize("file_name", [
    None, "", "b.csv", "exports/b.csv",
    pytest.param("data\\b.csv", marks=needs_a_backslash_that_is_no_separator),
])
def test_the_writer_replaces_no_file_that_was_not_read_where_it_chose_the_path(two_tables, file_name):
    # The case of B-588. Each of these wrote the rows of the new table over data/b.csv,
    # which nobody read, and reported success.
    package = with_a_new_table_b(two_tables, file_name)
    before = files(two_tables)
    error, _ = rewrite(package, two_tables)
    assert isinstance(error, ValueError), error
    assert str(error).startswith(
        "Table 'b' would be written to data/b.csv, and that would replace a file there. The "
        "tables.csv on disk lists that file, and read_salmon_datapackage() does not give its "
        "rows, so this call did not have them."
    )
    assert str(error).endswith("No file was changed.")
    assert files(two_tables) == before


@pytest.mark.parametrize("file_name", ["data/b.csv", "./data//b.csv"])
def test_the_writer_replaces_a_file_that_was_not_read_where_the_caller_gave_its_path(two_tables, file_name):
    package = with_a_new_table_b(two_tables, file_name)
    answer, said = rewrite(package, two_tables)
    assert not isinstance(answer, Exception), answer
    assert (two_tables / "data" / "b.csv").read_text(encoding="utf-8").split() == ["n", "99"]
    assert not any("on disk" in one for one in said)


def test_a_blank_file_name_for_a_table_whose_file_the_reader_holds_is_no_stop(two_tables):
    package, _ = read(two_tables)
    tables = package["tables"].assign(file_name=["data/a.csv", None])
    answer, _ = rewrite(
        package, two_tables, tables=tables,
        resources={**package["resources"], "b": pd.DataFrame({"n": [99]})},
    )
    assert not isinstance(answer, Exception), answer
    assert (two_tables / "data" / "b.csv").read_text(encoding="utf-8").split() == ["n", "99"]


def test_a_rewrite_keeps_a_file_whose_rows_a_later_row_with_the_same_id_replaced(two_tables):
    # A case of B-652. The reader holds the rows of data/b.csv for the id b, and not those
    # of data/b1.csv. The caller keeps one row for the id, and the other file was removed.
    (two_tables / "data" / "b1.csv").write_text("n\n7\n", encoding="utf-8")

    def two_rows(rows):
        rows = rows.iloc[[0, 1, 1]].reset_index(drop=True)
        rows.loc[1, "file_name"] = "data/b1.csv"
        return rows

    edit(two_tables, TABLES, two_rows)
    package, _ = read(two_tables)
    assert package["resources"]["b"]["n"].tolist() == [2]
    before = files(two_tables)
    answer, said = rewrite(package, two_tables, tables=package["tables"].iloc[[0, 2]])
    assert not isinstance(answer, Exception), answer
    assert [one for one in said if "on disk" in one] == [STAYS.replace("data/b.csv", "data/b1.csv")]
    assert not any("Removed data resource" in one for one in said)
    for name in ("data/a.csv", "data/b.csv", "data/b1.csv"):
        assert files(two_tables)[name] == before[name]
    assert read(two_tables)[0]["tables"]["file_name"].tolist() == ["data/a.csv", "data/b.csv"]


@pytest.mark.parametrize("source", ["metadata CSVs", "datapackage.json"])
def test_a_table_that_the_caller_takes_out_of_a_package_is_still_removed(two_tables, source):
    if source == "datapackage.json":
        # A package without column_dictionary.csv: the reader takes datapackage.json.
        (two_tables / "metadata" / "column_dictionary.csv").unlink()
    package, warned = read(two_tables)
    assert list(package["resources"]) == ["a", "b"] and warned == []
    taken_out = {**package, "resources": {"a": package["resources"]["a"]}}
    taken_out = as_given(taken_out)
    answer, said = rewrite(taken_out, two_tables)
    assert not isinstance(answer, Exception), answer
    assert "Removed data resource(s) no longer declared in tables.csv: data/b.csv" in said
    assert not any("on disk" in one for one in said)
    assert sorted(path.name for path in (two_tables / "data").iterdir()) == ["a.csv"]


def test_the_old_file_of_a_table_that_the_caller_moves_is_still_removed(two_tables):
    package, _ = read(two_tables)
    tables = package["tables"].assign(file_name=["data/a.csv", "data/moved.csv"])
    answer, said = rewrite(package, two_tables, tables=tables)
    assert not isinstance(answer, Exception), answer
    assert "Removed data resource(s) no longer declared in tables.csv: data/b.csv" in said
    assert sorted(path.name for path in (two_tables / "data").iterdir()) == ["a.csv", "moved.csv"]


def test_the_messages_name_each_file_that_was_not_read(tmp_path):
    root = tmp_path / "package"
    call(
        ms.create_sdp, {name: pd.DataFrame({"n": [1]}) for name in "abc"}, path=str(root),
        dataset_id="d", seed_semantics=False,
    )
    edit(root, TABLES, lambda rows: rows.assign(table_id=["a", "", ""]))
    package = as_given(read(root)[0])
    before = files(root)
    error, _ = rewrite(package, root, prune=True)
    assert str(error).startswith(
        "prune=True would delete 2 data files that tables.csv on disk lists in a row with no "
        "table_id: data/b.csv, data/c.csv. "
    )
    # A new table with no file_name would go to data/b.csv, and that is no deletion.
    row = package["tables"].assign(table_id="b", file_name=None)
    error, _ = rewrite(
        package, root, prune=True, tables=pd.concat([package["tables"], row], ignore_index=True),
        dictionary=pd.concat([package["dictionary"], package["dictionary"].assign(table_id="b")]),
        resources={**package["resources"], "b": pd.DataFrame({"n": [5]})},
    )
    assert str(error).startswith("prune=True would delete or replace 2 data files that tables.csv")
    assert files(root) == before
    answer, said = rewrite(package, root)
    assert not isinstance(answer, Exception), answer
    assert [one for one in said if "on disk" in one] == [
        "2 data files stay on disk, and the new tables.csv does not list them: data/b.csv, "
        "data/c.csv. read_salmon_datapackage() does not give the rows of these files, so this "
        "call did not have them. To read such a file, add a row with a table_id of its own and "
        "this file_name to tables.csv, then read the package again."
    ]
    assert {name: files(root)[name] for name in ("data/b.csv", "data/c.csv")} == {
        name: before[name] for name in ("data/b.csv", "data/c.csv")
    }
