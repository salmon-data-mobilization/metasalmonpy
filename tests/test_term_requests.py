import functools
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pandas as pd

from metasalmonpy import (
    detect_semantic_term_gaps,
    render_ontology_term_request,
    submit_term_request_issues,
    suggest_semantics,
    validate_semantics,
)


class TermRequestTests(unittest.TestCase):
    def test_detect_semantic_term_gaps_classifies_non_smn_candidates(self):
        suggestions = pd.DataFrame(
            {
                "dataset_id": ["d1", "d1"],
                "table_id": ["t1", "t1"],
                "column_name": ["run_id", "run_id"],
                "code_value": [pd.NA, pd.NA],
                "dictionary_role": ["variable", "variable"],
                "target_scope": ["column", "column"],
                "target_sdp_file": ["column_dictionary.csv", "column_dictionary.csv"],
                "target_sdp_field": ["term_iri", "term_iri"],
                "target_row_key": ["run_id", "run_id"],
                "search_query": ["run id", "run id"],
                "column_label": ["Run ID", "Run ID"],
                "column_description": ["Local run identifier", "Local run identifier"],
                "label": ["run id", "run identifier"],
                "iri": [pd.NA, pd.NA],
                "source": ["gbif", "worms"],
                "ontology": ["gbif", "worms"],
                "match_type": ["label", "label"],
                "definition": [pd.NA, pd.NA],
                "score": [0.9, 0.85],
            }
        )
        gaps = detect_semantic_term_gaps(suggestions=suggestions, include_dictionary_roles=["variable"])
        self.assertGreaterEqual(len(gaps), 1)
        self.assertEqual(gaps["placement_recommendation"].iloc[0], "profile")

    def test_render_and_dry_run_submit(self):
        gaps = pd.DataFrame(
            {
                "dataset_id": ["d1"],
                "table_id": ["t1"],
                "column_name": ["run_id"],
                "code_value": [pd.NA],
                "target_scope": ["column"],
                "target_sdp_file": ["column_dictionary.csv"],
                "target_sdp_field": ["term_iri"],
                "target_row_key": ["run_id"],
                "dictionary_role": ["variable"],
                "search_query": ["run id"],
                "column_label": ["Run ID"],
                "column_description": ["Dataset-specific run identifier"],
                "top_non_smn_source": ["gbif"],
                "top_non_smn_label": ["Run event id"],
                "top_non_smn_iri": [pd.NA],
                "top_non_smn_ontology": [pd.NA],
                "top_non_smn_match_type": ["label"],
                "top_non_smn_score": [0.9],
                "candidate_count": [1],
                "non_smn_sources": ["gbif"],
                "placement_recommendation": ["profile"],
                "placement_confidence": [0.82],
                "placement_rationale": ["contains internal identifier signal"],
            }
        )
        reqs = render_ontology_term_request(gaps, scope="profile", ask=False, profile_name="pacific-monitoring")
        self.assertEqual(reqs["request_scope"].iloc[0], "profile")
        self.assertIn("pacific-monitoring", reqs["request_title"].iloc[0])
        self.assertIn("New term template", reqs["request_body"].iloc[0])
        dry = submit_term_request_issues(reqs, dry_run=True, confirm=False)
        self.assertEqual(dry["status"].iloc[0], "dry_run")
        skipped = render_ontology_term_request(gaps, scope="skip", ask=False)
        uncertain = render_ontology_term_request(
            gaps,
            scope="uncertain",
            ask=False,
        )
        self.assertEqual(skipped["request_scope"].iloc[0], "skip")
        self.assertEqual(uncertain["request_scope"].iloc[0], "skip")

    def test_llm_request_new_term_remains_a_gap_even_with_smn_candidate(self):
        suggestions = pd.DataFrame(
            {
                "dataset_id": ["d1"],
                "table_id": ["t1"],
                "column_name": ["catch_weight"],
                "code_value": [pd.NA],
                "dictionary_role": ["variable"],
                "target_scope": ["column"],
                "target_sdp_file": ["column_dictionary.csv"],
                "target_sdp_field": ["term_iri"],
                "target_row_key": ["d1/t1/catch_weight"],
                "target_label": ["Catch weight"],
                "target_description": ["Whole-variable catch weight."],
                "search_query": ["catch weight"],
                "column_label": ["Catch weight"],
                "column_description": ["Whole-variable catch weight."],
                "source": ["smn"],
                "label": ["Fish weight"],
                "iri": ["https://w3id.org/smn/FishWeight"],
                "ontology": ["smn"],
                "match_type": ["label"],
                "definition": ["Weight of a fish."],
                "score": [0.95],
                "llm_decision": ["request_new_term"],
                "llm_confidence": [0.88],
                "llm_rationale": [
                    "FishWeight is a property, not the whole variable."
                ],
                "llm_new_term_label": ["Catch weight"],
                "llm_new_term_definition": [
                    "Weight associated with an observed catch."
                ],
                "llm_new_term_namespace": ["gcdfo"],
                "llm_escalated_from": ["reject_shortlist"],
            }
        )

        gaps = detect_semantic_term_gaps(suggestions=suggestions)

        self.assertEqual(len(gaps), 1)
        self.assertEqual(
            gaps["gap_detection_basis"].iloc[0],
            "llm_request_new_term",
        )
        self.assertEqual(gaps["llm_new_term_namespace"].iloc[0], "gcdfo")
        self.assertEqual(
            gaps["llm_escalated_from"].iloc[0],
            "reject_shortlist",
        )

    def test_detect_reads_assessments_attribute_when_suggestions_omitted(self):
        dictionary = pd.DataFrame(
            {
                "dataset_id": ["d1"],
                "table_id": ["t1"],
                "column_name": ["ocean_phase"],
                "column_label": ["Ocean phase"],
                "column_description": ["Assessment life-cycle phase."],
            }
        )
        dictionary.attrs["semantic_suggestions"] = pd.DataFrame()
        dictionary.attrs["semantic_llm_assessments"] = pd.DataFrame(
            {
                "dataset_id": ["d1"],
                "table_id": ["t1"],
                "column_name": ["ocean_phase"],
                "code_value": [pd.NA],
                "dictionary_role": ["constraint"],
                "target_scope": ["column"],
                "target_sdp_file": ["column_dictionary.csv"],
                "target_sdp_field": ["constraint_iri"],
                "search_query": ["ocean phase"],
                "llm_decision": ["request_new_term"],
                "llm_confidence": [0.8],
                "llm_rationale": ["No precise phase constraint exists."],
                "llm_new_term_label": ["Ocean phase"],
                "llm_new_term_definition": ["Marine life-cycle phase."],
            }
        )

        gaps = detect_semantic_term_gaps(dict_df=dictionary)

        self.assertEqual(len(gaps), 1)
        self.assertEqual(gaps["column_label"].iloc[0], "Ocean phase")
        self.assertEqual(
            gaps["gap_detection_basis"].iloc[0],
            "llm_request_new_term",
        )

    def test_gcdfo_namespace_routes_to_gcdfo_template_and_repo(self):
        suggestions = pd.DataFrame(
            {
                "dataset_id": ["d1"],
                "table_id": ["t1"],
                "column_name": ["ocean_phase"],
                "code_value": [pd.NA],
                "dictionary_role": ["constraint"],
                "target_scope": ["column"],
                "target_sdp_file": ["column_dictionary.csv"],
                "target_sdp_field": ["constraint_iri"],
                "target_row_key": ["d1/t1/ocean_phase"],
                "target_label": ["Ocean phase"],
                "target_description": ["Assessment life-cycle phase."],
                "search_query": ["ocean phase"],
                "column_label": ["Ocean phase"],
                "column_description": ["Assessment life-cycle phase."],
                "source": ["ols"],
                "label": ["Marine phase"],
                "iri": ["https://example.org/marine-phase"],
                "ontology": ["example"],
                "match_type": ["label"],
                "definition": ["Marine phase."],
                "score": [0.8],
                "llm_decision": ["request_new_term"],
                "llm_new_term_label": ["Ocean phase"],
                "llm_new_term_definition": ["Marine life-cycle phase."],
                "llm_new_term_namespace": [
                    "https://w3id.org/gcdfo/salmon#"
                ],
            }
        )
        gaps = detect_semantic_term_gaps(suggestions=suggestions)

        requests = render_ontology_term_request(
            gaps,
            scope="auto",
            ask=False,
        )

        self.assertEqual(requests["request_scope"].iloc[0], "gcdfo")
        self.assertEqual(
            requests["ontology_repo"].iloc[0],
            "dfo-pacific-science/dfo-salmon-ontology",
        )
        self.assertIn("GCDFO", requests["request_title"].iloc[0])
        self.assertIn(
            "dfo-salmon-ontology",
            requests["request_body"].iloc[0],
        )

    def test_live_submission_requires_explicit_confirmation(self):
        requests = pd.DataFrame(
            {
                "request_title": ["Request new shared SMN term: Test"],
                "request_body": ["Body"],
                "request_scope": ["smn"],
                "ontology_repo": [
                    "salmon-data-mobilization/salmon-domain-ontology"
                ],
            }
        )
        with self.assertRaisesRegex(ValueError, "confirm=True"):
            submit_term_request_issues(
                requests,
                token="unused",
                dry_run=False,
                confirm=False,
            )

    def test_conflicting_new_term_proposals_abort(self):
        dictionary = pd.DataFrame(
            {
                "dataset_id": ["d1"],
                "table_id": ["t1"],
                "column_name": ["catch_weight"],
            }
        )
        dictionary.attrs["semantic_suggestions"] = pd.DataFrame()
        dictionary.attrs["semantic_llm_assessments"] = pd.DataFrame(
            {
                "dataset_id": ["d1", "d1"],
                "table_id": ["t1", "t1"],
                "column_name": ["catch_weight", "catch_weight"],
                "code_value": [pd.NA, pd.NA],
                "dictionary_role": ["variable", "variable"],
                "target_scope": ["column", "column"],
                "target_sdp_file": [
                    "column_dictionary.csv",
                    "column_dictionary.csv",
                ],
                "target_sdp_field": ["term_iri", "term_iri"],
                "search_query": ["catch weight", "catch weight"],
                "llm_decision": [
                    "request_new_term",
                    "request_new_term",
                ],
                "llm_new_term_label": [
                    "Catch weight",
                    "Observed catch weight",
                ],
            }
        )

        with self.assertRaisesRegex(
            ValueError,
            "Conflicting llm_new_term_label",
        ):
            detect_semantic_term_gaps(dict_df=dictionary)


