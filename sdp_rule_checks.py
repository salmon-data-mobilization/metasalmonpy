"""The checks behind the ``sdp.rules.yaml`` rules that read a package's own files.

Mirrors metasalmon's ``R/sdp-rule-checks.R`` (hub item B-463, the port of
B-48). ``sdp_schema._sdp_rule_checks()`` maps each to its rule id; the rest live
beside what they read: ``observation_structures``, ``dictionary`` and
``vocabulary_graph``.
"""

from __future__ import annotations

import json
import os
import re
import warnings
from pathlib import Path
from typing import List, Optional, Sequence

import pandas as pd

from . import sdp_schema
from .metadata import is_review_placeholder, scalar_text
from .package_io import (
    _WRITABLE_LICENSES,
    _descriptor_apply_dataset_meta,
    _descriptor_apply_resource_meta,
    _descriptor_field_entry,
    _descriptor_is_data_table,
    _descriptor_same,
    _descriptor_temporal_text,
    _descriptor_text,
    _license_descriptor,
    _load_descriptor,
    _metadata_path,
    _metadata_text,
    _trimmed_unique,
    _validation_row_context,
)
from .sdp_methods import _descriptor_objects, _is_blank

# ---------------------------------------------------------------------------
# The package stage: structural errors in every mode
# ---------------------------------------------------------------------------
#
# ``context`` holds ``package`` and ``path``. ``path`` is ``None`` when the
# frames were never on disk, and a check then judges what the frames alone can
# show.


def _package_issue(
    issue_type: str,
    message: str,
    table_id: Optional[str] = None,
    column_name: Optional[str] = None,
) -> dict:
    return {
        "issue_type": issue_type,
        "table_id": table_id,
        "column_name": column_name,
        "value": None,
        "message": message,
    }


def _column(frame: object, name: str) -> list:
    """One column as a list, or nothing where the frame or the column is absent."""
    if not isinstance(frame, pd.DataFrame) or name not in frame.columns:
        return []
    return frame[name].tolist()


def _check_codes_file_present(context: dict) -> List[dict]:
    package = context["package"]
    # ``read_salmon_datapackage()`` returns no codes when the file is absent, and
    # an empty frame when the file is there with no rows.
    if package.get("codes") is not None:
        return []
    dictionary = package.get("dictionary")
    columns = [
        f"{scalar_text(table)}.{scalar_text(column)}"
        for table, column, role in zip(
            _column(dictionary, "table_id"),
            _column(dictionary, "column_name"),
            _column(dictionary, "column_role"),
        )
        if scalar_text(role) == "categorical"
    ]
    if not columns:
        return []
    named = ", ".join(columns)
    return [
        _package_issue(
            "codes",
            "metadata/codes.csv is missing, and column_dictionary.csv declares "
            f"{len(columns)} categorical column{'' if len(columns) == 1 else 's'}: "
            f"{named}.",
            column_name=named,
        )
    ]


def _check_code_values_present(context: dict) -> List[dict]:
    codes = context["package"].get("codes")
    if not isinstance(codes, pd.DataFrame):
        return []
    issues = []
    for position in range(len(codes)):
        row = codes.iloc[position]
        if not _is_blank(row.get("code_value")) or not _is_blank(row.get("vocabulary_iri")):
            continue
        where = _validation_row_context(codes, position, ("table_id", "column_name"))
        issues.append(
            _package_issue(
                "codes",
                f"metadata/codes.csv {where} has neither a code_value nor a "
                "vocabulary_iri. Fill one in, or delete the row.",
                table_id=row.get("table_id"),
                column_name=row.get("column_name"),
            )
        )
    return issues


