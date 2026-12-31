"""The three NuSEDS crosswalks give the same tables in R and in Python.

Each crosswalk is a table from a NuSEDS code to a shared term, written once in
metasalmon's ``R/nuseds-method-crosswalk.R`` and once in ``nuseds.py``. A change on
one side only gives the same data different terms in R and in Python. This calls
metasalmon's three exported functions with ``Rscript`` and compares every cell, and
the order of the rows and the columns, with this package's tables. A missing value
and an empty text are different values here.

It runs in the ``parity`` job of ``.github/workflows/parity.yml``, which installs
metasalmon ``main`` into ``/tmp/metasalmon-lib``, and wherever ``METASALMON_SRC``
names a metasalmon source tree. It skips where neither is present.

After a failure, copy the changed value from metasalmon's
``R/nuseds-method-crosswalk.R`` to ``nuseds.py``. If the change was made here first,
make it in metasalmon first.

*Retires when* both packages read the crosswalks from one shared file.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess

import pandas as pd
import pytest

import metasalmonpy

R_LIB_PATH = "/tmp/metasalmon-lib"
SOURCE = os.environ.get("METASALMON_SRC")
HAVE_R = shutil.which("Rscript") is not None and bool(SOURCE or os.path.isdir(R_LIB_PATH))
NAMES = (
    "nuseds_enumeration_method_crosswalk",
    "nuseds_estimate_method_crosswalk",
    "nuseds_estimate_classification_crosswalk",
)


@pytest.fixture(scope="module")
def r_tables():
    """Each table that metasalmon returns, as its columns in order."""
    env = dict(os.environ)
    if SOURCE:
        load = f"pkgload::load_all({json.dumps(SOURCE)}, quiet = TRUE)"
    else:
        load = "library(metasalmon)"
        env["R_LIBS"] = R_LIB_PATH
    calls = ", ".join(f"{name} = as.list({name}())" for name in NAMES)
    script = (
        f"suppressPackageStartupMessages({load}); "
        f'cat(jsonlite::toJSON(list({calls}), na = "null"))'
    )
    completed = subprocess.run(
        ["Rscript", "-e", script], capture_output=True, encoding="utf-8", timeout=300, env=env
    )
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout)


@pytest.mark.skipif(not HAVE_R, reason="Rscript or metasalmon library not available")
@pytest.mark.parametrize("name", NAMES)
def test_the_crosswalk_is_metasalmons_cell_for_cell(name, r_tables):
    ours = {
        column: [None if pd.isna(value) else value for value in values]
        for column, values in getattr(metasalmonpy, name)().items()
    }
    theirs = r_tables[name]
    assert theirs, f"metasalmon's {name}() gave no column"
    advice = f"{name}(): copy the changed value from metasalmon's R/nuseds-method-crosswalk.R."
    assert list(ours) == list(theirs), advice
    for column, values in theirs.items():
        assert ours[column] == values, f"column {column} of {advice}"
