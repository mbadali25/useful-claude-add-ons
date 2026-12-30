"""The isolated copy a Kimi crew role works in (`kimi_box`, CLDDEV-403), and
`crew_kimi_agent.run` with it.

Every repository, credential and `kimi` here is made up. The first part calls
`kimi_box` alone; the last runs the role against kimi_fixtures' fake `kimi`.
"""
import json
import os
import shutil
import subprocess
import sys
import types

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_kimi_agent as cka
import crew_never
import kimi_box
import kimi_probe
from kimi_fixtures import (fake_kimi_bin, kimi_home, npm_kimi_bin, only_absolute, pass_knobs,
                           plant)
from review_fixtures import git, init_repo

MARK = "ZZMARKERZZ"
# Assembled, so that no scanner reads this file as holding a key.
KEY_TEXT = "-----BEGIN " + "RSA PRIVATE KEY-----\n" + MARK + "\n"
READ = ("Read",)
WHICH = shutil.which
REAL_SECRET_VALUES = kimi_box.secret_values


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
    "r\u00e9sum\u00e9.txt", "a[1].txt", "keyboard.py", "environment.ts", "env.d.ts",
    "tokens.css", "notes.txt.bak", "a~b.txt", "release-1.2"])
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
    ".docker/config.json", "kubeconfig", "deep/.kube/config", ".ENV", "Infra/PROD.TFVARS",
    ".env~", "env.local", "prod.env.bak", "prod.tfvars.bak", "prod.tfvars~", "prod.tfvars.bak.2",
    ".prod.tfvars.swp", "#a.key#", "a.key.old~", ".npmrc.bak", "server.key.bak", ".secrets",
    "secrets", "secrets/db.txt", "secret.txt", "passwords.txt", ".vault_pass", ".vault-token",
    ".my.cnf", ".dockercfg", ".terraformrc", "terraform.rc", "local.settings.json", "token.json",
    "prod.tfvars.2024-12-30", "prod.tfvars.prev", "prod.tfvars.disabled", "prod.tfvars - Copy",
    "prod.tfvars (1)", "prod.tfvars - Copy (2)", "Copy of server.key", "server.key.txt",
    "SECRET~1.TXT", "PRODUC~1.TFV", "dir/AB12CD~1"])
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


# Assembled, so that no scanner reads this file as holding a credential.
_IS = "="


@pytest.mark.parametrize("text", [
    "DB_PASS" + _IS + "hunting", "export DB_PASSWORD" + _IS + "correcthorse",
    "password" + ": correcthorse", "password" + ": correcthorse  # local",
    "password" + ": |\n  correct horse", "Server=a;Uid=b;" + "Pwd" + _IS + "hunting;",
    "x: Pwd" + _IS + "hunting;Server=a", "AccountName=a;AccountKey" + _IS + "abcdefghij",
    "Authorization" + ": Basic YTpi\nnext line\n",
    "DB_PASS" + _IS + '"correcthorse"', "DB_PASS" + _IS + "'correcthorse'",
    "db_pass" + ": 'correcthorse'", "pwd " + _IS + ' "correcthorse"',
    "passphrase" + ": 'correct horse'", '{"a": 1, "pass"' + ': "correcthorse"}',
    "'password' " + _IS + "> 'correcthorse',", "'api_key' " + _IS + "> 'correcthorse',",
    "$c['pass'] " + _IS + " 'correcthorse';", "pass :" + _IS + ' "correcthorse"',
    '\\"pass\\"' + ': \\"correcthorse\\"', "pass " + _IS + ' \"\"\"\ncorrect horse\n\"\"\"',
    "client_secret" + _IS + "correcthorse", "API_KEY" + _IS + "correcthorse",
    "SECRET_KEY" + _IS + "correcthorse", "PGPASSWORD" + _IS + "correcthorse psql -h x",
    "<password" + ">correcthorse</password>"])
@pytest.mark.parametrize("end", ["\n", "\r\n"])
def test_a_credential_in_a_settings_file_is_left_out(repo, box, text, end):
    body = ("first line\n" + text + "\nlast line\n").replace("\n", end)
    (repo / "notes.txt").write_bytes(body.encode("utf-8"))

    assert "notes.txt - content crew does not send" in _listing(_build(repo, box))


