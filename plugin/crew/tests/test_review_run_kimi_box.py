"""The isolated copy a Kimi review round works in (CLDDEV-403).

`kimi_box.py` builds the copy and is tested in test_kimi_box.py. These cases
hold `review_run.py` to using it: where Kimi starts, what it is handed, what is
refused before a round is spent, and what happens to an answer from a run that
reached out. A fake `kimi`, throwaway repositories and made-up values only.
"""
import json
import os
import subprocess
import sys

import pytest
import yaml

import context  # noqa: F401  pylint: disable=unused-import
import crew_standards
import kimi_box
import review_kimi
import review_ledger
import review_prompt
import review_providers
import review_run
from kimi_fixtures import (KIMI_REVIEW, carry_knobs, fake_kimi_bin, kimi_home, npm_kimi_bin,
                           only_absolute, pass_knobs, plant)
from review_fixtures import bundle, git, init_repo

# Made up, and in no format any service issues.
MADE_UP = "password = zq81-made-up-value"


@pytest.fixture(name="repo")
def _repo(tmp_path):
    repo = init_repo(tmp_path / "r")
    (repo / ".gitignore").write_text("local-notes.txt\n", encoding="utf-8")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-qm", "ignore")
    (repo / "local-notes.txt").write_text("not for a reviewer\n", encoding="utf-8")
    (repo / "change.txt").write_text("change\n", encoding="utf-8")
    return repo


class Round:
    """One in-process Kimi round, and what the fake and the copy saw."""

    def __init__(self, repo, tmp_path, monkeypatch):
        self.repo, self.patch = repo, monkeypatch
        self.scratch, self.work = tmp_path / "scratch", tmp_path / "work"
        self.dump = tmp_path / "dump.jsonl"
        self.boxes = []
        pass_knobs(monkeypatch)
        monkeypatch.setattr(kimi_box, "VERIFIED", frozenset({("2.11.1", sys.platform)}))
        fakes = fake_kimi_bin(tmp_path / "bin")
        monkeypatch.setenv("PATH", str(fakes) + os.pathsep + os.environ.get("PATH", ""))
        monkeypatch.setenv("KIMI_CODE_HOME", str(kimi_home(tmp_path / "kimi-home")))
        monkeypatch.setenv("FAKE_KIMI_DUMP", str(self.dump))
        real = kimi_box.build

        def build(root, box, tools):
            self.boxes.append(box)
            return real(root, box, tools)

        monkeypatch.setattr(kimi_box, "build", build)

    def cut(self):
        """The bundle, with a prompt that lists its files as the real one does."""
        bundle(self.repo, self.scratch)
        manifest = json.loads((self.scratch / "manifest.json").read_text(encoding="utf-8"))
        manifest["manifest_path"] = str(self.scratch / "manifest.json")
        listed = "\n".join(review_prompt._bundle_block(manifest))  # pylint: disable=protected-access
        (self.scratch / "prompt.txt").write_text(
            f"Review {self.scratch.as_posix()}/diff.txt.\n{listed}\n", encoding="utf-8",
            newline="\n")
        return manifest

    def run(self, **knobs):
        for name, value in knobs.items():
            self.patch.setenv(name, value)
        if not (self.scratch / "prompt.txt").exists():
            self.cut()
        code = review_run.main(["--root", str(self.repo), "--ticket", "T1", "--scratch",
                                str(self.scratch), "--provider", "kimi", "--model", "k3",
                                "--work-dir", str(self.work)])
        path = self.work / "review.json"
        return code, json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    def calls(self):
        if not self.dump.exists():
            return []
        return [json.loads(line) for line in self.dump.read_text(encoding="utf-8").splitlines()]

    def rounds(self):
        return review_ledger.status(str(self.repo), "T1")["rounds"]


@pytest.fixture(name="lane")
def _lane(repo, tmp_path, monkeypatch):
    return Round(repo, tmp_path, monkeypatch)


def _names(text, folder):
    """True when `text` names `folder` in any spelling a path is written in."""
    return any(form in text for form in (str(folder), folder.as_posix(),
                                         json.dumps(str(folder))[1:-1]))