def _unsafe_table_path(root: Optional[Path], file_name: str) -> Optional[str]:
    """Why a ``tables.csv`` file name is not a safe relative path, or ``None``.

    The conditions are those of ``validate_safe_table_path()`` in the
    specification's ``scripts/validate_package.py``; a link is judged by where it
    leads, as there.
    """
    if "://" in file_name or file_name.startswith("//"):
        return "is a URL or network path"
    if "\\" in file_name:
        return "uses backslashes; use forward slashes"
    if re.match(r"/|~|[A-Za-z]:", file_name):
        return "is an absolute path"
    if ".." in file_name.split("/"):
        return "contains a '..' segment"
    if _is_in_package(root, file_name):
        real_root = os.path.realpath(root)
        if not os.path.realpath(root / file_name).startswith(os.path.join(real_root, "")):
            return "leads outside the package"
    return None


def _is_in_package(root: Optional[Path], file_name: str) -> bool:
    # Joined as text, as in R: a ``Path`` drops the slash that ends one.
    return root is not None and os.path.exists(f"{root}/{file_name}")


def _check_table_file_paths(context: dict) -> List[dict]:
    package = context["package"]
    root = None if context.get("path") is None else Path(context["path"])
    tables = package.get("tables")
    table_ids = _column(tables, "table_id")
    file_names = _column(tables, "file_name") or [None] * len(table_ids)
    issues = []
    for table_id, file_name in zip(map(scalar_text, table_ids), map(scalar_text, file_names)):
        if not table_id:
            continue
        # A blank file_name is a blank key field, which has a report of its own.
        unsafe = _unsafe_table_path(root, file_name) if file_name else None
        if unsafe is not None:
            message = (
                f"Table '{table_id}' file_name '{file_name}' is not a safe relative "
                f"path: it {unsafe}."
            )
        elif table_id not in (package.get("resources") or {}) or (
            root is not None and not _is_in_package(root, file_name)
        ):
            # The reader also looks for a bare name under ``data/``. The rule asks
            # for the file at the path the table gives.
            message = (
                f"Table '{table_id}' has file_name '{file_name}', but the file is at "
                f"'data/{file_name}', and file_name must give that path."
                if file_name and _is_in_package(root, f"data/{file_name}")
                else f"Table '{table_id}' points to resource '{file_name}', but that "
                "file could not be loaded."
            )
        else:
            continue
        issues.append(_package_issue("resource", message, table_id=table_id))
    return issues


def _check_dictionary_headers(context: dict) -> List[dict]:
    package = context["package"]
    dictionary = package.get("dictionary")
    resources = package.get("resources") or {}
    issues = []
    for table_id in _trimmed_unique(_column(package.get("tables"), "table_id")):
        if table_id not in resources:
            continue
        declared = _trimmed_unique(
            column
            for table, column in zip(
                _column(dictionary, "table_id"), _column(dictionary, "column_name")
            )
            if isinstance(table, str) and table == table_id
        )
        if not declared:
            issues.append(
                _package_issue(
                    "dictionary",
                    f"No dictionary rows found for table '{table_id}'.",
                    table_id=table_id,
                )
            )
            continue
        present = list(dict.fromkeys(str(column) for column in resources[table_id].columns))
        for columns, text in (
            (
                [column for column in declared if column not in present],
                "is missing dictionary columns in data",
            ),
            (
                [column for column in present if column not in declared],
                "has data columns not listed in column_dictionary.csv",
            ),
        ):
            if columns:
                named = ", ".join(columns)
                issues.append(
                    _package_issue(
                        "columns",
                        f"Table '{table_id}' {text}: {named}.",
                        table_id=table_id,
                        column_name=named,
                    )
                )
    return issues


# ---------------------------------------------------------------------------
# The metadata stage: findings
# ---------------------------------------------------------------------------


def _rule_finding(message: str, level: str, outcome: str) -> dict:
    """What a metadata check found.

    The level says what each validation mode does with it:

    ``error``
        refused in every mode
    ``strict``
        a warning, and refused under ``require_iris=True``: the state of a
        package that is not finished
    ``warning``
        a warning in every mode

    The outcome says what was found.
    """
    return {"message": message, "level": level, "outcome": outcome}


