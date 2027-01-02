"""Tests for ``write_sdp_semantic_closure()`` (metasalmon backlog #116, hub B-165).

The load-bearing assertion in most of these is not "a file appeared" but "the
validator that previously had no producer accepts what the producer wrote":
``eml._read_vocabulary()`` and ``eml._read_semantic_review()`` are the two gates
that made this gap visible, so they are the oracle here.

Every test is offline. ``search_fn`` is injected, so no test reaches w3id.org.

Mirrors ``tests/testthat/test-semantic-closure.R``, test for test, against the
same package shape: the bundled ``tests/data/eml/sdp-default`` fixture has the
four vocabulary rows and five review targets R's ``make_eml_test_sdp()`` builds,
including the one row that makes the two canonical sets differ.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import warnings
from pathlib import Path

import pandas as pd
import pytest

from metasalmonpy import (
    InvalidUTF8Error,
    read_salmon_datapackage,
    render_ontology_term_request,
    write_salmon_datapackage,
    write_sdp_semantic_closure,
    write_sdp_observation_structures,
)
from metasalmonpy import eml as eml_module
from metasalmonpy import semantic_closure as closure_module
from metasalmonpy.sdp_methods import SdpExtensionError
from metasalmonpy.term_requests import GAP_COLUMNS
from metasalmonpy.term_search import _search_failed_sources
from metasalmonpy.term_search_smn import _is_retired_term, _mark_retired_term

_DATA_DIR = Path(__file__).parent / "data" / "eml"

OBSERVED_IRI = "https://w3id.org/smn/ObservedRateOrAbundance"
STOCK_IRI = "https://w3id.org/smn/Stock"
OBSERVATION_IRI = "https://w3id.org/smn/Observation"
INVENTED_IRI = "https://w3id.org/smn/NoSuchTermHere"
QUANTITY_KIND_IRI = "http://qudt.org/vocab/quantitykind/Count"
UNIT_IRI = "http://qudt.org/vocab/unit/COUNT"


def _yaml_available() -> bool:
    try:
        import yaml  # noqa: F401
    except ImportError:
        return False
    return True


# The fixture package carries a reviewed EML sidecar, and the producer reads the
# closure paths out of it rather than guessing them, so every test built on that
# fixture needs PyYAML. The two tests at the end of this file are the ones that
# must run on BOTH dependency legs: a package with no sidecar needs no extra at
# all, and a package with one gets an error naming the extra rather than a
# silent fallback to the default paths.
_REQUIRES_YAML = pytest.mark.skipif(
    not _yaml_available(),
    reason="the reviewed EML sidecar needs PyYAML (the metasalmonpy[eml] extra)",
)


def _sdp(tmp_path: Path, measurement_term_iri: str = OBSERVED_IRI) -> str:
    """A copy of the bundled fixture, with the closure the fixture ships removed.

    Clearing is deliberate: a test must not be able to pass by reading what the
    fixture already put there.
    """
    target = tmp_path / "sdp"
    shutil.copytree(_DATA_DIR / "sdp-default", target)
    os.unlink(target / "metadata" / "semantic_vocabulary.csv")
    os.unlink(target / "reviewed_semantic_selections.csv")
    if measurement_term_iri != OBSERVED_IRI:
        dictionary_path = target / "metadata" / "column_dictionary.csv"
        dictionary_path.write_text(
            dictionary_path.read_text(encoding="utf-8").replace(
                OBSERVED_IRI, measurement_term_iri
            ),
            encoding="utf-8",
        )
    return str(target)


def _procedure_sdp(tmp_path: Path) -> str:
    """Bind a row-varying code column to the count measure as usedProcedure."""
    path = _sdp(tmp_path)
    pkg = read_salmon_datapackage(path)
    resources = dict(pkg["resources"])
    resources["counts"] = resources["counts"].assign(
        estimate_method=["mark_recapture", "expanded_count"]
    )
    dictionary = pd.concat(
        [
            pkg["dictionary"],
            pd.DataFrame(
                [
                    {
                        "dataset_id": "demo-salmon-2026",
                        "table_id": "counts",
                        "column_name": "estimate_method",
                        "column_label": "Estimate method",
                        "column_description": "Row-varying count estimation procedure.",
                        "column_role": "categorical",
                        "value_type": "string",
                        "term_type": "skos_concept",
                        "required": True,
                    }
                ]
            ),
        ],
        ignore_index=True,
    )
    codes = pd.DataFrame(
        [
            {
                "dataset_id": "demo-salmon-2026",
                "table_id": "counts",
                "column_name": "estimate_method",
                "code_value": "mark_recapture",
                "code_label": "Mark-recapture estimate",
                "code_description": "Mark-recapture procedure",
                "term_iri": "https://example.org/methods/mark-recapture",
                "term_type": "owl_named_individual",
            },
            {
                "dataset_id": "demo-salmon-2026",
                "table_id": "counts",
                "column_name": "estimate_method",
                "code_value": "expanded_count",
                "code_label": "Expanded count",
                "code_description": "Expanded-count procedure",
                "term_iri": "https://example.org/methods/expanded-count",
                "term_type": "owl_named_individual",
            },
        ],
        columns=list(pkg["codes"].columns),
    )
    # The package writer owns only SDP data/metadata and keeps the EML sidecar.
    write_salmon_datapackage(
        resources, pkg["dataset"], pkg["tables"], dictionary, codes,
        path=path, overwrite=True,
    )
    write_sdp_observation_structures(
        path,
        structures=pd.DataFrame(
            [
                {
                    "dataset_id": "demo-salmon-2026",
                    "table_id": "counts",
                    "observation_structure_id": "count_by_record",
                    "structure_label": "Count by record",
                    "structure_description": "One count observation per record.",
                }
            ]
        ),
        components=pd.DataFrame(
            [
                {
                    "dataset_id": "demo-salmon-2026",
                    "table_id": "counts",
                    "observation_structure_id": "count_by_record",
                    "component_order": order,
                    "column_name": column,
                    "component_role": role,
                    "component_relation_iri": relation,
                    "required_when_observed": True,
                }
                for order, column, role, relation in (
                    (1, "record_id", "dimension", ""),
                    (2, "count", "measure", ""),
                    (
                        3, "estimate_method", "attribute",
                        "http://www.w3.org/ns/sosa/usedProcedure",
                    ),
                )
            ]
        ),
    )
    return path


def _search_index() -> pd.DataFrame:
    """A deterministic stand-in index for ``find_terms()``, keyed by query text.

    Keyed by the query so that the IRI-to-query derivation is exercised rather
    than bypassed.
    """
    return pd.DataFrame(
        [
            {
                "query": "observed rate or abundance",
                "iri": OBSERVED_IRI,
                "label": "Observed rate or abundance",
                "definition": "An empirically observed compound measurement variable.",
                "source": "smn",
                "ontology": "smn",
                "resource_kind": "Class",
                "type_iris": "http://www.w3.org/2002/07/owl#Class",
            },
            {
                "query": "stock",
                "iri": STOCK_IRI,
                "label": "Stock",
                "definition": "An operationally defined grouping of salmon.",
                "source": "smn",
                "ontology": "smn",
                "resource_kind": "Class",
                "type_iris": "http://www.w3.org/2002/07/owl#Class",
            },
            {
                "query": "observation",
                "iri": OBSERVATION_IRI,
                "label": "Observation",
                "definition": "An act of observing a property of a feature of interest.",
                "source": "smn",
                "ontology": "smn",
                "resource_kind": "Class",
                "type_iris": "http://www.w3.org/2002/07/owl#Class",
            },
        ]
    )


def _search_stub(index: pd.DataFrame = None, calls: list = None):
    frame = _search_index() if index is None else index

    def search_fn(query, role=None, sources=None):
        if calls is not None:
            calls.append(query)
        hits = frame[frame["query"] == query].drop(columns=["query"]).copy()
        hits["score"] = [0.9] * len(hits)
        return hits.reset_index(drop=True)

    return search_fn


def _procedure_search_stub(calls: list):
    """Find code-resolved procedures only when the closure searches as method."""
    baseline = _search_stub()
    procedures = {
        "expanded count": {
            "iri": "https://example.org/methods/expanded-count",
            "label": "Expanded count",
            "definition": "An expanded-count abundance estimation procedure.",
        },
        "mark recapture": {
            "iri": "https://example.org/methods/mark-recapture",
            "label": "Mark-recapture estimate",
            "definition": "A mark-recapture abundance estimation procedure.",
        },
    }

    def search_fn(query, role=None, sources=None):
        calls.append((query, role))
        if role == "method" and query in procedures:
            return pd.DataFrame(
                [
                    {
                        **procedures[query],
                        "source": "smn",
                        "ontology": "smn",
                        "resource_kind": "Concept",
                        "type_iris": "http://www.w3.org/ns/sosa/Procedure",
                        "score": 0.9,
                    }
                ]
            )
        return baseline(query, role=role, sources=sources)

    return search_fn


def _degraded_stub(failed: str = "gcdfo"):
    """An empty result carrying the failed-source diagnostics ``find_terms()`` attaches.

    This is the harder half: the call returns normally, and only the attribute
    says the answer is unknown.
    """

    def search_fn(query, role=None, sources=None):
        hits = pd.DataFrame(
            columns=[
                "label",
                "iri",
                "definition",
                "source",
                "ontology",
                "resource_kind",
                "type_iris",
                "score",
            ]
        )
        hits.attrs["diagnostics"] = pd.DataFrame(
            [
                {
                    "source": failed,
                    "query": query,
                    "status": "http_error",
                    "count": 0,
                    "elapsed_secs": 0.0,
                    "error": "HTTP 503",
                }
            ]
        )
        return hits

    return search_fn


def _qudt_evidence() -> pd.DataFrame:
    """The two QUDT rows the fixture's dictionary uses.

    QUDT is not a searchable source, so this is what a hand-authored ``evidence``
    row looks like.
    """
    return pd.DataFrame(
        [
            {
                "iri": QUANTITY_KIND_IRI,
                "label": "Count",
                "definition": "A quantity kind for counts.",
                "source": "qudt",
                "ontology": "qudt",
                "resource_kind": "QuantityKind",
                "type_iris": "http://qudt.org/schema/qudt/QuantityKind",
                "native_type": "qudt:QuantityKind",
                "source_url": "https://qudt.org/3.1.1/vocab/quantitykind/",
                "confidence": "high",
                "review_rationale": "The column contains abundance counts.",
            },
            {
                "iri": UNIT_IRI,
                "label": "Count",
                "definition": "A counting unit.",
                "source": "qudt",
                "ontology": "qudt",
                "resource_kind": "Unit",
                "type_iris": "http://qudt.org/schema/qudt/Unit",
                "native_type": "qudt:Unit",
                "source_url": "https://qudt.org/3.1.1/vocab/unit/",
                "confidence": "high",
                "review_rationale": "The values use the reviewed counting unit.",
            },
        ]
    )


def _judgements(rows) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {"iri": iri, "confidence": confidence, "review_rationale": rationale}
            for iri, confidence, rationale in rows
        ]
    )


def _reviewed_evidence() -> pd.DataFrame:
    """What a reviewer actually supplies.

    The QUDT rows in full, plus their own judgement on every other target. Term
    evidence for the smn IRIs is left to the search, which is the division of
    labour the function is built around.
    """
    return pd.concat(
        [
            _qudt_evidence(),
            _judgements(
                [
                    (
                        OBSERVED_IRI,
                        "medium",
                        "The reviewed measurement type is intentionally broad.",
                    ),
                    (STOCK_IRI, "high", "The counts describe a salmon stock."),
                    (OBSERVATION_IRI, "high", "The row grain is an observation."),
                ]
            ),
        ],
        ignore_index=True,
    )


def _unresolvable_evidence() -> pd.DataFrame:
    """Every rationale supplied, so the only warning a run can raise is the gap."""
    return pd.concat(
        [
            _reviewed_evidence(),
            _judgements(
                [(INVENTED_IRI, "low", "Placeholder selection pending a minted term.")]
            ),
        ],
        ignore_index=True,
    )


def _full_evidence() -> pd.DataFrame:
    smn = []
    for iri, label, definition, confidence, rationale in (
        (
            OBSERVED_IRI,
            "Observed rate or abundance",
            "An empirically observed compound measurement variable.",
            "medium",
            "The reviewed measurement type is intentionally broad.",
        ),
        (
            STOCK_IRI,
            "Stock",
            "An operationally defined grouping of salmon.",
            "high",
            "The counts describe a salmon stock.",
        ),
        (
            OBSERVATION_IRI,
            "Observation",
            "An act of observing a property of a feature of interest.",
            "high",
            "The row grain is an observation.",
        ),
    ):
        smn.append(
            {
                "iri": iri,
                "label": label,
                "definition": definition,
                "source": "smn",
                "ontology": "smn",
                "resource_kind": "Class",
                "type_iris": "http://www.w3.org/2002/07/owl#Class",
                "native_type": "owl:Class",
                "source_url": "https://w3id.org/smn/",
                "confidence": confidence,
                "review_rationale": rationale,
            }
        )
    return pd.concat([_qudt_evidence(), pd.DataFrame(smn)], ignore_index=True)


def _file_sha256(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def test_the_vocabulary_field_order_matches_the_digest_verifier_exactly():
    # The digest is over these ten values joined by "\r". If the producer's field
    # list and the verifier's ever diverged, every hash the producer writes would
    # be wrong and ``_read_vocabulary()`` would reject a file it should accept,
    # with a message that does not say why.
    #
    # Python can import the verifier's own tuple, so the producer derives its
    # list rather than restating it and the two cannot diverge at all. R keeps a
    # second copy and pins it by evaluating the verifier's body, because R has no
    # way to reach a constant inside a function. This asserts the derivation, so
    # that replacing it with a literal fails here.
    assert closure_module._VOCABULARY_FIELDS == tuple(
        eml_module._VOCABULARY_SNAPSHOT_FIELDS
    )
    assert closure_module._VOCABULARY_FIELDS[0] == "iri"
    assert len(closure_module._VOCABULARY_FIELDS) == 10


@_REQUIRES_YAML
def test_the_two_canonical_sets_differ_and_the_producer_derives_both(tmp_path):
    path = _sdp(tmp_path)

    closure = write_sdp_semantic_closure(
        path,
        evidence=_reviewed_evidence(),
        search_fn=_search_stub(),
        quiet=True,
    )

    # The bundled-fixture difference, which is the same shape the shipped Fraser
    # coho example has: the table-level observation unit is a review target and
    # not a measurement vocabulary term.
    assert set(closure["review_targets"]["iri"]) - set(
        closure["measurement_iris"]
    ) == {OBSERVATION_IRI}
    assert set(closure["measurement_iris"]) - set(
        closure["review_targets"]["iri"]
    ) == set()
    assert len(closure["vocabulary"]) == 4
    assert len(closure["review"]) == 5
    assert len(closure["gaps"]) == 0


@_REQUIRES_YAML
def test_a_code_resolved_procedure_is_a_vocabulary_term_and_never_a_review_target(tmp_path):
    import yaml

    path = _procedure_sdp(tmp_path)
    procedures = {
        "https://example.org/methods/expanded-count",
        "https://example.org/methods/mark-recapture",
    }
    calls = []
    # Neither procedure has a review-target row or hand-supplied evidence.
    # Its vocabulary row must come from a method-role search result.
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        closure = write_sdp_semantic_closure(
            path,
            evidence=_reviewed_evidence(),
            search_fn=_procedure_search_stub(calls),
            quiet=True,
        )

    assert set(closure["measurement_iris"]) - set(
        closure["review_targets"]["iri"]
    ) == procedures
    assert set(closure["review_targets"]["iri"]) - set(
        closure["measurement_iris"]
    ) == {OBSERVATION_IRI}

    vocabulary = eml_module._read_character_csv(closure["files"]["vocabulary"])
    review = eml_module._read_character_csv(closure["files"]["review"])
    assert procedures <= set(vocabulary["iri"])
    assert procedures.isdisjoint(review["iri"])
    assert len(vocabulary) == 6
    assert len(review) == 5
    assert len(closure["gaps"]) == 0

    # A wrong fallback role produces no procedure hit in this stub, so the
    # test fails on the role decision as well as on the written file contents.
    for query in ("expanded count", "mark recapture"):
        assert [role for searched, role in calls if searched == query] == ["method"]

    pkg = read_salmon_datapackage(path)
    with open(Path(path) / "metadata" / "eml-mapping.yml", encoding="utf-8") as handle:
        mapping = yaml.safe_load(handle)
    assert len(eml_module._read_vocabulary(Path(path), pkg, mapping)) == 6
    assert len(eml_module._read_semantic_review(Path(path), pkg, mapping)) == 5


@_REQUIRES_YAML
@pytest.mark.parametrize("report_kind", ["gaps", "incomplete"])
def test_procedure_reports_use_carrying_code_addresses(tmp_path, report_kind):
    """B-266: mirror both outcomes of R B-265's first public control."""
    path = _procedure_sdp(tmp_path)
    codes = read_salmon_datapackage(path)["codes"]
    if report_kind == "gaps":
        # Make code and IRI ordering disagree: R B-265 orders addresses by
        # code_value before IRI, and the ordinary fixture cannot tell them apart.
        codes["term_iri"] = list(reversed(codes["term_iri"]))
        codes.to_csv(Path(path) / "metadata" / "codes.csv", index=False, na_rep="")
    procedures = set(codes["term_iri"])
    search = _search_stub() if report_kind == "gaps" else _procedure_search_stub([])

    def search_without_definitions(query, role=None, sources=None):
        hits = search(query, role=role, sources=sources)
        hits.loc[hits["iri"].isin(procedures), "definition"] = ""
        return hits

    with warnings.catch_warnings(record=True) as messages:
        warnings.simplefilter("always")
        closure = write_sdp_semantic_closure(
            path, evidence=_reviewed_evidence(),
            search_fn=search_without_definitions, quiet=True,
        )
    iri_field = "unresolved_iri" if report_kind == "gaps" else "iri"
    rows = closure[report_kind]
    rows = rows[rows[iri_field].isin(procedures)]
    carrying = codes.set_index("term_iri").loc[list(rows[iri_field])]
    assert len(rows) == 2
    assert list(rows["target_sdp_field"]) == ["term_iri"] * 2
    assert list(rows["target_sdp_file"]) == ["codes.csv"] * 2
    for field in ["dataset_id", "table_id", "column_name", "code_value"]:
        assert list(rows[field]) == list(carrying[field])
    keys = ["/".join(str(row[field]) for field in
                     ["dataset_id", "table_id", "column_name", "code_value"])
            for row in carrying.to_dict("records")]
    assert list(rows["target_row_key"]) == keys
    warning_text = "\n".join(str(message.message) for message in messages)
    assert "codes.csv term_iri" in warning_text
    assert all(key in warning_text for key in keys)
    if report_kind == "gaps":
        assert list(rows["code_value"]) == sorted(codes["code_value"])
        assert all("term_iri" in value for value in rows["placement_rationale"])
        assert all("method_iri" not in value for value in rows["placement_rationale"])
        requests = render_ontology_term_request(rows, scope="smn", ask=False)
        assert list(requests["target_row_key"]) == keys