def test_the_round_runs_in_the_copy_and_nowhere_else(lane, repo):
    code, review = lane.run()
    call = lane.calls()[-1]
    front = yaml.safe_load(call["agent_file"].split("---\n")[1])

    assert (code, review["verdict"]) == (0, "CLEAN"), review["reasons"]
    assert os.path.realpath(call["cwd"]) == os.path.join(lane.boxes[0], kimi_box.TREE)
    assert {"seed.txt", "change.txt", kimi_box.LISTING, ".kimi-code/local.toml"} <= set(
        call["files"])
    assert "local-notes.txt" not in call["files"]
    assert call["env"][kimi_box.TRUST] == "1"
    assert front["tools"] == ["Read"]
    said = "\n".join(call["argv"]) + (call["prompt_file"] or "")
    assert [str(p) for p in (repo, lane.scratch) if _names(said, p)] == []


def test_the_bundle_is_read_beside_the_copy(lane):
    """The prompt lists the copied parts; a READ of a path as listed there is a
    READ of that part, and what is recorded names the scratch directory."""
    manifest = lane.cut()

    code, review = lane.run(FAKE_KIMI_LISTED="1")
    said = (lane.scratch / "out.txt").read_text(encoding="utf-8")

    assert (code, review["parts_missing"]) == (0, []), review["reasons"]
    assert review["parts_expected"] == [part["path"] for part in manifest["parts"]]
    assert "READ|" + manifest["parts"][0]["path"] in said
    assert not _names(said, type(lane.scratch)(lane.boxes[0]))


def test_the_copied_manifest_does_not_name_the_scratch_directory(lane, monkeypatch):
    seen = {}
    real = review_run.launch

    def launch(cmd, root, timeout, **kwargs):
        if "--add-dir" in cmd:
            beside = cmd[cmd.index("--add-dir") + 1]
            for folder, _dirs, names in os.walk(beside):
                for name in names:
                    with open(os.path.join(folder, name), encoding="utf-8") as fh:
                        seen[name] = fh.read()
        return real(cmd, root, timeout, **kwargs)

    monkeypatch.setattr(review_run, "launch", launch)
    manifest = lane.cut()
    lane.run()

    assert {"prompt.txt", "manifest.json", "diff.txt", manifest["parts"][0]["name"]} <= set(seen)
    assert not _names(seen["manifest.json"] + seen["prompt.txt"], lane.scratch)
    assert json.loads(seen["manifest.json"])["bundle_sha256"] == manifest["bundle_sha256"]
    assert seen["diff.txt"] == (lane.scratch / "diff.txt").read_text(encoding="utf-8")


def _real_prompt(lane):
    """The prompt `review_run.py --prepare` writes: `review_prompt`'s, in full."""
    manifest = lane.cut()
    contract = review_prompt.build(str(lane.repo), "T1", manifest, str(lane.scratch))
    text = review_prompt.prompt_text(str(lane.scratch), contract.encode("utf-8"),
                                     review_prompt.NO_LANDMINES)
    (lane.scratch / "prompt.txt").write_bytes(text)
    return text.decode("utf-8")


def test_the_prompt_crew_really_builds_is_sent(lane, repo):
    """With every plugin standard in it, whatever the change's language."""
    for name in ("a.py", "a.ps1", "a.sh"):
        (repo / name).write_text("x = 1\n", encoding="utf-8")
    text = _real_prompt(lane)
    sets = os.listdir(crew_standards.references_dir())

    code, review = lane.run()

    assert all(f"(references/{name})" in text for name in sets)
    assert (code, review["verdict"]) == (0, "CLEAN"), review
    assert "== Development standards checklist" in lane.calls()[-1]["prompt_file"]


def test_the_real_prompt_does_not_name_the_repository(lane, repo):
    assert "MISSING: no spec at .work/tickets/T1/spec.md" in _real_prompt(lane)
    assert not _names(_real_prompt(lane), repo)


