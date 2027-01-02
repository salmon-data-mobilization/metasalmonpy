"""Every rule ``sdp.rules.yaml`` declares is checked (hub item B-463).

The port of metasalmon's ``test-sdp-rule-dispatch.R`` (B-48). The declared
rules and the validator were not connected, so rules were loaded and never
executed and nothing said so. These tests hold them together from both ends:

* every id the vendored file declares has a registered check, and every
  registered check answers a declared id;
* every id has a package here that breaks it, and validation refuses that
  package AND names that id, so an entry that checks nothing fails too.

A rule added to ``sdp.rules.yaml`` fails both until it has a check and a
violating package. Do not silence either by removing an id from the file: it is
vendored byte for byte from the specification.
"""

from __future__ import annotations

import copy
import datetime
import enum
import errno
import io
import json
import os
import re
import shutil
import stat
import warnings
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import requests

from metasalmonpy import (
    create_sdp,
    migrate_sdp_methods,
    package_io,
    read_salmon_datapackage,
    read_sdp_observation_structures,
    sdp_schema,
    set_sdp_column,
    set_sdp_dataset,
    write_salmon_datapackage,
    write_sdp_observation_structures,
)
from metasalmonpy.sdp_methods import SdpExtensionError
from sdp_rule_packages import (
    COMPONENTS_CSV,
    component_rows,
    conforming_package,
    data_resource,
    edit_csv,
    edit_descriptor,
    gcdfo,
    read_descriptor,
    read_rows,
    refusal,
    set_cell,
    smn,
    structure_rows,
    warned,
    write_back,
)

RULES_FILE = sdp_schema.vendored_path(sdp_schema.SDP_RULES_PATH)


# --- the scan that reads the ids ----------------------------------------------


def yaml_ids(text: str) -> list:
    yaml = pytest.importorskip("yaml", reason="PyYAML is in the [eml] extra")
    return [rule.get("id") or "" for rule in yaml.safe_load(text).get("rules") or []]


def test_the_scan_returns_the_ids_pyyaml_returns():
    text = RULES_FILE.read_text(encoding="utf-8")
    scanned = sdp_schema._scan_rule_ids(text)
    assert "methods_are_sosa_procedures" in scanned
    assert scanned == yaml_ids(text)


@pytest.mark.parametrize(
    "text",
    [
        "rules:\n  - id: one\n    severity: error\n  - severity: error\n    id: two\n",
        "rules:\n- id: 'one'\n- id: \"two\"  # a note\n- id: three # another\n",
        # Text that looks like an item, inside a block and a quoted value.
        "rules:\n- id: one\n  description: >-\n    - id: not_an_item\n\n    id: nor_this\n"
        "- id: two\n  description: \"folds onto\n    - id: neither\"\n",
        "rules:\n# a comment\n- id: one\n\n  # another\n  severity: error\nother:\n- id: not_a_rule\n",
        "rules:\n- severity: error\n- id: two\n",
        "version: 1\n",
        "rules: []\n",
        "rules:\nother: 1\n",
        "rules: # the checks\n- id: one\n",
        "rules: [] # none\n",
        # A sequence under a key, at the depth of the key.
        "rules:\n- id: one\n  tags:\n  - id: not_a_rule\n    note: x\n  - plain\n"
        "  severity: error\n- tags:\n  - a\n  id: two\n",
    ],
)
def test_the_scan_reads_other_layouts_as_pyyaml_does(text):
    assert sdp_schema._scan_rule_ids(text) == yaml_ids(text)


@pytest.mark.parametrize(
    "text",
    [
        "rules: [{id: one}]\n",
        "rules:\n  one: {severity: error}\n",
        "rules:\n- {id: one}\n",
        "rules:\n- id: >-\n    one\n",
        "rules:\n- id:\n    one\n",
    ],
)
def test_the_scan_refuses_a_layout_it_cannot_read(text):
    with pytest.raises(sdp_schema.SdpSchemaError, match="rules"):
        sdp_schema._scan_rule_ids(text)


# --- the dispatch -------------------------------------------------------------


def set_component(root, column, field, value):
    return set_cell(root, COMPONENTS_CSV, field, value, column_name=column)


def _no_codes(root):
    # Without the structure files, so the usedProcedure rule cannot answer for
    # this one.
    shutil.rmtree(root / "metadata" / "structure")
    (root / "metadata" / "codes.csv").unlink()


def _blank_code(root):
    edit_csv(root, "metadata/codes.csv", lambda rows: rows + [{**rows[0], "code_value": ""}])


def _outside_file(root):
    shutil.copy(root / "data" / "stock_recruit.csv", root.parent / "outside.csv")
    set_cell(root, "metadata/tables.csv", "file_name", "../outside.csv")


# One package per declared rule, each breaking that rule and no other.
RULE_VIOLATIONS = {
    "codes_required_for_categorical_columns": _no_codes,
    "code_value_required_without_vocabulary_iri": _blank_code,
    "measurement_columns_require_iadopt_fields": lambda root: set_cell(
        root, "metadata/column_dictionary.csv", "entity_iri", "", column_name="recruits"
    ),
    "table_file_paths_exist": _outside_file,
    "column_dictionary_matches_data_headers": lambda root: set_cell(
        root, "data/stock_recruit.csv", "unlisted", "x"
    ),
    "datapackage_consistent_with_csv_metadata": lambda root: set_cell(
        root, "metadata/dataset.csv", "title", "A title the descriptor does not carry"
    ),
    "observation_structure_files_are_paired": lambda root: (root / COMPONENTS_CSV).unlink(),
    "one_measure_per_observation_structure": lambda root: set_component(
        root, "age", "component_role", "measure"
    ),
    "observation_components_reference_columns": lambda root: set_component(
        root, "age", "column_name", "not_a_column"
    ),
    "observation_component_order": lambda root: set_component(
        root, "estimate_method", "component_order", "9"
    ),
    "dimensions_define_measure_grain": lambda root: set_cell(
        root, "data/stock_recruit.csv", "total_spawners", "101", return_year="2023"
    ),
    "methods_are_sosa_procedures": lambda root: set_cell(
        root, "metadata/tables.csv", "method_iri", smn("Stock")
    ),
    # A method where a modifier belongs: the mistake the rule names.
    "statistical_modifier_is_variable_identity": lambda root: set_cell(
        root, "metadata/column_dictionary.csv", "statistical_modifier_iri",
        smn("EnumerationMethod"), column_name="recruits",
    ),
    "row_varying_procedures_use_codes": lambda root: set_cell(
        root, "metadata/codes.csv", "term_iri", gcdfo("Type1"), code_value="mark_recapture"
    ),
}


def rule_ids(error):
    return getattr(error, "sdp_rule_ids", None)


def declare(monkeypatch, ids):
    monkeypatch.setattr(sdp_schema, "_sdp_rule_ids", lambda: list(ids))


def test_every_declared_rule_has_a_check_and_no_check_is_orphaned():
    declared = sdp_schema._scan_rule_ids(RULES_FILE.read_text(encoding="utf-8"))
    checks = sdp_schema._sdp_rule_checks()
    assert "methods_are_sosa_procedures" in declared
    assert set(declared) == set(checks)
    assert sdp_schema._sdp_unchecked_rule_ids() == []
    assert all(stages and all(map(callable, stages.values())) for stages in checks.values())


def test_the_package_each_violation_starts_from_passes_strict_validation(tmp_path):
    root = conforming_package(tmp_path)
    assert warned(root, require_iris=True) == ""


def test_every_declared_rule_has_a_package_that_breaks_it():
    declared = sdp_schema._scan_rule_ids(RULES_FILE.read_text(encoding="utf-8"))
    assert set(RULE_VIOLATIONS) == set(declared)


@pytest.mark.parametrize("rule_id", RULE_VIOLATIONS)
def test_strict_validation_refuses_a_package_that_breaks(rule_id, tmp_path):
    root = conforming_package(tmp_path)
    RULE_VIOLATIONS[rule_id](root)
    error = refusal(root)
    assert isinstance(error, ValueError)
    assert rule_ids(error) == [rule_id]


def test_a_declared_rule_with_no_check_is_reported(tmp_path, monkeypatch):
    # What an SDP release that adds a rule looks like to this version.
    root = conforming_package(tmp_path)
    declare(monkeypatch, sdp_schema._sdp_rule_ids() + ["synthetic_rule_with_no_check"])
    assert sdp_schema._sdp_unchecked_rule_ids() == ["synthetic_rule_with_no_check"]
    assert "synthetic_rule_with_no_check" in warned(root)
    error = refusal(root)
    assert "synthetic_rule_with_no_check" in str(error)
    assert rule_ids(error) == ["synthetic_rule_with_no_check"]


def test_the_declared_ids_drive_the_dispatch(tmp_path, monkeypatch):
    # The registry alone runs nothing: a rule the schema does not declare is not
    # checked, and one it declares is.
    rule_id = "codes_required_for_categorical_columns"
    root = conforming_package(tmp_path)
    RULE_VIOLATIONS[rule_id](root)
    assert rule_ids(refusal(root)) == [rule_id]
    declare(monkeypatch, [one for one in sdp_schema._sdp_rule_ids() if one != rule_id])
    assert refusal(root) is None


def test_a_schema_that_declares_no_rules_is_not_a_clean_validation(tmp_path, monkeypatch):
    root = conforming_package(tmp_path)
    declare(monkeypatch, [])
    assert "declares no rules" in str(refusal(root))
    assert "declares no rules" in warned(root)


@pytest.fixture
def selected_schema(monkeypatch):
    """Another schema bundle, selected by URL, with one file of it replaced."""

    def select(path=None, content=None):
        def fetch(base_url, wanted, timeout):
            if wanted != path:
                return sdp_schema.vendored_path(wanted).read_text(encoding="utf-8")
            if isinstance(content, Exception):
                raise content
            return content

        monkeypatch.setattr(sdp_schema, "_fetch_text", fetch)
        sdp_schema.set_sdp_schema_source("auto")
        sdp_schema.set_sdp_schema_base_url("https://example.org/sdp")

    yield select
    sdp_schema.set_sdp_schema_base_url(None)


def test_a_selected_schema_with_a_rule_nothing_checks_is_reported(selected_schema, tmp_path):
    root = conforming_package(tmp_path)
    rules = RULES_FILE.read_text(encoding="utf-8").replace("\nrules:\n", "\nrules: # the checks\n")
    item = re.search(r"^ *- id:", rules, re.MULTILINE).group()
    selected_schema(sdp_schema.SDP_RULES_PATH, f"{rules.rstrip()}\n{item} brand_new_rule\n")
    assert "does not check: brand_new_rule" in warned(root)
    assert rule_ids(refusal(root)) == ["brand_new_rule"]


@pytest.mark.parametrize(
    "path, content",
    [
        (sdp_schema.SDP_RULES_PATH, None),
        (sdp_schema.SDP_PROFILE_PATH, "<html>not the profile</html>"),
        (sdp_schema.SDP_PROFILE_PATH, '{"$id": "https://example.org/another"}'),
    ],
    ids=["flow style rules", "not JSON", "inconsistent"],
)
def test_a_selected_schema_that_cannot_be_understood_is_reported(
    path, content, selected_schema, tmp_path
):
    root = conforming_package(tmp_path)
    if content is None:
        head = RULES_FILE.read_text(encoding="utf-8").split("\nrules:\n")[0]
        content = head + "\nrules: [{id: brand_new_rule}]\n"
    selected_schema(path, content)
    message = warned(root)
    assert "could not be understood" in message
    assert "bundled with metasalmonpy" in message
    assert "could not be understood" in str(refusal(root))


