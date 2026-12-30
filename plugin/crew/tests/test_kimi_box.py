"""The isolated copy a Kimi crew role works in (`kimi_box`, CLDDEV-403), and
`crew_kimi_agent.run` with it.

Every repository, credential and `kimi` here is made up. The first part calls
`kimi_box` alone; the last runs the role against kimi_fixtures' fake `kimi`.
"""
import json
import os
import subprocess
import sys
import types

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_kimi_agent as cka
import kimi_box
import kimi_probe
from kimi_fixtures import fake_kimi_bin, kimi_home, pass_knobs
from review_fixtures import git, init_repo

MARK = "ZZMARKERZZ"
# Assembled, so that no scanner reads this file as holding a key.
KEY_TEXT = "-----BEGIN " + "RSA PRIVATE KEY-----\n" + MARK + "\n"
READ = ("Read",)


@pytest.fixture(autouse=True)
def _no_secret_named_variable(monkeypatch):
    """The developer's own secret-named variables are not this suite's input."""
    monkeypatch.setattr(kimi_box, "secret_values", lambda env=None: ())


@pytest.fixture(name="repo")
def _repo(tmp_path):
    return init_repo(tmp_path / "r")


@pytest.fixture(name="box")
def _box(tmp_path):
    path = tmp_path / "box"
    path.mkdir()
    return os.path.realpath(path)


def _put(repo, rel, text="plain\n", track=False):
    path = repo.joinpath(*rel.split("/"))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    if track:
        git(repo, "add", "-f", "--", rel)
    return path


def _build(repo, box):
    """{path: bytes} of the tree the box holds."""
    tree, _io = kimi_box.build(str(repo), box, READ)
    found = {}
    for folder, _dirs, names in os.walk(tree):
        for name in names:
            path = os.path.join(folder, name)
            with open(path, "rb") as fh:
                found[os.path.relpath(path, tree).replace(os.sep, "/")] = fh.read()
    return found


def _listing(files):
    return files[kimi_box.LISTING].decode("utf-8")


# --- what is copied -------------------------------------------------------------

def test_the_copy_holds_the_working_tree_content(repo, box):
    _put(repo, "seed.txt", "edited, not staged\n")
    _put(repo, "new/untracked.txt")
    _put(repo, "gone.txt", track=True).unlink()

    files = _build(repo, box)

    assert files["seed.txt"] == b"edited, not staged\n"
    assert "new/untracked.txt" in files
    assert "gone.txt" not in files and "gone.txt" not in _listing(files)


@pytest.mark.parametrize("name", [
    ".env.example", "app/.env.sample", "src/secrets.py", "docs/credentials.md", "with space.txt",
    "r\u00e9sum\u00e9.txt", "a[1].txt", "keyboard.py", "environment.ts"])
def test_an_ordinary_file_is_copied(repo, box, name):
    _put(repo, name)

    files = _build(repo, box)

    assert name in files and name in _listing(files)


@pytest.mark.parametrize("name", [
    ".env", "app/.env.local", "prod.env", "infra/prod.tfvars", "infra/x.auto.tfvars",
    "infra/x.tfvars.json", "terraform.tfstate", "terraform.tfstate.backup", ".npmrc", ".pypirc",
    ".netrc", "_netrc", ".envrc", ".git-credentials", "credentials", "credentials.json",
    "secrets.yaml", "my-secret-values.json", "appsettings.Production.json", "Web.config",
    "a.pem", "a.key", "a.p12", "a.pfx", "a.jks", "a.keystore", "a.ppk", "a.kdbx",
    "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519.old", ".aws/config", ".ssh/known_hosts",
    ".docker/config.json", "kubeconfig", "deep/.kube/config", ".ENV", "Infra/PROD.TFVARS"])
def test_a_denied_name_is_left_out_even_when_tracked(repo, box, name):
    _put(repo, name, MARK, track=True)

    files = _build(repo, box)

    assert name not in files
    assert MARK.encode() not in b"".join(files.values())
    assert f"{name} - a name crew does not send" in _listing(files)


def test_an_ignored_file_is_neither_copied_nor_named(repo, box):
    _put(repo, ".gitignore", "local/\n")
    _put(repo, "local/notes.txt", MARK)

    files = _build(repo, box)

    assert "local/notes.txt" not in _listing(files)
    assert MARK.encode() not in b"".join(files.values())


def test_secret_shaped_content_is_left_out_by_rule_name_only(repo, box):
    _put(repo, "notes.txt", KEY_TEXT, track=True)

    files = _build(repo, box)

    assert "notes.txt - content crew does not send (private-key)" in _listing(files)
    assert MARK.encode() not in b"".join(files.values())