@_REQUIRES_YAML
def test_shared_procedure_iri_keeps_every_code_address(tmp_path):
    """B-266: an IRI is unique; its carrying package rows need not be."""
    path = _procedure_sdp(tmp_path)
    codes = read_salmon_datapackage(path)["codes"]
    codes.loc[codes.index[1], "term_iri"] = codes["term_iri"].iloc[0]
    codes.to_csv(Path(path) / "metadata" / "codes.csv", index=False, na_rep="")
    with warnings.catch_warnings(record=True) as messages:
        warnings.simplefilter("always")
        closure = write_sdp_semantic_closure(
            path, evidence=_reviewed_evidence(), search_fn=_search_stub(), quiet=True,
        )
    gaps = closure["gaps"]
    gaps = gaps[gaps["unresolved_iri"] == codes["term_iri"].iloc[0]]
    keys = {"/".join(str(row[field]) for field in
                    ["dataset_id", "table_id", "column_name", "code_value"])
            for row in codes.to_dict("records")}
    assert len(gaps) == 2
    assert set(gaps["target_row_key"]) == keys
    assert set(gaps["code_value"]) == set(codes["code_value"])
    assert set(gaps["target_sdp_field"]) == {"term_iri"}
    requests = render_ontology_term_request(gaps, scope="smn", ask=False)
    assert len(requests) == 2
    assert set(requests["target_row_key"]) == keys
    assert requests["request_body"].nunique() == 2
    warning_text = "\n".join(str(message.message) for message in messages)
    assert "1 canonical measurement IRI(s)" in warning_text
    assert "2 package address(es)" in warning_text


