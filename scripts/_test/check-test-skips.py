#!/usr/bin/env python3
"""Suite for scripts/check-test-skips.py (CLDDEV-331). Throwaway fixtures only.

The central case runs a real pytest file twice, once with a test deliberately
skipped, and requires the check to pass the first run and fail the second.

    python3 scripts/_test/check-test-skips.py
"""
import contextlib
import importlib.util
import io
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.sax.saxutils import quoteattr

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("check_test_skips", ROOT / "scripts/check-test-skips.py")
skips = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(skips)
RESULTS = []


def case(label, ok, detail=""):
    RESULTS.append(ok)
    print(f"  {'PASS' if ok else 'FAIL'}  {label}" + ("" if ok else f"\n        {detail}"))


def junit(folder, tests):
    """tests: {name: None (passed) | (kind, reason)}"""
    folder.mkdir(parents=True, exist_ok=True)
    body = ""
    for name, result in tests.items():
        inner = ""
        if result and result[0] == "failure":
            inner = "<failure/>"
        elif result:
            inner = f"<skipped type={quoteattr('pytest.' + result[0])} message={quoteattr(result[1])}/>"
        body += f'<testcase classname="pkg.test_a" name={quoteattr(name)} time="0.5">{inner}</testcase>'
    (folder / "junit.xml").write_text(f"<testsuites><testsuite>{body}</testsuite></testsuites>", encoding="utf-8")


