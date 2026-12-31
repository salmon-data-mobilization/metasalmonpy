"""Measurement query parity with metasalmon (B-446), without live retrieval."""

import csv
import json
from pathlib import Path

import pandas as pd
import pytest

from metasalmonpy import infer_dictionary, suggest_semantics, write_semantic_review_packet
from metasalmonpy.semantics import _measurement_name_query


FIXTURES = Path(__file__).parent / "data" / "measurement_queries"
CASES = json.loads((FIXTURES / "cases.json").read_text(encoding="utf-8"))
ROLE_FOR_FIELD = {
    "term_iri": "variable", "unit_iri": "unit", "statistical_modifier_iri": "statistical_modifier"
}


@pytest.fixture(params=CASES, ids=list(CASES))
def query_case(request):
    spec = CASES[request.param]
    resources, dictionaries = {}, []
    for table_id, table in spec.items():
        measurements = table["measurements"]
        columns = {name: [1.5, 2.5, 3.5, 4.5, 5.5] for name in measurements}
        resources[table_id] = pd.DataFrame(columns | table.get("units", {}))
        dictionary = infer_dictionary(resources[table_id], dataset_id="d1", table_id=table_id)
        dictionary["column_role"] = "attribute"
        dictionary = dictionary.set_index("column_name")
        for name, metadata in measurements.items():
            dictionary.loc[name, "column_role"] = "measurement"
            for field, value in (metadata or {}).items():
                dictionary.loc[name, field] = value
        dictionaries.append(dictionary.reset_index())

    with (FIXTURES / "expected.csv").open(encoding="utf-8", newline="") as file:
        expected = {
            (row["table_id"], row["column_name"]): {role: row[role] for role in ROLE_FOR_FIELD.values()}
            for row in csv.DictReader(file)
            if row["case"] == request.param
        }
    # Keep each header in the R oracle, even if one of its slots is absent.
    assert expected.keys() == {
        (table_id, name) for table_id, table in spec.items() for name in table["measurements"]
    }
    return resources, pd.concat(dictionaries, ignore_index=True), expected


@pytest.fixture
def recording_search():
    searches = set()

    def search(query, role, sources):
        if role in ROLE_FOR_FIELD.values():
            searches.add((role, query))
        return pd.DataFrame()

    return search, searches


def assert_queries(targets, searched, expected):
    actual = {key: dict.fromkeys(ROLE_FOR_FIELD.values(), "") for key in expected}
    # A described column is searched for by its name too (hub item B-602).
    by_name = {
        ("variable", _measurement_name_query(target))
        for target in targets
        if target["target_query_basis"] == "definition_and_name"
    }
    for target in targets:
        field = target["target_sdp_field"]
        if target["target_scope"] != "column" or field not in ROLE_FOR_FIELD:
            continue
        key = (target["table_id"], target["column_name"])
        role = ROLE_FOR_FIELD[field]
        assert not actual[key][role], (key, field)
        assert target["search_query"], (key, field)
        assert target["search_role"] == role, (key, field)
        actual[key][role] = target["search_query"]
    assert actual == expected
    # Keys in the target payload show which table each lookup is for. The
    # injected search proves these are the lookups actually sent, with no
    # extra queries for the empty slots. Order and deduplication are irrelevant.
    assert searched == {
        (role, query)
        for roles in expected.values()
        for role, query in roles.items()
        if query
    } | by_name


def test_suggest_semantics_searches_r_measurement_queries(query_case, recording_search):
    resources, dictionary, expected = query_case
    search, searched = recording_search
    data = next(iter(resources.values())) if len(resources) == 1 else resources
    result = suggest_semantics(data, dictionary, search_fn=search)
    assert_queries(result.attrs["semantic_targets"].to_dict("records"), searched, expected)


def test_review_packet_recovers_r_measurement_queries(query_case, recording_search, tmp_path):
    resources, dictionary, expected = query_case
    search, searched = recording_search
    # A package without a shortlist must recover blank slots from dictionary
    # metadata and the resources on disk, not replay in-memory targets.
    metadata = tmp_path / "metadata"
    metadata.mkdir()
    (metadata / "dataset.csv").write_text("dataset_id\nd1\n", encoding="utf-8")
    (tmp_path / "data").mkdir()
    tables = []
    for table_id, frame in resources.items():
        file_name = f"data/{table_id}.csv"
        frame.to_csv(tmp_path / file_name, index=False)
        tables.append({"dataset_id": "d1", "table_id": table_id, "file_name": file_name})
    pd.DataFrame(tables).to_csv(metadata / "tables.csv", index=False)
    dictionary.to_csv(metadata / "column_dictionary.csv", index=False)
    built = write_semantic_review_packet(tmp_path, search_fn=search, quiet=True)
    packet = json.loads(Path(built["path"]).read_text(encoding="utf-8"))
    targets = [slot["target"] for unit in packet["units"] for slot in unit["slots"]]
    assert_queries(targets, searched, expected)