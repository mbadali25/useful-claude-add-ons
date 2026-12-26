#!/usr/bin/env python3
"""Suite for scripts/gate-venv.py (CLDDEV-235). Stdlib only; builds throwaway
fixtures, installs nothing and builds no venv.

Run: python3 scripts/_test/gate-venv.py
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = os.path.join(os.path.dirname(HERE), "gate-venv.py")


def load():
    spec = importlib.util.spec_from_file_location("gate_venv", TARGET)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def raises(exc, fn) -> bool:
    try:
        fn()
    except exc:
        return True
    return False


def write(path: str, text: str) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    return path


def workflows(tmp: str, **files) -> str:
    directory = os.path.join(tmp, ".github", "workflows")
    for name, body in files.items():
        write(os.path.join(directory, f"{name}.yml"), body)
    return directory


def fake_venv(gv, tmp: str, packages: dict, python: str = "3.12") -> str:
    """A venv-shaped directory; gv.capture answers for its interpreter."""
    venv = os.path.join(tmp, "venv")
    sub, ext = ("Scripts", ".exe") if os.name == "nt" else ("bin", "")
    for tool in ("python", "ruff"):
        write(os.path.join(venv, sub, tool + ext), "")
    rows = json.dumps([{"name": n, "version": v} for n, v in packages.items()])
    gv.capture = lambda argv: rows if "list" in argv else python + "\n"
    write(os.path.join(venv, gv.LOCK), json.dumps({"spec_sha256": spec_hash(gv, "gate")}))
    return venv


def spec_hash(gv, set_name: str) -> str:
    entry = {key: gv.SETS[set_name][key] for key in ("python", "requirements")}
    return hashlib.sha256(json.dumps(entry, sort_keys=True).encode()).hexdigest()


def good_packages(gv, **change) -> dict:
    out = {}
    for requirement in gv.SETS["gate"]["requirements"]:
        out[gv.split_requirement(requirement)[0]] = "1.0"
    out.update({"ruff": "0.16.9", "pylint": "4.1.5", "pytest": "8.4.2", "markdown": "3.11"})
    out.update(change)
    return out


def case_workflow_pins_reads_every_quoting(gv, tmp):
    directory = workflows(tmp, a=(
        "steps:\n"
        "  - run: python -m pip install --upgrade pip pyyaml 'pytest~=8.0'\n"
        "  - run: |\n"
        '      pip install "pytest~=8.0" pytest-xdist\n'
        "      # pip install 'ruff==9.9'\n"
        "      \"$RUNNER_TEMP/v/bin/python\" -m pip install 'ruff~=0.16.0' markdown && echo ok\n"
        "      pip install -r requirements.txt \\\n"
        "        'pylint~=4.0'\n"))
    write(os.path.join(tmp, "requirements.txt"), "")
    got = gv.workflow_pins(directory)
    for want in (("pytest", "~=8.0", "a.yml", 2), ("pytest", "~=8.0", "a.yml", 4),
                 ("ruff", "~=0.16.0", "a.yml", 6), ("markdown", "", "a.yml", 6),
                 ("pylint", "~=4.0", "a.yml", 7)):
        expect(want in got, f"missing {want} in {got}")
    names = {p[0] for p in got}
    expect("echo" not in names and "requirements-txt" not in names, f"non-packages: {names}")
    expect(not any(p[1] == "==9.9" for p in got), "a comment line was read")


def case_real_workflows_match_the_spec(gv, tmp):
    del tmp
    problems = gv.spec_drift()
    expect(problems == [], f"the spec and .github/workflows differ: {problems}")


def case_old_verify_gate_pins_fail(gv, tmp):
    """The lines verify-gate.yml:77 carried before CLDDEV-235."""
    directory = workflows(tmp, **{"verify-gate": (
        "run: |\n  python -m pip install 'pylint~=4.0' 'ruff==0.14.5' markdown\n")})
    text = "\n".join(gv.spec_drift(directory))
    expect("verify-gate.yml:2 installs ruff==0.14.5" in text, text)
    expect("verify-gate.yml:2 installs markdown (unpinned)" in text, text)


def case_spec_drift(gv, tmp):
    directory = workflows(tmp, a="pip install 'ruff~=0.16.0'\n", b="pip install 'ruff==0.14.5'\n")
    problems = gv.spec_drift(directory)
    expect(len(problems) == 2 and all("b.yml:1" in p for p in problems), str(problems))
    unknown = workflows(os.path.join(tmp, "u"), a="pip install 'mypy==1.0'\n")
    expect("no set lists" in gv.spec_drift(unknown)[0], "an unknown gate tool passed")
    one = workflows(os.path.join(tmp, "o"), a="pip install 'markdown==3.11'\n")
    expect(gv.spec_drift(one) == [], "a tool in one workflow only failed")
    none = workflows(os.path.join(tmp, "n"), a="echo nothing\n")
    expect(raises(gv.Unknown, lambda: gv.spec_drift(none)), "no pins at all read as ok")
    bad = workflows(os.path.join(tmp, "q"), a="pip install 'ruff\n")
    expect(raises(gv.Unknown, lambda: gv.spec_drift(bad)), "an unparseable line read as ok")


def case_satisfies(gv, tmp):
    del tmp
    for version, spec, want in (("0.17.6", "~=0.16.0", False), ("0.16.9", "~=0.16.0", True),
                                ("0.14.5", "~=0.16.0", False), ("4.1.5", "~=4.0", True),
                                ("5.0.0", "~=4.0", False), ("3.11", "==3.11", True),
                                ("3.11.1", "==3.11", False)):
        expect(gv.satisfies(version, spec) is want, f"{version} {spec} != {want}")
    expect(raises(gv.Unknown, lambda: gv.satisfies("0.16.0rc1", "~=0.16.0")), "rc compared")
    expect(raises(gv.Unknown, lambda: gv.satisfies("1.0", "!=2")), "unknown operator accepted")


def case_check_venv(gv, tmp):
    for label, change, python, want in (
            ("good", {}, "3.12", 0), ("ruff", {"ruff": "0.17.6"}, "3.12", 1),
            ("python", {}, "3.14", 1), ("rc", {"ruff": "0.16.0rc1"}, "3.12", 77)):
        venv = fake_venv(gv, os.path.join(tmp, label), good_packages(gv, **change), python)
        code, problems, _ = gv.check_venv(venv)
        expect(code == want, f"{label}: {code} {problems}")
    packages = good_packages(gv)
    del packages["markdown"]
    venv = fake_venv(gv, os.path.join(tmp, "absent"), packages)
    expect(gv.check_venv(venv)[0] == 1, "a missing package passed")
    expect(gv.check_venv(os.path.join(tmp, "nothing"))[0] == 77, "a missing venv was not 77")
    venv = fake_venv(gv, os.path.join(tmp, "junk"), {})
    gv.capture = lambda argv: "not json" if "list" in argv else "3.12\n"
    expect(gv.check_venv(venv)[0] == 77, "an unreadable pip list was not 77")


def case_location(gv, tmp):
    checkout, tree = os.path.join(tmp, "checkout"), os.path.join(tmp, "trees", "lane")
    gv.capture = lambda argv: f"worktree {tree}\nHEAD x\n"
    trees = gv.worktrees(checkout)
    for path in (checkout, os.path.join(checkout, "v"), os.path.join(tree, "v")):
        expect(raises(gv.Refused, lambda p=path: gv.refuse_location(p, trees)), f"accepted {path}")
    gv.refuse_location(os.path.join(tmp, "cache", "gate-py3.12"), trees)
    gv.refuse_location(tree + "-other", trees)
    root = os.path.join(tmp, "root")
    expect(gv.venv_dir("gate", {"CREW_GATE_VENV_ROOT": root}) == os.path.join(root, "gate-py3.12"),
           "CREW_GATE_VENV_ROOT ignored")
    real = load()
    real.refuse_location(real.venv_dir("gate", {}))


def case_run_uses_the_absolute_path(gv, tmp):
    venv = fake_venv(gv, tmp, good_packages(gv))
    calls = []
    gv.venv_dir = lambda *a, **k: venv
    gv.refuse_location = lambda *a, **k: None
    gv.execute = lambda argv: calls.append(argv) or 5
    expect(gv.main(["run", "ruff", "--", "check", "."]) == 5, "the tool's rc was lost")
    expect(calls == [[gv.tool_path(venv, "ruff"), "check", "."]], str(calls))
    expect(os.path.isabs(calls[0][0]), "not absolute")
    fake_venv(gv, tmp, good_packages(gv, ruff="0.17.6"))
    del calls[:]
    expect(gv.main(["run", "--fallback", "ruff", "--", "check"]) == 1 and not calls,
           "a drifted venv ran, or fell back")


def case_run_without_a_venv(gv, tmp):
    calls = []
    gv.venv_dir = lambda *a, **k: os.path.join(tmp, "absent")
    gv.refuse_location = lambda *a, **k: None
    gv.execute = lambda argv: calls.append(argv) or 0
    expect(gv.main(["run", "ruff", "--", "check"]) == 77 and not calls, "ran without --fallback")
    gv.capture = lambda argv: "ruff 0.17.6"
    gv.running_drift = lambda tool: ["ruff 0.17.6 does not satisfy ~=0.16.0"]
    expect(gv.main(["run", "--fallback", "ruff", "--", "check"]) == 77,
           "an unpinned clean run read as a pass")
    expect(calls == [[sys.executable, "-m", "ruff", "check"]], str(calls))
    expect(gv.main(["run", "--fallback", "python", "--", "x.py"]) == 77,
           "an unpinned clean python run read as a pass")
    gv.execute = lambda argv: calls.append(argv) or 1
    expect(gv.main(["run", "--fallback", "ruff", "--", "check"]) == 1, "findings were hidden")
    gv.running_drift = lambda tool: []
    gv.execute = lambda argv: calls.append(argv) or 0
    expect(gv.main(["run", "--fallback", "ruff", "--", "check"]) == 0,
           "an interpreter that matches the pins (CI) did not pass")

    def missing(argv):
        raise gv.Unknown("no module")
    gv.capture = missing
    del calls[:]
    expect(gv.main(["run", "--fallback", "ruff", "--", "check"]) == 77 and not calls,
           "a missing tool was not 77")


def case_running_drift(gv, tmp):
    del tmp
    good = {"ruff": "0.16.9", "pylint": "4.1.5"}
    gv.running_python = lambda: "3.12"
    gv.running_version = good.get
    expect(gv.running_drift("ruff") == [] and gv.running_drift("python") == [], "pinned drifted")
    gv.running_version = {"ruff": "0.14.5", "pylint": "4.1.5"}.get
    expect(gv.running_drift("ruff") and gv.running_drift("python"), "old ruff accepted")
    expect(gv.running_drift("pylint") == [], "pylint judged by ruff")
    gv.running_version = {}.get
    expect(gv.running_drift("ruff"), "a missing distribution accepted")
    gv.running_version = good.get
    gv.running_python = lambda: "3.14"
    expect(gv.running_drift("ruff"), "another python accepted")


def case_requirements_files_are_followed(gv, tmp):
    directory = os.path.join(tmp, ".github", "workflows")
    write(os.path.join(directory, "a.yml"),
          "pip install 'ruff~=0.16.0'\npip install -r req/dev.txt\n")
    write(os.path.join(tmp, "req", "dev.txt"), "# c\n-r base.txt\nsomething>=1  # why\n")
    write(os.path.join(tmp, "req", "base.txt"), "pytest==9.1.1\n")
    text = "\n".join(gv.spec_drift(directory))
    expect("installs pytest==9.1.1" in text, f"a requirements file was skipped: {text!r}")
    write(os.path.join(directory, "a.yml"), "pip install 'ruff~=0.16.0' -rgone.txt\n")
    expect(raises(gv.Unknown, lambda: gv.spec_drift(directory)), "an unreadable -r read as ok")


def case_other_installers_are_seen(gv, tmp):
    for label, body in (("uvtool", "uv tool install ruff==0.14.5\n"),
                        ("uvpip", "uv pip install 'ruff==0.14.5'\n"),
                        ("uvat", "uv tool install ruff@0.14.5\n"),
                        ("pipx", "pipx install 'ruff==0.14.5'\n"),
                        ("uvx", "uvx ruff@0.14.5 check .\n"),
                        ("action", "  - uses: astral-sh/ruff-action@v3\n")):
        directory = workflows(os.path.join(tmp, label), a=body)
        expect(any("installs ruff" in p for p in gv.spec_drift(directory)), f"{label} unseen")


def case_python_minor_matches_setup_python(gv, tmp):
    pins = "pip install 'ruff~=0.16.0'\n"
    for label, version, want in (
            ("same", 'python-version: "3.12"\n', 0),
            ("matrix", 'python-version: ["3.11", "3.12"]\n'
                       "python-version: ${{ matrix.python-version }}\n", 0),
            ("moved", 'python-version: "3.13"\n', 2)):
        directory = workflows(os.path.join(tmp, label), **{"pylint": pins + version,
                                                           "verify-gate": version})
        problems = [p for p in gv.spec_drift(directory) if "python" in p]
        expect(len(problems) == want, f"{label}: {problems}")
    directory = workflows(os.path.join(tmp, "none"), **{"verify-gate": pins})
    expect(any("python" in p for p in gv.spec_drift(directory)), "no python-version read as ok")
    for entry in gv.SETS.values():
        expect(os.path.isfile(os.path.join(gv.WORKFLOWS, entry["workflow"])), entry["workflow"])


def case_spec_hash_is_read(gv, tmp):
    venv = fake_venv(gv, tmp, good_packages(gv))
    expect(gv.check_venv(venv)[0] == 0, "a matching build record failed")
    write(os.path.join(venv, gv.LOCK), '{"spec_sha256": "0"}')
    expect(gv.check_venv(venv)[0] == 1, "a venv built from another spec passed")
    os.remove(os.path.join(venv, gv.LOCK))
    expect(gv.check_venv(venv)[0] == 77, "a venv with no build record passed")


def case_build_is_locked(gv, tmp):
    venv = os.path.join(tmp, "root", "gate-py3.12")
    gv.venv_dir = lambda *a, **k: venv
    gv.refuse_location = lambda *a, **k: None
    ran = []
    gv.find_python = lambda minor: ran.append(minor) or ["x"]
    gv.execute = lambda argv: ran.append(argv) or 1
    other = load()
    with other.build_lock(venv):
        expect(gv.main(["build"]) == 77 and not ran, f"built under another build's lock: {ran}")
    expect(gv.main(["build"]) == 77 and ran, "the lock was not released")


CASES = [value for name, value in sorted(globals().items()) if name.startswith("case_")]


def main() -> int:
    failed = 0
    for case in CASES:
        with tempfile.TemporaryDirectory() as tmp:
            try:
                case(load(), tmp)
                print(f"PASS {case.__name__}")
            except Exception as exc:  # pylint: disable=broad-exception-caught
                failed += 1
                print(f"FAIL {case.__name__}: {type(exc).__name__}: {exc}")
    print(f"gate-venv suite: {len(CASES) - failed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