def test_a_selected_schema_that_cannot_be_reached_is_replaced_by_the_bundled_one(
    selected_schema, tmp_path
):
    root = conforming_package(tmp_path)
    selected_schema(sdp_schema.SDP_RULES_PATH, requests.ConnectionError("no route to host"))
    assert warned(root, require_iris=True) == ""


@pytest.mark.parametrize(
    "rule_id",
    [
        "codes_required_for_categorical_columns",
        "code_value_required_without_vocabulary_iri",
        "table_file_paths_exist",
    ],
)
def test_the_file_and_code_rules_are_refused_in_the_default_mode_too(rule_id, tmp_path):
    root = conforming_package(tmp_path)
    RULE_VIOLATIONS[rule_id](root)
    error = refusal(root, require_iris=False)
    assert rule_ids(error) == [rule_id]
    assert f"SDP rule: {rule_id}." in str(error)


def test_a_codes_row_with_no_value_says_what_to_do_about_it(tmp_path):
    # ``create_sdp()`` wrote such a row for blank text up to 0.6.3.
    root = conforming_package(tmp_path)
    _blank_code(root)
    assert "or delete the row" in str(refusal(root, require_iris=False))
    edit_csv(root, "metadata/codes.csv", lambda rows: [r for r in rows if r["code_value"]])
    assert refusal(root) is None


def test_a_boolean_column_of_procedures_is_matched_to_the_codes_as_written(tmp_path):
    # The data file holds TRUE and FALSE, and so do the codes.
    codes = {"mark_recapture": "TRUE", "expanded_count": "FALSE"}
    root = conforming_package(tmp_path)

    def coded(field):
        return lambda rows: [{**row, field: codes[row[field]]} for row in rows]

    edit_csv(root, "metadata/codes.csv", coded("code_value"))
    edit_csv(root, "data/stock_recruit.csv", coded("estimate_method"))
    set_cell(
        root, "metadata/column_dictionary.csv", "value_type", "boolean",
        column_name="estimate_method",
    )
    write_back(root)
    assert warned(root, require_iris=True) == ""
    set_cell(root, "metadata/codes.csv", "code_value", "True", code_value="TRUE")
    assert "unregistered code(s) TRUE. metadata/codes.csv has True, FALSE." in str(refusal(root))


def test_a_dictionary_with_no_column_role_is_refused_by_the_component_rule(tmp_path):
    root = conforming_package(tmp_path)
    edit_csv(
        root, "metadata/column_dictionary.csv",
        lambda rows: [{k: v for k, v in row.items() if k != "column_role"} for row in rows],
    )
    assert "must bind a measurement dictionary column" in str(refusal(root, require_iris=False))


def test_a_column_is_bound_at_most_once_in_a_structure(tmp_path):
    root = conforming_package(tmp_path)
    set_cell(
        root, COMPONENTS_CSV, "column_name", "stock_id",
        observation_structure_id="total_spawners_by_brood", component_order="2",
    )
    error = refusal(root)
    assert rule_ids(error) == ["observation_component_order"]
    assert "bound at most once" in str(error)


def test_a_structure_cannot_bind_a_column_the_data_file_lacks(tmp_path):
    # Validation reports the header first, so the structure writer shows it.
    root = conforming_package(tmp_path, structures=False)
    edit_csv(
        root, "data/stock_recruit.csv",
        lambda rows: [{key: row[key] for key in row if key != "age"} for row in rows],
    )
    with pytest.raises(ValueError, match="has no column age, which an observation component"):
        write_sdp_observation_structures(root, structure_rows(), component_rows())


def test_a_blank_code_value_beside_a_vocabulary_iri_is_a_reference(tmp_path):
    root = conforming_package(tmp_path)
    reference = {"code_value": "", "vocabulary_iri": "https://w3id.org/gcdfo/salmon"}
    edit_csv(root, "metadata/codes.csv", lambda rows: rows + [{**rows[0], **reference}])
    assert refusal(root) is None


@pytest.mark.parametrize(
    "file_name",
    [
        "https://example.org/data.csv",
        "//server/share/data.csv",
        "/etc/hostname",
        "~/data.csv",
        "C:/data/data.csv",
        "data\\stock_recruit.csv",
        "data/../../outside.csv",
        "data",
        "data/stock_recruit.csv/",
        "data/" + "a" * 300 + ".csv",
        # The reader finds this one under data/. The rule asks for the path.
        "stock_recruit.csv",
    ],
)
def test_a_table_path_must_name_a_file_inside_the_package(file_name, tmp_path):
    root = conforming_package(tmp_path, structures=False)
    set_cell(root, "metadata/tables.csv", "file_name", file_name)
    for require_iris in (False, True):
        assert rule_ids(refusal(root, require_iris)) == ["table_file_paths_exist"]


def test_a_bare_file_name_is_refused_with_the_path_to_write(tmp_path):
    root = conforming_package(tmp_path, structures=False)
    set_cell(root, "metadata/tables.csv", "file_name", "stock_recruit.csv")
    message = str(refusal(root, require_iris=False))
    assert "the file is at 'data/stock_recruit.csv', and file_name must give that path" in message
    assert "could not be loaded" not in message
    write_back(root)
    assert refusal(root) is None


@pytest.mark.parametrize("content", ["", "\n"], ids=["no bytes", "a newline"])
def test_an_empty_data_file_is_reported_by_the_header_rule(content, tmp_path):
    root = conforming_package(tmp_path, structures=False)
    (root / "data" / "stock_recruit.csv").write_text(content)
    for require_iris in (False, True):
        error = refusal(root, require_iris)
        assert rule_ids(error) == ["column_dictionary_matches_data_headers"]
        assert "Table 'stock_recruit' is missing dictionary columns in data: stock_id" in str(error)


def test_a_link_is_judged_by_where_it_leads(tmp_path):
    root = conforming_package(tmp_path, structures=False)
    outside = tmp_path / "outside.csv"
    shutil.copy(root / "data" / "stock_recruit.csv", outside)
    link = root / "data" / "linked.csv"
    try:
        os.symlink(outside, link)
    except OSError:
        pytest.skip("Filesystem does not permit symlink creation")
    set_cell(root, "metadata/tables.csv", "file_name", "data/linked.csv")
    edit_descriptor(root, lambda d: data_resource(d).update(path="data/linked.csv"))
    assert "outside the package" in str(refusal(root))
    link.unlink()
    os.symlink(root / "data" / "stock_recruit.csv", link)
    assert refusal(root) is None


# --- the descriptor against the CSVs ------------------------------------------


def test_a_stale_descriptor_warns_and_is_refused_under_strict_validation(tmp_path):
    # The CSVs are canonical and documented as editable, so a package between an
    # edit and a rewrite is unfinished rather than broken.
    root = conforming_package(tmp_path)
    RULE_VIOLATIONS["datapackage_consistent_with_csv_metadata"](root)
    stale = "datapackage.json title does not match metadata/dataset.csv title."
    assert stale in warned(root)
    message = str(refusal(root))
    assert stale in message
    assert "write_salmon_datapackage()" in message


def _field(descriptor, position):
    return data_resource(descriptor)["schema"]["fields"][position]


def _undeclared(descriptor):
    extra = copy.deepcopy(data_resource(descriptor))
    extra.update(name="dropped_table", path="data/dropped_table.csv")
    descriptor["resources"].append(extra)


def _without_codes(descriptor):
    descriptor["resources"] = [r for r in descriptor["resources"] if r["name"] != "sdp_codes"]


def _fields_by_name(descriptor):
    schema = data_resource(descriptor)["schema"]
    schema["fields"] = {field["name"]: field for field in schema["fields"]}


DRIFTS = {
    "id": lambda d: d.update(id="another-dataset"),
    "license": lambda d: d["licenses"][0].update(name="MIT"),
    "contributor": lambda d: d["contributors"][0].update(title="Somebody else"),
    "contact": lambda d: d["contributors"][1].pop("email"),
    "resource": lambda d: d["resources"].remove(data_resource(d)),
    "resource_name": lambda d: data_resource(d).update(name="another_table"),
    "resource_title": lambda d: data_resource(d).update(title="Another title"),
    "resource_description": lambda d: data_resource(d).update(description="Another"),
    # The package has no primary key.
    "primary_key": lambda d: data_resource(d)["schema"].update(primaryKey="stock_id"),
    "bare_number": lambda d: d["resources"].append(1),
    "bare_text": lambda d: d["resources"].append("notes"),
    "bare_boolean": lambda d: d["resources"].append(True),
    "path": lambda d: data_resource(d).update(path="data/other.csv"),
    "metadata": _without_codes,
    "undeclared": _undeclared,
    "order": lambda d: data_resource(d)["schema"]["fields"].reverse(),
    "fields_by_name": _fields_by_name,
    "type": lambda d: _field(d, 1).update(type="string"),
    "required": lambda d: _field(d, 1).pop("constraints"),
    "unit": lambda d: _field(d, 4).update(unit_iri="https://example.org/unit"),
    "schema_by_reference": lambda d: data_resource(d).update(schema="schemas/stock.json"),
}


@pytest.mark.parametrize("drift", DRIFTS)
def test_drift_is_caught_wherever_the_descriptor_repeats_the_csvs(drift, tmp_path):
    root = edit_descriptor(conforming_package(tmp_path), DRIFTS[drift])
    assert rule_ids(refusal(root)) == ["datapackage_consistent_with_csv_metadata"]
    assert refusal(root, require_iris=False) is None


@pytest.mark.parametrize(
    "entry, columns, added",
    [
        ("creator", "creator", {}),
        ("contact", "contact_name and contact_email", {}),
        ("contact", "contact_name", {"contact_email": ""}),
        ("contact", "contact_name, contact_email and contact_org", {"contact_org": "Data Unit"}),
    ],
)
def test_a_contributor_that_differs_is_reported_with_the_columns_it_is_built_from(
    entry, columns, added, tmp_path
):
    # Hub item B-528. The message named a column `contact`, which dataset.csv
    # does not have.
    root = conforming_package(tmp_path)
    for field, value in added.items():
        set_cell(root, "metadata/dataset.csv", field, value)
    header = read_rows(root, "metadata/dataset.csv")[0]
    assert set(columns.replace(" and ", ", ").split(", ")) <= set(header)

    def change(descriptor):
        descriptor["contributors"] = [
            one for one in descriptor["contributors"] if one["role"] != entry
        ]

    message = warned(edit_descriptor(root, change))
    assert (
        f"datapackage.json contributors does not match metadata/dataset.csv {columns}." in message
    )


def test_a_primary_key_is_compared_as_it_is_written(tmp_path):
    # A Frictionless tool looks for a column with that exact name.
    root = set_cell(
        conforming_package(tmp_path, structures=False), "metadata/tables.csv",
        "primary_key", "stock_id, return_year",
    )
    for written, agrees in (
        (["stock_id", "return_year"], True),
        (["stock_id ", "return_year"], False),
        ("stock_id,return_year", False),
        (["return_year", "stock_id"], False),
    ):
        edit_descriptor(root, lambda d: data_resource(d)["schema"].update(primaryKey=written))
        assert ("primaryKey does not match" in warned(root)) is not agrees, written
        assert (refusal(root) is None) is agrees, written


