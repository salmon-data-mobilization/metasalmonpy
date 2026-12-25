"""A package that passes strict validation, for the SDP rule tests to break.

Shared by ``test_sdp_rule_dispatch.py`` and ``test_procedure_reachability.py``.
The rows are those of metasalmon's ``helper-observation-structures.R``.
"""

from __future__ import annotations

import csv
import json
import warnings
from pathlib import Path

import pandas as pd

from metasalmonpy import (
    read_salmon_datapackage,
    validate_salmon_datapackage,
    write_salmon_datapackage,
    write_sdp_observation_structures,
)

COMPONENTS_CSV = "metadata/structure/observation_components.csv"
SOSA_USED_PROCEDURE = "http://www.w3.org/ns/sosa/usedProcedure"


def smn(name: str) -> str:
    return "https://w3id.org/smn/" + name


def gcdfo(name: str) -> str:
    return "https://w3id.org/gcdfo/salmon#" + name


def _rows(columns: str, *rows: tuple) -> pd.DataFrame:
    return pd.DataFrame(list(rows), columns=columns.split(), dtype=object)


def conforming_package(
    directory: Path,
    structures: bool = True,
    method_iri=gcdfo("FixedSiteCensusManual"),
    protocol_iri=None,
) -> Path:
    data = _rows(
        "stock_id brood_year return_year age total_spawners recruits estimate_method",
        ("fraser", 2019, 2022, 3, 100, 40, "mark_recapture"),
        ("fraser", 2019, 2023, 4, 100, 55, "expanded_count"),
        ("fraser", 2020, 2024, 4, 120, 60, "expanded_count"),
    )
    measured = ("http://qudt.org/vocab/unit/INDIV", smn("Abundance"), smn("Stock"))
    dictionary = _rows(
        "column_name column_label column_description column_role value_type "
        "unit_label unit_iri term_iri term_type property_iri entity_iri",
        ("stock_id", "Stock", "Stock identifier", "identifier", "string",
         None, None, None, None, None, None),
        ("brood_year", "Brood year", "Brood year", "temporal", "integer",
         None, None, None, None, None, None),
        ("return_year", "Return year", "Return year", "temporal", "integer",
         None, None, None, None, None, None),
        ("age", "Age", "Age at return", "attribute", "integer",
         "year", "http://qudt.org/vocab/unit/YR", None, None, None, None),
        ("total_spawners", "Total spawners", "Estimated total spawners",
         "measurement", "number", "individual", measured[0],
         "https://example.org/variables/spawners", "owl_class", *measured[1:]),
        ("recruits", "Recruits", "Estimated recruits", "measurement", "number",
         "individual", measured[0], "https://example.org/variables/recruits",
         "owl_class", *measured[1:]),
        ("estimate_method", "Estimate method",
         "Row-varying recruit estimation procedure", "categorical", "string",
         None, None, None, "skos_concept", None, None),
    )
    dictionary["required"] = True
    codes = _rows(
        "column_name code_value code_label code_description vocabulary_iri "
        "term_iri term_type",
        ("estimate_method", "mark_recapture", "Mark-recapture estimate",
         "Mark-recapture procedure", None, gcdfo("MarkRecaptureFieldProgram"),
         "owl_named_individual"),
        ("estimate_method", "expanded_count", "Expanded count",
         "Expanded-count procedure", None, gcdfo("VisualGroundCount"),
         "owl_named_individual"),
    )
    for frame in (dictionary, codes):
        frame["dataset_id"] = "structure-test"
        frame["table_id"] = "stock_recruit"

    root = Path(directory) / "package"
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        write_salmon_datapackage(
            {"stock_recruit": data},
            pd.DataFrame(
                {
                    "dataset_id": ["structure-test"],
                    "title": ["Observation structure test"],
                    "description": ["Mixed-grain fixture"],
                    "creator": ["Example Salmon Program"],
                    "contact_name": ["Data Unit"],
                    "contact_email": ["data@example.org"],
                    "license": ["CC-BY-4.0"],
                }
            ),
            pd.DataFrame(
                {
                    "dataset_id": ["structure-test"],
                    "table_id": ["stock_recruit"],
                    "file_name": ["data/stock_recruit.csv"],
                    "table_label": ["Stock recruit"],
                    "description": ["Mixed-grain stock-recruit estimates"],
                    "observation_unit": ["Stock and brood year"],
                    "observation_unit_iri": [smn("Stock")],
                    "method_iri": [method_iri],
                    "protocol_iri": [protocol_iri],
                }
            ),
            dictionary,
            codes=codes,
            path=str(root),
        )
        if structures:
            write_sdp_observation_structures(root, structure_rows(), component_rows())
    return root


