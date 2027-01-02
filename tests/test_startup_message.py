"""The reminder that ``import metasalmonpy`` writes, each case in a new process.

metasalmon shows the same two lines on ``library(metasalmon)`` (PARITY.md row
77). A new process for each case, because the message is written once, when the
package is first imported, and this suite's conftest has already imported it.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import metasalmonpy

ROOT = Path(__file__).resolve().parents[1]

# Import this checkout by file location, as tests/conftest.py does, so the
# child never finds some other installed copy.
LOAD = r'''
import importlib.util, pathlib, sys
package = pathlib.Path(sys.argv[1])
spec = importlib.util.spec_from_file_location(
    "metasalmonpy", package / "__init__.py", submodule_search_locations=[str(package)])
ms = importlib.util.module_from_spec(spec)
sys.modules["metasalmonpy"] = ms
'''
IMPORT = LOAD + "spec.loader.exec_module(ms)\n"

MESSAGE = (
    f"metasalmonpy {metasalmonpy.__version__}\n"
    "This package changes often. Run metasalmonpy.check_for_updates() "
    "to see if there is a newer release.\n"
)


def run(script, *flags, quiet=None):
    env = {k: v for k, v in os.environ.items() if k != "METASALMONPY_QUIET"}
    if quiet is not None:
        env["METASALMONPY_QUIET"] = quiet
    return subprocess.run(
        [sys.executable, *flags, "-c", script, str(ROOT)],
        capture_output=True, text=True, timeout=120, env=env,
    )


def test_import_writes_the_reminder_to_stderr_and_nothing_to_stdout():
    result = run(IMPORT)
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""
    assert result.stderr == MESSAGE


@pytest.mark.parametrize("value", ["1", "true"])
def test_the_variable_hides_the_reminder(value):
    result = run(IMPORT, quiet=value)
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""
    assert result.stderr == ""


@pytest.mark.parametrize("value", ["", "0"])
def test_an_empty_or_zero_variable_does_not_hide_it(value):
    assert run(IMPORT, quiet=value).stderr == MESSAGE


def test_import_makes_no_network_request_even_one_whose_error_is_caught():
    # Each route records the attempt before it raises, so a request inside a
    # try/except in the package is still seen.
    script = LOAD + r'''
import json, socket, urllib.request
import requests
seen = []
def block(name):
    def blocked(*args, **kwargs):
        seen.append(name)
        raise OSError("no network in this test")
    return blocked
socket.socket.connect = block("socket.connect")
socket.socket.connect_ex = block("socket.connect_ex")
socket.create_connection = block("socket.create_connection")
socket.getaddrinfo = block("socket.getaddrinfo")
urllib.request.urlopen = block("urllib.request.urlopen")
requests.get = block("requests.get")
requests.Session.request = block("requests.Session.request")
spec.loader.exec_module(ms)
print(json.dumps(seen))
'''
    result = run(script)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == []
    assert result.stderr == MESSAGE


def test_the_reminder_is_not_a_warning():
    result = run(IMPORT, "-W", "error")
    assert result.returncode == 0, result.stderr
    assert result.stderr == MESSAGE


@pytest.mark.parametrize("stream", ["None", "closed", "broken"])
def test_import_succeeds_where_stderr_cannot_be_written(stream):
    setup = {
        "None": "sys.stderr = None",
        "closed": "import io; sys.stderr = io.StringIO(); sys.stderr.close()",
        "broken": (
            "class Broken:\n"
            "    def write(self, text):\n"
            "        raise OSError('stream is gone')\n"
            "    def flush(self):\n"
            "        pass\n"
            "sys.stderr = Broken()"
        ),
    }[stream]
    script = LOAD + setup + "\nspec.loader.exec_module(ms)\nprint(ms.__version__)\n"
    result = run(script)
    assert result.returncode == 0
    assert result.stdout == metasalmonpy.__version__ + "\n"


@pytest.mark.parametrize("method", ["spawn", "forkserver"])
def test_a_pool_of_worker_processes_gives_one_copy(method, tmp_path):
    # A file, not -c, so each worker runs the top of the script again and
    # imports the package, as the workers of a user's script do.
    script = tmp_path / "pool_script.py"
    script.write_text(
        # The path is in the script, because the forkserver has no arguments.
        IMPORT.replace("sys.argv[1]", repr(str(ROOT)))
        + "import multiprocessing\n"
        + "if __name__ == '__main__':\n"
        + f"    with multiprocessing.get_context({method!r}).Pool(4) as pool:\n"
        + "        print(sum(pool.map(abs, range(8))))\n",
        encoding="utf-8",
    )
    env = {k: v for k, v in os.environ.items() if k != "METASALMONPY_QUIET"}
    result = subprocess.run(
        [sys.executable, str(script)],
        capture_output=True, text=True, timeout=300, env=env,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == "28\n"
    assert result.stderr == MESSAGE