@pytest.mark.parametrize("codes", [
    None,
    pd.DataFrame({"term_iri": [INVENTED_IRI]}),
    pd.DataFrame([{
        "dataset_id": "dataset", "table_id": "table", "column_name": "column",
        "code_value": "code", "term_iri": STOCK_IRI,
    }]),
])
def test_code_only_context_refuses_a_fictional_address(codes):
    with pytest.raises(ValueError, match="codes.csv"):
        closure_module._target_context(
            INVENTED_IRI, pd.DataFrame(columns=["iri"]), pd.DataFrame(), codes,
        )


def test_code_context_uses_the_dataset_qualified_parent_and_code_label_fallback():
    parents = pd.DataFrame([
        {"dataset_id": "other", "table_id": "table", "column_name": "column",
         "column_label": "Wrong parent", "column_description": "Wrong description"},
        {"dataset_id": "dataset", "table_id": "table", "column_name": "column",
         "column_label": "Right parent", "column_description": "Right description"},
    ])
    codes = pd.DataFrame([
        {"dataset_id": "dataset", "table_id": "table", "column_name": "column",
         "code_value": value, "term_iri": INVENTED_IRI,
         "code_label": "", "code_description": ""}
        for value in ["z", "a"]
    ])
    contexts = closure_module._target_context(
        INVENTED_IRI, pd.DataFrame(columns=["iri"]), parents, codes,
    )
    assert [row["code_value"] for row in contexts] == ["a", "z"]
    assert [row["target_label"] for row in contexts] == ["a", "z"]
    assert [row["label"] for row in contexts] == ["Right parent"] * 2
    assert [row["target_description"] for row in contexts] == ["Right description"] * 2


@_REQUIRES_YAML
def test_both_written_files_satisfy_the_validators_that_had_no_producer(tmp_path):
    import yaml

    path = _sdp(tmp_path)

    # No warning: nothing is unresolved and every rationale was supplied.
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        closure = write_sdp_semantic_closure(
            path,
            evidence=_reviewed_evidence(),
            search_fn=_search_stub(),
            quiet=True,
        )

    assert Path(closure["files"]["vocabulary"]).is_file()
    assert Path(closure["files"]["review"]).is_file()

    pkg = read_salmon_datapackage(path)
    with open(Path(path) / "metadata" / "eml-mapping.yml", encoding="utf-8") as handle:
        mapping = yaml.safe_load(handle)

    # These two calls are the point of the item: before it, nothing in the
    # package could produce a file either of them accepts.
    vocabulary = eml_module._read_vocabulary(Path(path), pkg, mapping)
    assert len(vocabulary) == 4
    review = eml_module._read_semantic_review(Path(path), pkg, mapping)
    assert len(review) == 5
    assert list(review["decision"]) == ["accepted"] * 5


@_REQUIRES_YAML
def test_the_sidecar_digests_are_rewritten_so_no_user_hand_writes_one(tmp_path):
    import yaml

    path = _sdp(tmp_path)

    closure = write_sdp_semantic_closure(
        path,
        evidence=_reviewed_evidence(),
        search_fn=_search_stub(),
        quiet=True,
    )

    with open(Path(path) / "metadata" / "eml-mapping.yml", encoding="utf-8") as handle:
        mapping = yaml.safe_load(handle)
    assert mapping["semantic_vocabulary"]["sha256"] == _file_sha256(
        closure["files"]["vocabulary"]
    )
    assert mapping["semantic_review"]["sha256"] == _file_sha256(
        closure["files"]["review"]
    )
    # Every row's own snapshot digest, recomputed from the row as written.
    written = eml_module._read_character_csv(closure["files"]["vocabulary"])
    expected = [
        eml_module._vocabulary_snapshot_sha256(written.iloc[index].to_dict())
        for index in range(len(written))
    ]
    assert list(written["reviewed_snapshot_sha256"]) == expected


@_REQUIRES_YAML
def test_an_unresolvable_iri_becomes_a_gap_and_both_files_are_still_written(tmp_path):
    import yaml

    path = _sdp(tmp_path, measurement_term_iri=INVENTED_IRI)

    # The stub knows nothing about the invented IRI, so its evidence cannot be
    # resolved and no ``evidence`` row supplies it. A rationale IS supplied for
    # it, so the gap warning is the only warning this call can raise.
    with pytest.warns(RuntimeWarning, match="could not be resolved"):
        closure = write_sdp_semantic_closure(
            path,
            evidence=_unresolvable_evidence(),
            search_fn=_search_stub(),
            quiet=True,
        )

    # GAP, NOT ABORT: the files exist.
    assert Path(closure["files"]["vocabulary"]).is_file()
    assert Path(closure["files"]["review"]).is_file()
    assert len(closure["review"]) == 5

    # And the gap is in the shape the term-request pipeline consumes.
    gaps = closure["gaps"]
    assert len(gaps) == 1
    assert list(gaps["unresolved_iri"]) == [INVENTED_IRI]
    assert list(gaps["gap_detection_basis"]) == ["no_candidates"]
    assert list(gaps["target_sdp_field"]) == ["term_iri"]
    assert list(gaps["dictionary_role"]) == ["variable"]
    assert list(gaps["candidate_count"]) == [0]
    # The IRI's own namespace says where the term would have to be minted.
    assert list(gaps["placement_recommendation"]) == ["smn"]
    assert set(GAP_COLUMNS) <= set(gaps.columns)

    # The unresolved row is omitted rather than invented, so the vocabulary is
    # short by exactly one and the EML gate says so in the same terms.
    assert len(closure["vocabulary"]) == 3
    assert INVENTED_IRI not in set(closure["vocabulary"]["iri"])
    pkg = read_salmon_datapackage(path)
    with open(Path(path) / "metadata" / "eml-mapping.yml", encoding="utf-8") as handle:
        mapping = yaml.safe_load(handle)
    with pytest.raises(ValueError, match="canonical measurement IRI"):
        eml_module._read_vocabulary(Path(path), pkg, mapping)


@_REQUIRES_YAML
def test_the_gap_table_is_accepted_by_render_ontology_term_request(tmp_path):
    path = _sdp(tmp_path, measurement_term_iri=INVENTED_IRI)

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        closure = write_sdp_semantic_closure(
            path,
            evidence=_unresolvable_evidence(),
            search_fn=_search_stub(),
            quiet=True,
        )
    requests = render_ontology_term_request(closure["gaps"], ask=False)
    assert len(requests) >= 1
    assert "request_scope" in requests.columns


@_REQUIRES_YAML
def test_no_llm_request_is_constructed_on_the_closure_path(tmp_path, monkeypatch):
    path = _sdp(tmp_path)

    # A raising binding on the one function that performs the provider call is
    # the sentinel: if anything on this path reached the LLM, this test fails.
    from metasalmonpy import llm_review

    def explode(*args, **kwargs):  # pragma: no cover - must never run
        raise AssertionError("LLM review must never run on the closure path.")

    monkeypatch.setattr(llm_review, "request_json", explode)
    monkeypatch.setattr(llm_review, "_request_json_with_retries", explode)

    closure = write_sdp_semantic_closure(
        path,
        evidence=_reviewed_evidence(),
        search_fn=_search_stub(),
        quiet=True,
    )
    assert len(closure["vocabulary"]) == 4


@_REQUIRES_YAML
def test_fully_hand_supplied_evidence_runs_no_search_at_all(tmp_path):
    path = _sdp(tmp_path)

    def explode(*args, **kwargs):  # pragma: no cover - must never run
        raise AssertionError("search_fn must not be called.")

    closure = write_sdp_semantic_closure(
        path,
        evidence=_full_evidence(),
        search_fn=explode,
        quiet=True,
    )
    assert len(closure["vocabulary"]) == 4
    assert len(closure["gaps"]) == 0
    assert len(closure["placeholders"]) == 0


@_REQUIRES_YAML
def test_the_iri_local_name_is_the_query_when_no_review_trail_exists(tmp_path):
    path = _sdp(tmp_path)
    calls: list = []

    write_sdp_semantic_closure(
        path,
        evidence=_reviewed_evidence(),
        search_fn=_search_stub(calls=calls),
        quiet=True,
    )
    # ``ObservedRateOrAbundance`` -> "observed rate or abundance", ``Stock`` ->
    # "stock". Recovering the reviewer's query from the IRI they accepted is what
    # makes evidence re-resolvable without asking the user to restate it.
    assert "observed rate or abundance" in calls
    assert "stock" in calls
    # QUDT rows are fully supplied, so they are never searched.
    assert "count" not in calls