def _finding_rule_ids(rows: Sequence[dict]) -> List[str]:
    """The rules behind a set of rows, for the exception and for its message."""
    return list(dict.fromkeys(row["sdp_rule_id"] for row in rows if row.get("sdp_rule_id")))


def _rule_id_lines(rule_ids: Sequence[str]) -> List[str]:
    return [f"SDP rule: {', '.join(rule_ids)}."] if rule_ids else []


def _rule_hint_lines(rule_ids: Sequence[str]) -> List[str]:
    """What to do about a refusal, where the messages alone do not say."""
    if "datapackage_consistent_with_csv_metadata" not in rule_ids:
        return []
    return [
        "The metadata CSVs are canonical, and write_salmon_datapackage() derives "
        "datapackage.json from them: after editing the CSVs by hand, read the "
        "package with read_salmon_datapackage() and write it back to the same path "
        "with overwrite=True."
    ]


def _report_sdp_rule_findings(findings: Sequence[dict], require_iris: bool) -> None:
    """Report the findings that validation does not report by another route.

    Under ``require_iris=True`` only the warnings are reported here: the rest join
    the final review issues, so one run names everything left to resolve.
    """

    def lines(level_findings, first, last=()):
        messages = list(dict.fromkeys(finding["message"] for finding in level_findings))
        shown = messages[:10]
        if len(messages) > len(shown):
            shown.append(f"{len(messages) - len(shown)} more not shown.")
        return "\n".join([first, *shown, *last])

    def at(level):
        return [finding for finding in findings if finding["level"] == level]

    if not require_iris:
        errors = at("error")
        if errors:
            rule_ids = _finding_rule_ids(errors)
            one = len(errors) == 1
            error = ValueError(
                lines(
                    errors,
                    f"Salmon Data Package validation failed: {len(errors)} metadata "
                    f"value{'' if one else 's'} break{'s' if one else ''} an SDP rule.",
                    _rule_id_lines(rule_ids),
                )
            )
            error.sdp_rule_ids = rule_ids
            raise error
        unfinished = at("strict")
        if unfinished:
            rule_ids = _finding_rule_ids(unfinished)
            one = len(unfinished) == 1
            warnings.warn(
                lines(
                    unfinished,
                    f"{len(unfinished)} SDP rule finding{'' if one else 's'} to "
                    "resolve before publication.",
                    [
                        *_rule_hint_lines(rule_ids),
                        *_rule_id_lines(rule_ids),
                        "require_iris=True reports "
                        + ("it as an error." if one else "these as errors."),
                    ],
                ),
                UserWarning,
                stacklevel=3,
            )
    unchecked = at("warning")
    if unchecked:
        one = len(unchecked) == 1
        warnings.warn(
            lines(
                unchecked,
                f"{len(unchecked)} metadata value{'' if one else 's'} could not be "
                "checked against an SDP rule.",
                _rule_id_lines(_finding_rule_ids(unchecked)),
            ),
            UserWarning,
            stacklevel=3,
        )


def _report_unchecked_sdp_rules(require_iris: bool) -> None:
    """A rule nothing checks is not a rule the package passed."""
    unchecked = sdp_schema._sdp_unchecked_rule_ids()
    not_understood = sdp_schema._sdp_schema_not_understood()
    if not_understood:
        message = (
            "The SDP schema the settings select was fetched but could not be "
            "understood, so the package is checked against the one bundled with "
            f"metasalmonpy: {not_understood}"
        )
    elif not sdp_schema._sdp_rule_ids():
        message = "The loaded SDP schema declares no rules, so none was checked."
    elif unchecked:
        message = (
            f"The loaded SDP schema declares {len(unchecked)} "
            f"rule{'' if len(unchecked) == 1 else 's'} this version of metasalmonpy "
            f"does not check: {', '.join(unchecked)}. Update metasalmonpy, or select "
            "the SDP schema release it implements."
        )
    else:
        return
    if require_iris:
        error = ValueError(message)
        error.sdp_rule_ids = unchecked
        raise error
    warnings.warn(message, UserWarning, stacklevel=3)


