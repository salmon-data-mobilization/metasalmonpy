"""The CSV files in ``data/`` are metasalmon's.

Both packages read these tables, for example the ranks of the ontologies in
``ontology-preferences.csv`` and the EML units in ``eml-unit-crosswalk.csv``. A
table changed on one side only gives the same data different results in R and in
Python. This compares each CSV file in ``data/`` byte for byte with the file of the
same name in metasalmon's ``inst/extdata/``. It runs in the ``parity`` job of
``.github/workflows/parity.yml``, which clones metasalmon ``main`` to
``/tmp/metasalmon``, and wherever ``METASALMON_PATH`` names a checkout. It skips
where neither is present.

After a failure, copy the changed file from metasalmon's ``inst/extdata/`` to
``data/``. If the change was made here first, make it in metasalmon first.

*Retires when* both packages read these tables from one shared file.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

DATA = Path(__file__).resolve().parent.parent / "data"
NAMES = sorted(path.name for path in DATA.glob("*.csv"))


def _hub_data():
    for candidate in (os.environ.get("METASALMON_PATH"), "/tmp/metasalmon"):
        if candidate:
            path = Path(candidate) / "inst" / "extdata"
            if path.is_dir():
                return path
    return None


def test_there_are_csv_files_to_compare():
    # With no name, the test below would have no case and would pass.
    assert "ontology-preferences.csv" in NAMES


@pytest.mark.skipif(
    _hub_data() is None,
    reason="no metasalmon checkout (METASALMON_PATH or the parity job's /tmp/metasalmon)",
)
@pytest.mark.parametrize("name", NAMES)
def test_the_csv_file_is_metasalmons_byte_for_byte(name):
    theirs = _hub_data() / name
    assert theirs.is_file(), f"metasalmon has no inst/extdata/{name}"
    assert (DATA / name).read_bytes() == theirs.read_bytes(), (
        f"data/{name} differs from metasalmon's inst/extdata/{name}. "
        "Copy the changed file from metasalmon."
    )
