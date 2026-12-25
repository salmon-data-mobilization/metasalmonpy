"""What a text editor or a spreadsheet leaves in a package file, read as metasalmon reads it.

* **A byte-order mark** (hub item B-481). Excel's "CSV UTF-8" and Notepad add one. Every
  reader of a package file reads past it.
* **A line break inside a quoted cell** (hub item B-521). readr's ``trim_ws`` leaves it
  there, so the cell is not the value without it. The message shows the break.
"""

import json
import warnings
from pathlib import Path

import pytest

pd = pytest.importorskip("pandas")

from metasalmonpy import migrate_sdp_methods, set_sdp_dataset, validate_salmon_datapackage
from metasalmonpy.metadata import read_sdp_csv
from test_observation_structures import _sdp as structure_package
from test_sdp_methods_migration import (
    add_legacy_descriptor_state,
    add_legacy_dictionary_methods,
    add_legacy_registry,
    make_migration_test_sdp,
)
from test_shared_vocabulary_terms import example

MARK = b"\xef\xbb\xbf"
STRUCTURE = "metadata/structure/"


def add_mark(path: Path) -> Path:
    data = path.read_bytes()
    assert not data.startswith(MARK)
    path.write_bytes(MARK + data)
    return path


def verdict(root: Path, require_iris: bool = False):
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        try:
            validate_salmon_datapackage(root, require_iris=require_iris)
            refusal = None
        except ValueError as error:
            refusal = str(error)
    return refusal, [str(one.message) for one in caught]


def edit(root: Path, name: str, column: str, change, row: int = 0) -> None:
    path = root / "metadata" / f"{name}.csv"
    frame = read_sdp_csv(path)
    frame.loc[row, column] = change(frame.loc[row, column])
    frame.to_csv(path, index=False, lineterminator="\n")


@pytest.mark.parametrize("names", [
    ["observation_structures.csv"],
    ["observation_components.csv"],
    ["observation_structures.csv", "observation_components.csv"],
])
def test_a_mark_in_the_observation_structure_files_changes_no_verdict(tmp_path, names):
    root = structure_package(tmp_path)
    before = verdict(root)
    assert before[0] is None
    for name in names:
        add_mark(root / STRUCTURE / name)
    assert verdict(root) == before


def test_set_sdp_dataset_reads_past_a_mark_in_the_descriptor(tmp_path):
    root = example(tmp_path)
    descriptor = add_mark(root / "datapackage.json")
    set_sdp_dataset(root, title="A new title", quiet=True)
    assert json.loads(descriptor.read_text(encoding="utf-8"))["title"] == "A new title"
    assert read_sdp_csv(root / "metadata/dataset.csv")["title"].tolist() == ["A new title"]


def test_migrate_sdp_methods_reads_past_a_mark_in_the_descriptor(tmp_path):
    def migrated(name, mark):
        root = make_migration_test_sdp(tmp_path / name)
        method = "https://ex.org/m/mark-recapture"
        add_legacy_dictionary_methods(root, {"abundance": method, "density": method})
        add_legacy_registry(root)
        add_legacy_descriptor_state(root)
        if mark:
            add_mark(root / "datapackage.json")
        migrate_sdp_methods(root)
        return {one.relative_to(root).as_posix(): one.read_bytes()
                for one in root.rglob("*") if one.is_file()}

    assert migrated("marked", True) == migrated("plain", False)


@pytest.mark.parametrize("name, column", [
    ("column_dictionary", "term_iri"),
    ("tables", "observation_unit_iri"),
    ("codes", "term_iri"),  # The example has none, so the edit writes one.
])
def test_a_semantic_iri_that_ends_in_a_line_break_is_refused_and_shown(tmp_path, name, column):
    root = example(tmp_path)
    iris = read_sdp_csv(root / f"metadata/{name}.csv")[column].tolist()
    row = next((at for at, iri in enumerate(iris) if iri), 0)
    iri = iris[row] or "https://w3id.org/gcdfo/salmon#EnumerationMethod"
    edit(root, name, column, lambda _: iri, row)
    assert verdict(root, True)[0] is None
    edit(root, name, column, lambda _: iri + "\n", row)
    refusal, _ = verdict(root, True)
    assert f"'{iri}\\n'" in refusal and "absolute IRI" in refusal


@pytest.mark.parametrize("column", ["value_type", "column_role"])
def test_a_cell_that_holds_only_a_line_break_is_not_a_blank_one(tmp_path, column):
    root = example(tmp_path)
    edit(root, "column_dictionary", column, lambda _: "")
    assert verdict(root)[0] is None
    edit(root, "column_dictionary", column, lambda _: "\n")
    assert f"Invalid {column} in rows" in verdict(root)[0]
