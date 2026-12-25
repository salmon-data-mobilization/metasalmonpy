"""Every smn and gcdfo term that the package shows to a reader exists.

People copy examples. The semantic review guide named ``smn:SpawnerAbundance``,
which does not exist, and no test could see it: ``https://w3id.org/smn/<name>``
answers 200 for any name. This compares each name with the term list that
validation uses, and needs no network. Mirrors metasalmon's
``test-shipped-example-terms.R``.

Read here: the README, the guides, the docstrings, every text file under ``data/``
and the three NuSEDS crosswalks. Not read: ``CHANGELOG.md``, which names wrong
terms as history, and comments, which discuss names that are not terms.

Hub item B-462 adds ``test_shared_vocabulary_terms.py``, which checks the full IRIs
in the README, the guides, the code and the CSV and Markdown files of ``data/``. It
does not read short names (``gcdfo:SpawnerAbundance``), which is how the crosswalks
write a term, nor the other files of ``data/``.

A new term fails here until the list has it. That is the rule for examples: strict
validation refuses a term that the list does not have.

*The skip retires when* the list is in ``data/`` (hub item B-462), and the skip can
then be deleted. The list is not read from a metasalmon checkout, because the guide
is corrected in the same change that adds it. *The test retires when* validation
reads these files itself.
"""

from __future__ import annotations

import ast
import csv
import json
import re
from pathlib import Path

import pytest

from metasalmonpy import nuseds

ROOT = Path(__file__).resolve().parent.parent
TERM_LIST = ROOT / "data" / "shared-vocabulary-terms.csv"
NAMESPACES = {"smn": "https://w3id.org/smn/", "gcdfo": "https://w3id.org/gcdfo/salmon#"}

_IRI = re.compile(r"https?://w3id\.org/(?:smn|gcdfo)[/#][^\s\"'<>`|(){}\[\],;\\]*")
_CURIE = re.compile(r"(?<![A-Za-z0-9_:/#.-])(smn|gcdfo):([A-Za-z][A-Za-z0-9_-]*)")

needs_list = pytest.mark.skipif(
    not TERM_LIST.is_file(),
    reason="the list of smn and gcdfo terms is not shipped yet (hub item B-462)",
)


def _terms_in(text):
    """The names in ``text``, each as shown and as the IRI that it stands for."""
    iris = [re.sub(r"[.:]+$", "", iri) for iri in _IRI.findall(text)]
    shown = [(iri, iri) for iri in iris]
    shown += [(f"{p}:{name}", NAMESPACES[p] + name) for p, name in _CURIE.findall(text)]
    return list(dict.fromkeys(shown))


def _problems(text, terms, ontologies=(), data=False):
    """The names in ``text`` that are not current terms.

    ``terms`` gives whether each listed IRI is retired. In data another spelling of a
    real term is a problem too. In prose it is not, because the validation guide
    shows the spellings that validation refuses.
    """
    lower = {iri.lower() for iri in terms}
    found = []
    for shown, iri in _terms_in(text):
        name = re.sub(r"^https?://w3id\.org/(?:smn[/#]|gcdfo/salmon[/#]?|gcdfo[/#])", "", iri)
        # The ontology itself, a version of it, a path below it, or a document.
        if not name or "/" in name or re.fullmatch(r"\d+\.\d+\.\d+", name) or iri in ontologies:
            continue
        namespace = NAMESPACES["smn" if "org/smn" in iri else "gcdfo"]
        if iri in terms:
            if terms[iri]:
                found.append(f"{shown} is retired")
        elif (namespace + name).lower() not in lower:
            found.append(f"{shown} is unlisted")
        elif data:
            found.append(f"{shown} is respelled")
    return found


@pytest.fixture(scope="module")
def shipped():
    with TERM_LIST.open(encoding="utf-8", newline="") as handle:
        terms = {row["iri"]: row["retired"] == "TRUE" for row in csv.DictReader(handle)}
    manifest = json.loads(TERM_LIST.with_suffix(".json").read_text(encoding="utf-8"))
    ontologies = {
        iri for one in manifest["vocabularies"].values() for iri in one.get("ontology_iris", [])
    }
    return terms, ontologies


