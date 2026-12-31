"""The packages that every SDP validator runs (hub stream S-01).

The specification keeps one package that meets every rule and at least one
broken package for each rule in ``sdp.rules.yaml``, with the verdict each must
get. Its own validator, metasalmon and metasalmonpy all run them, so that a rule
means the same thing in the three. ``test_sdp_rule_dispatch.py`` holds the checks
of this package to the declared rules with packages written here; this file holds
the verdicts to the ones the specification expects. It is the port of
metasalmon's ``test-sdp-conformance.R``.

``data/sdp-conformance/`` is a copy, and its manifest names the commit it was
copied from. Do not edit it: change the set in smn-data-pkg.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from pathlib import Path

from metasalmonpy import sdp_schema
from sdp_rule_packages import refusal

CONFORMANCE = Path(__file__).resolve().parent / "data" / "sdp-conformance"
SET_PATH = "conformance/sdp-conformance.json"

# The broken packages that validation does not refuse yet, by case id. An entry
# says why and names the item that retires it, and the test fails when validation
# refuses its package, so the entry goes in the same change that closes the gap.
# A gap here that metasalmon does not have is a parity deviation and needs its
# row in both registers.
#
# Hub item B-515 asks for these two, and B-514 for the same two in metasalmon.
KNOWN_GAPS = {
    "datapackage_consistent_with_csv_metadata__unit_label": (
        "A field entry of datapackage.json is compared on the keys that "
        "write_salmon_datapackage() writes, and it does not write unit_label or "
        "column_role. Retires with B-515: a carried one must equal its dictionary cell."
    ),
    "datapackage_consistent_with_csv_metadata__unknown_field_key": (
        "A key of a field entry that is no column of the dictionary is ignored. "
        "Retires with B-515, which refuses it, as SPECIFICATION.md asks."
    ),
}


def read_set() -> dict:
    return json.loads((CONFORMANCE / "sdp-conformance.json").read_text(encoding="utf-8"))


def write_package(conformance: dict, directory: Path, case: dict = None) -> Path:
    """A folder with the files of the good package, changed as one case says."""
    files = dict(conformance["good"]["files"])
    if case is not None:
        files.update(case["changed_files"])
    root = Path(directory) / (case["id"] if case else "good")
    for path, lines in files.items():
        if lines is None:
            continue
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    return root


def problems(conformance: dict, directory: Path, gaps: dict = KNOWN_GAPS) -> list:
    """Where strict validation and the expected verdicts disagree, one text each."""
    found = []
    error = refusal(write_package(conformance, directory))
    if error is not None:
        found.append(f"good: refused, and it must pass: {error}")
    for case in conformance["cases"]:
        error = refusal(write_package(conformance, directory, case))
        rules = getattr(error, "sdp_rule_ids", None)
        if case["id"] in gaps:
            if error is not None:
                found.append(f"{case['id']}: refused now, so remove its known gap")
        elif error is None:
            found.append(f"{case['id']}: passed, and it breaks {case['rule']}")
        elif rules != [case["rule"]]:
            found.append(
                f"{case['id']}: refused under {', '.join(rules or ['no rule'])}, "
                f"not {case['rule']}: {error}"
            )
    ids = [case["id"] for case in conformance["cases"]]
    found.extend(f"{gap}: a known gap, and not a case" for gap in gaps if gap not in ids)
    return found


def case_of(conformance: dict, case_id: str) -> dict:
    return next(case for case in conformance["cases"] if case["id"] == case_id)


def test_the_conformance_set_is_the_one_its_manifest_names():
    manifest = json.loads((CONFORMANCE / "manifest.json").read_text(encoding="utf-8"))
    digest = hashlib.sha256((CONFORMANCE / "sdp-conformance.json").read_bytes()).hexdigest()
    assert manifest["files"] == {SET_PATH: digest}
    # The commit is checked by its shape only. That the copy is the file at that commit
    # needs the network, so whoever renews the copy compares the bytes.
    assert re.fullmatch("[0-9a-f]{40}", manifest["commit"])
    assert manifest["source"].startswith("https://github.com/")
    assert read_set()["source"] == manifest["source"]


def test_the_conformance_set_covers_the_rules_this_package_vendors():
    conformance = read_set()
    rules = sdp_schema.vendored_path(sdp_schema.SDP_RULES_PATH).read_text(encoding="utf-8")
    declared = sdp_schema._scan_rule_ids(rules)
    assert "methods_are_sosa_procedures" in declared
    assert conformance["spec_version"] == sdp_schema.sdp_profile_version()
    assert conformance["rules"] == declared
    assert {case["rule"] for case in conformance["cases"]} == set(declared)
    # The comparison below reads every case as one that must be refused.
    assert conformance["good"]["verdict"] == "accept"
    assert {case["verdict"] for case in conformance["cases"]} == {"refuse"}


def test_strict_validation_gives_the_verdicts_the_specification_expects(tmp_path):
    assert problems(read_set(), tmp_path) == []


# --- the rest shows that the comparison can fail ------------------------------


def test_a_broken_package_that_passes_is_reported(tmp_path):
    conformance = read_set()
    assert conformance["cases"]
    for case in conformance["cases"]:
        case["changed_files"] = {}
    assert problems(conformance, tmp_path, gaps={}) == [
        f"{case['id']}: passed, and it breaks {case['rule']}" for case in conformance["cases"]
    ]


def test_a_refused_good_package_is_reported(tmp_path):
    conformance = read_set()
    del conformance["good"]["files"]["metadata/codes.csv"]
    assert problems(conformance, tmp_path)[0].startswith("good: refused")


def test_a_refusal_under_another_rule_is_reported(tmp_path):
    conformance = read_set()
    case_of(conformance, "observation_component_order")["changed_files"] = copy.deepcopy(
        case_of(conformance, "table_file_paths_exist")["changed_files"]
    )
    (problem,) = problems(conformance, tmp_path)
    assert problem.startswith("observation_component_order: refused under table_file_paths_exist,")


def test_a_refusal_that_names_no_rule_is_reported(tmp_path):
    conformance = read_set()
    case_of(conformance, "observation_component_order")["changed_files"] = {
        "metadata/tables.csv": [
            line.replace(",survey_id,", ",no_such_column,")
            for line in conformance["good"]["files"]["metadata/tables.csv"]
        ]
    }
    (problem,) = problems(conformance, tmp_path)
    assert problem.startswith("observation_component_order: refused under no rule,")


def test_a_refusal_under_the_rule_and_one_more_is_reported(tmp_path):
    conformance = read_set()
    methods = case_of(conformance, "methods_are_sosa_procedures")
    title = case_of(conformance, "datapackage_consistent_with_csv_metadata")
    methods["changed_files"] = {**methods["changed_files"], **title["changed_files"]}
    conformance["cases"] = [methods]
    (problem,) = problems(conformance, tmp_path, gaps={})
    assert problem.startswith(
        "methods_are_sosa_procedures: refused under datapackage_consistent_with_csv_metadata, "
        "methods_are_sosa_procedures, not "
    )


def test_a_refusal_of_the_final_review_that_names_no_rule_is_reported(tmp_path):
    conformance = read_set()
    case = case_of(conformance, "methods_are_sosa_procedures")
    case["changed_files"] = {
        "metadata/tables.csv": [
            line.replace(",https://w3id.org/smn/Stock,survey_id,", ",,survey_id,")
            for line in conformance["good"]["files"]["metadata/tables.csv"]
        ]
    }
    conformance["cases"] = [case]
    (problem,) = problems(conformance, tmp_path, gaps={})
    assert problem.startswith("methods_are_sosa_procedures: refused under no rule, not ")


def test_a_known_gap_that_has_closed_or_is_not_a_case_is_reported(tmp_path):
    gaps = {
        **KNOWN_GAPS,
        "table_file_paths_exist": "a reason, and the item that retires it",
        "no_such_case": "a reason, and the item that retires it",
    }
    assert problems(read_set(), tmp_path, gaps=gaps) == [
        "table_file_paths_exist: refused now, so remove its known gap",
        "no_such_case: a known gap, and not a case",
    ]