# ---------------------------------------------------------------------------
# ``datapackage.json`` against the CSVs it is derived from
# ---------------------------------------------------------------------------


def _check_descriptor_agreement(context: dict) -> List[dict]:
    """``datapackage_consistent_with_csv_metadata``.

    The expected values come from the builders that write the descriptor
    (``package_io``), so this compares the file with what a rewrite would put in
    it. It follows ``validate_descriptor()`` in the specification's
    ``scripts/validate_package.py``: identity, license, contributors, one resource
    per metadata file and per table, and each table's key and fields. An optional
    annotation that a table or field entry leaves out is not a disagreement, and
    neither is a key that no CSV column holds, except in a field entry: the
    specification says which keys that one may have. A contact's organization that
    the descriptor leaves out is a disagreement, and so is a table that
    ``tables.csv`` does not declare: that script accepts both.

    A disagreement is a ``strict`` finding because the rule is about a PUBLISHED
    descriptor. The CSVs are canonical and documented as editable by hand, and
    between an edit and a rewrite the descriptor is stale by design.
    """
    root = Path(context["path"])
    descriptor_path = root / "datapackage.json"
    if not descriptor_path.exists() or not all(
        # Without the CSVs the frames were read FROM the descriptor.
        _metadata_path(root, name).exists()
        for name in ("dataset.csv", "tables.csv", "column_dictionary.csv")
    ):
        return []
    descriptor = _load_descriptor(descriptor_path)
    if descriptor is None:
        return [
            _rule_finding(
                "datapackage.json could not be parsed as a JSON object. A rewrite "
                "replaces it, so correct it first if you added anything to it by hand.",
                "strict",
                "disagrees",
            )
        ]

    package = context["package"]
    tables = package["tables"]
    resources = _descriptor_objects(descriptor.get("resources"))
    messages = _bare_resources(descriptor.get("resources"))
    messages += _dataset_differences(descriptor, package["dataset"].iloc[0])
    messages += _metadata_file_differences(resources, root)
    for _, table in tables.iterrows():
        messages += _table_differences(resources, table, package["dictionary"])
    messages += _undeclared_tables(resources, tables)
    return [_rule_finding(message, "strict", "disagrees") for message in messages]


def _bare_resources(resources: object) -> List[str]:
    """An entry of ``resources`` that is text, a number or a boolean."""
    if isinstance(resources, dict):
        resources = list(resources.values())
    bare = [
        json.dumps(entry)
        for entry in (resources if isinstance(resources, list) else ())
        if entry is not None and not isinstance(entry, (dict, list))
    ]
    if not bare:
        return []
    return [
        f"datapackage.json has {'an entry' if len(bare) == 1 else 'entries'} of resources "
        f"that {'is not a JSON object' if len(bare) == 1 else 'are not JSON objects'}: "
        f"{', '.join(bare)}."
    ]