def test_a_secret_named_variables_value_is_left_out(repo, box, monkeypatch):
    monkeypatch.setattr(kimi_box, "secret_values", lambda env=None: (("X_TOKEN", MARK),))
    _put(repo, "notes.txt", f"it is {MARK}\n")

    files = _build(repo, box)

    assert "notes.txt - content crew does not send (env:X_TOKEN)" in _listing(files)
    assert MARK.encode() not in b"".join(files.values())


def test_text_too_long_to_scan_and_binary_files_are_left_out(repo, box):
    _put(repo, "long.txt", "a" * 5000)
    (repo / "blob.bin").write_bytes(b"x\0y")
    (repo / "late.bin").write_bytes(b"x" * 9000 + b" \0")

    listing = _listing(_build(repo, box))

    assert f"long.txt - content crew does not send ({kimi_box.LONG_RUN})" in listing
    assert "blob.bin - a binary file" in listing and "late.bin - a binary file" in listing


def test_only_crews_own_kimi_project_files_are_in_the_copy(repo, box):
    for name in (".mcp.json", ".kimi-code/local.toml", ".agents/a.md", "sub/AGENTS.md"):
        _put(repo, name, MARK, track=True)

    files = _build(repo, box)

    assert MARK.encode() not in b"".join(files.values())
    assert {n for n in files if n.startswith(".kimi-code/")} == {
        ".kimi-code/local.toml", ".kimi-code/files.txt"}
    assert not {".mcp.json", ".agents/a.md", "sub/AGENTS.md"} & set(files)


def test_a_link_is_never_followed(repo, box, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "f.txt").write_text(MARK, encoding="utf-8")
    try:
        os.symlink(outside / "f.txt", repo / "file-link.txt")
        os.symlink(outside, repo / "dir-link", target_is_directory=True)
    except OSError:
        pytest.skip("this account may not make symbolic links")

    files = _build(repo, box)

    assert MARK.encode() not in b"".join(files.values())
    assert "file-link.txt - a link" in _listing(files)


def test_a_file_reached_through_a_linked_directory_is_left_out(repo, box, tmp_path):
    """Git still lists a tracked file whose directory was replaced by a link
    (a junction on Windows, which needs no privilege)."""
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "f.txt").write_text(MARK, encoding="utf-8")
    _put(repo, "d/f.txt", track=True).unlink()
    (repo / "d").rmdir()
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(repo / "d"), str(outside)],
                       check=True, capture_output=True)
    else:
        os.symlink(outside, repo / "d", target_is_directory=True)

    files = _build(repo, box)

    assert MARK.encode() not in b"".join(files.values())
    assert "d/f.txt - a link" in _listing(files)


def test_a_submodule_is_left_out(repo, box):
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True,
                          capture_output=True, text=True).stdout.strip()
    git(repo, "update-index", "--add", "--cacheinfo", f"160000,{head},sub")
    _put(repo, "sub/inner.txt", MARK)

    files = _build(repo, box)

    assert MARK.encode() not in b"".join(files.values())
    assert "sub - not a regular file" in _listing(files)


# --- the rule -------------------------------------------------------------------

def test_the_rule_denies_reads_outside_the_box(repo, box):
    rules = _build(repo, box)[".kimi-code/local.toml"].decode("utf-8")
    at = box.replace("\\", "/")

    assert (f"[[permission.rules]]\ndecision = \"deny\"\n"
            f"pattern = 'Read(!{{{at}/**,{at}/**/.*,{at}/**/.*/**}})'\n") in rules
    for tool in ("Bash", "Write", "Edit", "Grep", "Glob", "FetchURL"):
        assert f"pattern = '{tool}'\n" in rules


@pytest.mark.parametrize("char", list("*?[]{}()!,'\n"))
def test_a_box_path_the_rule_could_not_name_is_refused(char, tmp_path):
    with pytest.raises(kimi_box.Refused):
        kimi_box.rules_text(str(tmp_path) + char + "x", READ)


# --- refusals ---------------------------------------------------------------------

def _refused(repo, box):
    with pytest.raises(kimi_box.Refused) as caught:
        kimi_box.build(str(repo), box, READ)
    return str(caught.value)


def test_a_git_failure_is_refused(tmp_path, box):
    (tmp_path / "plain").mkdir()

    assert "git ls-files exited" in _refused(tmp_path / "plain", box)