@pytest.mark.parametrize("line", [
    "pass: yes.", "    Pass: yes.x", "    Pass: yes.#zq81", "    Pass: zq81yes.", "Password: yes.zq",
    "    Pass: yes. zq81", '    Pass: "yes.zq81"', "Pass: yes."])
def test_only_crews_own_answer_line_is_passed_over(lane, line):
    """The line as the checklist prints it, whole; anything near it is scanned."""
    _real_prompt(lane)
    near = kimi_box.secret_rule(line, ())
    with open(lane.scratch / "prompt.txt", "a", encoding="utf-8") as fh:
        fh.write(line + "\n")

    code, _review = lane.run()

    assert code == (2 if near else 0)


def test_crews_own_answer_line_is_passed_over_in_the_prompt_only(lane, capsys):
    (lane.repo / "change.txt").write_text("    Pass: yes.\n", encoding="utf-8")
    _real_prompt(lane)

    code, review = lane.run()

    assert (code, review, lane.calls()) == (2, None, [])
    assert "kimi probe: withheld" in capsys.readouterr().err


def _npm(lane, tmp_path, *before):
    """Kimi as npm installs it, with `before` ahead of it on PATH."""
    fakes, node = npm_kimi_bin(tmp_path / "npm", tmp_path / "node"), tmp_path / "node"
    lane.patch.setenv("PATH", os.pathsep.join([*before, str(fakes), str(node),
                                               os.environ["PATH"]]))
    return fakes


@pytest.mark.parametrize("before", [(), (".",), ("",)], ids=["plain", "dot", "empty"])
def test_a_program_the_repository_holds_is_not_run(lane, repo, tmp_path, before):
    """The copy is the working directory, and it holds the repository's files."""
    _npm(lane, tmp_path, *before)
    marker = tmp_path / "ran.txt"
    plant(repo, marker, "node", "git")

    code, review = lane.run()

    assert not marker.exists(), marker.read_text(encoding="utf-8")
    assert (code, review["verdict"]) == (0, "CLEAN"), review["reasons"]
    assert "node.cmd" in lane.calls()[-1]["files"]
    assert all(only_absolute(call) for call in lane.calls())


@pytest.mark.parametrize("before,names", [((), ("kimi", "node", "git")), ((".",), ("kimi", "node"))],
                         ids=["plain", "dot"])
def test_a_review_started_in_the_repository_runs_none_of_its_programs(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        lane, repo, tmp_path, before, names):
    fakes = _npm(lane, tmp_path, *before)
    marker = tmp_path / "ran.txt"
    plant(repo, marker, *names)
    lane.cut()
    env = {k: v for k, v in os.environ.items() if k.upper() != "NODEFAULTCURRENTDIRECTORYINEXEPATH"}
    carry_knobs(fakes, env)

    done = subprocess.run(
        [*KIMI_REVIEW, "--root", str(repo), "--ticket", "T1", "--scratch", str(lane.scratch),
         "--provider", "kimi", "--model", "k3", "--work-dir", str(lane.work)],
        cwd=repo, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
        timeout=300, check=False)

    assert not marker.exists(), marker.read_text(encoding="utf-8")
    assert done.returncode in ((0,) if sys.version_info >= (3, 12) else (0, 2)), done.stderr


@pytest.mark.parametrize("name,code", [("node", 0), ("kimi", 2)])
def test_a_repository_folder_on_path_is_not_searched(lane, repo, tmp_path, name, code):
    """The review is started elsewhere; only `--root` says which repository it is."""
    tools = repo / "tools"
    tools.mkdir()
    marker = tmp_path / "ran.txt"
    plant(tools, marker, name)
    _npm(lane, tmp_path, str(tools))

    assert lane.run()[0] == code
    assert not marker.exists(), marker.read_text(encoding="utf-8")


def _secret_in_the_prompt(lane):
    lane.cut()
    with open(lane.scratch / "prompt.txt", "a", encoding="utf-8") as fh:
        fh.write(MADE_UP + "\n")


def _secret_in_the_change(lane):
    (lane.repo / "change.txt").write_text(MADE_UP + "\n", encoding="utf-8")
    lane.cut()