def test_a_bare_entry_of_resources_is_reported_with_its_text(tmp_path):
    # One appended beside the entries the package needs, which no other
    # comparison sees. A null is no entry.
    root = edit_descriptor(
        conforming_package(tmp_path), lambda d: d["resources"].extend(["notes{1}", 1, None])
    )
    assert 'entries of resources that are not JSON objects: "notes{1}", 1.' in warned(root)
    edit_descriptor(root, lambda d: d.update(resources=d["resources"][:-3] + [None]))
    assert warned(root, require_iris=True) == ""


def test_an_omission_and_an_added_key_are_not_disagreements(tmp_path):
    def change(descriptor):
        _field(descriptor, 4).pop("unit_iri")
        data_resource(descriptor)["note"] = "added by hand"
        descriptor["keywords"] = ["salmon"]

    assert refusal(edit_descriptor(conforming_package(tmp_path), change)) is None


@pytest.mark.parametrize("key", ["unit_label", "column_role"])
def test_a_field_entry_may_carry_any_other_column_of_its_dictionary_row(tmp_path, key):
    # The writer adds neither, and the specification permits both.
    root = conforming_package(tmp_path)
    held = {"unit_label": "individual", "column_role": "measurement"}[key]

    def carry(position, value):
        return edit_descriptor(root, lambda d: _field(d, position).update({key: value}))

    assert refusal(carry(4, held)) is None
    message = str(refusal(carry(4, "count")))
    assert f"field 'total_spawners' does not match metadata/column_dictionary.csv: {key}." in message
    carry(4, held)
    # ``stock_id`` has no unit, and an empty cell may be carried empty.
    if key == "unit_label":
        assert refusal(carry(0, "")) is None
        assert refusal(carry(0, None)) is None
        assert "field 'stock_id' does not match" in str(refusal(carry(0, "count")))


@pytest.mark.parametrize("key", ["note{1}", "format", "required", "column_label", "method_iri"])
def test_a_field_entry_has_no_key_of_its_own(tmp_path, key):
    root = edit_descriptor(
        conforming_package(tmp_path), lambda d: _field(d, 4).update({key: "x"})
    )
    error = refusal(root)
    assert error.sdp_rule_ids == ["datapackage_consistent_with_csv_metadata"]
    assert f"field 'total_spawners' has a key that a field entry may not have: {key}." in str(error)
    assert "column_role" in str(error) and "unit_label" in str(error)


@pytest.mark.parametrize("key", ["method_iri", "custom"])
def test_a_method_that_only_the_descriptor_holds_is_not_lost_by_the_advice(tmp_path, key):
    # sdp-0.2.0 had the method of a column here. The hint of the rule asks for a
    # rewrite, and that drops the key.
    root = conforming_package(tmp_path)
    method = gcdfo("FixedSiteCensusManual")
    value = method if key == "method_iri" else {"iAdopt:methodIri": method}
    # Both measurement columns, because a method of one table is for all of them.
    edit_descriptor(root, lambda d: [_field(d, n).update({key: value}) for n in (4, 5)])
    set_cell(root, "metadata/tables.csv", "method_iri", "")
    assert "Run migrate_sdp_methods() before a rewrite" in str(refusal(root))
    migrate_sdp_methods(root)
    assert read_rows(root, "metadata/tables.csv")[0]["method_iri"] == method
    assert key not in _field(read_descriptor(root), 4)
    assert refusal(root) is None


def test_the_keys_of_the_writer_are_permitted_under_a_schema_that_lacks_one(
    selected_schema, tmp_path
):
    path = sdp_schema.SDP_METADATA_SCHEMA_PATHS["column_dictionary"]
    schema = json.loads(sdp_schema.vendored_path(path).read_text(encoding="utf-8"))
    schema["fields"] = [one for one in schema["fields"] if one["name"] != "entity_iri"]
    selected_schema(path, json.dumps(schema))
    root = conforming_package(tmp_path)
    assert "entity_iri" in _field(read_descriptor(root), 4)
    assert refusal(root) is None


def test_a_setter_keeps_the_keys_a_person_added_in_step(tmp_path):
    # Without this, a package with ``unit_label`` in its descriptor is refused
    # after ``set_sdp_column()``, which wrote the dictionary alone.
    root = edit_descriptor(
        conforming_package(tmp_path),
        lambda d: _field(d, 4).update(unit_label="individual", column_role="measurement"),
    )
    set_sdp_column(root, "total_spawners", unit_label="fish", quiet=True)
    assert _field(read_descriptor(root), 4)["unit_label"] == "fish"
    assert refusal(root) is None
    set_sdp_column(root, "total_spawners", unit_label=pd.NA, quiet=True)
    assert "unit_label" not in _field(read_descriptor(root), 4)
    assert _field(read_descriptor(root), 4)["column_role"] == "measurement"
    assert refusal(root) is None

    # An entry without the key gets none, and the file keeps its bytes. The space
    # at its end is not what a rewrite would put there.
    descriptor = root / "datapackage.json"
    written = descriptor.read_bytes() + b" \n"
    descriptor.write_bytes(written)
    set_sdp_column(root, "recruits", unit_label="fish", quiet=True)
    assert descriptor.read_bytes() == written


@pytest.mark.parametrize("resources", [5, True, "x", {"name": "y2019"}, None, [5, "x", None]])
@pytest.mark.parametrize("field", ["unit_label", "column_label"])
def test_a_setter_passes_over_resources_that_are_no_list_of_objects(tmp_path, resources, field):
    # Such a file names no table, so it stays as it is, and the cell is set.
    root = edit_descriptor(
        conforming_package(tmp_path), lambda d: d.update(resources=resources)
    )
    set_sdp_column(root, "total_spawners", quiet=True, **{field: "fish"})
    rows = read_rows(root, "metadata/column_dictionary.csv")
    assert next(r for r in rows if r["column_name"] == "total_spawners")[field] == "fish"
    assert read_descriptor(root)["resources"] == resources


def test_each_end_of_the_temporal_coverage_is_compared_with_its_own_cell(tmp_path):
    # The writer emits no ``temporal`` without a start, and an end alone is still
    # not wrong.
    root = conforming_package(tmp_path)
    set_cell(root, "metadata/dataset.csv", "temporal_end", "2003-01-01")
    edit_descriptor(root, lambda d: d.update(temporal={"end": "2003-01-01"}))
    assert refusal(root) is None
    edit_descriptor(root, lambda d: d.update(temporal={"end": "2004-01-01"}))
    assert "temporal.end" in str(refusal(root))


def test_no_descriptor_is_nothing_to_disagree_with(tmp_path):
    root = conforming_package(tmp_path, structures=False)
    (root / "datapackage.json").unlink()
    assert refusal(root) is None


# A metadata cell, and how a CSV spells it in a column of mixed values and in one
# of its own dtype. ``datapackage.json`` holds that text, whatever the spelling.
SECOND = datetime.datetime(2019, 1, 2, 3, 4, 5)
TYPED_CELLS = {
    "float": (2019.0, "2019.0", "2019.0"),
    "small_float": (1e-07, "1e-07", "1e-07"),
    "bool": (True, "True", "TRUE"),
    "int": (2019, "2019", "2019"),
    "decimal": (Decimal("1.50"), "1.50", "1.50"),
    "numpy_float": (np.float64(2019), "2019.0", "2019.0"),
    "numpy_float32": (np.float32(0.1), "0.1", "0.1"),
    "numpy_int": (np.int64(2019), "2019", "2019"),
    "numpy_bool": (np.bool_(True), "True", "TRUE"),
    "numpy_datetime": (
        np.datetime64(SECOND, "s"), "2019-01-02T03:04:05", "2019-01-02T03:04:05Z",
    ),
    "date": (datetime.date(2019, 1, 2), "2019-01-02", "2019-01-02"),
    "datetime": (SECOND, "2019-01-02T03:04:05Z", "2019-01-02T03:04:05Z"),
    "timestamp": (pd.Timestamp(SECOND), "2019-01-02T03:04:05Z", "2019-01-02T03:04:05Z"),
}


@pytest.mark.parametrize("native", [False, True], ids=["object", "native"])
@pytest.mark.parametrize("kind", TYPED_CELLS)
def test_a_package_just_written_agrees_with_itself_whatever_its_cells_hold(kind, native, tmp_path):
    value, *spellings = TYPED_CELLS[kind]
    text = spellings[native]
    root = tmp_path / "package"

    def frame(rows, typed, **columns):
        cells = pd.Series([value] * rows, dtype=None if native else object)
        return pd.DataFrame({**columns, **{name: cells for name in typed}})

    repeated = ("title", "description", "creator", "contact_name", "contact_email", "contact_org")
    labels = ("table_label", "description")
    fields = ("column_label", "column_description")
    write_salmon_datapackage(
        {value: pd.DataFrame({"site": ["a"], "count": [1.5]})},
        frame(1, ("dataset_id", *repeated, "temporal_start", "temporal_end"), license=["MIT"]),
        frame(
            1, ("dataset_id", "table_id", *labels),
            file_name=["data/t.csv"], observation_unit=["Stock"],
            observation_unit_iri=[smn("Stock")], primary_key=["site"],
        ),
        frame(
            2, ("dataset_id", "table_id", *fields),
            column_name=["site", "count"], column_role=["identifier", "attribute"],
            value_type=["string", "number"], required=[True, False],
        ),
        path=str(root),
    )
    for require_iris in (False, True):
        assert warned(root, require_iris) == ""

    dataset, = read_rows(root, "metadata/dataset.csv")
    table, = read_rows(root, "metadata/tables.csv")
    column = read_rows(root, "metadata/column_dictionary.csv")[0]
    assert {dataset[name] for name in ("dataset_id", *repeated, "temporal_start")} == {text}
    assert {table[name] for name in ("dataset_id", "table_id", *labels)} == {text}
    assert {column[name] for name in fields} == {text}

    descriptor = read_descriptor(root)
    resource = descriptor["resources"][-1]
    field = resource["schema"]["fields"][0]
    people = [one["title"] for one in descriptor["contributors"]]
    assert descriptor["temporal"] == {"start": text, "end": text}
    assert [
        descriptor["id"], descriptor["title"], *people, resource["name"], resource["title"],
        field["description"],
    ] == [text] * (5 + len(people))


def test_codes_edited_with_pandas_still_name_their_table(tmp_path):
    # A gap makes the year a float, so the tables are named 2019.0 and 2020.0, and
    # ``pd.read_csv()`` gives the ``table_id`` of ``codes.csv`` back as a number.
    root = tmp_path / "package"
    catch = pd.DataFrame({"year": [2019, 2019, 2020, None], "gear": ["GN", "TR", "GN", "TR"]})
    quietly(
        create_sdp, dict(list(catch.groupby("year"))), path=str(root), dataset_id="d",
        seed_semantics=False,
    )
    package = read_salmon_datapackage(root)
    codes = pd.read_csv(root / "metadata" / "codes.csv")
    codes["code_label"] = "Gear " + codes["code_value"]
    quietly(
        write_salmon_datapackage, package["resources"], package["dataset"], package["tables"],
        package["dictionary"], codes=codes, path=str(root), overwrite=True,
    )
    assert {row["table_id"] for row in read_rows(root, "metadata/codes.csv")} == {"2019.0", "2020.0"}
    assert "datapackage.json" not in warned(root)


