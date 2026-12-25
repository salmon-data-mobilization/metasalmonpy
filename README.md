# metasalmonpy

Python implementation of the
[metasalmon](https://github.com/salmon-data-mobilization/metasalmon) workflows
for Salmon Data Packages (SDPs). It provides the same core package-creation,
semantic-review, term-governance, validation, and EDH metadata lifecycle for
Python users.

[Documentation](https://salmon-data-mobilization.github.io/metasalmonpy/) |
[API reference](https://salmon-data-mobilization.github.io/metasalmonpy/reference/) |
[Issue tracker](https://github.com/salmon-data-mobilization/metasalmonpy/issues)

## Installation

Install the released package from its tagged source archive:

```bash
python -m pip install \
  "metasalmonpy @ https://github.com/salmon-data-mobilization/metasalmonpy/archive/refs/tags/v0.6.3.tar.gz"
```

The package version is a claim of behavioural parity with metasalmon; see the
[parity guide](guides/parity.qmd). A checkout of `main` can contain unreleased
changes even while reporting the released version. The tagged archive pins the
package source; no wheel release asset or local Git installation is required.
Lock dependencies separately when reproducing a complete environment.

For development:

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -e ".[test]"
```

The core package requires pandas and Requests. The default selected semantic-IRI
verifier adds its HTTPX backend through the optional `verify` extra:

```bash
pip install -e ".[verify]"
```

For packages without `metadata/eml-mapping.yml`, `verify_sdp_semantic_iris()`
with an injected `requester` remains available with core dependencies alone.
A present sidecar uses the existing native YAML parser, requiring PyYAML from
`pip install -e ".[eml]"`; its explicit supported `semantic_review.path`
selects the reviewed ledger. Using the default requester without `[verify]`,
or reading a sidecar without PyYAML, raises an installation message before
requests or report replacement. Development transport tests use
`pip install -e ".[test,verify]"`; mapped-sidecar controls also need `[eml]`.
Core tests still collect, skipping only controls for missing optional backends.

## Quickstart

```python
import pandas as pd
from metasalmonpy import create_sdp, validate_salmon_datapackage

df = pd.DataFrame({"species": ["Coho", "Chinook"], "count": [100, 200]})
package_path = create_sdp(
    df,
    path="demo-sdp",
    dataset_id="demo",
    table_id="observations",
    seed_semantics=False,
)

# After reviewing metadata and replacing MISSING/REVIEW values:
validate_salmon_datapackage(package_path, require_iris=True)
```

If you edited the metadata CSVs in a spreadsheet, [rewrite the package](guides/edh-validation.qmd#rewrite-the-package) before strict validation, so that `datapackage.json` agrees with them.

Strict validation also refuses an `smn` or `gcdfo` IRI that names no term. `review_metadata()` lists it where a `set_sdp_*()` call can correct it. In another file, such as the reviewed-selections ledger, only the message of `validate_salmon_datapackage()` names it, with its file, row and field. Those addresses answer for any name, so an IRI that opens in a browser is not shown to be a term by that. Validation compares each one with a list of the two vocabularies' terms that ships with the package, and needs no network to do it.

`create_sdp()` writes data under `data/`, metadata under `metadata/`, a
Frictionless `datapackage.json`, and a review checklist. Use
`write_salmon_datapackage()` when the metadata tables are already prepared.
The previous `create_salmon_datapackage*()` names remain as deprecated
compatibility aliases.

## Semantic review

Deterministic retrieval remains the default. LLM review is strictly opt-in:
context files never enable it by themselves, and context inputs must be local
paths rather than parsed pandas/XML objects.

```python
from metasalmonpy import infer_dictionary, suggest_semantics

dictionary = infer_dictionary(
    df,
    dataset_id="demo",
    table_id="observations",
)

reviewed = suggest_semantics(
    df,
    dictionary,
    sources=["smn"],  # Explicit sources are a strict allowlist, including retries.
    llm_assess=True,
    llm_provider="openrouter",
    llm_context_files=["data-dictionary.csv"],
)

suggestions = reviewed.attrs["semantic_suggestions"]
assessments = reviewed.attrs["semantic_llm_assessments"]
```

Measurement candidates are reviewed as six-slot bundles: variable, property,
entity, unit, constraint, and statistical modifier. (sdp-0.3.0 removed the
dictionary method slot; the `method` role survives for `codes.csv` term
targets.) The stable 30-column assessment schema
records retries and escalation provenance. Provider failures preserve the
deterministic shortlist, and conservative validators can downgrade unsupported
acceptances without inventing or substituting terms.

Use `detect_semantic_term_gaps()` to combine candidate gaps with final
`request_new_term` decisions. `render_ontology_term_request()` supports SMN,
GCDFO, and local-profile routing; submission always requires explicit curator
confirmation. `chat_decomposition()` provides a resumable interactive review
for a measurement column.

The optional `context` extra adds Excel and PDF context readers:

```bash
pip install -e ".[context,test]"
```

## Access private CSVs from GitHub

```python
from metasalmonpy import github_raw_url, read_github_csv

# Token discovery checks GITHUB_PAT/GH_TOKEN or your git credential store.
# Run metasalmon::ms_setup_github() once in R to create/store a PAT with repo scope.

dim_date = read_github_csv(
    "data/gold/dimension_tables/dim_date.csv",
    repo="dfo-pacific-science/qualark-data",
)
dim_date_pinned = read_github_csv(
    "data/gold/dimension_tables/dim_date.csv",
    ref="v0.3.0",
    repo="dfo-pacific-science/qualark-data",
)

print(
    github_raw_url(
        "data/gold/dimension_tables/dim_date.csv",
        repo="dfo-pacific-science/qualark-data",
    )
)
```

## Running tests

```bash
.venv/bin/python -m pytest -q
.venv/bin/python tests/smoke.py
```

Tests and CI use deterministic injected provider adapters. They blank provider
credentials and never spend OpenAI/OpenRouter credits. Live-provider evaluation
is a separate, explicitly invoked maintainer check.

## Building the documentation

Install [Quarto](https://quarto.org/docs/get-started/) and the documentation
extra, then generate the API pages and render the site:

```bash
python -m pip install -e ".[docs]"
python -m quartodoc build
quarto render
```

The source site is `_quarto.yml`, `index.qmd`, `getting-started.qmd`,
`guides/`, and public Python docstrings. `reference/`, `_sidebar.yml`, and
`_site/` are generated.

## Compatibility

- This package's version number is a **parity claim**: it names the metasalmon
  release whose functionality it actually delivers. The number itself lives in
  `pyproject.toml` and in `AGENTS.md`'s mirror contract, and is stated for
  readers in the [R and Python parity guide](guides/parity.qmd); this line
  deliberately no longer restates it, having said `0.1.6` for the three releases
  after 0.1.6.
- The R package remains the normative SDP/ontology contract. Python-native
  implementation details and test harnesses intentionally differ where the
  public behavior does not.

## Extras
- Validate metadata CSVs: `python -m metasalmonpy.scripts.validate_sdp --dataset metadata/dataset.csv --tables metadata/tables.csv --dictionary metadata/column_dictionary.csv [--codes metadata/codes.csv] [--require-semantics]`
- Draft a new term request: `python -m metasalmonpy.scripts.draft_new_term --label "<label>" --definition "<definition>" --term-type skos_concept --parent-iri <iri>`
- Enable term search cache: set `METASALMONPY_CACHE=1` (read at call time; the
  pre-rename `SALMONPY_CACHE` spelling still works with a `DeprecationWarning`
  until the first release after the S10 parity release)
- Check explicitly for a newer release: `python -c "import metasalmonpy; print(metasalmonpy.check_for_updates())"`

## Releasing

The public distribution currently uses GitHub Releases rather than PyPI.
Release tags match the package version and include both the source distribution
and wheel produced by `python -m build`.