class NoCandidateGapTests(unittest.TestCase):
    """Zero-candidate targets are gaps, not silence (hub backlog #97).

    Both entry paths used to short-circuit on empty suggestions, so a concept
    no vocabulary contains -- one retrieval finds nothing for -- produced
    zero gaps and a result that read as clean. suggest_semantics() now
    attaches the discovered targets as ``semantic_targets``, and
    detect_semantic_term_gaps() reports any target with no retrieval evidence
    at all as ``gap_detection_basis = "no_candidates"``. Mirrors metasalmon
    main's test-term-request-helpers.R regression tests, which were verified
    RED on the pre-fix R tree.
    """

    @staticmethod
    def _dictionary(columns):
        from metasalmonpy import infer_dictionary

        data = pd.DataFrame({name: [1.0, 2.0] for name in columns})
        dictionary = infer_dictionary(
            data,
            dataset_id="demo",
            table_id="t1",
        )
        return data, dictionary

    def test_zero_candidate_target_is_a_no_candidates_gap(self):
        from metasalmonpy import suggest_semantics
        from metasalmonpy.term_requests import GAP_COLUMNS

        data, dictionary = self._dictionary(["cryptic_novel_metric"])
        dictionary.loc[0, "column_role"] = "measurement"
        dictionary.loc[0, "column_description"] = (
            "A concept no vocabulary contains a term for"
        )

        def empty_search(query, role=None, sources=None):
            return pd.DataFrame()

        out = suggest_semantics(
            data,
            dictionary,
            sources=["ols"],
            max_per_role=1,
            search_fn=empty_search,
        )
        suggestions = out.attrs["semantic_suggestions"]
        self.assertEqual(len(suggestions), 0)

        targets = out.attrs["semantic_targets"]
        self.assertIsInstance(targets, pd.DataFrame)
        self.assertGreaterEqual(len(targets), 1)

        gaps = detect_semantic_term_gaps(out)
        self.assertGreaterEqual(len(gaps), 1)
        self.assertEqual(list(gaps.columns), GAP_COLUMNS)
        self.assertTrue((gaps["gap_detection_basis"] == "no_candidates").all())

        term_row = gaps[
            (gaps["column_name"] == "cryptic_novel_metric")
            & (gaps["target_sdp_field"] == "term_iri")
        ]
        self.assertEqual(len(term_row), 1)
        self.assertEqual(int(term_row["candidate_count"].iloc[0]), 0)
        self.assertTrue(pd.isna(term_row["top_non_smn_iri"].iloc[0]))
        self.assertTrue(pd.isna(term_row["llm_decision"].iloc[0]))

    def test_no_candidates_and_candidate_gap_coexist_per_target(self):
        from metasalmonpy import suggest_semantics

        data, dictionary = self._dictionary(
            ["spawner_count", "cryptic_novel_metric"]
        )
        dictionary["column_role"] = "measurement"
        dictionary.loc[
            dictionary["column_name"] == "spawner_count",
            "column_description",
        ] = "Natural-origin spawner abundance estimate"
        dictionary.loc[
            dictionary["column_name"] == "cryptic_novel_metric",
            "column_description",
        ] = "A concept no vocabulary contains a term for"

        # Candidates exist only for the spawner column, and only non-SMN
        # ones, so it is a classic candidate_gap; the cryptic column finds
        # nothing anywhere.
        def selective_search(query, role=None, sources=None):
            if "spawner" not in str(query).lower():
                return pd.DataFrame()
            return pd.DataFrame(
                {
                    "label": ["Spawner abundance"],
                    "iri": ["https://example.org/spawner-abundance"],
                    "source": ["ols"],
                    "ontology": ["demo"],
                    "role": [role],
                    "match_type": ["label"],
                    "definition": ["External candidate"],
                    "score": [0.9],
                }
            )

        out = suggest_semantics(
            data,
            dictionary,
            sources=["ols"],
            max_per_role=1,
            search_fn=selective_search,
        )
        gaps = detect_semantic_term_gaps(out)

        cryptic = gaps[gaps["column_name"] == "cryptic_novel_metric"]
        spawner = gaps[gaps["column_name"] == "spawner_count"]
        self.assertGreaterEqual(len(cryptic), 1)
        self.assertTrue(
            (cryptic["gap_detection_basis"] == "no_candidates").all()
        )
        # The distinction is per TARGET, not per column: the spawner targets
        # whose query matched keep the historical candidate_gap basis, while
        # its unit target -- whose "count" query found nothing -- is reported
        # as no_candidates.
        self.assertEqual(
            spawner.loc[
                spawner["target_sdp_field"] == "term_iri",
                "gap_detection_basis",
            ].tolist(),
            ["candidate_gap"],
        )
        self.assertEqual(
            spawner.loc[
                spawner["target_sdp_field"] == "unit_iri",
                "gap_detection_basis",
            ].tolist(),
            ["no_candidates"],
        )

        # The include filters apply to no-candidate targets exactly as they
        # apply to suggestion-backed ones.
        only_variable = detect_semantic_term_gaps(
            out,
            include_dictionary_roles=["variable"],
        )
        self.assertTrue(
            (only_variable["dictionary_role"] == "variable").all()
        )
        self.assertIn(
            "no_candidates",
            only_variable.loc[
                only_variable["column_name"] == "cryptic_novel_metric",
                "gap_detection_basis",
            ].tolist(),
        )

        # The explicit-suggestions path is unchanged: it sees only the rows it
        # was handed, so an empty table still yields an empty result.
        self.assertEqual(
            len(detect_semantic_term_gaps(suggestions=pd.DataFrame())),
            0,
        )

    def test_an_assessed_target_is_not_a_no_candidates_gap(self):
        # "No candidates" means no retrieval evidence at all: a target with an
        # assessment of ANY decision was found and judged, so it keeps its
        # historical treatment (here: no gap, because the decision is not
        # request_new_term).
        from metasalmonpy import suggest_semantics
        from metasalmonpy.llm_review import normalize_assessment_rows

        data, dictionary = self._dictionary(["cryptic_novel_metric"])
        dictionary.loc[0, "column_role"] = "measurement"
        dictionary.loc[0, "column_description"] = (
            "A concept no vocabulary contains a term for"
        )

        def empty_search(query, role=None, sources=None):
            return pd.DataFrame()

        out = suggest_semantics(
            data,
            dictionary,
            sources=["ols"],
            max_per_role=1,
            search_fn=empty_search,
        )
        targets = out.attrs["semantic_targets"]
        assessed = targets.copy()
        assessed["llm_decision"] = "review"
        out.attrs["semantic_llm_assessments"] = normalize_assessment_rows(
            assessed
        )

        gaps = detect_semantic_term_gaps(out)
        self.assertEqual(len(gaps), 0)


