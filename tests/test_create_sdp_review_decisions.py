"""create_sdp(overwrite=True) keeps the review decisions of semantic_suggestions.csv (issue #166)."""
import functools
import warnings

import pandas as pd
import pytest

from metasalmonpy import create_sdp, package_io, semantics
from test_create_sdp_sidecar_atomicity import _stub_search

HEADER = b"dataset_id,table_id,column_name,iri,decision,decision_reason\n"
ACCEPTED = HEADER + b"demo,counts,fish,https://example.org/x,accept,checked by a person\n"
NO_DECISION = HEADER + b"demo,counts,fish,https://example.org/x,,\ndemo,counts,fish,https://example.org/y,not_selected,\n"


@pytest.fixture
def package(tmp_path, monkeypatch):
    """A package, and a way to write it again with or without new suggestions."""
    monkeypatch.setattr(
        semantics, "suggest_semantics",
        functools.partial(semantics.suggest_semantics, search_fn=_stub_search),
    )
    root = tmp_path / "pkg"

    def write(seed=False, **options):
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            create_sdp(
                {"counts": pd.DataFrame({"site": ["A", "B"], "fish": [12, 20]})}, path=str(root),
                dataset_id="demo", seed_semantics=seed, seed_verbose=False, **options,
            )
        said = [one for one in caught if "semantic_suggestions.csv" in str(one.message)]
        assert all(one.filename == __file__ for one in said if "prune" not in str(one.message))
        return [str(one.message) for one in said]

    assert write() == []
    return root, write


def shortlists(root):
    return {path.name: path.read_bytes() for path in root.glob("semantic_suggestions*")}


def test_a_file_with_decisions_stays_where_no_new_suggestions_are_made(package):
    root, write = package
    (root / "semantic_suggestions.csv").write_bytes(ACCEPTED)
    for _ in range(2):
        said, = write(overwrite=True)
        assert "records 1 review decision, so it stays in the package" in said
        assert shortlists(root) == {"semantic_suggestions.csv": ACCEPTED}
    assert "no semantic_suggestions.csv" not in (root / "README-review.txt").read_text().lower()


def test_a_file_with_decisions_is_saved_beside_the_new_suggestions(package):
    root, write = package
    path = root / "semantic_suggestions.csv"
    assert write(seed=True, overwrite=True) == []
    new = path.read_bytes()
    second = ACCEPTED + b"demo,counts,site,https://example.org/z,reject,not this\n"
    for old, held in ((ACCEPTED, "records 1 review decision."), (second, "records 2 review decisions.")):
        path.write_bytes(old)
        said, = write(seed=True, overwrite=True)
        assert held in said
    assert "It is now semantic_suggestions-reviewed-2.csv" in said
    assert shortlists(root) == {
        "semantic_suggestions.csv": new,
        "semantic_suggestions-reviewed.csv": ACCEPTED,
        "semantic_suggestions-reviewed-2.csv": second,
    }
    # Another rewrite leaves the saved files.
    assert write(seed=True, overwrite=True) == []
    assert len(shortlists(root)) == 3


@pytest.mark.parametrize("old", [NO_DECISION, b"column_name,iri\nfish,https://example.org/x\n", b""])
def test_an_old_shortlist_with_no_decision_goes_as_before(package, old):
    root, write = package
    path = root / "semantic_suggestions.csv"
    path.write_bytes(old)
    assert write(overwrite=True) == [] and shortlists(root) == {}
    path.write_bytes(old)
    assert write(seed=True, overwrite=True) == [] and list(shortlists(root)) == [path.name]
    assert path.read_bytes() != old


@pytest.mark.parametrize("row", [
    b'demo,counts,fish,"https://example.org/x,accept,checked\n',
    # A decision that is one column too far to the right, and one that is cut off.
    b"demo,counts,fish, caught,,accept,checked\n",
    b"demo,counts,fish,https://example.org/x\n",
])
def test_a_file_that_cannot_be_read_in_full_can_hold_decisions(package, row):
    root, write = package
    damaged = HEADER + row
    (root / "semantic_suggestions.csv").write_bytes(damaged)
    said, = write(overwrite=True)
    assert "could not be read in full and can hold review decisions, so it stays" in said
    assert shortlists(root) == {"semantic_suggestions.csv": damaged}


def test_a_copy_that_cannot_be_written_leaves_the_old_file(package, monkeypatch):
    root, write = package
    (root / "semantic_suggestions.csv").write_bytes(ACCEPTED)
    install = package_io.atomic_write

    def full_disk(payload, path, *args, **options):
        if "reviewed" in str(path):
            raise OSError("No space left on device")
        return install(payload, path, *args, **options)

    monkeypatch.setattr(package_io, "atomic_write", full_disk)
    with pytest.raises(OSError, match="No space left"):
        write(seed=True, overwrite=True)
    assert shortlists(root) == {"semantic_suggestions.csv": ACCEPTED}


def test_prune_still_deletes_after_its_warning(package):
    root, write = package
    (root / "semantic_suggestions.csv").write_bytes(ACCEPTED)
    said, = write(overwrite=True, prune=True)
    assert "prune=True is about to delete semantic_suggestions.csv, which records 1 review decision." in said
    assert shortlists(root) == {}