def structure_rows() -> pd.DataFrame:
    frame = _rows(
        "observation_structure_id structure_label structure_description",
        ("total_spawners_by_brood", "Total spawners by brood",
         "One logical total-spawner observation per stock and brood year."),
        ("recruits_by_age", "Recruits by age",
         "One logical recruit observation per stock, brood year, return year, and age."),
    )
    frame.insert(0, "table_id", "stock_recruit")
    frame.insert(0, "dataset_id", "structure-test")
    return frame


def component_rows() -> pd.DataFrame:
    frame = _rows(
        "observation_structure_id component_order column_name component_role "
        "component_relation_iri required_when_observed",
        ("total_spawners_by_brood", 1, "stock_id", "dimension", None, True),
        ("total_spawners_by_brood", 2, "brood_year", "dimension", None, True),
        ("total_spawners_by_brood", 3, "total_spawners", "measure", None, True),
        ("recruits_by_age", 1, "stock_id", "dimension", None, True),
        ("recruits_by_age", 2, "brood_year", "dimension", None, True),
        ("recruits_by_age", 3, "return_year", "dimension", None, True),
        ("recruits_by_age", 4, "age", "dimension", None, True),
        ("recruits_by_age", 5, "recruits", "measure", None, True),
        ("recruits_by_age", 6, "estimate_method", "attribute",
         SOSA_USED_PROCEDURE, True),
    )
    frame.insert(0, "table_id", "stock_recruit")
    frame.insert(0, "dataset_id", "structure-test")
    return frame


def read_rows(root: Path, relative: str) -> list:
    with (Path(root) / relative).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def edit_csv(root: Path, relative: str, change) -> Path:
    """Edit one CSV by hand, which leaves ``datapackage.json`` as it was."""
    rows = read_rows(root, relative)
    changed = change(rows)
    rows = rows if changed is None else changed
    with (Path(root) / relative).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(
            stream, list(dict.fromkeys(key for row in rows for key in row)), lineterminator="\n"
        )
        writer.writeheader()
        writer.writerows(rows)
    return root


def set_cell(root: Path, relative: str, field: str, value: str, **where: str) -> Path:
    def change(rows):
        for row in rows:
            if all(row[key] == wanted for key, wanted in where.items()):
                row[field] = value

    return edit_csv(root, relative, change)


def read_descriptor(root: Path) -> dict:
    return json.loads((Path(root) / "datapackage.json").read_text(encoding="utf-8"))


def edit_descriptor(root: Path, change) -> Path:
    """Change ``datapackage.json`` in place."""
    descriptor = read_descriptor(root)
    change(descriptor)
    (Path(root) / "datapackage.json").write_text(
        json.dumps(descriptor, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return root


def data_resource(descriptor: dict) -> dict:
    return next(r for r in descriptor["resources"] if r["name"] == "stock_recruit")


def write_back(root: Path, **arguments) -> Path:
    """The rewrite the documentation asks for after a hand edit."""
    package = read_salmon_datapackage(root)
    return write_salmon_datapackage(
        package["resources"], package["dataset"], package["tables"],
        package["dictionary"], codes=package["codes"], path=str(root),
        overwrite=True, **arguments,
    )


def refusal(root: Path, require_iris: bool = True):
    """The exception validation raises, or ``None``."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            validate_salmon_datapackage(root, require_iris=require_iris)
        except Exception as error:  # noqa: BLE001 - the caller asserts on it
            return error
    return None


def warned(root: Path, require_iris: bool = False) -> str:
    """The text of every warning a validation that returns gives."""
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        validate_salmon_datapackage(root, require_iris=require_iris)
    return "\n".join(str(one.message) for one in caught)