def _secret_beside_the_change(lane):
    """In the changed file, far from the hunk: the diff alone does not show it."""
    lines = [MADE_UP, *(f"line {n}" for n in range(40))]
    (lane.repo / "seed.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    git(lane.repo, "add", "-A")
    git(lane.repo, "commit", "-qm", "long")
    (lane.repo / "seed.txt").write_text("\n".join(lines[:-1] + ["edited"]) + "\n",
                                        encoding="utf-8")
    lane.cut()
    assert "made-up" not in (lane.scratch / "diff.txt").read_text(encoding="utf-8")


def _secret_in_the_webtest_rows(lane):
    lane.cut()
    (lane.scratch / review_prompt.WEBTEST_FINDINGS_FILE).write_text(MADE_UP + "\n",
                                                                     encoding="utf-8")


def _denied_name(lane):
    (lane.repo / ".env.local").write_text("NAME=value\n", encoding="utf-8")
    lane.cut()


@pytest.mark.parametrize("arrange", [
    _secret_in_the_prompt, _secret_in_the_change, _secret_beside_the_change,
    _secret_in_the_webtest_rows, _denied_name])
def test_what_crew_does_not_send_stops_the_round_before_any_call(lane, capsys, arrange):
    arrange(lane)

    code, review = lane.run()
    err = capsys.readouterr().err

    # Exit 2 with "kimi probe:" is what walks on to the next provider.
    assert (code, review, lane.calls(), lane.rounds(), lane.boxes) == (2, None, [], [], []), err
    assert "kimi probe: withheld" in err and "no round spent" in err
    assert "zq81" not in err


def test_a_part_that_is_not_the_manifests_is_not_sent(lane, capsys):
    manifest = lane.cut()
    with open(manifest["parts"][0]["path"], "a", encoding="utf-8") as fh:
        fh.write("+more\n")

    code, review = lane.run()

    assert (code, review, lane.calls(), lane.rounds()) == (2, None, [], [])
    assert "kimi probe: withheld" in capsys.readouterr().err


def test_a_part_outside_the_scratch_directory_is_not_sent(lane, capsys, tmp_path):
    manifest = lane.cut()
    part = manifest["parts"][0]
    moved = tmp_path / "elsewhere.patch"
    os.replace(part["path"], moved)
    part["path"] = str(moved)
    (lane.scratch / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    code, review = lane.run()

    assert (code, review, lane.calls(), lane.rounds()) == (2, None, [], [])
    assert "kimi probe: withheld" in capsys.readouterr().err


def test_a_bundle_changed_after_the_probe_is_checked_again(lane, monkeypatch, capsys):
    lane.cut()
    real = review_run._probe_kimi  # pylint: disable=protected-access

    def probe(args, before):
        answer = real(args, before)
        with open(lane.scratch / "prompt.txt", "a", encoding="utf-8") as fh:
            fh.write(MADE_UP + "\n")
        return answer

    monkeypatch.setattr(review_run, "_probe_kimi", probe)

    code, review = lane.run()

    assert (code, review, len(lane.calls()), lane.rounds()) == (2, None, 1, [])
    assert "kimi probe: no-copy" in capsys.readouterr().err


def test_an_unverified_version_makes_no_call(lane, capsys):
    code, review = lane.run(FAKE_KIMI_VERSION="2.11.2")
    err = capsys.readouterr().err

    assert (code, review, lane.calls(), lane.rounds(), lane.boxes) == (2, None, [], [], []), err
    assert "kimi probe: unverified-version" in err and "2.11.2" in err


def test_a_refused_copy_spends_no_round(lane, monkeypatch, capsys):
    """There is no fallback to the repository: only the probe was called."""
    def refuse(_root, box, _tools):
        lane.boxes.append(box)
        raise kimi_box.Refused("the copy could not be made (made up)")

    monkeypatch.setattr(kimi_box, "build", refuse)

    code, review = lane.run()
    err = capsys.readouterr().err

    assert (code, review, len(lane.calls()), lane.rounds()) == (2, None, 1, []), err
    assert "kimi probe: no-copy" in err and "(made up)" in err
    assert not os.path.exists(lane.boxes[0])


@pytest.mark.parametrize("call", ["read-the-repository", "search"])
def test_an_answer_from_a_run_that_reached_out_is_not_used(lane, repo, call):
    asked = ["Read", {"path": str(repo / "local-notes.txt")}] if call != "search" else [
        "Grep", {"pattern": "x"}]

    code, review = lane.run(FAKE_KIMI_CALLS=json.dumps([asked]))

    assert (code, review["verdict"], review["failure_class"], review["refunded"]) == (
        3, "INCOMPLETE", "tree", False), review["reasons"]
    assert any(r.startswith("kimi: the run ") for r in review["reasons"]), review["reasons"]
    assert (lane.scratch / "out.txt").read_text(encoding="utf-8") == ""


def test_a_timed_out_round_is_still_the_tools_failure(lane, monkeypatch):
    """A stream cut off in mid-line is what a timeout leaves, not a run that
    reached out: refunded as before."""
    real, calls = review_run.launch, []

    def launch(*args, **kwargs):
        calls.append(1)
        done = real(*args, **kwargs)
        return (done[0].rstrip()[:-5], "", None, True) if len(calls) == 3 else done

    monkeypatch.setattr(review_run, "launch", launch)

    code, review = lane.run()

    assert (code, review["failure_class"], review["refunded"]) == (3, "tool", True), (
        review["reasons"])


@pytest.mark.parametrize("ends", ["clean", "escaped", "raises"])
def test_the_copy_is_removed_however_the_round_ends(lane, monkeypatch, ends):
    knobs = {"FAKE_KIMI_CALLS": '[["Grep", {}]]'} if ends == "escaped" else {}
    if ends == "raises":
        def finish(*_args, **_kwargs):
            raise RuntimeError("made up")

        monkeypatch.setattr(review_run, "finish", finish)
        with pytest.raises(RuntimeError):
            lane.run()
    else:
        lane.run(**knobs)

    assert len(lane.boxes) == 1 and not os.path.exists(lane.boxes[0])


def test_a_copy_that_cannot_be_removed_is_named(lane, monkeypatch, capsys):
    real = review_kimi.shutil.rmtree

    def rmtree(path, *args, **kwargs):
        if path in lane.boxes:
            raise PermissionError("held")
        return real(path, *args, **kwargs)

    monkeypatch.setattr(review_kimi.shutil, "rmtree", rmtree)
    monkeypatch.setattr(review_kimi, "REMOVE_WAIT_S", 0)

    code, _review = lane.run()
    err = capsys.readouterr().err
    monkeypatch.undo()
    review_kimi.shutil.rmtree(lane.boxes[0])

    assert code == 0 and "could not be removed" in err and lane.boxes[0] in err


@pytest.mark.parametrize("text,want", [
    ("{old}/diff.txt", "{new}/diff.txt"),
    ("see {old}.", "see {new}."),
    ("{old}-2/diff.txt", "{old}-2/diff.txt"),
    ("{old}2", "{old}2"),
])
def test_a_moved_path_is_the_whole_name(text, want):
    old, new = os.path.join(os.sep, "tmp", "a"), os.path.join(os.sep, "tmp", "b")

    for spell in (str, lambda p: p.replace("\\", "/"), lambda p: json.dumps(p)[1:-1]):
        got = review_kimi.moved(text.format(old=spell(old)), old, new)
        assert got == want.format(old=spell(old), new=spell(new))


def test_the_review_command_allows_reading_only(tmp_path):
    assert review_providers.KIMI_TOOLS == ("Read",)
    cmd = review_run.command_for("kimi", "EXE", "ROOT", "PROMPT", "M", "", str(tmp_path))
    text = (tmp_path / "kimi-reviewer.md").read_text(encoding="utf-8")

    assert "tools: [Read]\n" in text and kimi_box.LISTING in text
    assert "ROOT" not in cmd and cmd[-2:] == ["--add-dir", str(tmp_path)]
