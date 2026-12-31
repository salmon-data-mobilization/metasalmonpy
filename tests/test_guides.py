"""The guides' examples run, and every public name has a reference page.

The documentation build renders pages and executes no example, so a guide could
call a function wrongly and still publish. These tests run the Python blocks of
the two guides that need no network, no extra and no credential. The KNB guide
is not run here: its steps need a reviewed sidecar and a live vocabulary search.

Retires when: the documentation build executes the guides itself.
"""

import re
import warnings
from pathlib import Path

import pandas as pd
import pytest

import metasalmonpy

ROOT = Path(__file__).resolve().parent.parent
GUIDES = ROOT / "guides"


def _blocks(name):
    """The fenced blocks of one guide, as (heading, language, text)."""
    heading, language, lines, found = "", None, [], []
    for line in (GUIDES / name).read_text(encoding="utf-8").splitlines():
        if language is None and line.startswith("```"):
            language, lines = line[3:].strip(), []
        elif language is not None and line == "```":
            found.append((heading, language, "\n".join(lines)))
            language = None
        elif language is not None:
            lines.append(line)
        elif line.startswith("#"):
            heading = line.lstrip("# ").split(" {#")[0]
    return found


def _python(name, heading):
    code = [text for h, lang, text in _blocks(name) if h == heading and lang == "python"]
    assert code, f"{name} has no Python block under {heading!r}"
    return code


def _shown(name, heading):
    return [text for h, lang, text in _blocks(name) if h == heading and lang == ""]


def test_the_tidy_data_guide_runs(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    guide, scope = "tidy-data.qmd", {}

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        for code in _python(guide, "Check 2: column names that look like data values"):
            exec(code, scope)
    tidy = [str(w.message) for w in caught if "may not be tidy" in str(w.message)]
    shown = _shown(guide, "Check 2: column names that look like data values")[0]
    assert tidy and " ".join(shown.split()) == f"UserWarning: {tidy[0]}"

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        exec("from metasalmonpy import set_sdp_table", scope)
        for code in _python(guide, "Reshape wide data with `melt()`"):
            exec(code, scope)
    assert not [w for w in caught if "may not be tidy" in str(w.message)]
    shown = _shown(guide, "Reshape wide data with `melt()`")
    assert shown == [repr(scope["long"])]

    exec(_python(guide, "When the column names hold two things")[0], scope)
    shown = _shown(guide, "When the column names hold two things")
    assert shown == [repr(scope["long_two"])]

    # The first example names the package that the later ones create.
    exec(_python(guide, "Check 1: a declared primary key must identify a row")[0], {})


@pytest.mark.parametrize(
    "change, position",
    [
        (lambda df: pd.concat([df, df.iloc[[0]]], ignore_index=True), 0),
        (lambda df: df.assign(stream_id=[None, *df["stream_id"][1:]]), 1),
        (lambda df: df.drop(columns="survey_year"), 2),
    ],
)
def test_the_primary_key_messages_are_the_ones_shown(tmp_path, change, position):
    data = pd.DataFrame(
        {
            "stream_id": ["BEAR", "BEAR", "COHO"],
            "survey_year": [2021, 2022, 2021],
            "spawner_count": [310, 288, 980],
        }
    )
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        path = metasalmonpy.create_sdp(
            change(data),
            path=tmp_path / "escapement-sdp",
            dataset_id="escapement",
            table_id="escapement",
            seed_semantics=False,
            check_updates=False,
        )
        metasalmonpy.set_sdp_table(
            path, "escapement", primary_key="stream_id,survey_year", quiet=True
        )
        with pytest.raises(ValueError) as refused:
            metasalmonpy.validate_salmon_datapackage(path)
    shown = _shown("tidy-data.qmd", "Check 1: a declared primary key must identify a row")
    assert str(refused.value) == shown[position]


def test_the_migration_guide_runs(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    guide, scope = "migrating-to-sdp-0-3-0.qmd", {}
    exec(_python(guide, "Build an example to try it on")[0], scope)

    preview, migrate, place = _python(guide, "Preview, then migrate")
    capsys.readouterr()
    exec(preview, scope)
    printed = capsys.readouterr().out.strip()
    assert printed == _shown(guide, "Preview, then migrate")[0]
    assert (tmp_path / "weir-counts-sdp" / "metadata" / "methods.csv").exists()

    exec(migrate, scope)
    assert "Migration complete." in capsys.readouterr().out
    assert not (tmp_path / "weir-counts-sdp" / "metadata" / "methods.csv").exists()

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        exec(place, scope)
        tables = metasalmonpy.read_salmon_datapackage("weir-counts-sdp")["tables"]
        assert tables.loc[0, "protocol_citation"].startswith("Salmon Program. 2019.")
        one_page = {}
        for heading in ("One method for the whole table", "Cite a protocol"):
            exec(_python(guide, heading)[0], one_page)

    # The example package has no codes.csv, which the guide says reads as None.
    package = metasalmonpy.read_salmon_datapackage("weir-counts-sdp")
    assert package["codes"] is None


def test_the_migration_guide_method_by_row_example_runs(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    data = pd.DataFrame(
        {
            "stream_id": ["BEAR", "BEAR", "COHO"],
            "survey_year": [2023, 2024, 2023],
            "spawner_count": [412, 388, 1204],
        }
    )
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        path = metasalmonpy.create_sdp(
            data,
            path="weir-counts-sdp",
            dataset_id="weir-counts",
            table_id="escapement",
            seed_semantics=False,
            check_updates=False,
        )
        before = metasalmonpy.read_salmon_datapackage(path)["codes"]
        exec(_python("migrating-to-sdp-0-3-0.qmd", "The method varies by row")[0], {})
        package = metasalmonpy.read_salmon_datapackage(path)
        metasalmonpy.validate_salmon_datapackage(path)
    assert list(package["resources"]["escapement"]["enumeration_method"]) == [
        "weir",
        "aerial",
        "weir",
    ]
    assert len(package["codes"]) == len(before) + 2


def test_every_public_name_has_a_reference_page():
    """quartodoc builds pages only for the names ``_quarto.yml`` lists.

    metasalmon's ``scripts/check-pkgdown-index.R`` is the same check. Read with a
    line scan, because the core-dependencies leg has no YAML parser.
    """
    text = (ROOT / "_quarto.yml").read_text(encoding="utf-8")
    sections = text[text.index("\n  sections:\n") :]
    listed = re.findall(r"(?m)^        - (?:name: )?(\w+)$", sections)
    assert len(listed) == len(set(listed))
    assert set(listed) == set(metasalmonpy.__all__) - {"__version__"}