def _docstrings(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    nodes = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    texts = [ast.get_docstring(node) for node in ast.walk(tree) if isinstance(node, nodes)]
    return "\n".join(text for text in texts if text)


def test_a_name_that_is_not_a_term_is_found():
    terms = {
        "https://w3id.org/gcdfo/salmon#SpawnerAbundance": False,
        "https://w3id.org/gcdfo/salmon#OldStatus": True,
        "https://w3id.org/smn/Stock": False,
    }
    text = "Use `smn:SpawnerAbundance`, or https://w3id.org/gcdfo/salmon#NaturalSpawnerCount."
    assert _problems(text, terms) == [
        "https://w3id.org/gcdfo/salmon#NaturalSpawnerCount is unlisted",
        "smn:SpawnerAbundance is unlisted",
    ]
    assert _problems("x,https://w3id.org/gcdfo/salmon#OldStatus,y", terms) == [
        "https://w3id.org/gcdfo/salmon#OldStatus is retired"
    ]

    # Another spelling of a real term is refused in data and may be shown in prose.
    spelling = "http://w3id.org/smn/Stock"
    assert _problems(spelling, terms, data=True) == [f"{spelling} is respelled"]
    assert _problems(spelling, terms) == []

    # Real terms, and addresses that are not the place of a term.
    fine = (
        "gcdfo:SpawnerAbundance, `smn:Stock`; https://w3id.org/smn/Stock. "
        "https://w3id.org/smn/<name> https://w3id.org/smn/0.0.5 my_smn:thing "
        "https://w3id.org/smn/modules/01-entity-systematics https://w3id.org/smn/research"
    )
    assert _problems(fine, terms, ontologies={"https://w3id.org/smn/research"}, data=True) == []


@needs_list
def test_the_readme_the_guides_and_the_docstrings_name_only_terms_that_exist(shipped):
    texts = {
        path.relative_to(ROOT).as_posix(): path.read_text(encoding="utf-8")
        for path in [ROOT / "README.md", *ROOT.glob("*.qmd"), *(ROOT / "guides").glob("*.qmd")]
    }
    texts.update({path.name: _docstrings(path) for path in ROOT.glob("*.py")})
    # The files were found and their terms were read.
    assert any("https://w3id.org/gcdfo/salmon#SpawnerAbundance" in text for text in texts.values())

    problems = [f"{name}: {one}" for name, text in texts.items() for one in _problems(text, *shipped)]
    assert problems == []


@needs_list
def test_the_shipped_data_files_name_only_terms_that_exist(shipped):
    suffixes = {".csv", ".json", ".md", ".txt", ".yaml", ".yml"}
    texts = {
        path.relative_to(ROOT).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted((ROOT / "data").rglob("*"))
        # The list itself has the retired terms.
        if path.suffix in suffixes and path.stem != TERM_LIST.stem
    }
    assert "https://w3id.org/gcdfo/salmon#SpawnerAbundance" in texts["data/column_dictionary.csv"]

    problems = [
        f"{name}: {one}"
        for name, text in texts.items()
        for one in _problems(text, *shipped, data=not name.endswith(".md"))
    ]
    assert problems == []


@needs_list
@pytest.mark.parametrize(
    "crosswalk",
    [
        nuseds.nuseds_enumeration_method_crosswalk,
        nuseds.nuseds_estimate_method_crosswalk,
        nuseds.nuseds_estimate_classification_crosswalk,
    ],
)
def test_the_nuseds_crosswalks_name_only_current_terms(crosswalk, shipped):
    values = [str(value) for value in crosswalk()["ontology_term"].dropna() if str(value)]
    assert len(values) > 5
    # Every value is read as a term, so none is passed over as text.
    text = "\n".join(values)
    assert {shown for shown, _ in _terms_in(text)} == set(values)
    assert _problems(text, *shipped, data=True) == []