@pytest.mark.parametrize("dataset_id", ["d", "1.0"])
def test_metadata_edited_with_pandas_still_names_the_columns(dataset_id, tmp_path):
    # Every name here is text that ``pd.read_csv()`` reads as a number.
    root = tmp_path / "package"
    data = pd.DataFrame([["Y", "N"], ["N", "Y"]], columns=["1.0", "2.0"])
    write_coded(root, data, ["Y", "N"], name="1.0", dataset_id=dataset_id, others=["2.0"])
    frames = {
        name: pd.read_csv(root / "metadata" / f"{name}.csv")
        for name in ("dataset", "tables", "column_dictionary", "codes")
    }
    frames["tables"]["primary_key"] = 1.0
    write_salmon_datapackage(
        {"t": data}, frames["dataset"], frames["tables"], frames["column_dictionary"],
        codes=frames["codes"], path=str(root), overwrite=True,
    )
    assert "datapackage.json" not in warned(root)
    schema = read_descriptor(root)["resources"][-1]["schema"]
    assert schema["primaryKey"] == "1.0"
    assert [field["name"] for field in schema["fields"]] == ["1.0", "2.0"]


def test_two_tables_are_not_written_to_one_file(tmp_path):
    # A path outside data/ loses its folder, so both of these become data/sites.csv.
    root = tmp_path / "package"
    tables = {"y2019": pd.DataFrame({"fish": [1]}), "y2020": pd.DataFrame({"fish": [2]})}
    quietly(create_sdp, tables, path=str(root), dataset_id="d", seed_semantics=False)
    for year in ("2019", "2020"):
        (root / year).mkdir()
        (root / "data" / f"y{year}.csv").rename(root / year / "sites.csv")
        set_cell(
            root, "metadata/tables.csv", "file_name", f"{year}/sites.csv", table_id=f"y{year}"
        )
    before = {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}

    def rewrite(package):
        return quietly(
            write_salmon_datapackage, package["resources"], package["dataset"],
            package["tables"], package["dictionary"], codes=package["codes"], path=str(root),
            overwrite=True,
        )

    package = read_salmon_datapackage(root)
    with pytest.raises(ValueError, match="'y2019' and 'y2020' would both be written to data/sites"):
        rewrite(package)
    assert {path: path.read_bytes() for path in root.rglob("*") if path.is_file()} == before

    # One path in two spellings is one file, and the message still names both tables.
    package["tables"]["file_name"] = ["data/sites.csv", "data//sites.csv"]
    with pytest.raises(ValueError, match="'y2019' and 'y2020' would both be written to data/"):
        rewrite(package)

    # Nothing is lost where the two hold the same data, or have a file each. Validation
    # compares each table with its own entry, and not with the first one at the path.
    package["tables"]["file_name"] = ["2019/sites.csv", "2020/sites.csv"]
    package["resources"]["y2020"] = package["resources"]["y2019"]
    rewrite(package)
    assert (root / "data" / "sites.csv").read_text() == "fish\n1\n"
    assert "datapackage.json" not in warned(root)
    # So the entry of a table that is gone from the CSVs has to be counted.
    for name in ("tables", "column_dictionary"):
        edit_csv(
            root, f"metadata/{name}.csv",
            lambda rows: [row for row in rows if row["table_id"] != "y2019"],
        )
    assert "lists more tables at 'data/sites.csv' than" in warned(root)
    package["tables"]["file_name"] = ["data/2019/sites.csv", "./data/2020/sites.csv"]
    package["resources"]["y2020"] = tables["y2020"]
    rewrite(package)
    assert (root / "data" / "2020" / "sites.csv").read_text() == "fish\n2\n"


def two_table_package(root):
    """Two tables, and a function that writes them back to other paths."""
    tables = {"a": pd.DataFrame({"n": [1]}), "b": pd.DataFrame({"n": [2]})}
    quietly(create_sdp, tables, path=str(root), dataset_id="d", seed_semantics=False)
    package = read_salmon_datapackage(root)

    def rewrite(
        file_names, resources=package["resources"], path=root, prune=False, table_ids=("a", "b")
    ):
        rows = [row % 2 for row in range(len(table_ids))]
        tables = package["tables"].iloc[rows].reset_index(drop=True)
        tables["file_name"] = file_names
        tables["table_id"] = table_ids
        with warnings.catch_warnings(record=True) as said:
            warnings.simplefilter("always")
            write_salmon_datapackage(
                resources, package["dataset"], tables, package["dictionary"],
                codes=package["codes"], path=str(path), overwrite=True, prune=prune,
            )
        return "\n".join(str(warning.message) for warning in said)

    return rewrite


def data_resources(root):
    """The ids and paths of the data tables in ``datapackage.json``."""
    resources = json.loads((root / "datapackage.json").read_text())["resources"]
    return {
        entry["name"]: entry["path"] for entry in resources if entry["path"].startswith("data/")
    }


def listed_paths(root):
    return list(pd.read_csv(root / "metadata" / "tables.csv")["file_name"])


def relist(root, old, new):
    tables = root / "metadata" / "tables.csv"
    text = tables.read_text()
    assert old in text
    tables.write_text(text.replace(old, new))


def ignores_case(directory):
    (directory / "case").touch()
    return (directory / "CASE").exists()


def test_two_paths_are_one_file_where_the_file_system_says_so(tmp_path, monkeypatch):
    # Hub item B-484.
    asked = []

    def ignoring(path):
        """The answer of a file system that ignores case, whatever this one does."""
        asked.append(path)
        return str(path).lower() in {str(there).lower() for there in tmp_path.rglob("*")}

    def one_file(first, second, target=tmp_path):
        return package_io._same_file(target, target / first, target / second)

    with monkeypatch.context() as patched:
        patched.setattr(package_io.Path, "exists", ignoring)
        assert one_file("data/a.csv", "data/A.csv")
        assert one_file("data/X/a.csv", "data/x/a.csv")
        assert one_file("A.csv", "a.csv")
        # It is asked inside the package, and leaves nothing there. On Windows nothing
        # is asked: two paths that differ only in case are equal there.
        expected = 0 if Path("A") == Path("a") else 3
        assert len(asked) == expected
        assert all(path.is_relative_to(tmp_path) for path in asked)
        assert not os.listdir(tmp_path)
        # It is asked only where it can matter. One accent can be stored in two ways.
        assert one_file("data//a.csv", "./data/a.csv")
        assert not one_file("data/a.csv", "data/b.csv")
        assert len(asked) == expected
        patched.setattr(package_io.Path, "exists", lambda path: True)
        assert one_file("data/\u00e9.csv", "data/e\u0301.csv")
    # With no answer, nothing is lost on a guess.
    (tmp_path / "file").touch()
    assert one_file("a.csv", "A.csv", target=tmp_path / "file")


def test_a_file_system_that_ignores_case_does_not_lose_a_table(tmp_path, monkeypatch):
    # Hub item B-484. As macOS and Windows are by default, and as the ``macos`` job of
    # CI runs it. Elsewhere the answer of the file system is replaced, so that the test
    # says something there too, and the two spellings stay two files.
    real = ignores_case(tmp_path)
    if not real:
        monkeypatch.setattr(
            package_io, "_same_file",
            lambda target, first, second: str(first).lower() == str(second).lower(),
        )
    root = tmp_path / "package"
    rewrite = two_table_package(root)

    assert "Removed" not in rewrite(["data/A.csv", "data/b.csv"])
    assert (root / "data" / "A.csv").read_text() == "n\n1\n"
    if real:
        assert sorted(os.listdir(root / "data")) == ["A.csv", "b.csv"]
        warned(root)
        # A table with no data has no file to give another name to (B-493).
        rewrite(["data/A.csv", "data/B.csv"], {"a": pd.DataFrame({"n": [1]})})
        assert listed_paths(root) == ["data/A.csv", "data/b.csv"]

    before = {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}
    fresh = tmp_path / "fresh"
    for path in (root, fresh):
        with pytest.raises(ValueError, match="takes data/x.csv and data/X.csv for one file"):
            rewrite(["data/x.csv", "2020/X.csv"], path=path)
    assert {path: path.read_bytes() for path in root.rglob("*") if path.is_file()} == before
    assert not os.listdir(fresh)
    # Nothing is lost where the two hold the same data.
    same_data = {"a": pd.DataFrame({"n": [1]}), "b": pd.DataFrame({"n": [1]})}
    for _ in range(2):
        rewrite(["data/x.csv", "data/X.csv"], same_data)
    assert (root / "data" / "x.csv").read_text() == "n\n1\n"


def test_a_file_system_that_respects_case_keeps_two_spellings_apart(tmp_path):
    if ignores_case(tmp_path):
        pytest.skip("this file system ignores case")
    root = tmp_path / "package"
    rewrite = two_table_package(root)

    assert "Removed data resource(s) no longer declared in tables.csv: data/a.csv" in rewrite(
        ["data/A.csv", "data/b.csv"]
    )
    assert sorted(os.listdir(root / "data")) == ["A.csv", "b.csv"]
    rewrite(["data/x.csv", "data/X.csv"])
    assert (root / "data" / "x.csv").read_text() == "n\n1\n"
    assert (root / "data" / "X.csv").read_text() == "n\n2\n"
    rewrite(["data/x/s.csv", "data/X/s.csv"])
    assert (root / "data" / "x" / "s.csv").read_text() == "n\n1\n"
    assert (root / "data" / "X" / "s.csv").read_text() == "n\n2\n"
    # The question leaves nothing behind.
    assert sorted(os.listdir(root)) == [
        ".sdp-package", "README-review.txt", "data", "datapackage.json", "metadata"
    ]


def files_of(root):
    return {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}


def test_a_folder_has_one_name_on_a_file_system_that_ignores_case(
    tmp_path, monkeypatch, capsys
):
    # Hub item B-496. On Linux, ``tables.csv`` with the other name is a table that
    # cannot be read.
    real = ignores_case(tmp_path)
    if not real:
        monkeypatch.setattr(
            package_io, "_same_file",
            lambda target, first, second: str(first).lower() == str(second).lower(),
        )
    root = tmp_path / "package"
    rewrite = two_table_package(root)

    def said(*args, **kwargs):
        capsys.readouterr()
        warnings_of = rewrite(*args, **kwargs)
        return warnings_of + capsys.readouterr().out

    def assert_paths(*expected):
        assert listed_paths(root) == list(expected)
        assert data_resources(root) == dict(zip("ab", expected))
        # The names as the disk gives them, and not as this test asks for them.
        on_disk = {
            os.path.relpath(os.path.join(folder, name), root).replace(os.sep, "/")
            for folder, _, names in os.walk(root / "data") for name in names
        }
        assert on_disk == {path.replace("//", "/") for path in expected}
        assert (root / expected[0]).read_text() == "n\n1\n"
        assert (root / expected[1]).read_text() == "n\n2\n"

    assert "file system" not in said(["data/Sub/a.csv", "data/b.csv"])
    # A new name for the folder of a table, and for a folder of another table.
    out = said(["data/sub/a.csv", "data/b.csv"])
    assert "takes data/sub/a.csv and data/Sub/a.csv for one file" in out
    assert "Removed" not in out
    assert_paths("data/Sub/a.csv", "data/b.csv")
    rewrite(["data/Sub/a.csv", "data//sub/New/b.csv"])
    assert_paths("data/Sub/a.csv", "data//Sub/New/b.csv")
    # No data for one table, whose folder has the other name in ``tables.csv``.
    if real:
        relist(root, "data/Sub/a.csv", "data/sub/a.csv")
        out = said(["data/sub/a.csv", "data/b.csv"], {"b": pd.DataFrame({"n": [2]})})
        assert "tables.csv has data/Sub/a.csv" in out
        assert_paths("data/Sub/a.csv", "data/b.csv")
    # Two tables in one file: the message has the names that the caller gave.
    with pytest.raises(ValueError, match="takes data/sub/x.csv and data/Sub/x.csv for one file"):
        rewrite(["data/sub/x.csv", "data/Sub/x.csv"])
    # Two names in one call, with nothing on disk. ``prune`` leaves no old folder.
    out = said(["data/sub/x/a.csv", "data/SUB/X/b.csv"], prune=True)
    assert "tables.csv has data/sub/x/b.csv" in out
    assert_paths("data/sub/x/a.csv", "data/sub/x/b.csv")
    # A table that has no data and no file yet, with and without ``prune``.
    for prune in (True, False):
        only_a = {"a": pd.DataFrame({"n": [1]})}
        rewrite(["data/sub/a.csv", "data/SUB/b.csv"], only_a, prune=prune)
        assert listed_paths(root) == ["data/sub/a.csv", "data/sub/b.csv"]
    # ``data`` keeps its name in ``tables.csv``, because the readers use it.
    if real:
        (root / "data").rename(root / "DATA")
        rewrite(["data/sub/a.csv", "data/b.csv"])
        assert data_resources(root) == {"a": "data/sub/a.csv", "b": "data/b.csv"}


