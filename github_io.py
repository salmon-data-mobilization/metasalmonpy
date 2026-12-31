from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import time
from typing import Dict, Optional

try:
    import importlib.metadata as importlib_metadata  # type: ignore
except ImportError:  # pragma: no cover
    import importlib_metadata  # type: ignore

import requests

from .metadata import EXTRA_CELLS_LEFT_OUT, _quoted_cell, _refuse_values_with_no_column

try:
    import pandas as pd
except ImportError as exc:  # pragma: no cover - import guard
    raise ImportError("metasalmonpy requires pandas; install via `pip install pandas`.") from exc


def github_raw_url(
    path: str, ref: str = "main", repo: Optional[str] = None
) -> str:
    """
    Build a stable raw.githubusercontent.com URL for a GitHub repository.

    If a full HTTP(S) URL is supplied, it is returned unchanged after stripping
    any query string; GitHub blob URLs are rewritten to raw URLs automatically.
    """
    target = _resolve_github_path(path, ref=ref, repo=repo)
    return target["url"]


def read_github_csv(
    path: str,
    ref: str = "main",
    repo: Optional[str] = None,
    token: Optional[str] = None,
    **kwargs,
) -> pd.DataFrame:
    """
    Read a CSV from a GitHub repository.

    Accepts a repo path or full GitHub/raw URL, sends the GitHub PAT via the
    Authorization header, retries transient errors, and returns a pandas DataFrame.
    ``**kwargs`` go to ``pandas.read_csv()``.

    Where the rows have more cells than the header, such as after a comma at the end of
    each row, the cells with no column are left out if all of them are empty. If one has a
    value, the call stops with ``pandas.errors.ParserError``. An ``index_col``, ``header``
    or ``names`` that you give keeps its effect.
    """
    target = _resolve_github_path(path, ref=ref, repo=repo)
    # A token is optional, mirroring metasalmon: public repositories work
    # anonymously, and the Authorization header is sent only when a token
    # is available.
    token = token or _github_token()

    headers = {
        "User-Agent": _user_agent(),
        "Accept": "text/csv",
    }
    if token:
        headers["Authorization"] = f"token {token}"

    resp = _perform_request(target["url"], headers=headers)

    if resp.status_code == 401:
        raise PermissionError("GitHub authentication failed. Refresh your PAT and retry.")

    if resp.status_code == 403:
        if resp.headers.get("x-github-sso"):
            raise PermissionError(
                "Access blocked by org SSO. Re-authorize your PAT for this org in GitHub settings."
            )
        raise PermissionError("Access to the repository was denied. Confirm your PAT has repo scope.")

    if resp.status_code == 404:
        hint = (
            "" if token else
            " No token was sent; if this is a private repository, set "
            "GITHUB_PAT/GH_TOKEN or configure git credentials."
        )
        raise FileNotFoundError(
            f"{target['path']} not found at ref {target['ref']} in {target['repo']}.{hint}"
        )

    resp.raise_for_status()
    return _read_downloaded_csv(resp.content, target["path"], kwargs)


# Arguments of ``pd.read_csv()`` that do not change where a cell or a row ends.
_VALUE_OPTIONS = {
    "cache_dates", "converters", "date_format", "decimal", "dtype", "dtype_backend",
    "false_values", "float_precision", "keep_default_na", "low_memory", "na_filter",
    "na_values", "parse_dates", "thousands", "true_values", "usecols",
}


