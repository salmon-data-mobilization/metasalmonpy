"""The term list is metasalmon's (hub item B-462).

``data/shared-vocabulary-terms.csv`` and its manifest decide what strict validation
refuses, and one script builds them, in metasalmon. A list changed on one side only
would let the two packages judge one package differently. This compares the copies
byte for byte. It runs in the ``parity`` job of ``.github/workflows/parity.yml``,
which clones metasalmon ``main`` to ``/tmp/metasalmon``, and wherever
``METASALMON_PATH`` names a checkout. It skips where neither holds the list.

It fails while metasalmon ``main`` has a new list and this package does not: copy
both files. *Retires when* the package stops shipping the list.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

DATA = Path(__file__).resolve().parent.parent / "data"
NAMES = ("shared-vocabulary-terms.csv", "shared-vocabulary-terms.json")


def _hub_data():
    for candidate in (os.environ.get("METASALMON_PATH"), "/tmp/metasalmon"):
        if candidate:
            path = Path(candidate) / "inst" / "extdata"
            if (path / NAMES[1]).is_file():
                return path
    return None


@pytest.mark.skipif(
    _hub_data() is None,
    reason="no metasalmon checkout with the term list (METASALMON_PATH or the parity job's /tmp/metasalmon)",
)
@pytest.mark.parametrize("name", NAMES)
def test_the_shipped_term_list_is_metasalmons_byte_for_byte(name):
    assert (DATA / name).read_bytes() == (_hub_data() / name).read_bytes()