@_REQUIRES_YAML
def test_a_recorded_decision_reason_becomes_the_review_rationale(tmp_path):
    path = _sdp(tmp_path)
    pd.DataFrame(
        [
            {
                "dataset_id": "demo-salmon-2026",
                "table_id": "counts",
                "column_name": "count",
                "target_sdp_field": "term_iri",
                "iri": OBSERVED_IRI,
                "search_query": "observed rate or abundance",
                "decision": "accepted",
                "decision_reason": "Chosen during review because the grain is a rate.",
            }
        ]
    ).to_csv(Path(path) / "semantic_suggestions.csv", index=False)

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        closure = write_sdp_semantic_closure(
            path,
            evidence=_qudt_evidence(),
            search_fn=_search_stub(),
            quiet=True,
        )
    review = closure["review"]
    row = review[review["target_sdp_field"] == "term_iri"]
    assert list(row["review_rationale"]) == [
        "Chosen during review because the grain is a rate."
    ]


@_REQUIRES_YAML
def test_a_target_with_no_recorded_rationale_gets_a_review_required_marker(tmp_path):
    path = _sdp(tmp_path)
    evidence = _qudt_evidence().drop(columns=["confidence", "review_rationale"])

    with pytest.warns(RuntimeWarning, match="REVIEW REQUIRED"):
        closure = write_sdp_semantic_closure(
            path,
            # Vocabulary evidence only: no judgement columns anywhere.
            evidence=evidence,
            search_fn=_search_stub(),
            quiet=True,
        )
    assert len(closure["placeholders"]) == 5
    assert all(
        value.startswith("REVIEW REQUIRED:")
        for value in closure["placeholders"]["review_rationale"]
    )
    # Positionally indexed, like every other frame this function returns.
    assert list(closure["placeholders"].index) == list(range(5))
    assert list(closure["review"]["confidence"]) == ["unassessed"] * 5


@_REQUIRES_YAML
def test_supplied_evidence_overlays_a_searched_term_field_by_field(tmp_path):
    """A row may correct ONE field and leave the rest to the search.

    Verified against R rather than only asserted: both producers, same package,
    same injected search, same evidence -- identical label, identical definition,
    and byte-identical files.
    """
    path = _sdp(tmp_path)
    evidence = _reviewed_evidence()
    evidence.loc[evidence["iri"] == STOCK_IRI, "label"] = "Stock (reviewer label)"

    closure = write_sdp_semantic_closure(
        path, evidence=evidence, search_fn=_search_stub(), quiet=True
    )

    stock = closure["vocabulary"][closure["vocabulary"]["iri"] == STOCK_IRI]
    # The supplied field wins.
    assert list(stock["label"]) == ["Stock (reviewer label)"]
    # And every field it did NOT supply still comes from the search.
    assert list(stock["definition"]) == [
        "An operationally defined grouping of salmon."
    ]
    assert list(stock["source"]) == ["smn"]
    # `native_type` and `source_url` are derived from the resolved source, which
    # is the pair no search fills.
    assert list(stock["native_type"]) == ["owl:Class"]
    assert list(stock["source_url"]) == ["https://w3id.org/smn/"]


@_REQUIRES_YAML
def test_a_target_sdp_field_row_narrows_evidence_to_one_slot(tmp_path):
    """An IRI selected in more than one slot can carry per-slot judgement.

    The scoped row wins for its own slot; the IRI-wide row still serves the rest.
    """
    path = _sdp(tmp_path)
    evidence = pd.concat(
        [
            pd.DataFrame(
                [
                    {
                        "iri": OBSERVATION_IRI,
                        "target_sdp_field": "observation_unit_iri",
                        "confidence": "scoped-high",
                    }
                ]
            ),
            _reviewed_evidence(),
        ],
        ignore_index=True,
    )

    closure = write_sdp_semantic_closure(
        path, evidence=evidence, search_fn=_search_stub(), quiet=True
    )

    review = closure["review"]
    scoped = review[review["target_sdp_field"] == "observation_unit_iri"]
    assert list(scoped["confidence"]) == ["scoped-high"]
    # Every other slot keeps the value its IRI-wide row supplied.
    assert list(review[review["target_sdp_field"] == "term_iri"]["confidence"]) == [
        "medium"
    ]
    assert list(review[review["target_sdp_field"] == "unit_iri"]["confidence"]) == [
        "high"
    ]


@_REQUIRES_YAML
def test_two_evidence_rows_for_one_iri_and_slot_are_refused(tmp_path):
    # The same guard R applies, in the same place: a second row for one IRI and
    # target field would make the evidence say two things about one slot.
    path = _sdp(tmp_path)
    evidence = pd.concat(
        [
            _reviewed_evidence(),
            pd.DataFrame([{"iri": STOCK_IRI, "label": "A second general row"}]),
        ],
        ignore_index=True,
    )
    with pytest.raises(ValueError, match="at most one row per IRI"):
        write_sdp_semantic_closure(
            path, evidence=evidence, search_fn=_search_stub(), quiet=True
        )


@_REQUIRES_YAML
def test_both_files_are_written_in_c_collation_order(tmp_path):
    path = _sdp(tmp_path)

    closure = write_sdp_semantic_closure(
        path,
        evidence=_reviewed_evidence(),
        search_fn=_search_stub(),
        quiet=True,
    )
    iris = list(closure["vocabulary"]["iri"])
    assert iris == sorted(iris)
    key = [
        "\r".join(
            str(closure["review"][name].iloc[index])
            for name in (
                "dataset_id",
                "table_id",
                "column_name",
                "target_scope",
                "target_sdp_field",
                "dictionary_role",
                "iri",
            )
        )
        for index in range(len(closure["review"]))
    ]
    assert key == sorted(key)
    # What was sorted is what was written: the file bytes carry the same order.
    written = eml_module._read_character_csv(closure["files"]["vocabulary"])
    assert list(written["iri"]) == iris


@_REQUIRES_YAML
def test_the_producer_is_byte_reproducible_across_two_runs(tmp_path):
    path = _sdp(tmp_path)

    first = write_sdp_semantic_closure(
        path,
        evidence=_reviewed_evidence(),
        search_fn=_search_stub(),
        quiet=True,
    )
    first_digests = [
        _file_sha256(first["files"][name]) for name in ("vocabulary", "review")
    ]
    second = write_sdp_semantic_closure(
        path,
        evidence=_reviewed_evidence(),
        search_fn=_search_stub(),
        quiet=True,
    )
    second_digests = [
        _file_sha256(second["files"][name]) for name in ("vocabulary", "review")
    ]
    assert first_digests == second_digests


@_REQUIRES_YAML
def test_evidence_must_be_rows_not_a_parsed_object(tmp_path):
    path = _sdp(tmp_path)

    with pytest.raises(ValueError, match="must be a data frame"):
        write_sdp_semantic_closure(path, evidence="metadata/vocab.csv", quiet=True)
    with pytest.raises(ValueError, match="must have an 'iri' column"):
        write_sdp_semantic_closure(
            path, evidence=pd.DataFrame([{"label": "x"}]), quiet=True
        )
    with pytest.raises(ValueError, match="cannot use"):
        write_sdp_semantic_closure(
            path,
            evidence=pd.DataFrame([{"iri": "x", "not_a_field": "y"}]),
            quiet=True,
        )
    with pytest.raises(ValueError, match="at most one row per IRI"):
        write_sdp_semantic_closure(
            path,
            evidence=pd.DataFrame(
                [{"iri": "x", "label": "a"}, {"iri": "x", "label": "b"}]
            ),
            quiet=True,
        )


@_REQUIRES_YAML
def test_an_inline_sidecar_key_is_reported_rather_than_rewritten(tmp_path):
    import yaml

    path = _sdp(tmp_path)
    mapping_path = Path(path) / "metadata" / "eml-mapping.yml"
    lines = mapping_path.read_text(encoding="utf-8").splitlines()

    # Flow style. Pinning the digest here would mean rewriting the document, so
    # the producer says so instead of appending a second key and making the YAML
    # say two things. This path is otherwise unreachable, which is why it has a
    # test.
    start = next(
        index for index, line in enumerate(lines) if line.startswith("semantic_review:")
    )
    lines = (
        lines[:start]
        + ["semantic_review: {path: reviewed_semantic_selections.csv, sha256: 'x'}"]
        + lines[start + 3 :]
    )
    mapping_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    with pytest.warns(RuntimeWarning, match="inline"):
        closure = write_sdp_semantic_closure(
            path,
            evidence=_reviewed_evidence(),
            search_fn=_search_stub(),
            quiet=True,
        )
    # The files are still written, and the vocabulary digest, which IS a block
    # mapping, is still pinned.
    assert Path(closure["files"]["review"]).is_file()
    with open(mapping_path, encoding="utf-8") as handle:
        mapping = yaml.safe_load(handle)
    assert mapping["semantic_vocabulary"]["sha256"] == _file_sha256(
        closure["files"]["vocabulary"]
    )
    assert mapping["semantic_review"]["sha256"] == "x"


def test_a_missing_package_directory_is_refused_before_anything_is_read(tmp_path):
    with pytest.raises(ValueError, match="does not exist"):
        write_sdp_semantic_closure(str(tmp_path / "absent"), quiet=True)