def _read_downloaded_csv(data: bytes, name: str, options: Dict[str, object]):
    """``pd.read_csv()``, with each value under its own column (hub item B-667).

    Where each row has more cells than the header, such as with a comma at the end,
    pandas takes the first cells of each row as its name and moves every value. This has
    the rule of :func:`metasalmonpy.read_sdp_csv`: cells with no column are left out where
    all are empty, and the read stops where one has a value. An ``index_col``, ``header``
    or ``names`` of the caller is a rule of its own, and pandas alone follows it.
    """
    header = options.get("header", "infer")
    if (
        options.get("index_col") is not None
        or options.get("names") is not None
        or not (header == "infer" or (type(header) is int and header == 0))
    ):
        return pd.read_csv(io.BytesIO(data), **options)

    # A first read of the cells as text says if a row is too long. In a read with types,
    # pandas 3 gives the names 2020 and 2021 the class that the rows of any table have.
    cells = {
        key: value for key, value in options.items()
        if key not in _VALUE_OPTIONS and key not in ("chunksize", "iterator")
    }
    # With one of these, such as another separator, only pandas knows the cells.
    plain = not set(cells) - {"index_col", "header", "names", "skipinitialspace"}
    if plain:
        # Where pandas before 3 reads a file in parts, it does not see that the first row
        # of a part is too long. Retires when: this package needs pandas 3.
        cells["low_memory"] = False
    fits = {**EXTRA_CELLS_LEFT_OUT, **cells, "index_col": False}
    text = {"dtype": str, "keep_default_na": False}
    try:
        frame = pd.read_csv(io.BytesIO(data), **cells, **text)
        moved = not frame.empty and not isinstance(frame.index, pd.RangeIndex)
        if not plain and not moved:
            # The Python engine of pandas gives a name of whole numbers no text.
            moved = not frame.equals(pd.read_csv(io.BytesIO(data), **fits, **text))
        if not moved:
            return pd.read_csv(io.BytesIO(data), **options)
    except pd.errors.ParserError as error:
        if not plain or "fields in line" not in str(error):
            raise pd.errors.ParserError(f"{name} cannot be read as a CSV file: {error}") from None
    if plain:
        _refuse_values_with_no_column(name, data)
    else:
        _refuse_last_cells(frame, name)
    return pd.read_csv(io.BytesIO(data), **{**EXTRA_CELLS_LEFT_OUT, **options, "index_col": False})


def _refuse_last_cells(frame: pd.DataFrame, name: str) -> None:
    """Stop where a cell with no column has a value, in a table that pandas moved.

    The first cells of each row became its name there. So the cells with no column are the
    last ones, as many as a name has parts.
    """
    cells = pd.concat(
        [frame.index.to_frame(index=False), frame.reset_index(drop=True)], axis=1
    )
    extra = cells.iloc[:, -frame.index.nlevels:]
    for number, row in enumerate(extra.itertuples(index=False), start=1):
        value = next((cell for cell in row if not pd.isna(cell) and str(cell).strip()), None)
        if value is not None:
            raise pd.errors.ParserError(
                f"{name} has a row with more cells than the header, so it cannot be read: "
                "its values could be in the wrong columns. In row "
                f"{number} below the header, the value {_quoted_cell(value)} has no column. "
                "Put a value that has the separator in double quotes, or give each value a "
                "column in the header, then try again."
            )


def ms_setup_github(repo: Optional[str] = None, token: Optional[str] = None) -> str:
    """
    Verify GitHub token discovery for private-repository CSV access.

    Python cannot safely create or store a PAT for you. Set GITHUB_PAT/GH_TOKEN
    or configure git credentials, then call this to confirm the token works.

    No default repository, mirroring metasalmon's 0.2.3 fix (#72): the old
    default pointed at a private dataset repo, so a no-argument call reported
    a perfectly good token as broken for everyone without access to it. The
    function's job is token discovery; verifying a particular repository is
    optional and caller-supplied.
    """
    token_val = token or _github_token()
    if not token_val:
        raise ValueError("No GitHub token found. Set GITHUB_PAT/GH_TOKEN or configure git credentials.")
    if repo is None:
        return token_val
    repo = repo.strip("/")
    resp = requests.get(
        f"https://api.github.com/repos/{repo}",
        headers={
            "Authorization": f"token {token_val}",
            "User-Agent": _user_agent(),
            "Accept": "application/vnd.github.v3+json",
        },
        timeout=15,
    )
    if resp.status_code == 401:
        raise PermissionError("GitHub authentication failed. Refresh your PAT and retry.")
    if resp.status_code == 403 and resp.headers.get("x-github-sso"):
        raise PermissionError("Access blocked by org SSO. Re-authorize your PAT for this org in GitHub settings.")
    if resp.status_code == 404:
        raise FileNotFoundError(f"Repository '{repo}' was not found or token lacks access.")
    resp.raise_for_status()
    return token_val