def everything_in(root):
    return {
        path.relative_to(root).as_posix(): path.read_bytes() if path.is_file() else None
        for path in root.rglob("*")
    }


def test_prune_changes_nothing_when_the_new_files_cannot_be_installed(tmp_path, monkeypatch):
    # Hub item B-496.
    root = tmp_path / "package"
    rewrite = two_table_package(root)
    (root / "notes").mkdir()
    (root / "notes" / "mine.txt").write_text("the person's own file")
    before = everything_in(root)

    # A file and a folder of one name, and a name that is too long for the disk.
    for path, message in (
        ("data/b.csv/a.csv", "could not be written, so prune=True deleted nothing"),
        (f"data/{'a' * 300}.csv", "name"),
    ):
        with pytest.raises((ValueError, OSError), match=message):
            rewrite([path, "data/b.csv"], prune=True)
        assert everything_in(root) == before

    # A move that fails, whichever it is. A program on Windows can hold a file open.
    moves, failing, vanishing = [], set(), set()
    move_entry = package_io._move_entry

    def move(entry, source, to):
        moves.append(entry)
        if len(moves) in vanishing:
            path = source / entry
            shutil.rmtree(path) if path.is_dir() else path.unlink()
        if len(moves) in failing:
            raise PermissionError(entry)
        move_entry(entry, source, to)

    monkeypatch.setattr(package_io, "_move_entry", move)
    rewrite(["data/a.csv", "data/b.csv"], prune=True)
    assert not (root / "notes").exists()
    assert not [path for path in everything_in(root) if "sdp-prune" in path]
    # Six entries have moved out and four have moved in. Now it is four and four.
    assert len(moves) == 10
    before = everything_in(root)
    for one in range(1, 9):
        moves.clear()
        failing = {one}
        with pytest.raises(ValueError, match="deleted nothing"):
            rewrite(["data/new.csv", "data/b.csv"], prune=True)
        assert everything_in(root) == before, one
    # An entry that is gone when it must move: an old one is no loss, a new one is.
    moves.clear()
    failing, vanishing = set(), {5}
    with pytest.raises(ValueError, match="deleted nothing"):
        rewrite(["data/new.csv", "data/b.csv"], prune=True)
    assert everything_in(root) == before
    moves.clear()
    vanishing = {1}
    rewrite(["data/a.csv", "data/b.csv"], prune=True)
    assert everything_in(root) == before
    # The old files that cannot be deleted are named, and the new package is in place.
    vanishing = set()
    with monkeypatch.context() as patched:
        patched.setattr(package_io, "_delete_folder", lambda folder: None)
        assert "Could not delete the folder" in rewrite(["data/a.csv", "data/b.csv"], prune=True)
    assert (root / "data" / "a.csv").read_text() == "n\n1\n"
    rewrite(["data/a.csv", "data/b.csv"], prune=True)
    assert everything_in(root) == before
    # If the old files cannot move back either, the message says where they are.
    moves.clear()
    failing = set(range(5, 20))
    with pytest.warns(UserWarning, match=r"are in .*sdp-prune-.*old"):
        with pytest.raises(ValueError, match="deleted nothing"):
            package_io._replace_dir_entries(root, {root / "data" / "new.csv": b"n"})
    [work] = root.glob(".sdp-prune-*")
    assert everything_in(work / "old") == before


def test_a_full_disk_changes_nothing(tmp_path, monkeypatch):
    # Hub item B-496, with and without ``prune``.
    root = tmp_path / "package"
    rewrite = two_table_package(root)
    before = everything_in(root)

    class FullDisk(io.FileIO):
        def write(self, data):
            super().write(data[:1])
            raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(os, "fdopen", FullDisk)
    for prune in (False, True):
        with pytest.raises(ValueError, match="No space left"):
            rewrite(["data/new.csv", "data/b.csv"], prune=prune)
        assert everything_in(root) == before


@pytest.mark.skipif(os.name == "nt", reason="Windows cannot move the working folder")
def test_prune_works_from_a_folder_inside_the_package(tmp_path, monkeypatch):
    # Hub item B-496. That folder moves with the old package, and a relative path
    # moves with it.
    root = tmp_path / "package"
    rewrite = two_table_package(root)
    (root / "scripts").mkdir()
    monkeypatch.chdir(root / "scripts")
    rewrite(["data/new.csv", "data/b.csv"], prune=True, path="../../package")
    assert {path.name for path in root.iterdir()} == {
        ".sdp-package", "data", "datapackage.json", "metadata"
    }
    assert (root / "data" / "new.csv").read_text() == "n\n1\n"
    # A path that is still right comes back as it was given.
    monkeypatch.chdir(tmp_path)
    package = read_salmon_datapackage(root)
    assert write_salmon_datapackage(
        package["resources"], package["dataset"], package["tables"], package["dictionary"],
        codes=package["codes"], path="package", overwrite=True, prune=True,
    ) == Path("package")
    # ``create_sdp()`` writes its own files after the swap.
    (root / "scripts").mkdir()
    monkeypatch.chdir(root / "scripts")
    quietly(
        create_sdp, {"a": pd.DataFrame({"n": [1]})}, path="../../package", dataset_id="d",
        seed_semantics=False, overwrite=True, prune=True,
    )
    assert {path.name for path in root.iterdir()} == {
        ".sdp-package", "README-review.txt", "data", "datapackage.json", "metadata"
    }


@pytest.mark.skipif(os.name == "nt", reason="Windows has no such folders")
def test_prune_deletes_a_read_only_folder_and_not_what_a_link_points_to(tmp_path):
    # Hub item B-496. metasalmon does too.
    root = tmp_path / "package"
    rewrite = two_table_package(root)
    outside = [tmp_path / name for name in ("folder", "file", "other")]
    outside[0].mkdir()
    for path in (outside[0] / "mine.txt", outside[1], outside[2]):
        path.write_text("mine")
    modes = [0o750, 0o640, 0o440]
    for path, mode in zip(outside, modes):
        path.chmod(mode)
    for mode in (0o555, 0o000):
        inner = root / "notes" / "inner"
        inner.mkdir(parents=True)
        for folder in (root, inner):
            for path in outside[:2]:
                (folder / path.name).symlink_to(path)
            os.link(outside[2], folder / "other")
        inner.chmod(mode)
        rewrite(["data/a.csv", "data/b.csv"], prune=True)
        assert {path.name for path in root.iterdir()} == {
            ".sdp-package", "data", "datapackage.json", "metadata"
        }
        assert [stat.S_IMODE(path.stat().st_mode) for path in outside] == modes
        assert (outside[0] / "mine.txt").read_text() == "mine"


@pytest.mark.skipif(os.name == "nt", reason="Windows has no such folders")
def test_prune_in_a_read_only_folder_says_why_it_stops(tmp_path):
    # Hub item B-496.
    root = tmp_path / "package"
    rewrite = two_table_package(root)
    before = everything_in(root)
    root.chmod(0o555)
    try:
        if os.access(root, os.W_OK):
            pytest.skip("this user can write to each folder")
        with pytest.raises(SdpExtensionError, match="deleted nothing: .*Permission denied"):
            rewrite(["data/new.csv", "data/b.csv"], prune=True)
        assert everything_in(root) == before
    finally:
        root.chmod(0o755)


def test_a_refused_path_stays_as_it_is_where_the_table_has_no_data(tmp_path):
    # Hub item B-496.
    root = tmp_path / "package"
    rewrite = two_table_package(root)
    there = set(os.listdir(root))
    paths = ["data/a.csv", "data/b.csv", "../Other/b.csv", "../OTHER/b.csv", "data/x/", 5, None]
    for prune in (False, True):
        rewrite(paths, table_ids=tuple("abcdefg"), prune=prune)
        listed = pd.read_csv(root / "metadata" / "tables.csv", dtype=str, keep_default_na=False)
        assert list(listed["file_name"]) == [*paths[:5], "5", ""]
        assert set(os.listdir(root)) <= there


@pytest.mark.parametrize("error", [KeyboardInterrupt, MemoryError])
def test_prune_puts_the_package_back_after_an_interrupt(error, tmp_path, monkeypatch):
    # Hub item B-496.
    root = tmp_path / "package"
    rewrite = two_table_package(root)
    before = everything_in(root)
    move_entry, moves = package_io._move_entry, []

    def move(*args):
        move_entry(*args)
        moves.append(args)
        if len(moves) == 6:
            raise error

    monkeypatch.setattr(package_io, "_move_entry", move)
    with pytest.raises(error):
        rewrite(["data/new.csv", "data/b.csv"], prune=True)
    assert everything_in(root) == before


def test_prune_puts_a_table_where_a_folder_was_and_the_reverse(tmp_path):
    # Hub item B-496.
    root = tmp_path / "package"
    rewrite = two_table_package(root)
    metadata = ("codes", "column_dictionary", "dataset", "tables")
    for paths in (["data/x/a.csv", "data/b.csv"], ["data/x", "data/b.csv/b.csv"]):
        rewrite(paths, prune=True)
        assert {path.relative_to(root).as_posix() for path in files_of(root)} == {
            ".sdp-package", "datapackage.json", *paths,
            *(f"metadata/{name}.csv" for name in metadata),
        }
        assert (root / paths[0]).read_text() == "n\n1\n"