# ---------------------------------------------------------------------------
# A LOOKUP THAT DID NOT ANSWER IS NOT AN ONTOLOGY GAP.
#
# These three are the same defect arriving by the routes a search has for
# failing to answer, and the reason they are one subject: in R each once produced
# a ``no_candidates`` gap row, an omitted vocabulary row, and a written closure
# -- which turns B-116's ruled gap-not-abort shape into a request that an
# ontology mint a term nobody established was missing. ``find_terms()`` already
# warns, in its own words, that such a result is unknown rather than an ontology
# gap.
# ---------------------------------------------------------------------------


@_REQUIRES_YAML
def test_a_search_that_raises_aborts_rather_than_manufacturing_a_gap(tmp_path):
    path = _sdp(tmp_path)

    def explode(*args, **kwargs):
        raise ConnectionError("connection reset by peer")

    with pytest.raises(RuntimeError, match="did not answer"):
        write_sdp_semantic_closure(
            path,
            evidence=_reviewed_evidence(),
            search_fn=explode,
            quiet=True,
        )

    # NOTHING WAS WRITTEN. The remedy is to re-run, so a half-derived closure on
    # disk would make the retry start from worse state than the first attempt did.
    assert not (Path(path) / "metadata" / "semantic_vocabulary.csv").exists()
    assert not (Path(path) / "reviewed_semantic_selections.csv").exists()


@_REQUIRES_YAML
def test_a_raised_search_error_is_redacted_where_it_is_captured(tmp_path):
    """External text is redacted at CAPTURE, not at display.

    Python's half of the cli-safety contract (PARITY.md row 37): there is no
    escaping layer, because an exception message is a finished string, but the
    redaction half applies exactly as it does in R. The message reaches a user,
    so a provider error carrying a credential must not carry it here.
    """
    path = _sdp(tmp_path)

    def explode(*args, **kwargs):
        raise ConnectionError("refused: api_key=sk-not-a-real-secret-value")

    with pytest.raises(RuntimeError) as caught:
        write_sdp_semantic_closure(
            path,
            evidence=_reviewed_evidence(),
            search_fn=explode,
            quiet=True,
        )
    assert "sk-not-a-real-secret-value" not in str(caught.value)
    assert "did not answer" in str(caught.value)


@_REQUIRES_YAML
def test_an_empty_result_with_failed_source_diagnostics_is_not_a_gap(tmp_path):
    path = _sdp(tmp_path)

    with pytest.raises(RuntimeError, match="did not answer"):
        write_sdp_semantic_closure(
            path,
            evidence=_reviewed_evidence(),
            search_fn=_degraded_stub(),
            quiet=True,
        )
    assert not (Path(path) / "metadata" / "semantic_vocabulary.csv").exists()
    assert not (Path(path) / "reviewed_semantic_selections.csv").exists()


def test_the_degraded_status_test_is_the_one_find_terms_applies():
    # Read rather than restated, so the producer's abort and ``find_terms()``'s
    # own warning cannot drift apart about what "did not answer" means.
    assert _search_failed_sources(
        pd.DataFrame(
            {"source": ["smn", "gcdfo"], "status": ["success", "http_error"]}
        )
    ) == ["gcdfo"]
    assert _search_failed_sources(
        pd.DataFrame({"source": ["smn"], "status": ["success"]})
    ) == []
    # Whatever ``attrs`` yields, including nothing at all.
    assert _search_failed_sources(None) == []
    assert _search_failed_sources(pd.DataFrame({"source": ["smn"]})) == []


@_REQUIRES_YAML
def test_a_term_found_with_a_blank_required_field_is_incomplete_not_a_gap(tmp_path):
    path = _sdp(tmp_path)

    # An ontology class with no definition. The IRI matches exactly, so the term
    # was FOUND; what is missing is evidence about it.
    index = _search_index()
    index.loc[index["iri"] == OBSERVED_IRI, "definition"] = ""

    with pytest.warns(RuntimeWarning, match="not an ontology gap"):
        closure = write_sdp_semantic_closure(
            path,
            evidence=_reviewed_evidence(),
            search_fn=_search_stub(index=index),
            quiet=True,
        )

    # NOT a gap: nothing asks the term-request pipeline to mint what was found.
    assert len(closure["gaps"]) == 0
    incomplete = closure["incomplete"]
    assert len(incomplete) == 1
    assert list(incomplete["iri"]) == [OBSERVED_IRI]
    assert list(incomplete["missing_fields"]) == ["definition"]
    assert list(incomplete["resolved_source"]) == ["smn"]
    assert list(incomplete["target_sdp_field"]) == ["term_iri"]
    assert list(incomplete["dictionary_role"]) == ["variable"]
    # The row is still omitted, because the validator refuses a blank definition,
    # and the other three are still written.
    assert len(closure["vocabulary"]) == 3
    assert Path(closure["files"]["vocabulary"]).is_file()


@_REQUIRES_YAML
def test_the_notice_on_a_retired_term_is_not_written_as_its_definition(tmp_path):
    path = _sdp(tmp_path)

    # What find_terms() returns for a retired term: the notice, then what the
    # vocabulary says.
    index = _search_index()
    row = index["iri"] == OBSERVED_IRI
    said = index.loc[row, "definition"].iloc[0]
    index.loc[row, "definition"] = _mark_retired_term(
        said, ["true"], replaced_by=["https://w3id.org/smn/Observation"]
    )
    assert _is_retired_term(index.loc[row, "definition"].iloc[0])

    closure = write_sdp_semantic_closure(
        path,
        evidence=_reviewed_evidence(),
        search_fn=_search_stub(index=index),
        quiet=True,
    )

    vocabulary = closure["vocabulary"]
    assert list(vocabulary.loc[vocabulary["iri"] == OBSERVED_IRI, "definition"]) == [said]
    assert "RETIRED TERM" not in Path(closure["files"]["vocabulary"]).read_text(encoding="utf-8")


@_REQUIRES_YAML
def test_a_retired_term_with_no_definition_is_incomplete_as_a_current_one_is(tmp_path):
    path = _sdp(tmp_path)

    # The notice is the whole of the text that find_terms() returns here. It is
    # this package's sentence, so the definition is still blank.
    index = _search_index()
    index.loc[index["iri"] == OBSERVED_IRI, "definition"] = _mark_retired_term("", ["true"])

    with pytest.warns(RuntimeWarning, match="not an ontology gap"):
        closure = write_sdp_semantic_closure(
            path,
            evidence=_reviewed_evidence(),
            search_fn=_search_stub(index=index),
            quiet=True,
        )

    incomplete = closure["incomplete"]
    assert list(incomplete["iri"]) == [OBSERVED_IRI]
    assert list(incomplete["missing_fields"]) == ["definition"]
    assert OBSERVED_IRI not in list(closure["vocabulary"]["iri"])


@_REQUIRES_YAML
@pytest.mark.skipif(os.name == "nt", reason="POSIX symlink semantics")
def test_a_linked_closure_output_is_refused_and_its_target_is_left_alone(tmp_path):
    path = _sdp(tmp_path)

    # The threat model: an SDP that arrived from a collaborator, whose own
    # content names a file the process can write.
    outside = tmp_path / "outside"
    outside.mkdir()
    external = outside / "keep-me.yml"
    # A YAML mapping, so the sidecar iteration exercises the write rather than
    # tripping over an unparseable link target on its way there.
    keep = "keep_me: true\nother: 1\n"

    for relative in (
        "metadata/semantic_vocabulary.csv",
        "reviewed_semantic_selections.csv",
        "metadata/eml-mapping.yml",
    ):
        # Rewritten each pass: the point of the loop is that each of the three
        # names is refused on its own, so each starts from an untouched target.
        external.write_text(keep, encoding="utf-8")
        target = Path(path) / relative
        original = target.read_bytes() if target.exists() else None
        if target.exists():
            target.unlink()
        target.symlink_to(external)

        with pytest.raises(SdpExtensionError, match="refuses to write"):
            write_sdp_semantic_closure(
                path,
                evidence=_reviewed_evidence(),
                search_fn=_search_stub(),
                quiet=True,
            )
        assert external.read_text(encoding="utf-8") == keep

        target.unlink()
        if original is not None:
            target.write_bytes(original)


@_REQUIRES_YAML
def test_a_failure_in_the_third_write_leaves_the_first_two_unchanged(
    tmp_path, monkeypatch
):
    path = _sdp(tmp_path)

    # A valid closure whose sidecar digests match its files.
    first = write_sdp_semantic_closure(
        path,
        evidence=_reviewed_evidence(),
        search_fn=_search_stub(),
        quiet=True,
    )
    mapping_path = Path(path) / "metadata" / "eml-mapping.yml"
    before_vocabulary = Path(first["files"]["vocabulary"]).read_bytes()
    before_mapping = mapping_path.read_bytes()

    # A second run that WOULD write different bytes, so a surviving old file is
    # distinguishable from a rewritten identical one. THE LAST ASSERTION IN THIS
    # TEST IS WHAT MAKES THAT TRUE RATHER THAN ASSUMED: the first draft of this
    # test supplied the changed definition on a `target_sdp_field`-scoped row,
    # which the vocabulary overlay correctly ignores, so both halves compared
    # identical bytes against identical bytes and the test passed against a
    # deliberately non-atomic writer.
    changed = _reviewed_evidence()
    changed.loc[
        changed["iri"] == STOCK_IRI, "definition"
    ] = "A deliberately different definition."

    # Half one: the sidecar render fails. Before the three writes became one set,
    # both CSVs had already replaced their valid versions by the time this ran,
    # and the sidecar kept its old digests -- a package that fails its own digest
    # check even though the call raised.
    def explode(*args, **kwargs):
        raise RuntimeError("sidecar digest render failed")

    monkeypatch.setattr(closure_module, "_set_mapping_digest", explode)
    with pytest.raises(RuntimeError, match="sidecar digest render failed"):
        write_sdp_semantic_closure(
            path, evidence=changed, search_fn=_search_stub(), quiet=True
        )
    monkeypatch.undo()
    assert Path(first["files"]["vocabulary"]).read_bytes() == before_vocabulary
    assert mapping_path.read_bytes() == before_mapping

    # Half two, with no mock in it: a stray directory where the ledger belongs
    # fails the second install. The first must not already be installed.
    review_path = Path(first["files"]["review"])
    review_path.unlink()
    review_path.mkdir()
    with pytest.raises(SdpExtensionError, match="directory"):
        write_sdp_semantic_closure(
            path, evidence=changed, search_fn=_search_stub(), quiet=True
        )
    assert Path(first["files"]["vocabulary"]).read_bytes() == before_vocabulary
    assert mapping_path.read_bytes() == before_mapping

    # AND THE TWO ASSERTIONS ABOVE ARE NOT VACUOUS. Clear the obstruction and let
    # the same call succeed: if `changed` did not really change the vocabulary
    # bytes, "unchanged" would have been true whatever the writer did.
    review_path.rmdir()
    write_sdp_semantic_closure(
        path, evidence=changed, search_fn=_search_stub(), quiet=True
    )
    assert Path(first["files"]["vocabulary"]).read_bytes() != before_vocabulary
    assert mapping_path.read_bytes() != before_mapping