def test_git_missing_is_refused(repo, box, monkeypatch):
    monkeypatch.setattr(kimi_box.review_checks, "resolve_executable", lambda _name: None)

    assert "git is not on PATH" in _refused(repo, box)


def test_over_either_cap_is_refused(repo, box, tmp_path, monkeypatch):
    _put(repo, "big.txt", "word " * 100)
    monkeypatch.setattr(kimi_box, "MAX_BYTES", 100)
    assert "byte cap" in _refused(repo, box)

    monkeypatch.undo()
    monkeypatch.setattr(kimi_box, "MAX_FILES", 1)
    other = tmp_path / "box2"
    other.mkdir()
    assert "over the 1 cap" in _refused(repo, os.path.realpath(other))


def test_an_unreadable_file_is_refused(repo, box, monkeypatch):
    def fail(*_args):
        raise PermissionError("no")
    monkeypatch.setattr(kimi_box._Copy, "_read", fail)  # pylint: disable=protected-access

    assert "could not be made (PermissionError)" in _refused(repo, box)


def test_an_unwritable_rule_is_refused(repo, box, monkeypatch):
    real = kimi_box._write  # pylint: disable=protected-access

    def fail(path, text):
        if path.endswith(kimi_box.RULES):
            raise OSError("full")
        real(path, text)
    monkeypatch.setattr(kimi_box, "_write", fail)

    assert "could not be made (OSError)" in _refused(repo, box)


def test_a_box_inside_a_repository_is_refused(repo):
    inside = repo / "tmp"
    inside.mkdir()

    assert "cannot hold the copy" in _refused(repo, os.path.realpath(inside))


# --- the version ------------------------------------------------------------------

@pytest.mark.parametrize("answer, fine", [
    (("2.11.1\n", "", 0, False), True), (("2.11.2\n", "", 0, False), False),
    (("", "", 0, False), False), (("2.11.1 beta", "", 0, False), False),
    (("2.11.1\n", "", 1, False), False), (("2.11.1\n", "", 0, True), False)])
def test_only_a_verified_version_is_used(monkeypatch, tmp_path, answer, fine):
    monkeypatch.setattr(kimi_box, "VERIFIED", frozenset({("2.11.1", sys.platform)}))

    why = kimi_box.version_problem("kimi", lambda *_a: answer, str(tmp_path))

    assert (why is None) is fine


def test_a_version_verified_elsewhere_or_that_cannot_run_is_not_used(monkeypatch, tmp_path):
    monkeypatch.setattr(kimi_box, "VERIFIED", frozenset({("2.11.1", "another-os")}))
    assert kimi_box.version_problem("kimi", lambda *_a: ("2.11.1", "", 0, False), str(tmp_path))

    def fail(*_args):
        raise OSError("no")
    assert "OSError" in kimi_box.version_problem("kimi", fail, str(tmp_path))


# --- the prompt check and the audit -------------------------------------------------

def test_withheld_names_the_rule_and_never_the_value():
    assert kimi_box.withheld("Where is the seed read?", ["src/a.py"], ()) is None
    assert ".env" in kimi_box.withheld("x", ["app/.env"], ())
    for text, values in ((KEY_TEXT, ()), (f"see {MARK}", (("X_TOKEN", MARK),))):
        why = kimi_box.withheld(text, [], values)
        assert why and MARK not in why


def _stream(*calls):
    return json.dumps({"role": "assistant", "content": None, "tool_calls": [
        {"function": {"name": n, "arguments": a}} for n, a in calls]}) + "\n"


def test_the_audit_passes_reads_inside_the_box(box):
    tree = os.path.join(box, "tree")
    inside = json.dumps({"path": os.path.join(box, "io", "prompt.txt")})

    assert kimi_box.audit(_stream(("Read", '{"path": "a/b.txt"}'), ("Read", inside)),
                          tree, box, READ) is None


@pytest.mark.parametrize("name, arguments", [
    ("Read", '{"path": "../../x"}'), ("Read", '{"path": "~/x"}'), ("Read", '{"path": "/x"}'),
    ("Read", "{}"), ("Read", "not json"), ("Read", '{"path": 1}'), ("Grep", '{"path": "a"}'),
    ("Bash", "{}")])
def test_the_audit_reports_anything_else(box, name, arguments):
    assert kimi_box.audit(_stream((name, arguments)), os.path.join(box, "tree"), box, READ)


@pytest.mark.parametrize("text", ["not json\n", '{"tool_calls": [{}]}\n', '{"tool_calls": 3}\n'])
def test_the_audit_does_not_pass_a_stream_it_cannot_read(box, text):
    assert "could not be read" in kimi_box.audit(text, os.path.join(box, "tree"), box, READ)