def test_a_table_that_moves_into_data_does_not_replace_an_unlisted_file(tmp_path):
    # Hub item B-485.
    root = tmp_path / "package"
    rewrite = two_table_package(root)
    own = root / "data" / "own.csv"
    own.write_text("the person's own file")
    before = files_of(root)

    for given in ("raw/own.csv", "own.csv", "raw//own.csv"):
        with pytest.raises(ValueError, match="'a' would be written to data/own.csv, .* not list"):
            rewrite([given, "data/b.csv"])
    assert files_of(root) == before

    # Nor is it a loss where tables.csv gives the table's file without ``data/``.
    relist(root, "data/a.csv", "a.csv")
    rewrite(["a.csv", "data/b.csv"], {"a": pd.DataFrame({"n": [3]}), "b": pd.DataFrame({"n": [2]})})
    # A free path, the table's own file, and the file of another table are no loss.
    rewrite(["raw/a.csv", "data/b.csv"])
    rewrite(["raw/b.csv", "raw/a.csv"])
    assert (root / "data" / "b.csv").read_text() == "n\n1\n"
    assert (root / "data" / "a.csv").read_text() == "n\n2\n"
    assert own.read_text() == "the person's own file"
    # The caller names the file, or asks for the deletion.
    for given in ("data/own.csv", "./data/own.csv"):
        rewrite(["data/a.csv", "data/b.csv"])
        own.write_text("the person's own file")
        rewrite([given, "data/b.csv"])
        assert own.read_text() == "n\n1\n"
    # ``data\own.csv`` names that file only where a backslash is a separator. On Linux and
    # macOS it is the name of no file in ``data/``, so the caller did not name the file
    # with it (hub item B-585, as metasalmon since B-588).
    if Path("data\\own.csv") != Path("data/own.csv"):
        rewrite(["data/a.csv", "data/b.csv"])
        own.write_text("the person's own file")
        with pytest.raises(ValueError, match="made this path from the file_name data.own.csv"):
            rewrite(["data\\own.csv", "data/b.csv"])
        assert own.read_text() == "the person's own file"
    (root / "data" / "more.csv").write_text("the person's own file")
    rewrite(["raw/more.csv", "data/b.csv"], prune=True)
    assert (root / "data" / "more.csv").read_text() == "n\n1\n"


@pytest.mark.parametrize("folder", ["raw/", ""], ids=["raw", "root"])
def test_a_table_read_from_outside_data_does_not_replace_the_persons_file(folder, tmp_path):
    # Hub item B-485. ``folder`` is where tables.csv on disk says that the table is.
    root = tmp_path / "package"
    rewrite = two_table_package(root)
    listed = root / folder / "a.csv"
    listed.parent.mkdir(exist_ok=True)
    own = root / "data" / "a.csv"
    own.rename(listed)
    relist(root, "data/a.csv", f"{folder}a.csv")
    own.write_text("the person's own file")

    # Read and written back, and with no path at all.
    for write in (lambda: write_back(root), lambda: rewrite([None, "data/b.csv"])):
        with pytest.raises(ValueError, match="would replace a file there"):
            write()
    assert own.read_text() == "the person's own file"
    assert listed.read_text() == "n\n1\n"
    # A copy that already holds the same bytes is no loss.
    shutil.copy(listed, own)
    write_back(root)
    assert own.read_text() == "n\n1\n"

    # A tables.csv saved with semicolons lists nothing, and the message allows for it.
    relist(root, ",", ";")
    changed = {"a": pd.DataFrame({"n": [9]}), "b": pd.DataFrame({"n": [2]})}
    with pytest.raises(ValueError, match="or cannot be read"):
        rewrite(["raw/a.csv", "data/b.csv"], changed)


def test_an_old_file_that_cannot_be_removed_is_named_and_not_called_removed(tmp_path, monkeypatch):
    root = tmp_path / "package"
    rewrite = two_table_package(root)
    rewrite(["data/old/a.csv", "data/b.csv"])
    # In place of a folder that this user cannot change, which Windows and an
    # administrator do not have.
    delete = package_io.Path.unlink

    def unlink(path, *args, **kwargs):
        if path == root / "data" / "old" / "a.csv":
            raise PermissionError(path)
        delete(path, *args, **kwargs)

    monkeypatch.setattr(package_io.Path, "unlink", unlink)
    said = rewrite(["data/a.csv", "data/b.csv"])
    assert "could not be removed: data/old/a.csv" in said
    assert "Removed" not in said
    assert (root / "data" / "a.csv").read_text() == "n\n1\n"


def test_a_file_name_that_names_a_folder_is_refused_before_anything_changes(tmp_path):
    # Hub item B-486.
    root = tmp_path / "package"
    rewrite = two_table_package(root)
    before = files_of(root)

    for given in ("data/a/", "raw/a/", "data/", "data/.", "raw/a/.", "."):
        for prune in (False, True):
            with pytest.raises(ValueError, match="must name a file"):
                rewrite([given, "data/b.csv"], prune=prune)
    assert files_of(root) == before

    # A path that is refused, in the package on disk, does not hide the other tables.
    for refused in ("data/a/", "../a.csv", "/a.csv"):
        rewrite(["data/a.csv", "data/b.csv"])
        relist(root, "data/a.csv", refused)
        assert "tables.csv: data/b.csv" in rewrite(["data/a.csv", "data/c.csv"])


def test_a_space_around_an_id_of_the_dictionary_does_not_lose_the_columns(tmp_path):
    # Hub item B-487.
    root = tmp_path / "package"
    quietly(
        create_sdp, pd.DataFrame({"n": [1]}), path=str(root), dataset_id="d", table_id="t",
        seed_semantics=False,
    )
    package = read_salmon_datapackage(root)

    def fields(everywhere=False, **ids):
        frames = dict(package, dictionary=package["dictionary"].assign(**ids))
        if everywhere:
            for frame in ("dataset", "tables"):
                known = {name: ids[name] for name in ids if name in package[frame]}
                frames[frame] = package[frame].assign(**known)
            if "table_id" in ids:
                frames["resources"] = {ids["table_id"]: package["resources"]["t"]}
        write_salmon_datapackage(
            frames["resources"], frames["dataset"], frames["tables"], frames["dictionary"],
            path=str(root), overwrite=True,
        )
        resources = json.loads((root / "datapackage.json").read_text())["resources"]
        return next(
            entry for entry in resources if entry["name"].strip() == "t"
        )["schema"]["fields"]

    expected = fields()
    assert len(expected) == 1
    for space in ("%s ", " %s", "\t%s "):
        for everywhere in (False, True):
            assert fields(everywhere, table_id=space % "t") == expected
            assert fields(everywhere, dataset_id=space % "d") == expected


def test_a_package_is_written_in_the_current_folder(tmp_path, monkeypatch):
    # Hub item B-491. ``two_table_package()`` writes it with ``create_sdp(path=".")``.
    root, outside = tmp_path / "package", tmp_path / "outside"
    root.mkdir()
    monkeypatch.chdir(root)
    rewrite = two_table_package(Path("."))
    for prune in (False, True):
        rewrite(["data/a.csv", "data/b.csv"])
        rewrite(["data/c.csv", "data/b.csv"], prune=prune)
        assert sorted(os.listdir("data")) == ["b.csv", "c.csv"]
        assert (root / "data" / "c.csv").read_text() == "n\n1\n"
        assert (root / "metadata" / "tables.csv").exists()
        assert (root / "datapackage.json").exists()
    quietly(set_sdp_dataset, ".", title="Another title")
    assert "Another title" in (root / "datapackage.json").read_text()

    # A link that leads outside is refused, as it is with any other path.
    for folder in ("data", "metadata"):
        (root / folder).rename(outside)
        (root / folder).symlink_to(outside)
        before = files_of(outside)
        for path in (".", "./", root):
            with pytest.raises(ValueError, match="symbolic-link path component"):
                rewrite(["data/a.csv", "data/b.csv"], path=path)
        if folder == "metadata":
            with pytest.raises(ValueError):
                set_sdp_dataset(".", title="A third title")
        assert files_of(outside) == before
        (root / folder).unlink()
        outside.rename(root / folder)


@pytest.mark.parametrize("ids", [("a", "b"), (2019, 2020)], ids=["text", "number"])
def test_a_table_that_the_call_has_no_data_for_keeps_its_file(ids, tmp_path, capsys):
    # Hub item B-493. A number in ``table_id`` is text in tables.csv.
    root = tmp_path / "package"
    rewrite = two_table_package(root)
    paths = ["data/a.csv", "data/b.csv"]
    a = pd.DataFrame({"n": [3]})
    rewrite(paths, {ids[0]: a, ids[1]: pd.DataFrame({"n": [2]})}, table_ids=ids)

    def b_is_kept(said):
        assert "Removed" not in said
        assert "so data/b.csv stays as before" in capsys.readouterr().out
        assert (root / "data" / "a.csv").read_text() == "n\n3\n"
        assert (root / "data" / "b.csv").read_text() == "n\n2\n"
        # The package still describes it.
        entry = json.loads((root / "datapackage.json").read_text())["resources"][-1]
        assert (entry["name"], entry["path"]) == (str(ids[1]), "data/b.csv")
        assert len(entry["schema"]["fields"]) == (1 if ids == ("a", "b") else 0)

    b_is_kept(rewrite(paths, {ids[0]: a}, table_ids=ids))
    # With no path given, the path is the one on disk.
    b_is_kept(rewrite(["data/a.csv", None], {ids[0]: a}, table_ids=ids))
    # A space in the name of the resource, or in the id of the table, is why the two
    # do not match.
    spaced = f"{ids[1]} "
    said = rewrite(paths, {ids[0]: a, spaced: pd.DataFrame({"n": [4]})}, table_ids=ids)
    assert "No table metadata found" in said
    b_is_kept(said)
    for path in ("data/b.csv", None):
        b_is_kept(rewrite(["data/a.csv", path], {ids[0]: a}, table_ids=[ids[0], spaced]))
    # Another spelling of the path is no other path.
    b_is_kept(rewrite(["data/a.csv", "./data//b.csv"], {ids[0]: a}, table_ids=ids))
    # A table with no id at all keeps its file too.
    relist(root, f",{ids[1]},data/b.csv", ",,data/b.csv")
    for missing in (None, ""):
        assert "Removed" not in rewrite(
            ["data/a.csv", None], {ids[0]: a}, table_ids=[ids[0], missing]
        )
        assert (root / "data" / "b.csv").read_text() == "n\n2\n"

    # A table that is no longer listed loses its file, and so does each with ``prune``.
    both = {ids[0]: a, ids[1]: pd.DataFrame({"n": [2]})}
    # Not while the row of data/b.csv on disk has no id: the reader gives no rows of such
    # a file, so it stays (hub item B-585).
    said = rewrite(["data/a.csv", "data/c.csv"], both, table_ids=ids)
    assert "Removed" not in said and "1 data file stays on disk" in said
    rewrite(paths, both, table_ids=ids)
    assert "tables.csv: data/b.csv" in rewrite(["data/a.csv", "data/c.csv"], both, table_ids=ids)
    rewrite(paths, both, table_ids=ids)
    rewrite(["data/b.csv", "data/b.csv"], {ids[0]: a}, table_ids=ids, prune=True)
    assert os.listdir(root / "data") == ["b.csv"]
    assert (root / "data" / "b.csv").read_text() == "n\n3\n"


