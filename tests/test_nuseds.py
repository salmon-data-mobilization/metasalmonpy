import unittest

import pandas as pd

from metasalmonpy import (
    nuseds_enumeration_method_crosswalk,
    nuseds_estimate_classification_crosswalk,
    nuseds_estimate_method_crosswalk,
)


class NusedsCrosswalkTests(unittest.TestCase):
    def test_enumeration_crosswalk_structure(self):
        cross = nuseds_enumeration_method_crosswalk()
        self.assertTrue({"nuseds_value", "method_family", "ontology_term", "notes"}.issubset(cross.columns))
        self.assertIn("Bank Walk", set(cross["nuseds_value"]))
        self.assertIn("unknown", set(cross["method_family"]))
        self.assertIn("FS", set(cross["method_family"]))

    def test_estimate_crosswalk_structure(self):
        cross = nuseds_estimate_method_crosswalk()
        self.assertTrue({"nuseds_value", "method_family", "guidance_interpretation", "ontology_term", "notes"}.issubset(cross.columns))
        self.assertIn("Sonar-ARIS", set(cross["nuseds_value"]))
        self.assertIn("depends", set(cross["method_family"]))
        self.assertIn("M", set(cross["method_family"]))

    def test_classification_crosswalk_maps_the_hyatt_types(self):
        # Hub backlog #101: ESTIMATE_CLASSIFICATION appeared nowhere in the
        # package although the released gcdfo 0.0.9 ships Type1-Type6 as
        # skos:Concepts under gcdfo:EstimateType, labelled to match the NuSEDS
        # strings (Hyatt 1997). A wiring gap, not an ontology gap — it must
        # not be filed as a term request. Mirrors metasalmon main's
        # test-nuseds-method-crosswalk.R.
        cross = nuseds_estimate_classification_crosswalk()

        self.assertEqual(
            list(cross.columns),
            ["nuseds_value", "estimate_type", "ontology_term", "notes"],
        )

        lookup = dict(zip(cross["nuseds_value"], cross["ontology_term"]))
        self.assertEqual(lookup["TRUE ABUNDANCE (TYPE-1)"], "gcdfo:Type1")
        self.assertEqual(lookup["TRUE ABUNDANCE (TYPE-2)"], "gcdfo:Type2")
        self.assertEqual(lookup["RELATIVE ABUNDANCE (TYPE-3)"], "gcdfo:Type3")
        self.assertEqual(lookup["RELATIVE ABUNDANCE (TYPE-4)"], "gcdfo:Type4")
        self.assertEqual(lookup["RELATIVE ABUNDANCE (TYPE-5)"], "gcdfo:Type5")
        self.assertEqual(lookup["PRESENCE-ABSENCE (TYPE-6)"], "gcdfo:Type6")

        # NO SURVEY THIS YEAR is an absence-of-observation marker, not an
        # estimate type: mapping it to any Type concept would be wrong, and
        # the crosswalk records that disposition instead of forcing a term.
        self.assertTrue(pd.isna(lookup["NO SURVEY THIS YEAR"]))
        no_survey_note = cross.loc[
            cross["nuseds_value"] == "NO SURVEY THIS YEAR", "notes"
        ].iloc[0]
        self.assertIn("absence", no_survey_note.lower())
        self.assertTrue(pd.isna(lookup["UNKNOWN"]))

        # The multi-year relative classifications have no released concept of
        # their own; they link at scheme level, the same convention the
        # estimate-method crosswalk uses for Cumulative CPUE.
        self.assertEqual(
            lookup["RELATIVE: CONSTANT MULTI-YEAR METHODS"],
            "gcdfo:EstimateType",
        )
        self.assertEqual(
            lookup["RELATIVE: VARYING MULTI-YEAR METHODS"],
            "gcdfo:EstimateType",
        )

    def test_crosswalks_carry_the_four_values_the_cleaned_release_adds(self):
        # Hub item B-439, the metasalmonpy half of B-438: the PSF cleaned
        # NuSEDS release (doi:10.5281/zenodo.19959144) holds four values the
        # crosswalks did not list. Brett ruled the targets on 2026-10-23: one
        # row maps, and three stay unmapped with a note. Each row is pinned
        # whole, with the strings metasalmon's
        # test-nuseds-method-crosswalk.R pins.
        def row(cross, value):
            rows = cross.loc[cross["nuseds_value"] == value]
            self.assertEqual(len(rows), 1, value)
            return {
                name: None if pd.isna(cell) else cell
                for name, cell in rows.iloc[0].items()
            }

        # An absence-of-observation marker, as NO SURVEY THIS YEAR is.
        self.assertEqual(
            row(nuseds_estimate_classification_crosswalk(), "NO SURVEY"),
            {
                "nuseds_value": "NO SURVEY",
                "estimate_type": None,
                "ontology_term": None,
                "notes": "Absence-of-observation marker, not an estimate type: no survey happened, so no Hyatt classification applies. Deliberately unmapped.",
            },
        )
        estimate = nuseds_estimate_method_crosswalk()
        # The concept Fixed Site Census already uses.
        self.assertEqual(
            row(estimate, "Fence Count"),
            {
                "nuseds_value": "Fence Count",
                "method_family": "FS",
                "guidance_interpretation": "Enumeration device/mode (often stored as estimate method)",
                "ontology_term": "gcdfo:FixedStationTally",
                "notes": "",
            },
        )
        # A field method in the estimate-method column.
        # gcdfo:AerialSurveyCount is an enumeration method, so it is not a
        # target here.
        self.assertEqual(
            row(estimate, "Aerial Survey"),
            {
                "nuseds_value": "Aerial Survey",
                "method_family": "unknown",
                "guidance_interpretation": "Method unknown/administrative label",
                "ontology_term": None,
                "notes": "Field method recorded in the estimate-method column, not an estimate method: gcdfo:AerialSurveyCount is an enumeration method. Deliberately unmapped.",
            },
        )
        # No documented gear or procedure stands behind the bare token.
        self.assertEqual(
            row(nuseds_enumeration_method_crosswalk(), "Net"),
            {
                "nuseds_value": "Net",
                "method_family": "unknown",
                "ontology_term": None,
                "notes": "Names no documented gear or procedure. Treat as method-unknown unless a specific field/analysis method is documented elsewhere.",
            },
        )


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