class HandPickedAcceptGapTests(unittest.TestCase):
    """A recorded hand-picked accept is not ontology-gap evidence (hub B-216).

    A gap row claims that retrieval found no ``smn`` term, and the term-request
    pipeline acts on that claim: render_ontology_term_request() drafts the
    request and submit_term_request_issues() files it. The row
    apply_sdp_semantics() records for ``accept_suggestion(iri=...)``, whose
    ``source`` is ``metadata_write._HAND_PICKED_SOURCE``, is a reviewer's
    decision, not retrieval output. Counted, its blank ``search_query`` made it
    a target of its own whose only candidate was not ``smn``, so a post-review
    ``semantic_suggestions.csv`` reported a gap for the slot the reviewer had
    just filled. Mirrors metasalmon's test-metadata-write.R test of the same
    behaviour (hub B-176).
    """

    # Outside w3id.org/smn/ on purpose: the detector counts that namespace as
    # smn whatever ``source`` says, so an smn IRI here never shows the false gap.
    HANDPICKED_IRI = "https://example.org/Handpicked"

    @staticmethod
    def _non_smn_hits(query, role=None, sources=None):
        # Retrieval finds only non-smn terms, and only for the variable slot, so
        # that slot is a real gap before the review and must stay one after it.
        if role != "variable":
            return pd.DataFrame()
        return pd.DataFrame(
            {
                "label": ["Fish count", "Tally"],
                "iri": [
                    "https://example.org/ols/FishCount",
                    "https://example.org/ols/Tally",
                ],
                "source": ["ols", "ols"],
                "ontology": ["ols", "ols"],
                "role": [role, role],
                "match_type": ["label_exact", "label_exact"],
                "definition": ["A count.", "A count."],
                "score": [4.5, 3.5],
            }
        )

    def test_the_post_review_file_yields_the_pre_review_gaps(self):
        from metasalmonpy import (
            accept_suggestion,
            apply_sdp_semantics,
            create_sdp,
            review_semantics,
            semantic_suggestions,
        )
        from metasalmonpy import semantics as sem
        from metasalmonpy.metadata_write import _HAND_PICKED_SOURCE

        seeded = functools.partial(
            sem.suggest_semantics, search_fn=self._non_smn_hits
        )
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            sem, "suggest_semantics", seeded
        ):
            path = str(
                create_sdp(
                    {"spawners": pd.DataFrame({"spawner_count": [120, 340]})},
                    path=Path(tmp) / "pkg",
                    dataset_id="demo-1",
                    semantic_max_per_role=2,
                    seed_semantics=True,
                    seed_verbose=False,
                    check_updates=False,
                )
            )
            before = detect_semantic_term_gaps(
                suggestions=semantic_suggestions(path)
            )
            # The premise: before the review the slot is one real non-smn gap.
            self.assertEqual(before["top_non_smn_source"].tolist(), ["ols"])

            review = accept_suggestion(
                review_semantics(path),
                "spawner_count",
                "variable",
                iri=self.HANDPICKED_IRI,
            )
            apply_sdp_semantics(path, review, quiet=True)
            record = semantic_suggestions(path)
            # The premise: what the detector is fed carries the recorded row.
            recorded = record[record["iri"] == self.HANDPICKED_IRI]
            self.assertEqual(recorded["source"].tolist(), [_HAND_PICKED_SOURCE])

            after = detect_semantic_term_gaps(suggestions=record)

        self.assertNotIn(self.HANDPICKED_IRI, after["top_non_smn_iri"].tolist())
        # Exactly the pre-review gap rows: the real gap survives and nothing is
        # added for the slot the reviewer filled.
        pd.testing.assert_frame_equal(after, before)

    def test_the_recorded_row_does_not_reach_the_embedded_assessments(self):
        """The drop precedes the embedded LLM fields, not only the candidates.

        apply_sdp_semantics() leaves a recorded row's LLM columns empty, so this
        row is built by hand, and what it pins is the order: a row dropped only
        from the candidate evidence would still reach the gap table as an
        ``llm_request_new_term`` target through the embedded assessments.
        """
        from metasalmonpy.metadata_write import _HAND_PICKED_SOURCE

        slot = {
            "dataset_id": "demo-1",
            "table_id": "spawners",
            "column_name": "spawner_count",
            "code_value": pd.NA,
            "dictionary_role": "variable",
            "target_scope": "column",
            "target_sdp_file": "column_dictionary.csv",
            "target_sdp_field": "term_iri",
        }
        suggestions = pd.DataFrame(
            [
                {
                    **slot,
                    "search_query": "spawner count",
                    "label": "Fish count",
                    "iri": "https://example.org/ols/FishCount",
                    "source": "ols",
                    "ontology": "ols",
                    "match_type": "label_exact",
                    "definition": "A count.",
                    "score": 4.5,
                    "llm_decision": "request_new_term",
                },
                {
                    **slot,
                    "search_query": pd.NA,
                    "label": pd.NA,
                    "iri": self.HANDPICKED_IRI,
                    "source": _HAND_PICKED_SOURCE,
                    "ontology": pd.NA,
                    "match_type": pd.NA,
                    "definition": pd.NA,
                    "score": pd.NA,
                    "llm_decision": "request_new_term",
                },
            ]
        )

        gaps = detect_semantic_term_gaps(suggestions=suggestions)

        # The retrieved row's own embedded request is still read; the recorded
        # row contributes nothing, as a candidate or as an assessment.
        self.assertEqual(gaps["search_query"].tolist(), ["spawner count"])
        self.assertEqual(
            gaps["gap_detection_basis"].tolist(),
            ["candidate_gap_and_llm_request_new_term"],
        )
        self.assertNotIn(self.HANDPICKED_IRI, gaps["top_non_smn_iri"].tolist())