def test_a_table_with_no_data_does_not_lose_its_file_to_another_path_or_table(tmp_path):
    # Hub item B-493.
    root = tmp_path / "package"
    rewrite = two_table_package(root)
    a = {"a": pd.DataFrame({"n": [3]})}

    def stops(file_names, message, **ids):
        before = files_of(root)
        with pytest.raises(ValueError, match=message):
            rewrite(file_names, a, **ids)
        assert files_of(root) == before

    # Another table is not written over it, but the same data is no loss.
    for given in ("data/b.csv", "raw/b.csv"):
        stops([given, "data/b.csv"], "is the file of table 'b'")
        stops([given, None], "is the file of table 'b'")
    rewrite(["data/b.csv", "data/b.csv"], {"a": pd.DataFrame({"n": [2]})})
    rewrite(["data/a.csv", "data/b.csv"])
    # The file at its new path can hold the rows of another table, as ``data/a.csv`` does.
    for given in ("data/a.csv", "data/moved.csv", "../b.csv"):
        stops(["data/c.csv", given], "so its file_name cannot change from data/b.csv")
    # A table that has another id now is not another table.
    rewrite(["data/a.csv", "data/b.csv"], a, table_ids=["a", "renamed"])
    assert (root / "data" / "b.csv").read_text() == "n\n2\n"
    stops(["data/c.csv", "data/a.csv"], "has the data of table 'a'", table_ids=["a", "new"])

    # The same where tables.csv gives its file without ``data/``.
    rewrite(["data/a.csv", "data/b.csv"])
    relist(root, "data/b.csv", "b.csv")
    stops(["raw/b.csv", "b.csv"], "is the file of table 'b'")
    rewrite(["data/a.csv", "b.csv"], a)
    assert (root / "data" / "b.csv").read_text() == "n\n2\n"
    assert "data/b.csv" in (root / "metadata" / "tables.csv").read_text()


@pytest.mark.parametrize("b", ["data/a.csv", "a.csv", "data/folder"])
def test_the_path_of_a_table_with_no_data_can_change_where_the_file_is_not_its_own(b, tmp_path, capsys):
    # Hub item B-493. Both tables at one path: the file is that of ``a``, which has the
    # data. ``a.csv`` has no file either, and the one at ``data/a.csv`` is listed for
    # ``a``. A folder is not the file of a table.
    root = tmp_path / "package"
    rewrite = two_table_package(root)
    changed = {"a": pd.DataFrame({"n": [3]})}

    def listed():
        resources = json.loads((root / "datapackage.json").read_text())["resources"]
        return (
            list(pd.read_csv(root / "metadata" / "tables.csv")["file_name"]),
            [entry["name"] for entry in resources],
        )

    (root / "data" / "folder").mkdir()
    (root / "data" / "b.csv").unlink()
    relist(root, "data/b.csv", b)
    capsys.readouterr()
    rewrite(["data/a.csv", b], changed)
    assert "stays as before" not in capsys.readouterr().out
    assert (root / "data" / "a.csv").read_text() == "n\n3\n"
    assert listed()[0] == ["data/a.csv", b]
    # So validation still reports that ``b`` has no file of its own.
    assert "b" not in listed()[1]
    rewrite(["data/a.csv", "data/b.csv"], changed)
    assert listed()[0] == ["data/a.csv", "data/b.csv"]
    # A new table at the path of a table that stays there does not take its file.
    rewrite(["data/a.csv", "data/b.csv"])
    rewrite(["data/b.csv", "data/b.csv"], {"new": pd.DataFrame({"n": [2]})}, table_ids=["new", "b"])
    assert (root / "data" / "b.csv").read_text() == "n\n2\n"
    assert "b" in listed()[1]
    # Three tables at one path, and one of them moves away: the others can stay there.
    on_disk = [(table_id, "data/b.csv") for table_id in "abc"]
    names = pd.Series(["data/b.csv", "data/b.csv", "data/c.csv"])
    assert package_io._kept_file(root, list("abc"), names, 0, on_disk) == "data/b.csv"


@pytest.mark.parametrize("path", ["data/a.csv", None])
def test_a_file_that_two_tables_share_is_not_lost_where_neither_has_data(path, tmp_path):
    # Hub item B-493.
    root = tmp_path / "package"
    rewrite = two_table_package(root)
    same = {"a": pd.DataFrame({"n": [1]}), "b": pd.DataFrame({"n": [1]})}
    new = {"c": pd.DataFrame({"n": [5]})}
    rewrite(["data/a.csv", "data/a.csv"], same)
    assert "Removed" not in rewrite([path, path, "data/c.csv"], new, table_ids=["a", "b", "c"])
    assert (root / "data" / "a.csv").read_text() == "n\n1\n"
    assert data_resources(root) == {"a": "data/a.csv", "b": "data/a.csv", "c": "data/c.csv"}
    # One moves away with its data, and the file is then that of the other.
    rewrite(["data/a.csv", "data/a.csv"], same)
    rewrite(["data/moved.csv", "data/a.csv"], {"a": pd.DataFrame({"n": [3]})})
    assert (root / "data" / "a.csv").read_text() == "n\n1\n"
    # One id with two files, which validation refuses, loses neither.
    rewrite(["data/a.csv", "data/b.csv"])
    relist(root, ",a,", ",b,")
    rewrite([None, None, "data/c.csv"], new, table_ids=["b", "b", "c"])
    assert sorted(os.listdir(root / "data")) == ["a.csv", "b.csv", "c.csv"]


def test_a_new_id_for_a_table_with_no_data_does_not_delete_its_rows(tmp_path):
    # Hub item B-493.
    root = tmp_path / "package"
    rewrite = two_table_package(root)
    a = {"a": pd.DataFrame({"n": [3]})}
    old_id = {**a, "b": pd.DataFrame({"n": [4]})}
    before = {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}
    message = "no file for the new table 'new', and it would delete data/b.csv, the file of table 'b'"
    for path in ("data/new.csv", None):
        for resources in (a, old_id):
            with pytest.raises(ValueError, match=message):
                rewrite(["data/a.csv", path], resources, table_ids=["a", "new"])
    assert {path: path.read_bytes() for path in root.rglob("*") if path.is_file()} == before
    # As the message says.
    rewrite(["data/a.csv", "data/b.csv"], a, table_ids=["a", "new"])
    assert (root / "data" / "b.csv").read_text() == "n\n2\n"
    # A listed table that had no file before is no new id, so ``new`` can still be removed.
    (root / "data" / "a.csv").unlink()
    rewrite(["data/a.csv", "data/c.csv"], {"c": pd.DataFrame({"n": [5]})}, table_ids=["a", "c"])
    assert os.listdir(root / "data") == ["c.csv"]


@pytest.mark.parametrize(
    "file_names",
    [pd.Categorical(["a.csv", ""]), [float("nan")] * 2, pd.array([None] * 2, dtype="Int64")],
    ids=["categorical", "float", "integer"],
)
def test_the_writer_can_fill_in_a_file_name_column_that_is_not_text(file_names, tmp_path):
    # Hub item B-489. ``pd.read_csv()`` gives a blank column as numbers.
    root = tmp_path / "package"
    rewrite = two_table_package(root)
    rewrite(file_names)
    assert listed_paths(root) == ["data/a.csv", "data/b.csv"]
    assert data_resources(root) == {"a": "data/a.csv", "b": "data/b.csv"}


def test_a_table_id_with_a_slash_and_no_path_keeps_its_folder(tmp_path):
    # As in metasalmon. Two ids that differ only in the folder were one file.
    root = tmp_path / "package"
    two_table_package(root)
    package = read_salmon_datapackage(root)
    rename = {"a": "x/t", "b": "y/t"}
    for frame in ("tables", "dictionary"):
        package[frame]["table_id"] = package[frame]["table_id"].replace(rename)
    package["tables"]["file_name"] = None
    write_salmon_datapackage(
        {rename[name]: data for name, data in package["resources"].items()},
        package["dataset"], package["tables"], package["dictionary"],
        path=str(root), overwrite=True,
    )
    assert (root / "data" / "x" / "t.csv").read_text() == "n\n1\n"
    assert (root / "data" / "y" / "t.csv").read_text() == "n\n2\n"


def write_one_column(root, column, **table):
    """A package of one text column, with the ``tables.csv`` cells given."""
    write_salmon_datapackage(
        {"t": pd.DataFrame({column: ["a"]})},
        pd.DataFrame({"dataset_id": ["d"], "title": ["T"], "description": ["D"]}),
        pd.DataFrame({"dataset_id": ["d"], "table_id": ["t"], **{k: [v] for k, v in table.items()}}),
        pd.DataFrame(
            {
                "dataset_id": ["d"], "table_id": ["t"], "column_name": [column],
                "column_label": ["L"], "column_description": ["D"], "column_role": ["identifier"],
                "value_type": ["string"], "required": [False],
            }
        ),
        path=str(root),
    )
    written = pd.read_csv(root / "metadata/tables.csv", dtype=str, keep_default_na=False)
    return written.iloc[0], read_descriptor(root)["resources"][-1]


@pytest.mark.parametrize(
    "key, column",
    [
        (enum.Enum("Column", {"SITE": "site"}, type=str).SITE, "site"),
        ("site\u00a0", "site\u00a0"),
        ("\u00a0x\u00a0", "\u00a0x\u00a0"),
    ],
    ids=["str_enum", "no_break_space", "no_break_space_both_ends"],
)
def test_a_primary_key_has_one_text_in_both_files(key, column, tmp_path):
    root = tmp_path / "package"
    table, resource = write_one_column(root, column, primary_key=key)
    assert table["primary_key"] == resource["schema"]["primaryKey"] == column
    assert "datapackage.json" not in warned(root)


def test_a_very_long_cell_that_is_not_text_is_written(tmp_path):
    # Longer than the 131072 characters that the csv module reads in one field.
    number = Decimal("1" * 140000)
    table, resource = write_one_column(tmp_path / "package", "site", table_label=number)
    assert table["table_label"] == resource["title"] == str(number)


def write_coded(root, data, codes, name="c", dataset_id="d", value_type="string", others=()):
    """A package whose coded column ``name`` has the codes given, and no hand edit."""
    write_salmon_datapackage(
        {"t": data},
        pd.DataFrame({"dataset_id": [dataset_id], "title": ["T"], "description": ["D"]}),
        pd.DataFrame({"dataset_id": [dataset_id], "table_id": ["t"]}),
        pd.DataFrame(
            {
                "dataset_id": dataset_id, "table_id": "t",
                "column_name": pd.Series([name, *others], dtype=object), "column_label": "L",
                "column_description": "D",
                "column_role": ["categorical", *("attribute" for _ in others)],
                "value_type": value_type, "required": False,
            }
        ),
        codes=pd.DataFrame(
            {
                "dataset_id": dataset_id, "table_id": "t",
                "column_name": pd.Series([name] * len(codes), dtype=object),
                "code_value": codes, "code_label": "L",
            }
        ),
        path=str(root),
    )
    return [row["code_value"] for row in read_rows(root, "metadata/codes.csv")]


GAP = pd.Series([True, False, None], dtype=object)
CODED_COLUMNS = {
    # A data column, codes for it, and both as the two files spell them.
    "true_false_and_a_gap": (GAP, GAP.dropna(), ["True", "False"]),
    "text_and_numbers": (["GN", 1.0, 2, None], ["GN", 1.0, 2], ["GN", "1.0", "2"]),
    "text_and_float_codes": (["1.5", "2.0"], [1.5, 2.0], ["1.5", "2.0"]),
    "decimals": ([Decimal("1.50"), None], [Decimal("1.50")], ["1.50"]),
    "categorical_floats": (pd.Categorical([1.0, 2.0, None]), [1.0, 2.0], ["1.0", "2.0"]),
    "categorical_dates": (
        pd.Categorical(pd.to_datetime(["2019-01-01", None])),
        pd.Categorical(pd.to_datetime(["2019-01-01"])),
        ["2019-01-01"],
    ),
    "enumeration": (["GN"], [enum.Enum("Gear", {"GN": "GN"}, type=str).GN], ["GN"]),
}


