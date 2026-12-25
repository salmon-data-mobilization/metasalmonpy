"""The files in ``data/`` that metasalmon also ships are metasalmon's.

Both packages read these files, for example the ranks of the ontologies in
``ontology-preferences.csv``, the EML units in ``eml-unit-crosswalk.csv`` and the
rules in ``schema/sdp.rules.yaml``. A file changed on one side only gives the same
data different results in R and in Python. This compares each file in ``data/`` byte
for byte with the file at the same path in metasalmon's ``inst/extdata/``. It runs
in the ``parity`` job of ``.github/workflows/parity.yml``, which clones metasalmon
``main`` to ``/tmp/metasalmon``, and wherever ``METASALMON_PATH`` names a checkout.
It skips where neither is present.

After a failure, copy the changed file from metasalmon's ``inst/extdata/`` to
``data/``. If the change was made here first, make it in metasalmon first.

``ONLY_HERE`` and ``DIFFERENT_ON_PURPOSE`` name each file that is not compared, with
the reason. An entry retires when metasalmon ships the same bytes at the same path,
and ``test_each_exception_is_still_needed`` fails then.

*Retires when* both packages read these files from one shared place.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

DATA = Path(__file__).resolve().parent.parent / "data"

# Files that metasalmon does not ship under inst/extdata/. A folder ends in "/".
ONLY_HERE = {
    "__init__.py": "makes data/ importable, so that the wheel carries it",
    "custom-gpt-prompt.md": "a prompt for a Custom GPT; metasalmon no longer ships one",
    "xsd/eml-2.2.0/": "metasalmon validates with the copy inside the R package emld",
}
# Files that metasalmon ships with other bytes.
DIFFERENT_ON_PURPOSE = {
    "sdp-bundle-manifest.json": "its note names each package's own loader, pin and test",
}


def _excepted(name):
    return name in DIFFERENT_ON_PURPOSE or any(
        name.startswith(key) if key.endswith("/") else name == key for key in ONLY_HERE
    )


FILES = sorted(
    path.relative_to(DATA).as_posix()
    for path in DATA.rglob("*")
    if path.is_file() and "__pycache__" not in path.parts
)
NAMES = [name for name in FILES if not _excepted(name)]


def _hub_data():
    for candidate in (os.environ.get("METASALMON_PATH"), "/tmp/metasalmon"):
        if candidate:
            path = Path(candidate) / "inst" / "extdata"
            if path.is_dir():
                return path
    return None


needs_metasalmon = pytest.mark.skipif(
    _hub_data() is None,
    reason="no metasalmon checkout (METASALMON_PATH or the parity job's /tmp/metasalmon)",
)


def test_there_are_files_to_compare():
    # With no name, the test below would have no case and would pass.
    assert {"ontology-preferences.csv", "schema/sdp.rules.yaml"} <= set(NAMES)


@needs_metasalmon
@pytest.mark.parametrize("name", NAMES)
def test_the_file_is_metasalmons_byte_for_byte(name):
    theirs = _hub_data() / name
    assert theirs.is_file(), (
        f"metasalmon has no inst/extdata/{name}. Add the file there, or name it in "
        "ONLY_HERE with the reason."
    )
    assert (DATA / name).read_bytes() == theirs.read_bytes(), (
        f"data/{name} differs from metasalmon's inst/extdata/{name}. "
        "Copy the changed file from metasalmon."
    )


@needs_metasalmon
def test_each_exception_is_still_needed():
    for name in ONLY_HERE:
        assert (DATA / name).exists(), f"ONLY_HERE names data/{name}, which is gone"
        assert not (_hub_data() / name).exists(), f"metasalmon ships {name} now: compare it"
    for name in DIFFERENT_ON_PURPOSE:
        ours, theirs = (json.loads((root / name).read_bytes()) for root in (DATA, _hub_data()))
        assert ours.pop("note") != theirs.pop("note"), f"{name} can be compared as it is now"
        # Everything but the note is the same: the tag and the SHA-256 of each file.
        assert ours == theirs, f"data/{name} differs from metasalmon's in more than its note"