@_REQUIRES_YAML
def test_an_empty_closure_writes_header_only_files(tmp_path):
    """A package with nothing annotated still gets both files, with headers only.

    The branch where no vocabulary row survives is the one where the per-row
    digest column has no rows to compute over, and it is reachable from an
    ordinary package: every measurement column left undecided.
    """
    path = _sdp(tmp_path)
    dictionary_path = Path(path) / "metadata" / "column_dictionary.csv"
    dictionary_path.write_text(
        dictionary_path.read_text(encoding="utf-8")
        .replace(",measurement,", ",attribute,")
        .replace(OBSERVED_IRI, "")
        .replace(STOCK_IRI, "")
        .replace(QUANTITY_KIND_IRI, "")
        .replace(UNIT_IRI, ""),
        encoding="utf-8",
    )
    tables_path = Path(path) / "metadata" / "tables.csv"
    tables_path.write_text(
        tables_path.read_text(encoding="utf-8").replace(OBSERVATION_IRI, ""),
        encoding="utf-8",
    )

    closure = write_sdp_semantic_closure(path, search_fn=_search_stub(), quiet=True)

    assert len(closure["vocabulary"]) == 0
    assert len(closure["review"]) == 0
    assert len(closure["gaps"]) == 0
    assert len(closure["placeholders"]) == 0
    # The digest column exists even with no rows to compute it over, so the file
    # carries the header ``_read_vocabulary()`` requires.
    assert "reviewed_snapshot_sha256" in closure["vocabulary"].columns
    vocabulary_text = Path(closure["files"]["vocabulary"]).read_text(encoding="utf-8")
    assert vocabulary_text.splitlines() == [
        ",".join(list(closure_module._VOCABULARY_FIELDS) + ["reviewed_snapshot_sha256"])
    ]
    review_text = Path(closure["files"]["review"]).read_text(encoding="utf-8")
    assert review_text.splitlines() == [",".join(closure_module._LEDGER_FIELDS)]


# ---------------------------------------------------------------------------
# THE TWO TESTS BELOW RUN ON BOTH DEPENDENCY LEGS, and that is their point.
#
# The sidecar is full YAML, which lives in the optional ``metasalmonpy[eml]``
# extra, and the producer reads the declared closure paths out of it. Falling
# back to the default paths when PyYAML is absent was the alternative and is
# wrong: those declared paths are the only thing stopping this writing a file the
# sidecar does not point at. So the gate is an error naming the extra, and a
# package with no sidecar needs no extra at all.
# ---------------------------------------------------------------------------


def test_a_package_with_no_sidecar_needs_no_extra(tmp_path):
    path = _sdp(tmp_path)
    os.unlink(Path(path) / "metadata" / "eml-mapping.yml")

    closure = write_sdp_semantic_closure(
        path,
        evidence=_reviewed_evidence(),
        search_fn=_search_stub(),
        quiet=True,
    )

    assert closure["files"]["mapping"] is None
    assert closure["files"]["vocabulary"].endswith("metadata/semantic_vocabulary.csv")
    assert closure["files"]["review"].endswith("reviewed_semantic_selections.csv")
    assert len(closure["vocabulary"]) == 4
    assert len(closure["review"]) == 5


def test_a_sidecar_with_no_pyyaml_raises_an_error_naming_the_extra(tmp_path):
    import builtins

    path = _sdp(tmp_path)
    real_import = builtins.__import__

    def blocked(name, *args, **kwargs):
        if name == "yaml":
            raise ImportError("blocked yaml")
        return real_import(name, *args, **kwargs)

    builtins.__import__ = blocked
    try:
        with pytest.raises(ImportError) as caught:
            write_sdp_semantic_closure(
                path,
                evidence=_reviewed_evidence(),
                search_fn=_search_stub(),
                quiet=True,
            )
    finally:
        builtins.__import__ = real_import
    message = str(caught.value)
    assert "metasalmonpy[eml]" in message
    assert "eml-mapping.yml" in message
    # AND NOTHING WAS WRITTEN TO THE DEFAULT PATHS. A fallback would have looked
    # like success here.
    assert not (Path(path) / "metadata" / "semantic_vocabulary.csv").exists()
    assert not (Path(path) / "reviewed_semantic_selections.csv").exists()


# ---------------------------------------------------------------------------
# NO WRITE FOLLOWS A LINK — the whole class, not one case of it.
#
# The symlink test above covers the three FINAL ENTRIES. These cover the rest of
# what R's security review on pull request #121 found: a linked package root, a
# linked intermediate directory component, and a sidecar whose declared path
# escapes the package. Codex runs a code review but **no security review** on
# this repository (measured 2026-09-16: metasalmon 7 of 7 pull requests have one,
# metasalmonpy 0 of 3, filed as hub B-190), so the review that found this class
# on the R half is not going to look for a regression on the port. These tests
# are what stands in for it.
#
# *Retires when:* a security review runs on this repository too, and even then
# these stay -- a review finds a class once, a test keeps it found.
# ---------------------------------------------------------------------------


@_REQUIRES_YAML
@pytest.mark.skipif(os.name == "nt", reason="POSIX symlink semantics")
def test_a_symlinked_package_root_is_refused(tmp_path):
    real = _sdp(tmp_path)
    link = tmp_path / "link-root"
    link.symlink_to(real)

    with pytest.raises(SdpExtensionError, match="must not be a symlink"):
        write_sdp_semantic_closure(
            str(link),
            evidence=_reviewed_evidence(),
            search_fn=_search_stub(),
            quiet=True,
        )
    assert not (Path(real) / "metadata" / "semantic_vocabulary.csv").exists()
    assert not (Path(real) / "reviewed_semantic_selections.csv").exists()