@pytest.mark.parametrize("kind", CODED_COLUMNS)
def test_codes_taken_from_the_data_are_written_as_the_data_is(kind, tmp_path):
    column, codes, written = CODED_COLUMNS[kind]
    root = tmp_path / "package"
    assert write_coded(root, pd.DataFrame({"c": column}), codes) == written
    assert [row["c"] for row in read_rows(root, "data/t.csv") if row["c"]] == written
    warned(root)  # raises if a value has no code


@pytest.mark.parametrize("label", [2019, 2019.0, True], ids=["int", "float", "bool"])
def test_codes_name_their_column_as_the_data_file_does(label, tmp_path):
    root = tmp_path / "package"
    data = pd.DataFrame([["x"], ["y"]], columns=pd.Index([label], dtype=object))
    write_coded(root, data, ["x", "y"], name=label)
    assert {row["column_name"] for row in read_rows(root, "metadata/codes.csv")} == {str(label)}
    warned(root)  # raises if a value has no code


@pytest.mark.parametrize("missing", [None, float("nan")], ids=["None", "NaN"])
def test_a_package_with_no_dataset_id_is_written_and_validation_reports_it(missing, tmp_path):
    root = tmp_path / "package"
    write_coded(root, pd.DataFrame({"c": ["x"]}), ["x"], dataset_id=missing)
    assert "dataset_id" in str(refusal(root))


def test_a_number_an_earlier_version_wrote_as_2019_0_still_agrees(tmp_path):
    # Up to 0.6.3 a float cell was 2019.0 in both files, and a boolean was
    # ``True`` in the CSV.
    root = conforming_package(tmp_path)
    set_cell(root, "metadata/dataset.csv", "temporal_start", "2019.0")
    set_cell(root, "metadata/dataset.csv", "title", "True")
    edit_descriptor(root, lambda d: d.update(title=True, temporal={"start": 2019.0}))
    assert warned(root, require_iris=True) == ""
    set_cell(root, "metadata/dataset.csv", "temporal_start", "2020.0")
    assert "temporal.start" in str(refusal(root))


# --- the documented way back from a hand edit ---------------------------------


def paths(root):
    return [resource["path"] for resource in read_descriptor(root)["resources"]]


def quietly(call, *arguments, **keywords):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return call(*arguments, **keywords)


def writes_silently(root):
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        return write_back(root)


def test_the_rewrite_a_refusal_asks_for_keeps_the_observation_structures(tmp_path):
    root = conforming_package(tmp_path)
    declared = paths(root)
    before = read_sdp_observation_structures(root)
    RULE_VIOLATIONS["datapackage_consistent_with_csv_metadata"](root)
    assert refusal(root) is not None

    writes_silently(root)
    assert warned(root, require_iris=True) == ""
    assert paths(root) == declared
    after = read_sdp_observation_structures(root)
    for name in ("structures", "components"):
        pd.testing.assert_frame_equal(before[name], after[name])


def test_a_rewrite_declares_the_structure_files_that_are_there(tmp_path):
    # A descriptor that lost them, which every rewrite produced before B-463.
    def lose(descriptor):
        descriptor["resources"] = [
            r for r in descriptor["resources"] if not r["path"].startswith("metadata/structure/")
        ]
        for key in ("observationStructures", "observationComponents"):
            del descriptor["sdp"]["metadata"][key]

    root = edit_descriptor(conforming_package(tmp_path), lose)
    assert "exactly one resource" in str(refusal(root))
    write_back(root)
    assert refusal(root) is None

    # One that cannot be read at all.
    (root / "datapackage.json").write_text("{not json", encoding="utf-8")
    quietly(write_back, root)
    assert refusal(root) is None

    # And none where the files are gone.
    shutil.rmtree(root / "metadata" / "structure")
    write_back(root)
    assert not any(path.startswith("metadata/structure/") for path in paths(root))
    assert refusal(root) is None


def test_a_package_written_over_another_dataset_does_not_take_its_added_keys(tmp_path):
    root = edit_descriptor(
        conforming_package(tmp_path, structures=False),
        lambda d: d.update(homepage="https://example.org/old", version="2.1"),
    )
    package = read_salmon_datapackage(root)
    for name in ("dataset", "tables", "dictionary", "codes"):
        package[name]["dataset_id"] = "another-dataset"
    with pytest.warns(UserWarning, match="another dataset.*homepage, version"):
        write_salmon_datapackage(
            package["resources"], package["dataset"], package["tables"],
            package["dictionary"], codes=package["codes"], path=str(root), overwrite=True,
        )
    descriptor = read_descriptor(root)
    assert descriptor["id"] == "another-dataset"
    assert not {"homepage", "version"} & set(descriptor)


ADDED = {
    "keywords": ["coho", "Fraser"],
    "sources": [{"title": "Field notes"}],
    # Numbers survive as they were typed.
    "spatial": {"bbox": [-123.123456, 49.987654]},
    "tolerance": 0.00001234,
    "homepage": None,
}


def test_a_rewrite_keeps_the_top_level_keys_a_person_added(tmp_path):
    root = edit_descriptor(conforming_package(tmp_path), lambda d: d.update(ADDED))
    writes_silently(root)
    descriptor = read_descriptor(root)
    assert {key: descriptor[key] for key in ADDED} == ADDED
    assert refusal(root) is None

    # Nothing is carried twice, and the setters and the writer agree on the bytes.
    file = root / "datapackage.json"
    before = file.read_bytes()
    write_back(root)
    assert file.read_bytes() == before
    set_sdp_dataset(root, title="Another title", quiet=True)
    after_setter = file.read_bytes()
    assert after_setter != before
    write_back(root)
    assert file.read_bytes() == after_setter

    # ``dataset.csv`` is canonical for its own columns, so a key that names one
    # it has filled in is not carried past it.
    set_cell(root, "metadata/dataset.csv", "keywords", "sockeye")
    write_back(root)
    assert set(ADDED) & set(read_descriptor(root)) == set(ADDED) - {"keywords"}

    # ``prune=True`` starts from nothing, here as for the files.
    quietly(write_back, root, prune=True)
    assert not set(ADDED) & set(read_descriptor(root))
    assert paths(root) == [
        f"metadata/{name}.csv" for name in ("dataset", "tables", "column_dictionary", "codes")
    ] + ["data/stock_recruit.csv"]


def test_a_rewrite_lists_only_the_resources_the_sdp_profile_accepts(tmp_path):
    root = conforming_package(tmp_path)
    declared = paths(root)

    # Tables the CSVs do not declare are the CSVs' to settle, and the sdp-0.2.0
    # method registry is one this package wrote.
    def add_tables(descriptor):
        _undeclared(descriptor)
        registry = {**descriptor["resources"][0]}
        registry.update(name="sdp_methods", path="metadata/methods.csv")
        descriptor["resources"].append(registry)

    edit_descriptor(root, add_tables)
    writes_silently(root)
    assert paths(root) == declared

    # A document is not a table. The writer says that it leaves one out.
    edit_descriptor(
        root,
        lambda d: d["resources"].extend(
            [
                {"name": "field-report", "path": "reports/field.pdf"},
                {"name": "protocol", "path": "https://example.org/protocol{1}.pdf"},
                {"name": "no-path"},
            ]
        ),
    )
    with pytest.warns(UserWarning, match=r"3 entries.*reports/field\.pdf.*protocol\{1\}\.pdf.*no-path"):
        write_back(root)
    assert paths(root) == declared
    assert refusal(root) is None


def test_a_rewrite_of_a_descriptor_it_cannot_read_says_what_is_lost(tmp_path):
    # With structure files, validation stops on the parse error itself.
    root = conforming_package(tmp_path, structures=False)
    (root / "datapackage.json").write_text('{"sources": [,', encoding="utf-8")
    # Validation says it first, while the file can still be corrected.
    assert "correct it first" in warned(root)
    with pytest.warns(UserWarning, match="could not be read"):
        write_back(root)
    assert refusal(root) is None


def test_a_license_the_writer_cannot_write_is_refused_with_a_way_forward(tmp_path):
    root = conforming_package(tmp_path)
    set_cell(root, "metadata/dataset.csv", "license", "CC0-1.0")
    error = refusal(root)
    assert rule_ids(error) == ["datapackage_consistent_with_csv_metadata"]
    accepted = "CC-BY-4.0, MIT, Open Government Licence - Canada, or the URL of the license text"
    assert "cannot write 'CC0-1.0'" in str(error)
    assert accepted in str(error)
    # The rewrite stops on the same value, and says the same.
    with pytest.raises(ValueError, match=re.escape(accepted)):
        write_back(root)

    set_cell(
        root, "metadata/dataset.csv", "license",
        "https://creativecommons.org/publicdomain/zero/1.0/",
    )
    write_back(root)
    assert refusal(root) is None

    # A license it can write needs no such advice.
    set_cell(root, "metadata/dataset.csv", "license", "MIT")
    message = str(refusal(root))
    assert "licenses does not match" in message
    assert "cannot write" not in message


@pytest.mark.parametrize("structures", [True, False])
def test_the_descriptor_is_read_as_metasalmon_reads_it(structures, tmp_path):
    root = conforming_package(tmp_path, structures=structures)
    file = root / "datapackage.json"
    text = file.read_text(encoding="utf-8")

    # Windows editors add a byte-order mark. It changes nothing in the metadata.
    file.write_text(text, encoding="utf-8-sig")
    assert "byte-order mark" in warned(root, require_iris=True)

    # Of two entries with one key, metasalmon sees the first.
    file.write_text(text.replace('"title"', '"title": "Another", "title"', 1), encoding="utf-8")
    assert "title does not match" in warned(root)

    # Not a JSON value, though Python's decoder takes it.
    file.write_text(text.replace('"title"', '"extra": NaN, "title"', 1), encoding="utf-8")
    assert re.search("could not (be )?parse", str(refusal(root)), re.IGNORECASE)


def _nodes(value, at=()):
    """The path to every value in a JSON document."""
    if at:
        yield at
    if isinstance(value, list):
        value = dict(enumerate(value))
    for key, child in value.items() if isinstance(value, dict) else ():
        yield from _nodes(child, at + (key,))


@pytest.mark.parametrize("kind", ["csv", "structures", "descriptor only"])
def test_no_shape_of_datapackage_json_is_an_unrelated_exception(kind, tmp_path):
    root = conforming_package(tmp_path, structures=kind == "structures")
    if kind == "descriptor only":
        shutil.rmtree(root / "metadata")
    descriptor = read_descriptor(root)
    resources = [resource["name"] for resource in descriptor["resources"]]
    # One entry of each kind stands for the rest, and one field for the fields.
    # The structures add checks on ``sdp`` and on their own resources alone.
    walked = [resources.index("sdp_dataset"), resources.index("stock_recruit")]
    top = set(descriptor)
    if kind == "structures":
        walked, top = [len(resources) - 1], {"sdp", "resources"}

    documents = ["text", 1, None, [], {}, ["text"], [{"a": "text"}]]
    for at in _nodes(descriptor):
        if (
            at[0] not in top
            or (at[0] == "resources" and len(at) > 1 and at[1] not in walked)
            or ("fields" in at[:-1] and at[4] != 4)
        ):
            continue
        for replacement in ("text", 1, None, {"a": ["text"]}, [{"a": "text"}]):
            document = copy.deepcopy(descriptor)
            parent = document
            for key in at[:-1]:
                parent = parent[key]
            parent[at[-1]] = replacement
            documents.append(document)

    for document in documents:
        (root / "datapackage.json").write_text(json.dumps(document), encoding="utf-8")
        error = refusal(root)
        assert error is None or isinstance(error, ValueError), (repr(error), document)