def _perform_request(url: str, headers: Dict[str, str], max_tries: int = 4) -> requests.Response:
    """Perform a GET with simple exponential backoff for transient errors."""
    last_exc: Optional[Exception] = None
    for attempt in range(max_tries):
        try:
            resp = requests.get(url, headers=headers, timeout=15)
        except requests.RequestException as exc:  # pragma: no cover - network failure
            last_exc = exc
            if attempt == max_tries - 1:
                raise
            time.sleep(2**attempt * 0.5)
            continue

        if resp.status_code >= 500 and attempt < max_tries - 1:
            time.sleep(2**attempt * 0.5)
            continue

        return resp

    if last_exc:
        raise last_exc

    raise RuntimeError("Request failed without a response.")


def _github_token() -> Optional[str]:
    """
    Look for a GitHub token in env vars or the git credential store.

    Order of precedence: GITHUB_PAT, GH_TOKEN, git credential helper (password entry).
    """
    for env_var in ("GITHUB_PAT", "GH_TOKEN"):
        value = os.getenv(env_var)
        if value:
            return value

    git = shutil.which("git")
    if not git:
        return None

    try:
        proc = subprocess.run(
            ["git", "credential", "fill"],
            input="protocol=https\nhost=github.com\n\n",
            text=True,
            capture_output=True,
            check=True,
            timeout=5,
        )
        for line in proc.stdout.splitlines():
            if line.startswith("password="):
                password = line.split("=", 1)[1].strip()
                if password:
                    return password
    except Exception:
        return None

    return None


def _resolve_github_path(path: str, ref: str, repo: Optional[str]) -> Dict[str, str]:
    if not isinstance(path, str) or not path.strip():
        raise ValueError("path must be a non-empty string.")
    if not isinstance(ref, str) or not ref.strip():
        raise ValueError("ref must be a non-empty string.")
    if repo is not None and (not isinstance(repo, str) or "/" not in repo):
        raise ValueError("repo must look like 'owner/name'.")

    clean_repo = repo.lstrip("/") if repo else None
    clean_ref = ref.strip()
    blob_pattern = re.compile(r"^https?://github\.com/([^/]+)/([^/]+)/blob/([^/]+)/(.+)$")
    raw_pattern = re.compile(r"^https?://raw\.githubusercontent\.com/([^/]+)/([^/]+)/([^/]+)/(.+)$")

    if re.match(r"^https?://", path):
        clean_url = path.split("?", 1)[0]

        blob_match = blob_pattern.match(clean_url)
        if blob_match:
            owner, name, blob_ref, blob_path = blob_match.groups()
            return {
                "url": f"https://raw.githubusercontent.com/{owner}/{name}/{blob_ref}/{blob_path}",
                "repo": f"{owner}/{name}",
                "ref": blob_ref,
                "path": blob_path,
            }

        raw_match = raw_pattern.match(clean_url)
        if raw_match:
            owner, name, raw_ref, raw_path = raw_match.groups()
            return {
                "url": clean_url,
                "repo": f"{owner}/{name}",
                "ref": raw_ref,
                "path": raw_path,
            }

        return {"url": clean_url, "repo": clean_repo or "", "ref": clean_ref, "path": path.lstrip("/")}

    clean_path = path.lstrip("/")
    if not clean_repo:
        raise ValueError("repo is required when path is not a full URL.")
    return {
        "url": f"https://raw.githubusercontent.com/{clean_repo}/{clean_ref}/{clean_path}",
        "repo": clean_repo,
        "ref": clean_ref,
        "path": clean_path,
    }


def _user_agent() -> str:
    try:
        version = importlib_metadata.version("metasalmonpy")
    except Exception:  # pragma: no cover - fallback only
        version = "unknown"
    return f"metasalmonpy/{version}"