@_REQUIRES_YAML
@pytest.mark.skipif(os.name == "nt", reason="POSIX symlink semantics")
def test_a_symlinked_intermediate_component_is_refused(tmp_path):
    path = _sdp(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    # `metadata/` itself is the link: every closure path under it would be
    # written through it, and the final entry check alone would not see this.
    stolen = outside / "stolen-metadata"
    shutil.move(str(Path(path) / "metadata"), str(stolen))
    (Path(path) / "metadata").symlink_to(stolen)

    with pytest.raises(SdpExtensionError, match="refuses to write"):
        write_sdp_semantic_closure(
            path,
            evidence=_reviewed_evidence(),
            search_fn=_search_stub(),
            quiet=True,
        )
    assert not (stolen / "semantic_vocabulary.csv").exists()


@_REQUIRES_YAML
def test_a_sidecar_declaring_an_escaping_path_is_refused(tmp_path):
    path = _sdp(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    mapping_path = Path(path) / "metadata" / "eml-mapping.yml"
    mapping_path.write_text(
        mapping_path.read_text(encoding="utf-8").replace(
            "  path: metadata/semantic_vocabulary.csv",
            "  path: ../../outside/escaped.csv",
        ),
        encoding="utf-8",
    )

    with pytest.raises(SdpExtensionError, match="refuses to write"):
        write_sdp_semantic_closure(
            path,
            evidence=_reviewed_evidence(),
            search_fn=_search_stub(),
            quiet=True,
        )
    assert not (outside / "escaped.csv").exists()
    assert list(outside.iterdir()) == []


@_REQUIRES_YAML
def test_a_sidecar_declaring_an_absolute_path_is_refused(tmp_path):
    path = _sdp(tmp_path)
    escape = tmp_path / "absolute.csv"
    mapping_path = Path(path) / "metadata" / "eml-mapping.yml"
    mapping_path.write_text(
        mapping_path.read_text(encoding="utf-8").replace(
            "  path: metadata/semantic_vocabulary.csv", f"  path: {escape}"
        ),
        encoding="utf-8",
    )

    with pytest.raises(SdpExtensionError, match="absolute closure path"):
        write_sdp_semantic_closure(
            path,
            evidence=_reviewed_evidence(),
            search_fn=_search_stub(),
            quiet=True,
        )
    assert not escape.exists()


@_REQUIRES_YAML
@pytest.mark.parametrize(
    "tagged_path,tag",
    [
        ("!expr 'other/evil.csv'", "!expr"),
        ("!foo 'other/evil.csv'", "!foo"),
        (
            "!<tag:example.org,2026:unknown> 'other/evil.csv'",
            "tag:example.org,2026:unknown",
        ),
    ],
)
def test_a_tagged_sidecar_refuses_closure_before_writing(tmp_path, tagged_path, tag):
    path = _sdp(tmp_path)
    mapping_path = Path(path) / "metadata" / "eml-mapping.yml"
    mapping_path.write_text(
        mapping_path.read_text(encoding="utf-8").replace(
            "  path: metadata/semantic_vocabulary.csv",
            f"  path: {tagged_path}",
        ),
        encoding="utf-8",
    )
    before = mapping_path.read_bytes()

    with pytest.raises(ValueError, match="eml-mapping.yml") as caught:
        write_sdp_semantic_closure(
            path,
            evidence=_reviewed_evidence(),
            search_fn=_search_stub(),
            quiet=True,
        )

    assert tag in str(caught.value)
    assert mapping_path.read_bytes() == before
    assert not (Path(path) / "metadata" / "semantic_vocabulary.csv").exists()
    assert not (Path(path) / "reviewed_semantic_selections.csv").exists()
    assert not (Path(path) / "other" / "evil.csv").exists()


@_REQUIRES_YAML
@pytest.mark.parametrize(
    "tagged_document",
    [
        "semantic_vocabulary:\n  path: !expr other/evil.csv\n---\nignored: true\n",
        "semantic_vocabulary:\n  path: metadata/custom-vocabulary.csv\n"
        "---\nignored: !foo value\n",
        "semantic_vocabulary:\n  path: metadata/custom-vocabulary.csv\n"
        "---\nignored: !foo [one, two]\n",
    ],
)
def test_a_tag_in_a_multidocument_sidecar_refuses_closure_before_writing(
    tmp_path, tagged_document
):
    path = _sdp(tmp_path)
    mapping_path = Path(path) / "metadata" / "eml-mapping.yml"
    mapping_path.write_text(tagged_document, encoding="utf-8")
    before = mapping_path.read_bytes()

    with pytest.raises(ValueError, match="eml-mapping.yml.*tag"):
        write_sdp_semantic_closure(
            path,
            evidence=_reviewed_evidence(),
            search_fn=_search_stub(),
            quiet=True,
        )

    assert mapping_path.read_bytes() == before
    assert not (Path(path) / "metadata" / "semantic_vocabulary.csv").exists()
    assert not (Path(path) / "reviewed_semantic_selections.csv").exists()
    assert not (Path(path) / "other" / "evil.csv").exists()


@_REQUIRES_YAML
@pytest.mark.parametrize(
    "text",
    [
        "semantic_vocabulary:\n  path: !!str metadata/custom.csv\n"
        "---\nignored: true\n",
        'notes: "!foo is literal"\n---\nignored: true\n',
        "semantic_vocabulary: [unterminated\n",
    ],
)
def test_malformed_sidecars_without_unknown_tags_keep_default_paths(
    tmp_path, text
):
    path = _sdp(tmp_path)
    mapping_path = Path(path) / "metadata" / "eml-mapping.yml"
    mapping_path.write_text(text, encoding="utf-8")

    assert closure_module._mapping_paths(str(mapping_path)) == dict(
        closure_module._DEFAULT_MAPPING_PATHS
    )


@_REQUIRES_YAML
def test_untagged_sidecar_still_directs_both_closure_paths(tmp_path):
    path = _sdp(tmp_path)
    mapping_path = Path(path) / "metadata" / "eml-mapping.yml"
    mapping_path.write_text(
        mapping_path.read_text(encoding="utf-8")
        .replace(
            "  path: metadata/semantic_vocabulary.csv",
            "  path: metadata/custom-vocabulary.csv",
        )
        .replace(
            "  path: reviewed_semantic_selections.csv",
            "  path: custom-review.csv",
        ),
        encoding="utf-8",
    )

    closure = write_sdp_semantic_closure(
        path,
        evidence=_reviewed_evidence(),
        search_fn=_search_stub(),
        quiet=True,
    )

    assert closure["files"]["vocabulary"] == str(
        Path(path) / "metadata" / "custom-vocabulary.csv"
    )
    assert closure["files"]["review"] == str(Path(path) / "custom-review.csv")
    assert Path(closure["files"]["vocabulary"]).is_file()
    assert Path(closure["files"]["review"]).is_file()
    assert not (Path(path) / "metadata" / "semantic_vocabulary.csv").exists()
    assert not (Path(path) / "reviewed_semantic_selections.csv").exists()


@_REQUIRES_YAML
def test_malformed_sidecar_keeps_the_closure_reader_legacy_fallback(tmp_path):
    path = _sdp(tmp_path)
    mapping_path = Path(path) / "metadata" / "eml-mapping.yml"
    mapping_path.write_text("semantic_vocabulary: [not valid\n", encoding="utf-8")

    assert closure_module._mapping_paths(str(mapping_path)) == dict(
        closure_module._DEFAULT_MAPPING_PATHS
    )


@_REQUIRES_YAML
@pytest.mark.parametrize(
    "tagged_value",
    ["!e!foo other/evil.csv", "!e!foo [one, two]", "!e!foo {key: value}"],
    ids=["scalar", "sequence", "mapping"],
)
def test_native_undefined_handle_is_unsupported_before_a_tag_event(tagged_value):
    import yaml

    source = f"semantic_vocabulary:\n  path: {tagged_value}\n"
    # Positive control: this is the native pre-event undefined-handle failure,
    # not an arbitrary malformed YAML error carrying a lexical exclamation.
    with pytest.raises(yaml.parser.ParserError) as caught:
        list(yaml.parse(source, Loader=yaml.SafeLoader))
    assert caught.value.problem == "found undefined tag handle '!e!'"
    assert closure_module._first_unsupported_sidecar_tag(yaml, source) is not None


@_REQUIRES_YAML
@pytest.mark.parametrize(
    "tagged_value",
    ["!e!foo other/evil.csv", "!e!foo [one, two]", "!e!foo {key: value}"],
    ids=["scalar", "sequence", "mapping"],
)
@pytest.mark.parametrize("existing_outputs", [False, True], ids=["absent", "existing"])
def test_undefined_handle_refuses_public_closure_without_changing_bytes(
    tmp_path, tagged_value, existing_outputs
):
    path = _sdp(tmp_path)
    mapping_path = Path(path) / "metadata" / "eml-mapping.yml"
    mapping_path.write_text(
        f"semantic_vocabulary:\n  path: {tagged_value}\n"
        "semantic_review:\n  path: other/review.csv\n",
        encoding="utf-8",
    )
    targets = [
        Path(path) / "metadata" / "semantic_vocabulary.csv",
        Path(path) / "reviewed_semantic_selections.csv",
    ]
    if existing_outputs:
        for target in targets:
            target.write_bytes(b"B429-ORIGINAL-OUTPUT-SENTINEL\n")
    before_targets = [target.read_bytes() if target.exists() else None for target in targets]
    before_mapping = mapping_path.read_bytes()
    error = None
    try:
        write_sdp_semantic_closure(
            path, evidence=_reviewed_evidence(), search_fn=_search_stub(), quiet=True
        )
    except ValueError as caught:
        error = caught
    # Collect the refusal and all byte controls so RED reports actual writer
    # damage as well as a missing exception. Existing sentinels must survive.
    observed = {
        "refused_undefined_handle": isinstance(error, ValueError) and "!e!" in str(error),
        "names_sidecar": "eml-mapping.yml" in str(error),
        "sidecar_bytes_preserved": mapping_path.read_bytes() == before_mapping,
        "closure_output_bytes_preserved": [
            target.read_bytes() if target.exists() else None for target in targets
        ] == before_targets,
        "declared_outputs_unwritten": not (Path(path) / "other").exists(),
    }
    assert observed == dict.fromkeys(observed, True)


@_REQUIRES_YAML
@pytest.mark.parametrize("prefix", ["", "!!str ", "! "])
def test_known_core_and_bare_tags_keep_declared_closure_paths(tmp_path, prefix):
    path = _sdp(tmp_path)
    mapping_path = Path(path) / "metadata" / "eml-mapping.yml"
    mapping_path.write_text(
        f"semantic_vocabulary:\n  path: {prefix}metadata/custom-vocabulary.csv\n"
        "semantic_review:\n  path: custom-review.csv\n"
        'notes: "found undefined tag handle !e!foo is literal"\n',
        encoding="utf-8",
    )
    closure = write_sdp_semantic_closure(
        path, evidence=_reviewed_evidence(), search_fn=_search_stub(), quiet=True
    )
    assert closure["files"]["vocabulary"] == str(
        Path(path) / "metadata" / "custom-vocabulary.csv"
    )
    assert closure["files"]["review"] == str(Path(path) / "custom-review.csv")
    assert Path(closure["files"]["vocabulary"]).is_file()
    assert Path(closure["files"]["review"]).is_file()
    assert not (Path(path) / "metadata" / "semantic_vocabulary.csv").exists()
    assert not (Path(path) / "reviewed_semantic_selections.csv").exists()


@_REQUIRES_YAML
@pytest.mark.parametrize(
    "source",
    [
        "semantic_vocabulary: [unterminated\n",
        "semantic_vocabulary: [unterminated\nnext: !e!foo later.csv\n",
        'notes: "found undefined tag handle !e!foo"\n---\nignored: true\n',
        "a scalar",
        "[one, two]",
        "null",
    ],
)
def test_undefined_handle_port_preserves_other_malformed_and_nonmapping_fallback(
    tmp_path, source
):
    import yaml

    path = _sdp(tmp_path)
    mapping_path = Path(path) / "metadata" / "eml-mapping.yml"
    mapping_path.write_text(source, encoding="utf-8")
    assert closure_module._first_unsupported_sidecar_tag(yaml, source) is None
    assert closure_module._mapping_paths(str(mapping_path)) == dict(
        closure_module._DEFAULT_MAPPING_PATHS
    )


# ---------------------------------------------------------------------------
# WHICH SIDECAR SPELLING IS A SIDECAR. Measured, because a Codex review on
# pull request #31 read `eml._default_mapping_path()` as supporting `.yaml` and
# it does not: it names `.yaml` only to refuse a package carrying both, and
# otherwise returns the `.yml` path unconditionally. R is identical.
# ---------------------------------------------------------------------------


def test_a_yaml_only_sidecar_is_not_a_sidecar_for_anything(tmp_path):
    """`.yaml` alone is invisible to the EML writer, so it is invisible here too.

    The two answers agreeing is the point: treating the package as having no
    sidecar cannot strand a digest, because nothing in the toolchain ever reads
    the `.yaml` to check one.
    """
    path = _sdp(tmp_path)
    mapping = Path(path) / "metadata" / "eml-mapping.yml"
    renamed = Path(path) / "metadata" / "eml-mapping.yaml"
    shutil.move(str(mapping), str(renamed))
    before = renamed.read_bytes()

    closure = write_sdp_semantic_closure(
        path,
        evidence=_reviewed_evidence(),
        search_fn=_search_stub(),
        quiet=True,
    )

    # No sidecar, default paths, and the `.yaml` left exactly as it was.
    assert closure["files"]["mapping"] is None
    assert closure["files"]["vocabulary"].endswith("metadata/semantic_vocabulary.csv")
    assert renamed.read_bytes() == before

    # And the reason that is correct rather than merely consistent: the EML
    # writer does not read the `.yaml` either, so there is no digest to strand.
    from metasalmonpy import eml as _eml

    assert str(_eml._default_mapping_path(path)).endswith("eml-mapping.yml")


def test_the_closure_reads_its_source_list_the_way_find_terms_does(tmp_path):
    # Twin of metasalmon's test of the same name (hub B-421). The closure used
    # to apply its own rule -- strip() and first-wins de-duplication, with no
    # lower-casing -- so " SMN" and "smn" were two sources here. It now reads
    # the list with the rule find_terms() and make_source_policy() apply. The
    # sidecar goes, as in test_a_package_with_no_sidecar_needs_no_extra, so this
    # runs in both dependency configurations.
    path = _sdp(tmp_path)
    os.unlink(Path(path) / "metadata" / "eml-mapping.yml")
    seen = []
    stub = _search_stub()

    def spy(query, role=None, sources=None):
        seen.append(list(sources))
        return stub(query, role=role, sources=sources)

    write_sdp_semantic_closure(
        path,
        evidence=_reviewed_evidence(),
        search_fn=spy,
        sources=[" SMN", "smn", "\u00a0Gcdfo", None],
        quiet=True,
    )
    assert seen
    assert all(sources == ["smn", "gcdfo"] for sources in seen), seen

    # A list that normalises to nothing is refused before anything is read.
    with pytest.raises(ValueError, match="must name at least one vocabulary source"):
        write_sdp_semantic_closure(path, search_fn=spy, sources=[" ", None, "\u3000"], quiet=True)


# --- a semantic_suggestions.csv that cannot be read as it is (hub item B-627) ------------
#
# The producer read nothing from such a file and did not say so. Each recorded reason became
# "REVIEW REQUIRED", and a term that only the recorded search text finds became a gap.

_RECORDED_QUERY = "fish counted each day"
_RECORDED_REASON = "René chose it in review: the grain is a rate."


def _recorded_decision(path: str, encoding: str = "utf-8", **cells: str) -> Path:
    """One accepted decision in ``semantic_suggestions.csv``, with its search text and reason."""
    row = {
        "dataset_id": "demo-salmon-2026",
        "table_id": "counts",
        "column_name": "count",
        "target_sdp_field": "term_iri",
        "iri": OBSERVED_IRI,
        "label": "Observed rate or abundance",
        "search_query": _RECORDED_QUERY,
        "decision": "accepted",
        "decision_reason": f'"{_RECORDED_REASON}"',
        **cells,
    }
    file = Path(path) / "semantic_suggestions.csv"
    file.write_bytes(f"{','.join(row)}\n{','.join(row.values())}\n".encode(encoding))
    return file


def _closure_of_the_recorded_decision(path: str) -> dict:
    """A closure where only the recorded search text finds the term of the decision."""
    index = _search_index()
    index.loc[index["iri"] == OBSERVED_IRI, "query"] = _RECORDED_QUERY
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return write_sdp_semantic_closure(
            path, evidence=_qudt_evidence(), search_fn=_search_stub(index), quiet=True
        )


def _the_recorded_decision_is_used(closure: dict) -> None:
    assert len(closure["gaps"]) == 0
    assert OBSERVED_IRI in set(closure["vocabulary"]["iri"])
    review = closure["review"]
    assert list(review.loc[review["target_sdp_field"] == "term_iri", "review_rationale"]) == [
        _RECORDED_REASON
    ]


def _bytes_of(path: str) -> dict:
    root = Path(path)
    return {
        file.relative_to(root).as_posix(): file.read_bytes()
        for file in sorted(root.rglob("*"))
        if file.is_file()
    }


@_REQUIRES_YAML
def test_a_recorded_decision_gives_the_search_text_and_the_reason(tmp_path):
    # The file as UTF-8. Without its search text the term is a gap, so this shows that the
    # tests below can see a file that was not read.
    path = _sdp(tmp_path)
    _recorded_decision(path)
    _the_recorded_decision_is_used(_closure_of_the_recorded_decision(path))
    os.unlink(Path(path) / "semantic_suggestions.csv")
    assert OBSERVED_IRI in set(_closure_of_the_recorded_decision(_sdp(tmp_path / "none"))["gaps"]["unresolved_iri"])


@_REQUIRES_YAML
@pytest.mark.parametrize(("column", "value", "shown"), [
    ("decision_reason", f'"{_RECORDED_REASON}"', "'Ren<e9> chose it in review: the grain is a rate.'"),
    ("search_query", "pêche par jour", "'p<ea>che par jour'"),
])
def test_a_decisions_file_that_is_not_utf_8_in_a_column_that_is_used_stops_the_closure(
    tmp_path, column, value, shown
):
    # As a spreadsheet program saves it in Windows-1252.
    path = _sdp(tmp_path)
    file = _recorded_decision(path, encoding="cp1252", **{column: value})
    before = _bytes_of(path)
    with pytest.raises(InvalidUTF8Error) as stop:
        _closure_of_the_recorded_decision(path)
    message = str(stop.value)
    assert message.startswith(f"{file} has text that is not valid UTF-8, so it cannot be read.")
    assert f"Column {column}, row 1 below the header, has {shown}." in message
    assert "Save the file as UTF-8, then try again." in message
    assert _bytes_of(path) == before


@_REQUIRES_YAML
def test_a_decisions_file_that_is_not_utf_8_in_a_column_that_is_not_used_is_read(tmp_path):
    path = _sdp(tmp_path)
    _recorded_decision(
        path, encoding="cp1252", label="Taux observé", decision_reason='"Chosen in review: the grain is a rate."'
    )
    closure = _closure_of_the_recorded_decision(path)
    assert len(closure["gaps"]) == 0
    review = closure["review"]
    assert list(review.loc[review["target_sdp_field"] == "term_iri", "review_rationale"]) == [
        "Chosen in review: the grain is a rate."
    ]


@_REQUIRES_YAML
def test_a_decisions_file_with_a_cell_that_has_no_column_stops_the_closure(tmp_path):
    # A reason with a comma and no double quotes.
    path = _sdp(tmp_path)
    file = _recorded_decision(path, decision_reason="Chosen in review, because the grain is a rate.")
    before = _bytes_of(path)
    with pytest.raises(pd.errors.ParserError) as stop:
        _closure_of_the_recorded_decision(path)
    message = str(stop.value)
    assert message.startswith(f"{file} has a row with more cells than the header, so it cannot be read")
    assert "Row 1 below the header has 10 cells, the header has 9" in message
    assert "the value 'because the grain is a rate.' has no column" in message
    assert _bytes_of(path) == before


@_REQUIRES_YAML
def test_a_decisions_file_in_utf_16_stops_the_closure(tmp_path):
    # As Notepad saves "Unicode", with a byte order mark. All of the text is ASCII, so no
    # column that the producer uses has a byte that is not UTF-8, and the file was read as
    # one with no decision.
    path = _sdp(tmp_path)
    file = _recorded_decision(
        path, encoding="utf-16", decision_reason='"Chosen in review: the grain is a rate."'
    )
    assert file.read_bytes().startswith((b"\xff\xfe", b"\xfe\xff"))
    before = _bytes_of(path)
    with pytest.raises(InvalidUTF8Error) as stop:
        _closure_of_the_recorded_decision(path)
    message = str(stop.value)
    assert message.startswith(f"{file} has text that is not valid UTF-8, so it cannot be read.")
    assert "Save the file as UTF-8, then try again." in message
    assert _bytes_of(path) == before


@_REQUIRES_YAML
def test_a_byte_after_a_tab_before_a_quote_stops_the_closure_in_the_reason(tmp_path):
    path = _sdp(tmp_path)
    file = _recorded_decision(
        path, encoding="cp1252", label='\t"Rate, observed"', decision_reason="René chose it"
    )
    with pytest.raises(InvalidUTF8Error) as stop:
        _closure_of_the_recorded_decision(path)
    assert "Column decision_reason, row 1 below the header, has 'Ren<e9> chose it'." in str(stop.value)
    assert str(stop.value).startswith(f"{file} has text")


@_REQUIRES_YAML
def test_a_decisions_file_with_no_line_has_no_decision(tmp_path):
    path = _sdp(tmp_path)
    (Path(path) / "semantic_suggestions.csv").write_bytes(b"")
    assert OBSERVED_IRI in set(_closure_of_the_recorded_decision(path)["gaps"]["unresolved_iri"])
