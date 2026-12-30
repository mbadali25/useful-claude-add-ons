"""Which programs a provider run may start (`review_launch`, CLDDEV-403).

`settle` alone, and `review_run.launch` asking it. The runs with a fake `kimi`
are in test_review_run_kimi_box.py and test_kimi_box.py.
"""
import os
import subprocess
import sys

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import review_launch
import review_run
from kimi_fixtures import npm_kimi_bin, plant

EXT = ".cmd" if os.name == "nt" else ""
WINDOWS = pytest.mark.skipif(os.name != "nt", reason="a batch launcher runs on Windows only")


@pytest.fixture(name="place")
def _place(tmp_path, monkeypatch):
    """A repository this process stands in, and Kimi and git installed elsewhere."""
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    (repo / "sub").mkdir()
    npm_kimi_bin(tmp_path / "npm", tmp_path / "node")
    plant(tmp_path / "node", tmp_path / "ran.txt", "git")
    monkeypatch.chdir(repo / "sub")
    monkeypatch.setenv("PATH", os.pathsep.join([str(tmp_path / "npm"), str(tmp_path / "node")]))
    return tmp_path


def _path(env):
    return next(v for k, v in env.items() if k.upper() == "PATH").split(os.pathsep)


def _kimi(folder):
    return [str(folder / f"kimi{EXT}"), "-p", "x"]


def test_an_installed_kimi_may_start(place):
    env, why = review_launch.settle(_kimi(place / "npm"))

    assert why is None and _path(env) == [str(place / "npm"), str(place / "node")]


@pytest.mark.parametrize("program", ["kimi", "codex"])
def test_no_provider_is_given_a_relative_path_entry(place, monkeypatch, program):
    monkeypatch.setenv("PATH", os.pathsep.join([".", "", "bin", os.environ["PATH"], ""]))

    env, why = review_launch.settle([str(place / "npm" / f"{program}{EXT}")])

    assert why is None and _path(env) == [str(place / "npm"), str(place / "node")]


@WINDOWS
@pytest.mark.parametrize("program", ["kimi", "codex"])
def test_no_provider_looks_in_its_working_directory(place, program):
    env, why = review_launch.settle([str(place / "npm" / f"{program}.cmd")],
                                    {"PATH": os.environ["PATH"]})

    assert why is None and env[review_launch.NO_CWD] == "1"


@pytest.mark.parametrize("spot", ["repo", "repo/sub", "repo/tools"])
def test_a_kimi_the_repository_holds_does_not_start(place, monkeypatch, spot):
    folder = place.joinpath(*spot.split("/"))
    folder.mkdir(exist_ok=True)
    plant(folder, place / "ran.txt", "kimi")
    for value in (os.environ["PATH"], str(folder) + os.pathsep + os.environ["PATH"]):
        monkeypatch.setenv("PATH", value)
        assert review_launch.settle(_kimi(folder))[0] is None


@WINDOWS
def test_the_repository_is_known_by_any_spelling(place, monkeypatch):
    """The `\\\\?\\` form names the same folder, on either side of the comparison."""
    tools, long = place / "repo" / "tools", "\\\\?\\"
    tools.mkdir()
    plant(tools, place / "ran.txt", "kimi", "node")
    spelled = long + str(tools)
    monkeypatch.setenv("PATH", spelled + os.pathsep + os.environ["PATH"])

    env, why = review_launch.settle(_kimi(place / "npm"))
    assert why is None and _path(env) == [str(place / "npm"), str(place / "node")]
    assert review_launch.settle([os.path.join(spelled, "kimi.cmd"), "-p", "x"])[0] is None

    monkeypatch.chdir(place)
    monkeypatch.setenv("PATH", str(tools) + os.pathsep + os.environ["PATH"])
    env, why = review_launch.settle(_kimi(place / "npm"), None, long + str(place / "repo"))
    assert why is None and _path(env) == [str(place / "npm"), str(place / "node")]


def test_a_folder_that_is_not_there_is_not_kept(place, monkeypatch):
    """Whether it is the repository's cannot be told, and nothing is in it."""
    monkeypatch.setenv("PATH", str(place / "gone") + os.pathsep + os.environ["PATH"])

    env, why = review_launch.settle(_kimi(place / "npm"))

    assert why is None and _path(env) == [str(place / "npm"), str(place / "node")]


def test_a_kimi_named_by_a_relative_path_does_not_start(place):
    plant(place / "repo" / "sub", place / "ran.txt", "kimi")

    assert review_launch.settle([os.path.join(".", f"kimi{EXT}")])[0] is None


def test_the_repository_named_by_the_caller_counts_too(place):
    env, why = review_launch.settle(_kimi(place / "npm"), None, str(place / "npm"))

    assert env is None and "outside the repository" in why


def test_a_git_the_repository_holds_stops_kimi(place, monkeypatch):
    plant(place / "repo" / "sub", place / "ran.txt", "git")
    monkeypatch.setattr(review_launch.shutil, "which", lambda _n: os.path.join(".", f"git{EXT}"))

    env, why = review_launch.settle(_kimi(place / "npm"))

    assert env is None and why.startswith("git ")


@WINDOWS
@pytest.mark.parametrize("extra", [(), ("repo",)], ids=["absent", "in the repository"])
def test_a_launcher_whose_node_cannot_be_found_does_not_start(place, monkeypatch, extra):
    plant(place / "repo", place / "ran.txt", "node")
    (place / "node" / "node.cmd").unlink()
    monkeypatch.setenv("PATH", os.pathsep.join([*(str(place / name) for name in extra),
                                                os.environ["PATH"]]))

    env, why = review_launch.settle(_kimi(place / "npm"))
    assert env is None and why.startswith("node ")

    (place / "npm" / "node.exe").write_bytes(b"")  # beside the launcher, as npm looks first
    assert review_launch.settle(_kimi(place / "npm"))[1] is None


@pytest.mark.parametrize("env", [{}, {"PATH": ""}])
def test_kimi_without_a_path_does_not_start(place, env):
    assert review_launch.settle(_kimi(place / "npm"), env)[0] is None


@WINDOWS
def test_a_launcher_that_cannot_be_read_does_not_start(place):
    (place / "npm" / "kimi.cmd").unlink()

    env, why = review_launch.settle(_kimi(place / "npm"))

    assert env is None and "could not be told" in why


def test_launch_starts_nothing_that_was_refused(place, monkeypatch):
    folder = place / "repo" / "sub"
    plant(folder, place / "ran.txt", "kimi")
    monkeypatch.setattr(review_run, "_reviewer_job", lambda: pytest.fail("went on"))
    started = []

    out, err, code, timed_out = review_run.launch(_kimi(folder), str(place), 60, started=started)

    assert (out, code, timed_out, started) == ("", None, False, [])
    assert err.startswith("could not start ") and not (place / "ran.txt").exists()


@WINDOWS
def test_this_process_does_not_look_in_its_working_directory(place):
    """Importing review_run is what a crew role on Kimi does too."""
    if sys.version_info < (3, 12):
        pytest.skip("shutil.which always looks there before Python 3.12")
    plant(place / "repo", place / "ran.txt", "zz-crew-made-up")
    env = {k: v for k, v in os.environ.items() if k.upper() != review_launch.NO_CWD.upper()}

    done = subprocess.run(
        [sys.executable, "-c", "import shutil, sys; sys.path.insert(0, sys.argv[1]); "
         "import crew_kimi_agent; print(shutil.which('zz-crew-made-up'))",
         os.path.dirname(review_run.__file__)],
        cwd=place / "repo", env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
        timeout=120, check=False)

    assert done.stdout.strip() == "None", done.stderr