class BlankParentTests(unittest.TestCase):
    """No request names a parent that nobody chose (hub item B-560).

    ``validate_semantics()`` proposed smn:TargetOrLimitRateOrAbundance as the
    parent of every measurement column without a term. The renderer does not read
    ``suggested_parent_iri``. It keeps the column in its result, so the old
    parent went out with each request that the column was joined to.
    """

    FIXED_PARENT = "TargetOrLimitRateOrAbundance"

    def _dictionary(self):
        return pd.DataFrame(
            {
                "dataset_id": "d1",
                "table_id": "t1",
                "column_name": ["id", "total_catch", "water_temperature"],
                "column_label": ["ID", "Total catch", "Water temperature"],
                "column_description": ["Row identifier", "Total catch", "Water temperature"],
                "column_role": ["identifier", "measurement", "measurement"],
                "value_type": ["string", "integer", "integer"],
                "term_iri": "",
            }
        )

    def _term_gaps(self, dictionary):
        # The search finds nothing, so each target is a gap and no network is used.
        suggested = suggest_semantics(
            None, dictionary, sources="ols", max_per_role=1,
            search_fn=lambda *args, **kwargs: pd.DataFrame(),
        )
        gaps = detect_semantic_term_gaps(suggested)
        gaps = gaps[gaps["target_sdp_field"] == "term_iri"].reset_index(drop=True)
        self.assertEqual(set(gaps["column_name"]), {"total_catch", "water_temperature"})
        return gaps

    def test_the_parent_of_validate_semantics_reaches_a_request_as_blank(self):
        dictionary = self._dictionary()
        gaps = self._term_gaps(dictionary)
        missing = validate_semantics(dictionary)["missing_terms"]
        parents = dict(zip(dictionary.loc[missing.index, "column_name"], missing["suggested_parent_iri"]))
        gaps["suggested_parent_iri"] = gaps["column_name"].map(parents)

        for scope in ("smn", "gcdfo", "profile", "auto"):
            with self.subTest(scope=scope):
                requests = render_ontology_term_request(gaps, scope=scope, profile_name="p")
                self.assertEqual(requests["suggested_parent_iri"].tolist(), ["", ""])
                self.assertNotIn(self.FIXED_PARENT, requests.to_csv())

    def test_each_form_of_a_blank_parent_gives_the_same_request(self):
        gaps = self._term_gaps(self._dictionary())
        parent_text = {
            "smn": "## Suggested parent term(s)\n\nCurator decision required.\n",
            "gcdfo": "* **Parent term(s):** Curator decision required.\n",
        }
        for scope in ("smn", "gcdfo", "profile", "auto"):
            without_column = render_ontology_term_request(gaps, scope=scope, profile_name="p")
            for body in without_column["request_body"]:
                self.assertIn(parent_text.get(scope, ""), body)
            for blank in ("", None, float("nan"), pd.NA):
                with self.subTest(scope=scope, blank=repr(blank)):
                    with_blank = gaps.copy()
                    with_blank["suggested_parent_iri"] = pd.Series([blank] * len(gaps), dtype=object)
                    requests = render_ontology_term_request(with_blank, scope=scope, profile_name="p")
                    pd.testing.assert_frame_equal(
                        requests.drop(columns="suggested_parent_iri"), without_column
                    )


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
