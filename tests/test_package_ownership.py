"""What ``overwrite=True`` is allowed to delete.

metasalmon 0.2.0 turned ``overwrite`` from "empty the directory" into "replace
only the files this writer owns", because the read → edit → write loop was
silently deleting reviewed SSSOM mapping sets, ordered measurement
decompositions, EML and EDH XML, ``eml-mapping.yml``, review notes and
``publication/`` artifacts. ``prune=True`` restores the old behaviour for a
caller who genuinely wants it.

The symlink guards in the same release are here too: ``Path.exists()`` follows
links, so a ``data/`` or ``metadata/`` replaced by one would make every managed
child resolve outside the package and be deleted there.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pandas as pd
import pytest

from metasalmonpy import create_sdp, read_salmon_datapackage, write_salmon_datapackage
from metasalmonpy.package_io import PACKAGE_SENTINEL, _package_ownership_bytes

R_PACKAGE = Path(__file__).resolve().parent / "data" / "resource_types" / "r-package"

SIDECARS = (
    "metadata/semantic/mapping-sets.json",
    "metadata/semantic/measurement-decompositions.json",
    "metadata/metadata-edh-hnap.xml",
    "eml-mapping.yml",
    "README-review.txt",
    "publication/recovery-manifest.json",
    "reproducibility/manifest.json",
)


def _package(tmp_path, name="pkg"):
    target = tmp_path / name
    shutil.copytree(R_PACKAGE, target)
    (target / PACKAGE_SENTINEL).write_bytes(_package_ownership_bytes())
    for relative in SIDECARS:
        path = target / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"reviewed {relative}\n", encoding="utf-8")
    return target


def _rewrite(target, **kwargs):
    package = read_salmon_datapackage(str(target))
    return write_salmon_datapackage(
        resources=package["resources"],
        dataset_meta=package["dataset"],
        table_meta=package["tables"],
        dict_df=package["dictionary"],
        codes=package["codes"],
        path=str(target),
        overwrite=True,
        **kwargs,
    )


def test_reviewed_sidecars_survive_a_rewrite(tmp_path):
    target = _package(tmp_path)
    _rewrite(target)
    for relative in SIDECARS:
        assert (target / relative).exists(), relative
        assert (target / relative).read_text(encoding="utf-8") == f"reviewed {relative}\n"


def test_prune_restores_the_delete_everything_behaviour(tmp_path):
    target = _package(tmp_path)
    _rewrite(target, prune=True)
    for relative in SIDECARS:
        assert not (target / relative).exists(), relative
    # The package itself is still written.
    assert (target / "data" / "obs.csv").exists()
    assert (target / "metadata" / "column_dictionary.csv").exists()


def _with_another_table(target, name="rivière"):
    """Add a table that the next call does not write, and give its file."""
    other = target / "data" / f"{name}.csv"
    other.write_text("a\n1\n", encoding="utf-8")
    tables = target / "metadata" / "tables.csv"
    previous = pd.read_csv(tables, dtype=str).fillna("")
    extra = previous.iloc[[0]].copy()
    extra["table_id"] = name
    extra["file_name"] = f"data/{name}.csv"
    pd.concat([previous, extra]).to_csv(tables, index=False)
    return other, tables


def _write_again(target, package, **kwargs):
    return write_salmon_datapackage(
        resources=package["resources"], dataset_meta=package["dataset"],
        table_meta=package["tables"], dict_df=package["dictionary"], codes=package["codes"],
        path=str(target), overwrite=True, **kwargs,
    )


UNREAD = {
    "Windows-1252": lambda text: text.encode("cp1252"),
    "UTF-16 with a mark": lambda text: text.encode("utf-16"),
    "UTF-16 without a mark": lambda text: text.encode("utf-16-le"),
    "a quote that does not close": lambda text: (text + 'x,"y\n').encode(),
    "a NUL byte": lambda text: (text + "x,y\0\n").encode(),
    "no file_name column": lambda text: text.replace("file_name", "file", 1).encode(),
}


@pytest.mark.parametrize("damage", UNREAD)
def test_prune_stops_where_nobody_could_read_the_old_tables(tmp_path, damage):
    target = _package(tmp_path)
    package = read_salmon_datapackage(str(target))
    other, tables = _with_another_table(target)
    tables.write_bytes(UNREAD[damage](tables.read_text(encoding="utf-8")))
    before = {path: path.read_bytes() for path in target.rglob("*") if path.is_file()}

    with pytest.raises(ValueError, match="prune=True would delete or replace data/rivière.csv. tables.csv"):
        _write_again(target, package, prune=True)
    assert {path: path.read_bytes() for path in target.rglob("*") if path.is_file()} == before

    # The message says to delete the file if the rows are not wanted. Then the call works.
    other.unlink()
    _write_again(target, package, prune=True)
    assert "obs" in read_salmon_datapackage(str(target))["resources"]


def test_prune_stops_where_an_open_quote_joins_two_rows(tmp_path):
    """The reader gives the first table and says nothing of the second."""
    target = _package(tmp_path)
    package = read_salmon_datapackage(str(target))
    other = target / "data" / "other.csv"
    other.write_text("a\n1\n", encoding="utf-8")
    (target / "metadata" / "tables.csv").write_text(
        "dataset_id,table_id,file_name,table_label,description\n"
        'demo,obs,data/obs.csv,Obs,"Counts, by site\n'
        'demo,other,data/other.csv,Other,"Counts, by year"\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="would delete or replace data/other.csv"):
        _write_again(target, package, prune=True)
    assert other.exists()


def test_prune_names_a_listed_file_outside_data(tmp_path):
    target = _package(tmp_path)
    package = read_salmon_datapackage(str(target))
    (target / "raw").mkdir()
    (target / "raw" / "old.csv").write_text("a\n1\n", encoding="utf-8")
    tables = target / "metadata" / "tables.csv"
    text = tables.read_text(encoding="utf-8").rstrip("\n")
    tables.write_bytes((text + "\nrivière,raw\\old.csv\n").encode("utf-16"))
    with pytest.raises(ValueError, match="would delete or replace raw/old.csv"):
        _write_again(target, package, prune=True)
    assert (target / "raw" / "old.csv").exists()


@pytest.mark.parametrize("encoding", ["cp1252", "utf-16", "utf-16-le"])
@pytest.mark.parametrize("name", ["raw/rivière.csv", "rivière.csv"])
def test_prune_names_a_file_outside_data_whose_name_is_not_ascii(tmp_path, name, encoding):
    target = _package(tmp_path)
    package = read_salmon_datapackage(str(target))
    (target / name).parent.mkdir(exist_ok=True)
    (target / name).write_text("a\n1\n", encoding="utf-8")
    tables = target / "metadata" / "tables.csv"
    tables.write_bytes((tables.read_text(encoding="utf-8") + f"demo,é,{name}\n").encode(encoding))
    with pytest.raises(ValueError, match=f"would delete or replace {name}"):
        _write_again(target, package, prune=True)


@pytest.mark.parametrize(
    "listed", ["raw//other.csv", "raw/./other.csv", "raw/sub/../other.csv", "raw\\other.csv", "other.csv"]
)
def test_prune_finds_the_file_that_the_reader_opens(tmp_path, listed):
    target = _package(tmp_path)
    package = read_salmon_datapackage(str(target))
    other = target / ("data" if listed == "other.csv" else "raw") / "other.csv"
    (target / "raw" / "sub").mkdir(parents=True)
    other.write_text("a\n1\n", encoding="utf-8")
    tables = target / "metadata" / "tables.csv"
    tables.write_text(tables.read_text(encoding="utf-8") + f'demo,{listed},"y\n', encoding="utf-8")
    with pytest.raises(ValueError, match=f"would delete or replace {other.relative_to(target).as_posix()}"):
        _write_again(target, package, prune=True)


def test_prune_does_not_replace_an_unread_file_at_a_path_that_the_writer_chose(tmp_path):
    target = _package(tmp_path)
    package = read_salmon_datapackage(str(target))
    _, tables = _with_another_table(target, name="obs2")
    tables.write_bytes((tables.read_text(encoding="utf-8") + "é\n").encode("cp1252"))
    package["resources"] = {"obs2": package["resources"]["obs"]}
    package["tables"] = package["tables"][package["tables"]["table_id"] == "obs"].assign(table_id="obs2", file_name=None)
    package["dictionary"] = package["dictionary"].assign(table_id="obs2")
    package["codes"] = None
    (target / "data" / "obs.csv").unlink()
    with pytest.raises(ValueError, match="would delete or replace data/obs2.csv"):
        _write_again(target, package, prune=True)
    # The caller gives the path, so the caller asks for that file to be replaced.
    package["tables"] = package["tables"].assign(file_name="data/obs2.csv")
    _write_again(target, package, prune=True)


def _tables_as(target, data):
    (target / "metadata" / "tables.csv").write_bytes(data)


@pytest.mark.parametrize("text", ["", "dataset_id,table_id,file_name\n", "dataset_id,table_id\n"])
def test_prune_has_no_stop_where_the_old_tables_list_nothing(tmp_path, text):
    target = _package(tmp_path)
    package = read_salmon_datapackage(str(target))
    _tables_as(target, text.encode())
    _write_again(target, package, prune=True)


def test_prune_has_no_stop_for_an_unlisted_file_or_a_file_of_the_package(tmp_path):
    target = _package(tmp_path)
    package = read_salmon_datapackage(str(target))
    notes = target / "data" / "notes.txt"
    notes.write_text("not listed\n", encoding="utf-8")
    text = (target / "metadata" / "tables.csv").read_text(encoding="utf-8")
    _tables_as(target, (text + "x,datapackage.json metadata/dataset.csv é\n").encode("cp1252"))
    _write_again(target, package, prune=True)
    assert not notes.exists()


def test_prune_has_no_stop_where_the_reader_took_the_file_from_the_descriptor(tmp_path):
    target = _package(tmp_path)
    package = read_salmon_datapackage(str(target))
    other, tables = _with_another_table(target)
    tables.write_bytes(tables.read_bytes().decode().encode("cp1252"))
    (target / "metadata" / "dataset.csv").unlink()
    with pytest.raises(ValueError, match="rivière.csv"):
        _write_again(target, package, prune=True)
    descriptor = json.loads((target / "datapackage.json").read_text(encoding="utf-8"))
    descriptor["resources"].append({"name": "other", "path": "data/rivière.csv"})
    (target / "datapackage.json").write_text(json.dumps(descriptor), encoding="utf-8")
    # A name that the reader does not have, or an earlier resource with the same name.
    for entries in ([{"path": "data/rivière.csv"}],
                    [{"name": "x", "path": "data/rivière.csv"}, {"name": "x", "path": "data/obs.csv"}]):
        changed = {**descriptor, "resources": entries}
        (target / "datapackage.json").write_text(json.dumps(changed), encoding="utf-8")
        with pytest.raises(ValueError, match="rivière.csv"):
            _write_again(target, package, prune=True)
    (target / "datapackage.json").write_text(json.dumps(descriptor), encoding="utf-8")
    _write_again(target, package, prune=True)
    assert not other.exists()


def test_the_descriptor_counts_only_where_the_reader_takes_it(tmp_path):
    target = _package(tmp_path)
    package = read_salmon_datapackage(str(target))
    _, tables = _with_another_table(target)
    tables.write_bytes(tables.read_bytes().decode().encode("cp1252"))
    descriptor = json.loads((target / "datapackage.json").read_text(encoding="utf-8"))
    descriptor["resources"].append({"name": "other", "path": "data/rivière.csv"})
    (target / "datapackage.json").write_text(json.dumps(descriptor), encoding="utf-8")
    with pytest.raises(ValueError, match="rivière.csv"):
        _write_again(target, package, prune=True)


def test_prune_reads_the_names_in_utf_16(tmp_path):
    """With a mark the text is known, so an unlisted name is no reason to stop."""
    target = _package(tmp_path)
    package = read_salmon_datapackage(str(target))
    _, tables = _with_another_table(target, name="old")
    (target / "data" / "été.csv").write_text("a\n1\n", encoding="utf-8")
    text = tables.read_text(encoding="utf-8")
    for encoding, named in (("utf-16", "data/old.csv"), ("utf-16-le", "data/old.csv, data/été.csv")):
        tables.write_bytes(text.encode(encoding))
        with pytest.raises(ValueError, match=f"replace {named}. tables.csv"):
            _write_again(target, package, prune=True)


def test_create_sdp_with_prune_stops_and_names_ten_files_at_most(tmp_path):
    target = tmp_path / "pkg"
    first = {"obs": pd.DataFrame({"site": ["A"], "fish": [1]})}
    made = dict(path=str(target), dataset_id="demo", seed_semantics=False, seed_verbose=False)
    create_sdp(first, **made)
    tables = target / "metadata" / "tables.csv"
    text = tables.read_text(encoding="utf-8")
    for at in range(12):
        (target / "data" / f"old{at:02}.csv").write_text("a\n1\n", encoding="utf-8")
        text += f"demo,é,data/old{at:02}.csv\n"
    tables.write_bytes(text.encode("cp1252"))
    with pytest.raises(ValueError, match=r"data/old09\.csv and 2 more\. tables\.csv"):
        create_sdp(first, overwrite=True, prune=True, **made)
    assert (target / "data" / "old11.csv").exists()


def test_prune_with_old_tables_that_can_be_read_deletes_as_before(tmp_path):
    target = _package(tmp_path)
    package = read_salmon_datapackage(str(target))
    other, _ = _with_another_table(target)
    _write_again(target, package, prune=True)
    assert not other.exists()


def test_prune_requires_overwrite(tmp_path):
    package = read_salmon_datapackage(str(R_PACKAGE))
    with pytest.raises(ValueError, match="prune=True requires overwrite=True"):
        write_salmon_datapackage(
            resources=package["resources"],
            dataset_meta=package["dataset"],
            table_meta=package["tables"],
            dict_df=package["dictionary"],
            codes=package["codes"],
            path=str(tmp_path / "new"),
            prune=True,
        )


def test_a_data_resource_a_previous_write_declared_is_removed(tmp_path):
    """An orphan would leave undeclared data a hand-made ZIP would carry."""
    target = _package(tmp_path)
    # The package this call will write, read before the orphan is planted, so
    # the writer genuinely does not declare it.
    package = read_salmon_datapackage(str(target))
    orphan = target / "data" / "old.csv"
    orphan.write_text("a\n1\n", encoding="utf-8")
    tables = target / "metadata" / "tables.csv"
    previous = pd.read_csv(tables, dtype=str).fillna("")
    extra = previous.iloc[[0]].copy()
    extra["table_id"] = "old"
    extra["file_name"] = "data/old.csv"
    pd.concat([previous, extra]).to_csv(tables, index=False)

    with pytest.warns(UserWarning, match="no longer declared"):
        write_salmon_datapackage(
            resources=package["resources"],
            dataset_meta=package["dataset"],
            table_meta=package["tables"],
            dict_df=package["dictionary"],
            codes=package["codes"],
            path=str(target),
            overwrite=True,
        )
    assert not orphan.exists()
    # And a file the writer never declared is untouched.
    assert (target / "README-review.txt").exists()


def test_an_undeclared_file_under_data_is_not_deleted(tmp_path):
    target = _package(tmp_path)
    stray = target / "data" / "notes.txt"
    stray.write_text("kept\n", encoding="utf-8")
    _rewrite(target)
    assert stray.read_text(encoding="utf-8") == "kept\n"


def test_a_symlinked_managed_directory_is_refused(tmp_path):
    target = _package(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "obs.csv").write_text("stolen\n", encoding="utf-8")
    package = read_salmon_datapackage(str(target))
    shutil.rmtree(target / "data")
    (target / "data").symlink_to(outside, target_is_directory=True)

    with pytest.raises(ValueError, match="symbolic-link path component"):
        write_salmon_datapackage(
            resources=package["resources"],
            dataset_meta=package["dataset"],
            table_meta=package["tables"],
            dict_df=package["dictionary"],
            codes=package["codes"],
            path=str(target),
            overwrite=True,
        )
    assert (outside / "obs.csv").read_text(encoding="utf-8") == "stolen\n"


def test_a_symlinked_package_root_is_refused(tmp_path):
    real = _package(tmp_path, name="real")
    package = read_salmon_datapackage(str(real))
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    for spelling in (str(link), str(link) + "/", str(link) + "/."):
        with pytest.raises(ValueError, match="package root is a symbolic link"):
            write_salmon_datapackage(
                resources=package["resources"],
                dataset_meta=package["dataset"],
                table_meta=package["tables"],
                dict_df=package["dictionary"],
                codes=package["codes"],
                path=spelling,
                overwrite=True,
                prune=True,
            )
    assert (real / "README-review.txt").exists()


def test_a_root_spelled_with_a_trailing_parent_reference_is_refused(tmp_path):
    """The one spelling no lexical check can make safe.

    ``readlink(2)`` resolves every component but the last, so ``link/..``
    inspects ``..`` *inside* the target and the root then denotes the target's
    parent — which can be an unrelated package.
    """
    real = _package(tmp_path, name="real")
    package = read_salmon_datapackage(str(real))
    with pytest.raises(ValueError, match=r"ends in '\.\.'"):
        write_salmon_datapackage(
            resources=package["resources"],
            dataset_meta=package["dataset"],
            table_meta=package["tables"],
            dict_df=package["dictionary"],
            codes=package["codes"],
            path=str(real / "data" / ".."),
            overwrite=True,
        )


def test_a_symlinked_metadata_file_is_refused_before_it_is_read(tmp_path):
    """The containment check runs before ``tables.csv`` is parsed.

    ``_package_managed_paths()`` reads the previous ``tables.csv``, so a
    ``metadata/tables.csv`` pointing at a FIFO or an enormous external file
    would be read before any guard ran.
    """
    target = _package(tmp_path)
    package = read_salmon_datapackage(str(target))
    outside = tmp_path / "elsewhere.csv"
    outside.write_text("dataset_id,table_id,file_name\nx,y,data/z.csv\n", encoding="utf-8")
    tables = target / "metadata" / "tables.csv"
    tables.unlink()
    tables.symlink_to(outside)

    with pytest.raises(ValueError, match="symbolic-link path component"):
        write_salmon_datapackage(
            resources=package["resources"],
            dataset_meta=package["dataset"],
            table_meta=package["tables"],
            dict_df=package["dictionary"],
            codes=package["codes"],
            path=str(target),
            overwrite=True,
        )
    assert outside.exists()


def test_overwrite_still_refuses_a_directory_this_package_does_not_own(tmp_path):
    target = tmp_path / "someone-elses"
    target.mkdir()
    (target / "important.txt").write_text("keep\n", encoding="utf-8")
    package = read_salmon_datapackage(str(R_PACKAGE))
    with pytest.raises(ValueError, match="Refusing to overwrite"):
        write_salmon_datapackage(
            resources=package["resources"],
            dataset_meta=package["dataset"],
            table_meta=package["tables"],
            dict_df=package["dictionary"],
            codes=package["codes"],
            path=str(target),
            overwrite=True,
        )
    assert (target / "important.txt").exists()