# --- the environment ----------------------------------------------------------------

def test_a_child_is_given_named_variables_only():
    given = {"Path": "p", "KIMI_CODE_HOME": "h", "HTTPS_PROXY": "http://proxy:1",
             "http_proxy": f"http://u:{MARK}@proxy:1", "X_TOKEN": MARK, "NODE_OPTIONS": "x",
             "LC_ALL": "C"}

    assert kimi_probe.kimi_env(given) == {
        "Path": "p", "KIMI_CODE_HOME": "h", "HTTPS_PROXY": "http://proxy:1", "LC_ALL": "C",
        "KIMI_CODE_NO_AUTO_UPDATE": "1"}


# --- the role, end to end against the fake -------------------------------------------

@pytest.fixture(name="role")
def _role(repo, tmp_path, monkeypatch, capsys):
    """Run a role; returns (exit code, stdout, the review launch or None)."""
    fakes = fake_kimi_bin(tmp_path / "bin")
    dump = tmp_path / "calls.jsonl"
    monkeypatch.setenv("PATH", str(fakes) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("KIMI_CODE_HOME", str(kimi_home(tmp_path / "home")))
    monkeypatch.setenv("FAKE_KIMI_DUMP", str(dump))
    monkeypatch.setenv("X_TOKEN", MARK + "-variable")
    pass_knobs(monkeypatch)
    monkeypatch.setattr(kimi_box, "VERIFIED", frozenset({("2.11.1", sys.platform)}))
    monkeypatch.setattr(cka, "SETTLE_S", 0)
    (repo / ".crew").mkdir()
    (repo / ".crew" / "config.json").write_text(json.dumps(
        {"dev": {"roles": {r: {"provider": "kimi", "model": "k3"}
                           for r in ("explorer", "security")}}}), encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "config")

    def run(task="Where is the seed read?", name="explorer", **more):
        args = types.SimpleNamespace(**{
            "role": name, "root": str(repo), "timeout": 60, "diff_base": None,
            "authors": ["claude"], "agents_dir": os.path.join(context._ROOT, "agents"),  # pylint: disable=protected-access
            **more})
        code = cka.run(args, task)
        said = capsys.readouterr()
        assert MARK not in said.out + said.err
        calls = [json.loads(line) for line in dump.read_text(encoding="utf-8").splitlines()] \
            if dump.exists() else []
        assert MARK not in json.dumps(calls)
        launched = [c for c in calls if kimi_probe.PROBE_PROMPT not in c["argv"]]
        return code, said.out, launched[0] if launched else None
    return run


def test_the_role_runs_in_the_copy_and_nowhere_else(repo, role):
    _put(repo, ".env", MARK)

    code, out, call = role()

    assert code == 0 and "KIMI UNAVAILABLE" not in out
    assert str(repo) not in json.dumps([call["cwd"], call["argv"]])
    assert "seed.txt" in call["files"] and ".env" not in call["files"]
    assert "Read(!{" in call["files"][".kimi-code/local.toml"]
    assert "X_TOKEN" not in call["names"] and kimi_box.TRUST in call["names"]


@pytest.mark.parametrize("calls", [[["Read", {"path": "/x/y"}]], [["Grep", {}]]])
def test_an_answer_from_a_run_that_reached_out_is_not_relayed(role, monkeypatch, calls):
    monkeypatch.setenv("FAKE_KIMI_CALLS", json.dumps(calls))

    code, out, _call = role()

    assert code == 3 and "KIMI UNAVAILABLE: escaped" in out


def test_a_secret_in_the_task_or_the_diff_launches_nothing(repo, role):
    code, out, call = role(task=KEY_TEXT)
    assert (code, call) == (3, None) and "KIMI UNAVAILABLE: withheld" in out

    _put(repo, "prod.tfvars", "x = 1\n", track=True)
    code, out, call = role(name="security", diff_base="HEAD")
    assert (code, call) == (3, None) and "KIMI UNAVAILABLE: withheld" in out


def test_an_unverified_version_launches_nothing(role, monkeypatch):
    monkeypatch.setenv("FAKE_KIMI_VERSION", "9.9.9")

    code, out, call = role()

    assert (code, call) == (3, None) and "KIMI UNAVAILABLE: unverified-version" in out


def test_a_copy_that_cannot_be_made_launches_nothing(role, monkeypatch):
    monkeypatch.setattr(kimi_box, "MAX_BYTES", 1)

    code, out, call = role()

    assert (code, call) == (3, None) and "KIMI UNAVAILABLE: failed" in out