@pytest.mark.parametrize("text", [
    "password: string", "password: str = None", "password = get_password()", "password=$DB_PASS",
    "The password: see the vault for it.", "password:", "DB_PASS=<yours>", "password: null",
    "pwd=$(pwd); cd /", 'DB_PASS="$PASS"', "pass = ''", "pass: \"\"", "'password' => '<yours>'",
    "pass: '***'", '{"pass": "pass"}', "<password></password>", "<password>${pw}</password>"])
def test_a_placeholder_is_not_a_credential(text):
    assert kimi_box.secret_rule(f"first line\n{text}\nlast line\n", ()) is None


def test_the_secret_named_variables_are_the_callers_own():
    given = {"X_TOKEN": MARK, "SHORT_TOKEN": "abc", "PATH": "a-long-enough-value"}

    assert REAL_SECRET_VALUES(given) == (("X_TOKEN", MARK),)


def test_the_real_variables_are_read_when_none_are_given(repo, box, monkeypatch):
    monkeypatch.setattr(kimi_box, "secret_values", REAL_SECRET_VALUES)
    monkeypatch.setattr(os, "environ", {**os.environ, "ZZ_TEST_TOKEN": MARK})
    _put(repo, "notes.txt", f"it is {MARK}\n")

    assert "notes.txt - content crew does not send (env:ZZ_TEST_TOKEN)" in _listing(
        _build(repo, box))


# --- the repository's own deny rules --------------------------------------------

def test_the_repositorys_own_deny_rules_are_kept(repo, box):
    _put(repo, ".claude/secrets-denylist", "config/\n")
    _put(repo, ".claude/settings.json", json.dumps(
        {"permissions": {"deny": ["Read(./private/**)", "Bash(rm *)"]}}))
    for name in ("config/a.txt", "deep/private/b.txt", "CONFIG2/c.txt"):
        _put(repo, name, MARK if "2" not in name else "plain\n", track=True)

    files = _build(repo, box)

    assert MARK.encode() not in b"".join(files.values())
    assert "CONFIG2/c.txt" in files
    for name in ("config/a.txt", "deep/private/b.txt"):
        assert f"{name} - a name crew does not send ({kimi_box.OWN_RULES})" in _listing(files)


def test_deny_rules_that_cannot_be_read_or_applied_are_refused(repo, box, tmp_path, monkeypatch):
    settings = _put(repo, ".claude/settings.json", "{not json")
    assert "could not be read" in _refused(repo, box)

    settings.unlink()
    _put(repo, ".claude/secrets-denylist", "config/\n")
    monkeypatch.setattr(kimi_box.crew_graph_ignore, "_ignored", lambda *_a, **_k: set())
    other = tmp_path / "box2"
    other.mkdir()
    assert "could not be applied" in _refused(repo, os.path.realpath(other))


def _rule_forms(repo):
    """Ways to write the full path of `<repo>/kept` in a Read rule."""
    full = os.path.realpath(repo).replace("\\", "/") + "/kept/**"
    if os.name != "nt":
        return ["/" + full.upper(), "/" + full]
    slashed = "//" + full[0].lower() + full[2:]
    return [full, "//" + full, full.replace("/", "\\"), slashed, slashed.upper()]


def test_a_full_path_rule_is_kept_in_every_form(repo, tmp_path):
    _put(repo, "kept/a.txt", MARK)
    _put(repo, "b.txt")
    for at, form in enumerate(_rule_forms(repo)):
        _put(repo, ".claude/settings.json", json.dumps(
            {"permissions": {"deny": [f"Read({form})", "Read(//zz-elsewhere/**)"]}}))
        box = tmp_path / f"box-{at}"
        box.mkdir()
        files = _build(repo, os.path.realpath(box))
        assert "kept/a.txt" not in files and "b.txt" in files, form


def test_a_rule_that_may_reach_into_the_repository_is_refused(repo, box):
    above = os.path.realpath(repo.parent).replace("\\", "/")
    for rule in (f"Read(//{above}/**)", f"Read(//{above})", f"Read(//{above}/*/x.txt)"):
        _put(repo, ".claude/settings.json", json.dumps({"permissions": {"deny": [rule]}}))
        with pytest.raises(kimi_box.Refused, match="reaches into the repository"):
            kimi_box._denylisted(str(repo), ["a.txt"])  # pylint: disable=protected-access


def test_a_backslash_in_the_denylist_is_a_separator_too(repo, box):
    _put(repo, ".claude/secrets-denylist", "conf\\local\n")
    _put(repo, "conf/local/a.txt", MARK)

    assert "conf/local/a.txt" not in _build(repo, box)