def _dataset_differences(descriptor: dict, dataset: pd.Series) -> List[str]:
    messages: List[str] = []

    def add(key: str, field: str, advice: str = "") -> None:
        messages.append(
            f"datapackage.json {key} does not match metadata/dataset.csv {field}.{advice}"
        )

    def carries(entry: dict, wanted: dict) -> bool:
        return all(_descriptor_same(entry.get(key), value) for key, value in wanted.items())

    license_text = scalar_text(dataset.get("license"))
    without_license = dataset.copy()
    without_license["license"] = None
    expected = _descriptor_apply_dataset_meta(
        {"id": dataset.get("dataset_id")}, without_license
    )
    for key in ("id", "title", "description"):
        if not _descriptor_same(descriptor.get(key), expected[key]):
            add(key, "dataset_id" if key == "id" else key)

    entries = _descriptor_objects(descriptor.get("licenses"))
    if license_text and not is_review_placeholder(license_text):
        try:
            known: dict = _license_descriptor(license_text)
        except ValueError:
            known = {}
        if len(known) > 1:
            carried = any(carries(entry, known) for entry in entries)
        else:
            carried = any(
                _descriptor_same(entry.get(key), license_text)
                for entry in entries
                for key in ("name", "title", "path")
            )
        if not carried:
            # Where a rewrite stops on the value, the general advice leads
            # nowhere.
            add(
                "licenses",
                "license",
                ""
                if known
                else f" write_salmon_datapackage() cannot write '{license_text}' "
                f"there. In dataset.csv, use {_WRITABLE_LICENSES}.",
            )
    elif not license_text and entries:
        add("licenses", "license")

    # The dataset.csv columns that an entry of `contributors` is built from
    # (`_descriptor_apply_dataset_meta()`): the message names those, and
    # dataset.csv has no column called `contact`.
    contact_columns = {
        "title": "contact_name", "email": "contact_email", "organization": "contact_org"
    }
    contributors = _descriptor_objects(descriptor.get("contributors"))
    for contributor in expected.get("contributors", []):
        if not any(carries(entry, contributor) for entry in contributors):
            columns = (
                ["creator"]
                if contributor["role"] == "creator"
                else [name for key, name in contact_columns.items() if key in contributor]
            )
            # "contact_name", or "contact_name, contact_email and contact_org".
            named = [", ".join(columns[:-1]), columns[-1]]
            add("contributors", " and ".join(one for one in named if one))

    # Carrying no temporal coverage is an omission; carrying another one is not.
    # Each bound is compared with its own cell and not with the builder's block,
    # which has no end where there is no start.
    temporal = descriptor.get("temporal")
    for bound in ("start", "end"):
        if not isinstance(temporal, dict) or bound not in temporal:
            continue
        cell = f"temporal_{bound}"
        if not _descriptor_same(temporal[bound], _descriptor_temporal_text(dataset.get(cell))):
            add(f"temporal.{bound}", cell)
    return messages


def _metadata_file_differences(resources: List[dict], root: Path) -> List[str]:
    listed = [_descriptor_text(resource.get("path")) for resource in resources]
    return [
        f"datapackage.json has no resource for metadata/{name}."
        for name in ("dataset.csv", "tables.csv", "column_dictionary.csv", "codes.csv")
        if (root / "metadata" / name).exists() and f"metadata/{name}" not in listed
    ]


#: The keys that ``_descriptor_field_entry()`` builds from the core columns.
_FIELD_ENTRY_CORE_KEYS = ("name", "title", "type", "description", "constraints")


