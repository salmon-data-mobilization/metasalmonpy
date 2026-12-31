"""The conformance set is metasalmon's (hub stream S-01).

``test_sdp_conformance.py`` and metasalmon's ``test-sdp-conformance.R`` each hold
one package to the verdicts of the set it vendors. They hold the two packages to
the same verdicts only while the two copies are the same, so this compares them
byte for byte. It runs in the ``parity`` job of ``.github/workflows/parity.yml``,
which clones metasalmon ``main`` to ``/tmp/metasalmon``, and wherever
``METASALMON_PATH`` names a checkout. It skips where neither holds the set.

It fails while metasalmon ``main`` has a new set and this package does not: copy
both files. *Retires when* the suite stops vendoring the set.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

CONFORMANCE = Path(__file__).resolve().parent / "data" / "sdp-conformance"
NAMES = ("sdp-conformance.json", "manifest.json")


def _hub_set():
    for candidate in (os.environ.get("METASALMON_PATH"), "/tmp/metasalmon"):
        if candidate:
            path = Path(candidate) / "tests" / "testthat" / "fixtures" / "sdp-conformance"
            if (path / "manifest.json").is_file():
                return path
    return None


@pytest.mark.skipif(
    _hub_set() is None,
    reason="no metasalmon checkout with the set (METASALMON_PATH or the parity job's /tmp/metasalmon)",
)
@pytest.mark.parametrize("name", NAMES)
def test_the_vendored_conformance_set_is_metasalmons_byte_for_byte(name):
    assert (CONFORMANCE / name).read_bytes() == (_hub_set() / name).read_bytes()