def read_github_csv_dir(
    path: str,
    ref: str = "main",
    repo: Optional[str] = None,
    token: Optional[str] = None,
    pattern: str = r"\.csv$",
    **kwargs,
) -> Dict[str, pd.DataFrame]:
    """
    Read all CSV files from a GitHub directory.

    Uses the GitHub Contents API to list directory contents, filter for CSV files,
    and read each into a pandas DataFrame.

    Parameters
    ----------
    path : str
        Path to directory in repository (e.g., "data" or "inst/extdata")
        or full GitHub URL. Use "" for repository root.
    ref : str, default="main"
        Git reference (branch, tag, or commit SHA)
    repo : str, optional
        Repository in "owner/name" format (required if path is not a full URL)
    token : str, optional
        GitHub personal access token (PAT). If None, uses _github_token()
    pattern : str, default=r"\\.csv$"
        Regex pattern to filter files (case-insensitive)
    **kwargs
        Additional arguments passed to pd.read_csv()

    Returns
    -------
    Dict[str, pd.DataFrame]
        Dictionary mapping filenames (without .csv extension) to DataFrames

    Raises
    ------
    ValueError
        If no GitHub token found or path is invalid
    PermissionError
        If authentication fails or SSO authorization required
    FileNotFoundError
        If directory not found

    Examples
    --------
    >>> # Read all CSVs from a directory
    >>> data = read_github_csv_dir(
    ...     "inst/extdata",
    ...     repo="salmon-data-mobilization/metasalmon",
    ...     ref="main"
    ... )
    >>> print(data.keys())  # dict_keys(['column_dictionary', 'nuseds-fraser-coho-sample', ...])
    >>> print(data['column_dictionary'].head())
    """
    target = _resolve_github_path(path if path else "dummy", ref=ref, repo=repo)
    # Token optional, mirroring metasalmon: public repositories work
    # anonymously.
    token_val = token or _github_token()

    # Build API endpoint for directory contents
    api_url = f"https://api.github.com/repos/{target['repo']}/contents"
    if path and path.strip():
        # Remove leading slashes and handle blob URLs
        clean_path = path.strip().lstrip("/")
        # If it's a blob URL, extract just the path part
        if "/blob/" in clean_path:
            clean_path = target['path']
        api_url = f"{api_url}/{clean_path}"

    headers = {
        "User-Agent": _user_agent(),
        "Accept": "application/vnd.github.v3+json",
    }
    if token_val:
        headers["Authorization"] = f"token {token_val}"

    # Add ref parameter
    params = {"ref": target["ref"]}

    try:
        resp = requests.get(api_url, headers=headers, params=params, timeout=15)

        if resp.status_code == 401:
            raise PermissionError("GitHub authentication failed. Refresh your PAT and retry.")

        if resp.status_code == 403:
            if resp.headers.get("x-github-sso"):
                raise PermissionError(
                    "Access blocked by org SSO. Re-authorize your PAT for this org in GitHub settings."
                )
            raise PermissionError("Access to the repository was denied. Confirm your PAT has repo scope.")

        if resp.status_code == 404:
            raise FileNotFoundError(
                f"Directory '{path}' not found at ref '{target['ref']}' in {target['repo']}."
            )

        resp.raise_for_status()
        contents = resp.json()

    except requests.RequestException as exc:
        raise RuntimeError(f"Unable to list directory contents: {exc}") from exc

    # Handle single file response (API returns dict, not list)
    if isinstance(contents, dict) and contents.get("type") == "file":
        raise ValueError(
            f"Path '{path}' is a file, not a directory. Use read_github_csv() instead."
        )

    # Ensure contents is a list
    if not isinstance(contents, list):
        print(f"ℹ Directory '{path}' is empty or invalid.")
        return {}

    # Filter for CSV files
    csv_files = [
        item for item in contents
        if item.get("type") == "file" and re.search(pattern, item.get("name", ""), re.IGNORECASE)
    ]

    if not csv_files:
        print(f"ℹ No CSV files found in '{path}'.")
        return {}

    # Read each CSV file
    print(f"ℹ Reading {len(csv_files)} CSV file{'s' if len(csv_files) > 1 else ''}...")
    result = {}

    for item in csv_files:
        file_path = item["path"]
        # Use read_github_csv to handle authentication and retries
        df = read_github_csv(
            path=file_path,
            ref=target["ref"],
            repo=target["repo"],
            token=token_val,
            **kwargs
        )
        # Use filename without extension as key
        filename = re.sub(r"\.csv$", "", item["name"], flags=re.IGNORECASE)
        result[filename] = df

    return result


__all__ = [
    "github_raw_url",
    "ms_setup_github",
    "read_github_csv",
    "read_github_csv_dir"
]