def _with_filter(repo):
    git(repo, "config", "filter.other.clean", "git stripspace")
    git(repo, "config", "filter.lfs.clean", "git stripspace")
    _put(repo, ".gitattributes", "*.enc filter=other\n*.big filter=lfs\n")


def test_a_file_git_keeps_in_another_form_is_left_out(repo, box):
    _with_filter(repo)
    _put(repo, "a.enc", MARK)
    _put(repo, "a.big")

    files = _build(repo, box)

    assert "a.enc" not in files and "a.big" in files
    assert f"a.enc - {kimi_box.FILTERED}" in _listing(files)


def test_an_attribute_answer_that_is_short_is_refused(repo, box, monkeypatch):
    real = kimi_box._git  # pylint: disable=protected-access
    monkeypatch.setattr(kimi_box, "_git", lambda root, args, data=b"":
                        b"" if args[0] == "check-attr" else real(root, args, data))

    assert "check-attr" in _refused(repo, box)


def test_a_directory_below_the_top_is_refused(repo, box):
    _put(repo, "sub/a.txt")

    assert "not the top of its repository" in _refused(repo / "sub", box)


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


def test_a_hard_link_is_left_out(repo, box, tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text(MARK, encoding="utf-8")
    try:
        os.link(outside, repo / "linked.txt")
    except OSError:
        pytest.skip("this volume has no hard links")

    files = _build(repo, box)

    assert MARK.encode() not in b"".join(files.values())
    assert "linked.txt - a link" in _listing(files)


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


# --- the change -------------------------------------------------------------------

def _change(repo, base="HEAD"):
    manifest = cka.review_patch.compute(str(repo), base)[0]
    return kimi_box.change_withheld(str(repo), manifest, ())


def _commit(repo, message="more"):
    git(repo, "add", "-A", "-f")
    git(repo, "commit", "-q", "-m", message)


LONG_KEY = KEY_TEXT + "".join(f"line {n}\n" for n in range(40))


def test_an_ordinary_change_may_be_sent(repo):
    _put(repo, "a.txt")
    _commit(repo)
    _put(repo, "a.txt", "changed\n")
    _put(repo, "with space.txt")
    (repo / "seed.txt").unlink()

    assert _change(repo) is None
    assert _change(repo, "HEAD~1") is None


def test_a_change_is_judged_by_the_whole_file_not_the_hunk(repo):
    _put(repo, "deploy.txt", LONG_KEY)
    _commit(repo)
    _put(repo, "deploy.txt", LONG_KEY.replace("line 20\n", "line twenty\n"))
    patch = cka.diff_bundle(str(repo), "HEAD")

    assert "line twenty" in patch and kimi_box.secret_rule(patch, ()) is None
    assert "private-key" in _change(repo)


def test_a_change_is_judged_by_the_file_as_it_was_too(repo):
    _put(repo, "deploy.txt", LONG_KEY)
    _commit(repo)
    _put(repo, "deploy.txt", LONG_KEY.replace(KEY_TEXT, "").replace("line 20\n", ""))

    assert "private-key" in _change(repo)


def test_a_committed_ticket_file_in_the_bundle_is_judged_too(repo):
    _put(repo, ".work/T-1.md", LONG_KEY)
    _commit(repo)
    _put(repo, ".work/T-1.md", LONG_KEY.replace("line 20\n", "line twenty\n"))
    _commit(repo)
    base = subprocess.run(["git", "rev-parse", "HEAD~1"], cwd=repo, check=True,
                          capture_output=True, text=True).stdout.strip()

    assert "line twenty" in cka.diff_bundle(str(repo), base)
    assert "private-key" in _change(repo, base)


def test_a_change_to_a_path_the_repository_denies_is_withheld(repo):
    _put(repo, ".claude/secrets-denylist", "config/\n")
    _put(repo, "config/a.txt")

    assert kimi_box.OWN_RULES in _change(repo)


@pytest.mark.parametrize("encoding", ["utf-16", "utf-16-be", "utf-32"])
@pytest.mark.parametrize("attribute", ["*.txt diff\n", ""])
def test_a_change_holding_a_nul_byte_is_withheld(repo, encoding, attribute):
    """`diff` makes git print the file as text, and not list it as binary."""
    _put(repo, ".gitattributes", attribute)
    (repo / "deploy.txt").write_bytes(LONG_KEY.encode(encoding))
    manifest = cka.review_patch.compute(str(repo), "HEAD")[0]
    entry = next(e for e in manifest["entries"] if e["path"] == "deploy.txt")

    assert entry["binary"] is not bool(attribute)
    assert "a binary file" in _change(repo)

    _commit(repo)
    (repo / "deploy.txt").write_text("plain\n", encoding="utf-8")
    assert "a binary file" in _change(repo)


def test_a_change_to_a_file_git_keeps_in_another_form_is_withheld(repo):
    _with_filter(repo)
    _put(repo, "a.enc")

    assert kimi_box.FILTERED in _change(repo)


def test_a_change_to_a_linked_file_is_withheld(repo, tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("plain\n", encoding="utf-8")
    try:
        os.link(outside, repo / "linked.txt")
    except OSError:
        pytest.skip("this volume has no hard links")

    assert "a link" in _change(repo)


def test_a_change_git_cannot_show_is_refused(repo):
    _put(repo, "a.txt")
    manifest = cka.review_patch.compute(str(repo), "HEAD")[0]
    manifest["entries"][0]["new_id"] = "1" * 40

    with pytest.raises(kimi_box.Refused):
        kimi_box.change_withheld(str(repo), manifest, ())


@pytest.mark.parametrize("name", ["PRODUC~1.TFV", "a/../b", "prod.tfvars~"])
def test_a_path_that_may_be_another_file_is_withheld(name):
    assert kimi_box.withheld("x", [name], ())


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


@pytest.mark.parametrize("before", [(), (".",)], ids=["plain", "dot"])
def test_a_role_runs_no_program_the_repository_holds(repo, role, tmp_path, monkeypatch, before):
    """`node` is what npm's launcher starts by name; the copy holds the repository's."""
    fakes, node = npm_kimi_bin(tmp_path / "npm", tmp_path / "node"), tmp_path / "node"
    monkeypatch.setenv("PATH", os.pathsep.join([*before, str(fakes), str(node),
                                                os.environ["PATH"]]))
    marker = tmp_path / "ran.txt"
    plant(repo, marker, "node", "git")
    _commit(repo)

    code, out, call = role()

    assert not marker.exists(), marker.read_text(encoding="utf-8")
    assert code == 0 and "KIMI UNAVAILABLE" not in out
    assert "node.cmd" in call["files"] and only_absolute(call)


@pytest.mark.parametrize("name", ["kimi", "node", "git"])
def test_a_role_started_elsewhere_runs_no_program_of_the_repository(repo, role, tmp_path,
                                                                    monkeypatch, name):
    """The repository is the one `--root` names, not the one the role is started in."""
    fakes, node = npm_kimi_bin(tmp_path / "npm", tmp_path / "node"), tmp_path / "node"
    marker, tools, git_exe = tmp_path / "ran.txt", repo / "tools", WHICH("git")
    tools.mkdir()
    plant(tools, marker, name)
    _commit(repo)
    # crew's own git calls are not what is asked here.
    monkeypatch.setattr(kimi_box.review_checks, "resolve_executable",
                        lambda asked, **_more: git_exe if asked == "git" else WHICH(asked))
    monkeypatch.setattr(cka.crew_common, "resolve_tool", lambda asked, *_a, **_more: (
        git_exe if asked == "git" else WHICH(asked)))
    monkeypatch.setenv("PATH", os.pathsep.join([str(tools), str(fakes), str(node),
                                                os.environ["PATH"]]))
    monkeypatch.chdir(tmp_path)

    code, out, call = role()

    assert not marker.exists(), marker.read_text(encoding="utf-8")
    if name == "node":  # passed over: the next one on PATH is used
        assert code == 0 and str(tools) not in call["path"].split(os.pathsep)
    else:
        assert (code, call) == (3, None) and "KIMI UNAVAILABLE: unverified-version" in out


@pytest.mark.parametrize("named", [".", "deep/er"])
def test_the_repository_a_role_names_is_the_whole_one(repo, named):
    (repo / "deep" / "er").mkdir(parents=True)

    assert cka._repository(str(repo / named)) == os.path.realpath(repo)  # pylint: disable=protected-access
    assert cka._repository(str(repo.parent)) == os.path.realpath(repo.parent)  # pylint: disable=protected-access


@pytest.mark.parametrize("flags", [(), ("-I",)], ids=["plain", "isolated"])
@pytest.mark.parametrize("name", ["kimi", "node", "git"])
@pytest.mark.parametrize("where", ["beside", "dot", "absolute"])
def test_the_probe_by_itself_runs_no_program_of_the_repository(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        repo, tmp_path, where, name, flags):
    """Run in the repository. `-I` is how providers_report.py starts it."""
    fakes, node = npm_kimi_bin(tmp_path / "npm", tmp_path / "node"), tmp_path / "node"
    marker, tools = tmp_path / "ran.txt", repo / "tools"
    tools.mkdir()
    plant(tools if where == "absolute" else repo, marker, name)
    first = {"beside": [], "dot": ["."], "absolute": [str(tools)]}[where]
    env = dict(os.environ, KIMI_CODE_HOME=str(kimi_home(tmp_path / "home")),
               PATH=os.pathsep.join([*first, str(fakes), str(node), os.environ["PATH"]]))
    env = {k: v for k, v in env.items() if k.upper() != "NODEFAULTCURRENTDIRECTORYINEXEPATH"}

    done = subprocess.run([sys.executable, *flags, kimi_probe.__file__], cwd=repo, env=env,
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120,
                          check=False)

    assert not marker.exists(), marker.read_text(encoding="utf-8")
    searched = where != "beside" or os.name == "nt" and sys.version_info < (3, 12)
    if name == "node" or not searched:
        assert (done.returncode, done.stdout) == (0, "kimi: ok - answered PROBE_OK\n"), done.stderr
    else:
        assert done.returncode == 1, done.stdout
        assert done.stdout.startswith("kimi: unknown - kimi was not started: "), done.stdout


def test_a_role_started_in_the_repository_does_not_run_its_kimi(repo, role, tmp_path,
                                                               monkeypatch):
    """As `shutil.which` answers on Windows before Python 3.12: the file beside it."""
    marker = tmp_path / "ran.txt"
    plant(repo, marker, "kimi")
    _commit(repo)
    monkeypatch.chdir(repo)
    monkeypatch.setattr(kimi_probe.shutil, "which", lambda asked, **_more: (
        os.path.join(".", "kimi.cmd" if os.name == "nt" else "kimi") if asked == "kimi"
        else WHICH(asked)))

    code, out, call = role()

    assert not marker.exists(), marker.read_text(encoding="utf-8")
    assert (code, call) == (3, None) and "KIMI UNAVAILABLE: unverified-version" in out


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


def test_a_change_that_is_withheld_or_cannot_be_told_launches_nothing(repo, role, monkeypatch):
    _put(repo, "deploy.txt", LONG_KEY)
    _commit(repo)
    _put(repo, "deploy.txt", LONG_KEY.replace("line 20\n", "line twenty\n"))
    code, out, call = role(name="security", diff_base="HEAD")
    assert (code, call) == (3, None) and "KIMI UNAVAILABLE: withheld" in out

    def fail(*_args):
        raise kimi_box.Refused("cannot be told")
    monkeypatch.setattr(kimi_box, "change_withheld", fail)
    code, out, call = role(name="security", diff_base="HEAD")
    assert (code, call) == (3, None) and "withheld - cannot be told" in out


def test_a_copy_left_behind_is_named(role, monkeypatch):
    real = cka._remove  # pylint: disable=protected-access
    monkeypatch.setattr(cka, "_remove", lambda box: real(box) or "the copy is still there")
    monkeypatch.setenv("FAKE_KIMI_CALLS", json.dumps([["Grep", {}]]))
    code, out, _call = role()
    assert code == 3 and "escaped" in out and "the copy is still there" in out

    monkeypatch.setattr(kimi_box, "MAX_BYTES", 1)
    code, out, _call = role()
    assert code == 3 and "byte cap; the copy is still there" in out


def test_an_unverified_version_launches_nothing(role, monkeypatch):
    monkeypatch.setenv("FAKE_KIMI_VERSION", "9.9.9")

    code, out, call = role()

    assert (code, call) == (3, None) and "KIMI UNAVAILABLE: unverified-version" in out


def test_the_restated_secret_shapes_are_the_shared_ones():
    ours, shared = kimi_box.BEARER_RE, crew_never.BEARER_RE
    assert (ours.pattern, ours.flags) == (shared.pattern, shared.flags)
    assert kimi_box.ENV_VALUE_MIN == crew_never.ENV_VALUE_MIN


def test_a_copy_that_cannot_be_made_launches_nothing(role, monkeypatch):
    monkeypatch.setattr(kimi_box, "MAX_BYTES", 1)

    code, out, call = role()

    assert (code, call) == (3, None) and "KIMI UNAVAILABLE: failed" in out