def run(*argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = skips.main(list(map(str, argv)))
    return code, out.getvalue()


def artifacts(base, default, *, slow=None, wallclock=None):
    junit(base / "crew-windows-default-1", default)
    junit(base / "crew-windows-default-2", {"other": None})
    junit(base / "crew-windows-slow-1", slow or {"s": None})
    junit(base / "crew-windows-wallclock", wallclock or {"w": None})
    return base


def deliberate_skip(tmp, baseline):
    """A real pytest run, not a hand-written JUnit."""
    test = tmp / "test_real.py"
    for name, mark, want in (("runs", "", 0), ("skipped", "@pytest.mark.skip(reason='deliberate')\n", 1)):
        art = artifacts(tmp / f"real-{name}", {"known": ("skip", "posix")})
        test.write_text(f"import pytest\n\n{mark}def test_guard():\n    assert True\n", encoding="utf-8")
        subprocess.run([sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "--rootdir", tmp,
                        "--junitxml", art / "crew-windows-default-2/junit.xml", test],
                       check=True, capture_output=True, cwd=tmp, timeout=120)
        code, out = run("check", "--artifacts", art, "--baseline", baseline)
        ok = code == want and (("test_guard" in out and "deliberate" in out) == bool(want))
        case(f"a real pytest test that is {name} -> exit {want}", ok, out)


def main():
    with tempfile.TemporaryDirectory(prefix="crew-skips-") as folder:
        tmp = Path(folder)
        green = artifacts(tmp / "green", {"a": None, "known": ("skip", "posix")})
        junit(green / "crew-linux-3.12-combined-1", {"a": None, "known": None, "nt": ("skip", "Windows only")})
        junit(green / "crew-linux-3.13-combined-1", {"a": ("skip", "3.13"), "known": None})
        code, out = run("record", "--artifacts", green, "--run", "1", "--sha", "abc", "--folder", tmp / "base")
        baseline = tmp / "base/windows-skips.json"
        record = json.loads((tmp / "base/tests.json").read_text(encoding="utf-8"))
        windows = record["sets"]["windows default"]
        case("record writes both files", code == 0 and baseline.is_file(), out)
        case("record holds counts, outcomes and durations per platform",
             (windows["tests"], windows["passed"], windows["skipped"], windows["seconds"]) == (3, 2, 1, 1.5)
             and windows["files"]["pkg.test_a"]["tests"] == 3 and "linux-3.12 combined" in record["sets"], windows)

        linux = skips.read_baseline(tmp / "base/linux-skips.json", ("combined",))
        case("record lists the Linux skips of every Python version",
             linux == {"combined": {"pkg.test_a::nt", "pkg.test_a::a"}}, linux)

        def check(label, want, art, *needles, base=baseline):
            code, out = run("check", "--artifacts", art, "--baseline", base)
            case(label, code == want and all(n in out for n in needles), f"exit {code}: {out}")

        check("the recorded run passes", 0, green, "PASS")
        deliberate_skip(tmp, baseline)
        check("an old test newly skipped fails, with its reason", 1,
              artifacts(tmp / "n1", {"a": ("skip", "why not"), "known": ("skip", "posix")}), "pkg.test_a::a", "why not",
              "scripts/baselines/windows-skips.json")
        check("a new test that never ran fails", 1,
              artifacts(tmp / "n2", {"a": None, "known": ("skip", "posix"), "new": ("skip", "x")}), "::new")
        check("a test newly xfailed fails", 1,
              artifacts(tmp / "n3", {"a": ("xfail", "bug"), "known": ("skip", "posix")}), "xfailed")
        check("a new skip in the slow set fails", 1,
              artifacts(tmp / "n4", {"known": ("skip", "posix")}, slow={"s": ("skip", "x")}), "slow set")
        check("a new skip in the wallclock set fails", 1,
              artifacts(tmp / "n5", {"known": ("skip", "posix")}, wallclock={"w": ("skip", "x")}), "wallclock set")
        check("a listed test of one set does not excuse another set", 1,
              artifacts(tmp / "n6", {"known": ("skip", "posix")}, slow={"known": ("skip", "posix")}), "slow set")
        check("the same skip with a different reason passes", 0,
              artifacts(tmp / "n7", {"a": None, "known": ("skip", "tmp/123")}))
        check("a listed test that runs again is a notice, not a failure", 0,
              artifacts(tmp / "n8", {"a": None, "known": None}), "::notice::", "::known")
        many = artifacts(tmp / "n9", {f"t{i}": ("skip", "x") for i in range(skips.SHOWN + 7)})
        check("a long list is cut and says how much is left", 1, many, "and 7 more")
        code, out = run("check", "--artifacts",
                        artifacts(tmp / "n10", {"a": ("skip", "one\n::error::two")}), "--baseline", baseline)
        case("a reason cannot start a workflow command",
             code == 1 and not re.search(r"^::error::two", out, re.M) and "%0A" in out, out)

        split = artifacts(tmp / "split", {"a": None, "known": ("skip", "posix")})
        (split / "crew-windows-wallclock/junit.xml").unlink()
        (split / "crew-windows-wallclock").rmdir()
        check("a set with no artifact fails", 1, split, "wallclock")
        junit(split / "crew-windows-wallclock-1", {"w": None})
        junit(split / "crew-windows-wallclock-2", {"v": ("skip", "late")})
        check("a split wallclock set is read, every part of it", 1, split, "pkg.test_a::v")
        junit(split / "crew-windows-wallclock-2", {"v": None})
        check("a split wallclock set with nothing new passes", 0, split)
        junit(split / "crew-windows-wallclock-2", {})
        junit(split / "crew-windows-wallclock-1", {})
        check("a set with no tests fails", 1, split, "no test results")
        (split / "crew-windows-slow-1/junit.xml").write_text("<testsuites>", encoding="utf-8")
        check("an unreadable JUnit fails", 1, split, "cannot read")
        check("a missing artifact directory fails", 1, tmp / "absent", "no artifact directory")
        check("a missing baseline fails", 1, green, "cannot read the baseline", base=tmp / "absent.json")
        (tmp / "bad.json").write_text('{"sets": {"default": []}}', encoding="utf-8")
        check("a baseline without every set fails", 1, green, "cannot read the baseline", base=tmp / "bad.json")

        before = baseline.read_bytes()
        red = artifacts(tmp / "red", {"a": ("failure", "")})
        code, out = run("record", "--artifacts", red, "--run", "2", "--sha", "d", "--folder", tmp / "base")
        case("record refuses a red run and leaves the baseline alone",
             code == 1 and baseline.read_bytes() == before, out)

    shipped = skips.read_baseline(skips.SKIPS)
    case("the shipped baseline is readable and covers every set", all(shipped[n] for n in skips.WINDOWS_SETS))
    case("the shipped Linux baseline is readable and not empty",
         bool(skips.read_baseline(skips.LINUX_SKIPS, ("combined",))["combined"]))
    failed = RESULTS.count(False)
    print(f"\n{len(RESULTS) - failed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
