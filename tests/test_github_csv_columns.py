"""read_github_csv() and rows with more cells than the header (hub item B-667)."""
from unittest import mock

import pandas as pd
import pytest

from metasalmonpy import github_io, read_github_csv, read_github_csv_dir

COMMA = b"year,count\n2020,5,\n2021,7,\n"


@pytest.fixture
def github(monkeypatch):
    """Give the bytes of the file that GitHub sends."""
    def serve(content):
        answer = mock.Mock(status_code=200, content=content, headers={})
        monkeypatch.setattr(github_io, "_perform_request", lambda url, headers: answer)
        monkeypatch.setattr(github_io, "_github_token", lambda: None)
        return lambda **options: read_github_csv("data/x.csv", repo="owner/repo", **options)
    return serve


@pytest.mark.parametrize(("data", "options"), [
    (COMMA, {}), (COMMA, {"header": 0}), (COMMA, {"index_col": None}), (COMMA, {"names": None}),
    (COMMA, {"engine": "python"}), (COMMA, {"nrows": 2}), (COMMA, {"dtype": {"count": int}}),
    (b"year,count\n2020,5,,\n2021,7,,\n", {}), (b"year,count\n2020,5\n2021,7,\n", {}),
    (b"year;count\n2020;5;\n2021;7;\n", {"sep": ";"}),
    (b"# made by a script\nyear,count\n2020,5, \n2021,7,\n", {"skiprows": 1}),
    (b"year,count\n2020, 5,\n2021, 7,\n", {"skipinitialspace": True}),
    (b"# made by a script\nyear,count\n2020,5,,\n2021,7,,\n", {"comment": "#"}),
])
def test_each_value_stays_under_its_own_column(github, data, options):
    # Release 0.6.3 gave ``year`` the values 5 and 7 and ``count`` none.
    frame = github(data)(**options)
    assert frame.to_dict("list") == {"year": [2020, 2021], "count": [5, 7]}
    assert isinstance(frame.index, pd.RangeIndex)


def test_a_file_that_is_read_in_parts_keeps_its_columns(github):
    parts = list(github(COMMA)(chunksize=1))
    assert [part.to_dict("list") for part in parts] == [
        {"year": [2020], "count": [5]}, {"year": [2021], "count": [7]},
    ]


@pytest.mark.parametrize(("data", "options", "place"), [
    (b"site,count\nRiver, east,5\n", {}, "Row 1 below the header has 3 cells"),
    (b"year,count\n2020,5\n2021,7,x\n", {}, "Row 2 below the header has 3 cells"),
    (b"year;count\n2020;5;\n2021;7;x\n", {"sep": ";"}, "In row 2 below the header, the value 'x'"),
    (b"year;count\n2020;5\n2021;7;x\n", {"sep": ";"}, "line 3"),
    (b"year,count\n2020,5,\n2021,7,x\n", {"engine": "python"}, "In row 2 below the header, the value 'x'"),
])
def test_a_value_with_no_column_stops_and_names_the_file_and_the_row(github, data, options, place):
    with pytest.raises(pd.errors.ParserError) as error:
        github(data)(**options)
    assert "data/x.csv" in str(error.value) and place in str(error.value)


def test_what_the_caller_says_about_the_columns_keeps_its_effect(github):
    read = github(COMMA)
    assert read(index_col=0).index.tolist() == [2020, 2021]
    assert read(index_col=False).to_dict("list") == {"year": [2020, 2021], "count": [5, 7]}
    assert read(header=None, names=["a", "b", "c"])["a"].tolist() == ["year", "2020", "2021"]
    assert read(names=["a", "b", "c"], header=0)["b"].tolist() == [5, 7]
    plain = github(b"a,b\n1,NA\n2,x\n")
    pd.testing.assert_frame_equal(plain(), pd.DataFrame({"a": [1, 2], "b": [None, "x"]}), check_dtype=False)
    assert plain(keep_default_na=False)["b"].tolist() == ["NA", "x"]
    assert plain(usecols=["b"]).columns.tolist() == ["b"]
    assert github(COMMA)(usecols=["count"]).to_dict("list") == {"count": [5, 7]}


def test_a_directory_is_read_by_the_same_rule(github, monkeypatch):
    github(COMMA)
    listing = mock.Mock(status_code=200, headers={})
    listing.json.return_value = [
        {"type": "file", "name": "x.csv", "path": "data/x.csv",
         "download_url": "https://raw.githubusercontent.com/owner/repo/main/data/x.csv"},
    ]
    monkeypatch.setattr(github_io.requests, "get", lambda *args, **options: listing)
    frames = read_github_csv_dir("data", repo="owner/repo")
    assert [frame.to_dict("list") for frame in frames.values()] == [{"year": [2020, 2021], "count": [5, 7]}]