def _table_differences(
    resources: List[dict], table: pd.Series, dictionary: pd.DataFrame
) -> List[str]:
    from .sdp_field_setters import _field_entry_optional_keys

    table_id = scalar_text(table.get("table_id"))
    file_name = scalar_text(table.get("file_name"))
    if not table_id or not file_name:
        return []
    there = [one for one in resources if _descriptor_same(one.get("path"), file_name)]
    # Two tables with the same data can share a file, and each has its own entry.
    named = [one for one in there if _descriptor_same(one.get("name"), table_id)]
    resource = next(iter(named or there), None)
    if resource is None:
        return [
            f"datapackage.json has no resource for table '{table_id}' at "
            f"'{file_name}', which metadata/tables.csv declares."
        ]
    messages: List[str] = []

    def add(text: str) -> None:
        messages.append(f"datapackage.json resource '{table_id}' {text}")

    expected = _descriptor_apply_resource_meta({"schema": {}}, table)
    if not _descriptor_same(resource.get("name"), table_id):
        add("is not named by its table_id.")
    for key, field in (("title", "table_label"), ("description", "description")):
        if resource.get(key) is not None and not _descriptor_same(
            resource[key], expected.get(key)
        ):
            add(f"{key} does not match metadata/tables.csv {field}.")
    schema = resource.get("schema")
    # Frictionless also allows a path or a URL here; the specification does not.
    if not isinstance(schema, (dict, list)):
        add("has no inline schema.")
        return messages
    schema = schema if isinstance(schema, dict) else {}
    if _key_columns(schema.get("primaryKey")) != _key_columns(
        expected["schema"].get("primaryKey")
    ):
        add("primaryKey does not match metadata/tables.csv primary_key.")

    rows = dictionary.loc[[value == table_id for value in dictionary["table_id"].map(str)]]
    # An object here is not a list of fields, whatever its values are.
    fields = schema.get("fields")
    fields = _descriptor_objects(fields) if isinstance(fields, list) else []
    if len(fields) != len(rows) or not all(
        map(_descriptor_same, (field.get("name") for field in fields), rows["column_name"])
    ):
        add("does not list the columns of metadata/column_dictionary.csv in its order.")
        return messages
    optional = _field_entry_optional_keys()
    for field, (_, row) in zip(fields, rows.iterrows()):
        column = scalar_text(row.get("column_name"))
        entry = _descriptor_field_entry(row)
        differs = [
            key
            for key in ("title", "type", "description")
            if not _descriptor_same(field.get(key), entry.get(key))
        ] + [
            key
            for key in optional
            if key in field and not _descriptor_same(field[key], row.get(key))
        ]
        constraints = field.get("constraints")
        required = isinstance(constraints, dict) and constraints.get("required") is True
        if required != ("constraints" in entry):
            differs.append("constraints.required")
        if differs:
            add(
                f"field '{column}' does not match "
                f"metadata/column_dictionary.csv: {', '.join(differs)}."
            )
        unknown = [key for key in field if key not in (*_FIELD_ENTRY_CORE_KEYS, *optional)]
        if unknown:
            # The two places where sdp-0.2.0 had the method of a column. The rewrite
            # that every one of these findings advises drops both.
            custom = field.get("custom")
            methods = [field.get("method_iri")]
            methods += [custom.get("iAdopt:methodIri")] if isinstance(custom, dict) else []
            add(
                f"field '{column}' has a key that a field entry may not have: "
                f"{', '.join(unknown)}. Besides {', '.join(_FIELD_ENTRY_CORE_KEYS)}, it "
                f"may have only {', '.join(optional)}."
                + (
                    ""
                    if all(map(_is_blank, methods))
                    else " Run migrate_sdp_methods() before a rewrite, which would lose the "
                    "method: it moves the method to metadata/tables.csv."
                )
            )
    return messages


def _key_columns(value: object) -> List[str]:
    """A primary key as column names, whatever shape it is written in.

    Untrimmed: ``" site "`` names a column no data file has.
    """
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        return [column for item in value for column in _key_columns(item)]
    return [] if value is None else [_metadata_text(value)]


def _undeclared_tables(resources: List[dict], tables: pd.DataFrame) -> List[str]:
    """A table the CSVs no longer declare.

    A reader of the descriptor alone, which is what a Frictionless tool is, still
    sees it.
    """
    declared = [scalar_text(value) for value in tables["file_name"]]
    listed = [
        _descriptor_text(resource.get("path"))
        for resource in resources
        if _descriptor_is_data_table(resource)
    ]
    return [
        f"datapackage.json lists a table at '{path}', which metadata/tables.csv "
        "does not declare."
        for path in listed
        if path is not None and path not in declared
    ] + [
        # Two tables can share a file, so the entries at a declared path are counted.
        f"datapackage.json lists more tables at '{path}' than metadata/tables.csv "
        "declares there."
        for path in dict.fromkeys(listed)
        if path in declared and listed.count(path) > declared.count(path)
    ]
