#!/usr/bin/env python3
"""Regression suite for adopt / import / recall / gardener / schedule / capture.

    python3 hooks/scripts/_test/test_memory_ops.py

Plain assertions, no pytest, same shape as test_vault_ops.py. Everything runs
in a throwaway HOME with a fake Obsidian registry; nothing installs, nothing
schedules, nothing reaches the network. The gardener's processor is a local
python script standing in for `claude -p`.

The guards pinned here, each sabotage-tested (reintroduce the bug -> red):
  * exactly one primary: zero or two is refused and nothing is written
  * import never overwrites: a collision leaves the existing file byte-identical
  * gardener bound: 6 queued -> 5 processed, never more
  * ack only after a write: a processor that claims a file it did not write,
    or that fails, leaves its item queued
  * recall budget: sum(len(line)+1) <= --max-chars, and vault priority holds
  * writers use the primary only: an unmounted primary is refused, never
    replaced by a recall vault
  * ack needs a write: naming a file that existed, untouched, acks nothing
  * git under --commit is bounded: a hanging pre-commit hook is cut off
  * schedule quoting: ' space $(...) ` % in paths are text, never executed
  * import containment (no symlinked dirs) and suffix-collision idempotence
  * adopt refuses while any discovered vault has no role
  * the runner acks on what a before/after vault snapshot shows changed, not on
    the path the processor reported (a misreport, or a note Obsidian moved)
  * a processor that writes nothing, or exits 1, is not acked, and its bounded
    stdout+stderr land in the reason and the run log
  * an item whose session page exists is acked without running the processor;
    `reconcile` without --apply writes nothing
  * the default processor runs with --settings disableAllHooks, CREW_HOOKS=off
    and OBSIDIAN_VAULT_GARDENER=1, and leaves no .crew/ in the vault
  * its prompt arrives whole on stdin and every flag survives, through a real
    `claude.cmd` stub on Windows; no argv part holds a newline
  * a timeout stops the processor's whole process tree, not just the child
  * 3 failures set an item aside, visibly; a processor that cannot start, or a
    timeout on a part-spent budget, does not count; a run exits non-zero while
    any item is set aside
  * a `.cmd`/`.bat` processor is never given a value cmd.exe would interpret
  * ack requires attribution: a changed file only counts for an item if its
    frontmatter carries that item's id - an unrelated vault change in the same
    before/after window acks nothing and is never credited or committed
  * a processor's stdout/stderr are read into a bounded ring buffer, not
    accumulated whole, while it runs
  * an item's before-snapshot reuses the previous item's after-snapshot (only
    changed files get re-hashed), and snapshot time counts against the run's
    deadline - a snapshot that spends it stops the item before its processor
    ever starts
"""
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, "..")
sys.path.insert(0, SCRIPTS)
import obsidian_common  # noqa: E402  pylint: disable=wrong-import-position
import vault_garden  # noqa: E402  pylint: disable=wrong-import-position
import vault_ops  # noqa: E402  pylint: disable=wrong-import-position
import vault_recall  # noqa: E402  pylint: disable=wrong-import-position
import vault_setup  # noqa: E402  pylint: disable=wrong-import-position

FAILURES = []


def check(desc, got, want):
    if got != want:
        FAILURES.append(f"{desc}: got {got!r}, want {want!r}")


def check_true(desc, cond):
    if not cond:
        FAILURES.append(desc)


def check_in(desc, needle, haystack):
    if needle not in haystack:
        FAILURES.append(f"{desc}: {needle!r} not found in {haystack[:600]!r}")


class Sandbox:
    """A throwaway HOME + config + fake Obsidian registry + fixed host id."""

    def __init__(self, config=None, app_vaults=None, host="hosta"):
        self.tmp = tempfile.mkdtemp(prefix="obsidian-memory-test-")
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(os.path.join(self.home, ".claude", "obsidian"))
        self.config_file = os.path.join(self.home, ".claude", "obsidian", "config.json")
        if config is not None:
            with open(self.config_file, "w", encoding="utf-8") as fh:
                json.dump(config, fh)
        self.app_vaults = app_vaults or {}
        self.host = host
        self._saved = {}
        self._old_app_json = None

    def vault(self, name, files=None):
        path = os.path.join(self.tmp, name)
        os.makedirs(os.path.join(path, ".obsidian"), exist_ok=True)
        for rel, text in (files or {}).items():
            full = os.path.join(path, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)
        return path

    def write_config(self, config):
        with open(self.config_file, "w", encoding="utf-8") as fh:
            json.dump(config, fh)

    def config_bytes(self):
        try:
            with open(self.config_file, "rb") as fh:
                return fh.read()
        except OSError:
            return None

    def config(self):
        with open(self.config_file, "r", encoding="utf-8") as fh:
            return json.load(fh)

    def __enter__(self):
        for key in ("HOME", "OBSIDIAN_VAULT_PATH", "OBSIDIAN_VAULT_CONFIG", "OBSIDIAN_VAULT_HOST"):
            self._saved[key] = os.environ.pop(key, None)
        os.environ["HOME"] = self.home
        os.environ["OBSIDIAN_VAULT_HOST"] = self.host
        app_json = os.path.join(self.tmp, "obsidian.json")
        with open(app_json, "w", encoding="utf-8") as fh:
            json.dump({"vaults": self.app_vaults}, fh)
        self._old_app_json = obsidian_common.obsidian_app_json_path
        obsidian_common.obsidian_app_json_path = lambda: app_json
        return self

    def __exit__(self, *_exc):
        obsidian_common.obsidian_app_json_path = self._old_app_json
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(self.tmp, ignore_errors=True)
        return False


def run_cli(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = vault_ops.main(argv, prober=object())
    return code, out.getvalue() + err.getvalue()


def tree_snapshot(root):
    snap = {}
    for base, _dirs, files in os.walk(root):
        for name in files:
            full = os.path.join(base, name)
            with open(full, "rb") as fh:
                snap[os.path.relpath(full, root)] = (fh.read(), os.path.getmtime(full))
    return snap


# --- adopt: roles, exactly one primary, idempotence ------------------------------

def _t_adopt():
    with Sandbox() as sb:
        a = sb.vault("alpha")
        b = sb.vault("beta")
        c = sb.vault("gamma")
        sb.write_config({"vaults": {"alpha": {"path": a}, "beta": {"path": b}}})
        sb.app_vaults = {}
        app_json = obsidian_common.obsidian_app_json_path()
        with open(app_json, "w", encoding="utf-8") as fh:
            json.dump({"vaults": {"id-gamma": {"path": c}}}, fh)

        code, out = run_cli(["adopt"])
        check("listing with no roles yet exits 0", code, 0)
        check_in("listing shows a discovered-only vault", "gamma", out)
        check_in("listing shows unassigned", "unassigned", out)

        before = sb.config_bytes()
        code, out = run_cli(["adopt", "--role", "alpha=primary", "--role", "beta=primary"])
        check("two primaries is refused (exit 2)", code, 2)
        check_in("refusal names the reason", "exactly one", out)
        check("two primaries: config untouched", sb.config_bytes(), before)

        code, out = run_cli(["adopt", "--role", "alpha=primary", "--role", "beta=primary",
                             "--apply"])
        check("two primaries refused even with --apply", code, 2)
        check("two primaries --apply: config untouched", sb.config_bytes(), before)

        code, out = run_cli(["adopt", "--role", "alpha=recall", "--apply"])
        check("zero primaries is refused", code, 2)
        check_in("zero primaries names the reason", "no vault has role primary", out)
        check("zero primaries: config untouched", sb.config_bytes(), before)

        code, out = run_cli(["adopt", "--role", "nosuch=recall"])
        check("unknown vault is a usage error", code, 2)

        code, out = run_cli(["adopt", "--role", "alpha=boss"])
        check("unknown role is a usage error", code, 2)

        roles = ["--role", "alpha=primary", "--role", "beta=recall", "--role", "gamma=ignore"]
        code, out = run_cli(["adopt"] + roles)
        check("valid roles dry run exits 1", code, 1)
        check("dry run writes nothing", sb.config_bytes(), before)

        code, out = run_cli(["adopt"] + roles + ["--apply"])
        check("valid roles apply exits 0", code, 0)
        cfg = sb.config()["vaults"]
        check("alpha is primary", cfg["alpha"].get("role"), "primary")
        check("primary is also default", cfg["alpha"].get("default"), True)
        check("beta is recall", cfg["beta"].get("role"), "recall")
        check("gamma (discovered only) was added with its path", cfg["gamma"].get("path"), c)
        check("gamma is ignore", cfg["gamma"].get("role"), "ignore")

        after = sb.config_bytes()
        mtime = os.path.getmtime(sb.config_file)
        code, out = run_cli(["adopt"] + roles + ["--apply"])
        check("idempotent re-run exits 0", code, 0)
        check_in("idempotent re-run says so", "Nothing to change", out)
        check("idempotent re-run leaves bytes identical", sb.config_bytes(), after)
        check("idempotent re-run does not rewrite the file", os.path.getmtime(sb.config_file),
              mtime)

        code, out = run_cli(["adopt", "--role", "beta=primary", "--apply"])
        check("promoting a second primary without demoting the first is refused", code, 2)
        check("...and writes nothing", sb.config_bytes(), after)

        code, out = run_cli(["adopt", "--role", "alpha=recall", "--role", "beta=primary",
                             "--apply"])
        check("moving primary in one call is accepted", code, 0)
        cfg = sb.config()["vaults"]
        check("default moved with primary", (cfg["alpha"].get("default"),
                                              cfg["beta"].get("default")), (None, True))
        check("capture target follows primary", obsidian_common.resolve_vault_path(), b)

        vaults = obsidian_common.discover_vaults()
        chosen, _ = vault_ops.select(vaults, all_vaults=True)
        check("--all never includes an ignore-role vault", sorted(chosen), ["alpha", "beta"])

        code, out = run_cli(["adopt"])
        check("listing a valid role set exits 0", code, 0)
        sb.write_config({"vaults": {"alpha": {"path": a, "role": "primary"},
                                    "beta": {"path": b, "role": "primary"}}})
        code, out = run_cli(["adopt"])
        check("listing a hand-edited two-primary config fails", code, 1)
        check_in("and says why", "[FAIL]", out)


# --- import: dry run, provenance, never overwrite ----------------------------------

def _t_import():
    with Sandbox() as sb:
        primary = sb.vault("mem", {"imported/notes/clash.md": "ORIGINAL - do not touch\n"})
        src = os.path.join(sb.tmp, "notes")
        os.makedirs(os.path.join(src, "sub"))
        with open(os.path.join(src, "plain.md"), "wb") as fh:
            fh.write(b"# Plain\r\nline one\r\nline two\r\n")
        with open(os.path.join(src, "sub", "fm.md"), "w", encoding="utf-8") as fh:
            fh.write("---\ntitle: \"Has FM\"\ntags:\n  - x\n---\nbody\n")
        with open(os.path.join(src, "clash.md"), "w", encoding="utf-8") as fh:
            fh.write("incoming clash\n")
        with open(os.path.join(src, "image.png"), "wb") as fh:
            fh.write(b"\x89PNG")
        sb.write_config({"vaults": {"mem": {"path": primary, "role": "primary",
                                            "default": True}}})

        before = tree_snapshot(primary)
        code, out = run_cli(["import", "--source", src])
        check("import dry run exits 1 (work pending)", code, 1)
        check("import dry run writes nothing", tree_snapshot(primary), before)
        check_in("dry run reports the collision", "COLLISION", out)

        code, out = run_cli(["import", "--source", src, "--apply", "--json"])
        report = json.loads(out[:out.rindex("}") + 1])
        check("apply with a collision exits 1", code, 1)
        check("counts", report["counts"], {"write": 2, "collision": 1})
        check("non-markdown counted", report["non_markdown_skipped"], 1)
        clash = os.path.join(primary, "imported", "notes", "clash.md")
        with open(clash, "r", encoding="utf-8") as fh:
            check("collision never overwrites", fh.read(), "ORIGINAL - do not touch\n")

        plain = os.path.join(primary, "imported", "notes", "plain.md")
        with open(plain, "rb") as fh:
            raw = fh.read()
        check_true("imported file is LF only", b"\r" not in raw)
        text = raw.decode("utf-8")
        check_in("provenance: imported_from is the absolute source path",
                 f"imported_from: {json.dumps(os.path.join(src, 'plain.md'))}", text)
        check_in("provenance: imported_at present", "imported_at: 20", text)
        check_true("body preserved", text.endswith("# Plain\nline one\nline two\n"))

        with open(os.path.join(primary, "imported", "notes", "sub", "fm.md"),
                  "r", encoding="utf-8") as fh:
            fm = fh.read()
        check_true("existing frontmatter kept and extended",
                   fm.startswith("---\ntitle: \"Has FM\"\ntags:\n  - x\nimported_from: "))
        check("only one frontmatter block", fm.count("---\n"), 2)

        snap = tree_snapshot(primary)
        code, out = run_cli(["import", "--source", src, "--apply", "--json"])
        report = json.loads(out[:out.rindex("}") + 1])
        check("re-run: previously imported files are recognised",
              report["counts"].get("already-imported"), 2)
        check("re-run writes nothing new", tree_snapshot(primary), snap)

        code, out = run_cli(["import", "--source", src, "--apply", "--suffix-collisions"])
        suffixed = os.path.join(primary, "imported", "notes", "clash (imported).md")
        check_true("--suffix-collisions writes beside the collision", os.path.isfile(suffixed))
        with open(clash, "r", encoding="utf-8") as fh:
            check("...and still never overwrites", fh.read(), "ORIGINAL - do not touch\n")

        code, out = run_cli(["import", "--source", primary])
        check("importing the primary into itself is refused", code, 2)
        code, out = run_cli(["import", "--source", src, "--dest-subdir", "../escape"])
        check("a dest-subdir escaping the vault is refused", code, 2)


# --- recall: labels, budget, priority, read-only -------------------------------------

def _t_recall():
    with Sandbox() as sb:
        a = sb.vault("alpha", {
            "wiki/Port collisions break the bridge.md":
                "---\ntitle: \"Port collisions break the bridge\"\n---\n# Port collision\n"
                "Two vaults on one port collision: the loser never binds.\n" * 3,
            "other.md": "nothing relevant here\n"})
        b = sb.vault("beta", {"b-note.md": "# Weak\nport mentioned once\n"})
        c = sb.vault("gamma", {"g.md": "# port collision port collision\n"})
        sb.write_config({"vaults": {"alpha": {"path": a, "role": "primary", "default": True},
                                    "beta": {"path": b, "role": "recall"},
                                    "gamma": {"path": c, "role": "ignore"}}})
        before = {k: tree_snapshot(v) for k, v in (("a", a), ("b", b), ("c", c))}

        code, out = run_cli(["recall", "--query", "port collision", "--json"])
        res = json.loads(out)
        check("recall exits 0", code, 0)
        check("default order is primary then recall; ignore excluded", res["vaults"],
              ["alpha", "beta"])
        top = res["results"][0]
        check("top hit labelled with its vault", top["vault"], "alpha")
        check("top hit labelled with its note path", top["path"],
              "wiki/Port collisions break the bridge.md")
        check_true("line carries vault and path",
                   top["line"].startswith("[alpha] wiki/Port collisions break the bridge.md: "))

        code, out = run_cli(["recall", "--query", "port collision", "--vaults", "beta,alpha",
                             "--json"])
        res = json.loads(out)
        check("--vaults order is priority: weaker beta hit ranks first",
              [r["vault"] for r in res["results"]][:2], ["beta", "alpha"])

        for budget in (1, 30, 60, 90, 150, 400, 5000):
            code, out = run_cli(["recall", "--query", "port collision", "--max-chars",
                                 str(budget), "--json"])
            res = json.loads(out)
            used = sum(len(r["line"]) + 1 for r in res["results"])
            check_true(f"max-chars {budget} respected (used {used})", used <= budget)
            check(f"reported chars match at {budget}", res["chars"], used)

        code, out = run_cli(["recall", "--query", "port collision", "--max-chars", "60",
                             "--vaults", "beta,alpha", "--json"])
        res = json.loads(out)
        check("a tight budget keeps the higher-priority vault",
              [r["vault"] for r in res["results"]], ["beta"])
        check_true("and says it truncated", res["truncated"])

        code, out = run_cli(["recall", "--query", "port", "--vaults", "alpha,nosuch,gamma",
                             "--json"])
        res = json.loads(out)
        check("an unknown or ignored vault is an error exit", code, 1)
        check("both are named, not dropped", sorted(e["vault"] for e in res["errors"]),
              ["gamma", "nosuch"])

        after = {k: tree_snapshot(v) for k, v in (("a", a), ("b", b), ("c", c))}
        check("recall is read-only", after, before)


def _t_recall_walk():
    with Sandbox() as sb:
        notes = {f"note{i}.md": "unrelated prose" for i in range(400)}
        notes["a.md"] = "quartz"
        notes["z-quartz.md"] = "# quartz\nquartz"
        sb.write_config({"vaults": {"walk": {"path": sb.vault("walk", notes), "role": "primary"}}})
        previous = os.getcwd()
        try:
            os.chdir(sb.tmp)
            for args in ([], ["--timeout-ms", "1500"]):
                ticks = (i * 0.005 for i in range(1000))
                with patch.object(vault_recall.time, "monotonic", side_effect=ticks):
                    code, res = _recall_json(["--query", "quartz"] + args)
                check("timed recall succeeds", code, 0)
                check("only the explicit short timeout cuts the walk", res["truncated"], bool(args))
                check("late filename ranks first if reached", _paths(res),
                      ["a.md"] if args else ["z-quartz.md", "a.md"])
            # 402 notes at 7 ms each take 2.8 s: past the default, which must leave crew's 4 s some room.
            for name, call in (("CLI", lambda: _recall_json(["--query", "quartz"])[1]),
                               ("recall()", lambda: vault_recall.recall("quartz"))):
                ticks = (i * 0.007 for i in range(1000))
                with patch.object(vault_recall.time, "monotonic", side_effect=ticks):
                    check_true(f"the {name} default stops the walk before 2.8 s", call()["truncated"])
        finally:
            os.chdir(previous)


def _t_recall_weights():
    with Sandbox() as sb:
        notes = {f"a{i}.md": "bridge" for i in range(8)}
        notes.update({"z.md": "Port entries.", "blank.md": "support entries"})
        sb.write_config({"vaults": {"v": {"path": sb.vault("v", notes), "role": "primary"}}})
        res = vault_recall.recall("bridge port-entry")
        check("rare joined plural beats common word", _paths(res)[0], "z.md")
        check("all ten notes count, only one exact hit", res["results"][0]["score"], 2.4)
        res = vault_recall.recall("bridge port-entry entries")
        check("below-floor matches still count in df", res["results"][0]["score"], 4.19)
        check("prefilter preserves below-floor counts", res["below_floor"], 9)


def _t_recall_matcher():
    terms = ("port", "entry", "entries", "releases", "news", "t-0083", "vault_recall.py", "port-collision", "café")
    for term in terms:
        parts = vault_recall.parts_of(term)
        forms = sorted(vault_recall.variants(parts[-1]), key=len, reverse=True)
        steps = [re.escape(p) for p in parts[:-1]]
        steps.append("(?:" + "|".join(re.escape(f) for f in forms) + ")")
        texts = [term + " here", "end " + term, "_" + term, "-" + term, "a" + term + "b",
                 "a" + term, term + "b", "support port", "supportport port", "\n".join(parts)]
        texts.extend(" ".join([*parts[:-1], form]) for form in forms)
        for single_line in (False, True):
            separator = r"(?:[^\w\n]|_)+" if single_line else r"[\W_]+"
            old = re.compile(r"(?<![^\W_])" + separator.join(steps) + r"(?![^\W_])")
            _, new = vault_recall.matcher(term, single_line)
            for text in texts:
                check(f"{term} {single_line=} in {text!r}", new.findall(text), old.findall(text))


def _t_recall_read():
    limit = vault_recall.MAX_BYTES
    cases = {
        "empty": b"", "plain": b"note", "crlf": b"a\r\nb", "cr": b"a\rb",
        "invalid": b"a\xffb", "truncated": b"a\xf0\x9f",
        "second chunk": b"a" * 65536 + b"tail",
        "two bytes": "é".encode("utf-8") * (limit + 1),
        "four bytes": "\U0001f332".encode("utf-8") * (limit + 1),
        "chunk crlf": b"a" * 65535 + b"\r\nend",
        "limit crlf": b"a" * (limit - 1) + b"\r\nend",
    }
    with Sandbox() as sb:
        path = os.path.join(sb.tmp, "note.md")
        for label, data in cases.items():
            with open(path, "wb") as fh:
                fh.write(data)
            with open(path, "r", encoding="utf-8", errors="replace", newline=None) as fh:
                expected = fh.read(limit)
            check_true(f"note read matches text mode for {label}", vault_recall._read_note(path) == expected)


def _t_recall_floor():
    with Sandbox() as sb:
        notes = {"a.md": "bridge", "b.md": "bridge quartz"}
        sb.write_config({"vaults": {"v": {"path": sb.vault("v", notes), "role": "primary"}}})
        with patch.object(vault_recall, "score_note", wraps=vault_recall.score_note) as score:
            res = vault_recall.recall("bridge quartz crystal")
        check("only the qualifying note is scored", score.call_count, 1)
        check("one note below floor", res["below_floor"], 1)
        check("bridge df includes the dropped note", res["results"][0]["score"], 1.79)


def _t_recall_blocks():
    with Sandbox() as sb:
        notes = {name: "quartz" for name in ("a.md", "b.md", "c.md")}
        sb.write_config({"vaults": {"v": {"path": sb.vault("v", notes), "role": "primary"}}})
        with patch.object(vault_recall, "split_blocks", wraps=vault_recall.split_blocks) as split:
            res = vault_recall.recall("quartz", max_chars=len("[v] a.md: quartz\n"))
        check("one note fits", _paths(res), ["a.md"])
        check("only the output note is split", split.call_count, 1)


def _t_recall_gains():
    with Sandbox() as sb:
        note = "quartz quartz\n" + "# amber\n" * 4 + "bridge\n" * 7 + "#tag\n   ## Head\ncrystal"
        sb.write_config({"vaults": {"v": {"path": sb.vault("v", {"a.md": note}), "role": "primary"}}})
        for term, score in (("quartz", 0.69), ("amber", 6.24), ("bridge", 3.47),
                            ("tag", 0.69), ("head", 2.08), ("crystal", 0.69)):
            check(f"line score for {term}", vault_recall.recall(term)["results"][0]["score"], score)


def _t_recall_lines():
    with Sandbox() as sb:
        notes = {"a.md": "port-\ncollision", "b.md": "port\ncollision",
                 "c.md": "port-\ncollision\nport\ncollision\n\nport collision"}
        sb.write_config({"vaults": {"v": {"path": sb.vault("v", notes), "role": "primary"}}})
        res = vault_recall.recall("port-collision")
        check("joined terms stay on one line", _paths(res), ["c.md"])
        check("only one line and one document match", res["results"][0]["score"], 1.39)
        check("only the intact block matches", res["results"][0]["snippet"], "port collision")


def _t_recall_fields():
    with Sandbox() as sb:
        notes = {"a.md": "---\ntitle: amber\nproject: quartz\n---\n# crystal\nbridge",
                 "b.md": "---\ntitle: garnet\nproject: topaz\n"}
        sb.write_config({"vaults": {"v": {"path": sb.vault("v", notes), "role": "primary"}}})
        res = vault_recall.recall("amber quartz crystal bridge", min_terms=3)
        check("title, heading and prose count", res["results"][0]["matched"], 3)
        check("metadata alone never counts", vault_recall.recall("quartz")["results"], [])
        hit = vault_recall.recall("garnet topaz", min_terms=2)["results"][0]
        check("unclosed frontmatter stays prose", (hit["title"], hit["score"]), ("b", 2.2))


def _t_recall_sentences():
    with Sandbox() as sb:
        first = "The crystal is wrapped across three lines."
        second = "Keep this sentence too."
        notes = {"a.md": "Earlier prose. The crystal\nis wrapped across\nthree lines. " + second
                         + " " + "padding " * 40 + "ends.",
                 "b.md": "A crystal\nand a gemstone.\n\n- gemstone\n> unrelated",
                 "c.md": "Pebble " + "stone " * 110 + "ends."}
        sb.write_config({"vaults": {"v": {"path": sb.vault("v", notes), "role": "primary"}}})
        res = vault_recall.recall("crystal")
        check("wrapped paragraph ends at a sentence", res["results"][0]["snippet"], first + " " + second)
        _, res = _recall_json(["--query", "crystal", "--max-chars", "65"])
        check("tight budget drops the trailing sentence", res["results"][0]["snippet"], first)
        check_true("sentence dropped for budget", res["truncated"])
        res = vault_recall.recall("crystal gemstone")
        check("best block joins prose only", res["results"][0]["snippet"], "A crystal and a gemstone.")
        res = vault_recall.recall("pebble")
        snippet = res["results"][0]["snippet"]
        check_true("hard cap respects word boundaries", len(snippet) <= 600 and snippet.endswith("stone..."))
        res = vault_recall.recall("pebble", max_chars=45)
        check("first sentence may be shortened", res["results"][0]["snippet"], "Pebble stone stone stone stone...")


def _t_recall_wrapped_blocks():
    with Sandbox() as sb:
        notes = {"l.md": "- The marmot item is wrapped\n  onto a second line.",
                 "q.md": "> The otter quote is wrapped\n> onto a second line.",
                 "u.md": "heron/" + "x" * 700, "v.md": "A heron here."}
        sb.write_config({"vaults": {"v": {"path": sb.vault("v", notes), "role": "primary"}}})
        check("a wrapped list item comes back whole", vault_recall.recall("marmot")["results"][0]["snippet"],
              "- The marmot item is wrapped onto a second line.")
        check("a wrapped quote comes back whole", vault_recall.recall("otter")["results"][0]["snippet"],
              "> The otter quote is wrapped onto a second line.")
        res = vault_recall.recall("heron")
        check("an unbroken run does not drop the later results", _paths(res), ["u.md", "v.md"])
        check("an unbroken run is cut at the hard cap", len(res["results"][0]["snippet"]), 600)


def _t_recall_punctuation_run():
    with Sandbox() as sb:
        notes = {"dots.md": "quartz " + "." * 30000 + "x " + "?!" * 5000 + "y"}
        sb.write_config({"vaults": {"v": {"path": sb.vault("v", notes), "role": "primary"}}})
        start = time.perf_counter()
        res = vault_recall.recall("quartz")
        took = time.perf_counter() - start
        check("a note with a long punctuation run is returned", _paths(res), ["dots.md"])
        check_true(f"a long run of . ! ? is scanned in linear time ({took:.2f}s)", took < 10)


# --- recall relevance (T-0083): excluded folders, stop words, floor, kind, project -----

def _recall_json(argv):
    try:
        code, out = run_cli(["recall"] + argv + ["--json"])
    except SystemExit as exc:  # an option this CLI does not know: argparse exits 2
        return exc.code, {"results": [], "unparsed": f"SystemExit {exc.code}"}
    except Exception as exc:  # pylint: disable=broad-except
        # a crash is that check's failure, not the end of every later check
        return f"raised {type(exc).__name__}", {"results": []}
    try:
        return code, json.loads(out)
    except ValueError:
        return code, {"results": [], "unparsed": out}


def _paths(res):
    return [r["path"] for r in res.get("results", [])]


def _t_recall_relevance():  # pylint: disable=too-many-locals,too-many-statements
    archived = "wiki/sessions/archive/2026-07/Session - x.md"
    with Sandbox() as sb:
        vaults = {
            "arch": sb.vault("arch", {archived: "# Bridge port collision\nbridge port collision\n"}),
            "filt": sb.vault("filt", {
                ".obsidian/app.json": json.dumps({"userIgnoreFilters": ["private/", "/tmp.*/"]}),
                "private/n.md": "zebra crossing\n", "tmpstuff/n.md": "zebra crossing\n",
                "pub.md": "zebra crossing\n"}),
            "broken": sb.vault("broken", {
                ".obsidian/app.json": "{not json",
                archived: "zebra crossing\n", "keep.md": "zebra crossing\n"}),
            "huge": sb.vault("huge", {".obsidian/app.json": "[" * 100000,
                                      "keep.md": "zebra crossing\n"}),
            # One spelling of the sessions folder, and it is not the lowercase one the
            # prefixes are written in. `wiki/sessions/Archive/` beside `wiki/Sessions/`
            # is two folders on Linux and ONE on a case-insensitive filesystem (Windows,
            # macOS), where the first spelling created wins and the note comes back as
            # `wiki/sessions/s.md`: the fixture, not recall, was wrong there.
            "case": sb.vault("case", {
                "wiki/Sessions/Archive/2026-07/Session - y.md": "# quokka\nquokka\nquokka\n",
                "wiki/Sessions/s.md": "# quokka\nquokka\n",
                "wiki/Concepts/c.md": "a quokka\n"}),
            "links": sb.vault("links", {archived: "a narwhal\n", "wiki/real.md": "a narwhal\n"}),
            "words": sb.vault("words", {"a.md": "support and report\n", "b.md": "the port.\n"}),
            "joined": sb.vault("joined", {
                "a.md": "the obsidian-vault plugin\n", "b.md": "runs crew-context.sh\n",
                "c.md": "see vault_recall.py\n", "port-collisions-break-the-bridge.md": "none\n",
                "t.md": "ticket t-0083 done\n", "pl.md": "two bridges here\n",
                "pl2.md": "a lone sprocket\n"}),
            "links2": sb.vault("links2", {"wiki/real.md": "a walrus\n", ".trash/n.md": "a walrus\n",
                                          "node_modules/m.md": "a walrus\n"}),
            "pairs": sb.vault("pairs", {
                "q00.md": "the release notes\n", "q01.md": "this is not right\n",
                "q02.md": "the news today\n", "q03.md": "whats new today\n",
                "q04.md": "the state machine\n", "q05.md": "stat the file\n",
                "q06.md": "two plans\n", "q07.md": "the planes fly\n",
                "q08.md": "two boxes\n", "q09.md": "the boxer\n",
                "q10.md": "ticket T-0083 shipped\n", "q11.md": "ticket L-0083 shipped\n",
                "q12.md": "see github.com/x\n", "q13.md": "see example.com/x\n",
                "q14.md": "edit vault_recall.py now\n", "q15.md": "the vault config.py file\n",
                "q16.md": "a vault, then recall, then py\n",
                "q17.md": "runs crew-context.sh\n", "q18.md": "the crew wiki\n",
                "q19.md": "a port collision here\n", "q20.md": "port-collisions again\n",
                "q21.md": "port moved; one collision\n",
                "q22.md": "two others here\n", "q23.md": "the other one\n",
                "q24.md": "the release went out\n", "q25.md": "clear the cache now\n",
                "q26.md": "a good use case\n", "q27.md": "region us-east-1 only\n",
                "q28.md": "read the log\n", "q29.md": "one tag left\n",
                "q30.md": "one entry\n", "q31.md": "the policy says\n",
                "q32.md": "edit the py file\n", "q33.md": "fresh news today\n"}),
            "snip": sb.vault("snip", {"s.md": "support " + "filler " * 60 + "the port here\n"}),
            "floor": sb.vault("floor", {
                "note-a.md": "the port only\n", "note-b.md": "the port and the collision\n"}),
            "kinds": sb.vault("kinds", {
                "wiki/sessions/Session - a.md": "# widget\n# widget\nwidget\nwidget\nwidget\n",
                "wiki/other.md": "# widget\nwidget\nwidget\n",
                "wiki/concepts/c.md": "a widget\n",
                "wiki/decisions/D-001 - d.md": "a widget\n"}),
            "proj": sb.vault("proj", {
                "wiki/concepts/p1.md": "---\nproject: \"crew\"\n---\na gizmo\n",
                "wiki/concepts/p2.md": "# gizmo\ngizmo\n",
                "wiki/concepts/p3.md": "---\nproject: other\n---\n# gizmo\n# gizmo\ngizmo\n"}),
            "fold": sb.vault("fold", {"wiki/concepts/acme/crew/n.md": "a gadget\n"}),
            "dirc": sb.vault("dirc", {
                "wiki/concepts/Recall ranking.md":
                    "---\nproject: crew\n---\nvault recall ranking\n",
                archived: "---\nproject: elsewhere\n---\n# vault recall ranking\n"
                          "vault recall ranking\n"}),
            "pbeta": sb.vault("pbeta", {"wiki/sessions/Session - s.md": "a sprocket\n"}),
            "palpha": sb.vault("palpha", {
                "wiki/concepts/x.md": "---\nproject: crew\n---\n# sprocket\nsprocket\n"}),
        }
        outside = os.path.join(sb.tmp, "outside.md")
        with open(outside, "w", encoding="utf-8", newline="\n") as fh:
            fh.write("a narwhal\n")
        linked = True
        try:
            os.symlink(os.path.join(vaults["links"], archived),
                       os.path.join(vaults["links"], "wiki", "into-archive.md"))
            os.symlink(outside, os.path.join(vaults["links"], "wiki", "out-of-vault.md"))
            os.symlink(os.path.join(vaults["links2"], ".trash", "n.md"),
                       os.path.join(vaults["links2"], "wiki", "to-trash.md"))
            os.symlink(os.path.join(vaults["links2"], "node_modules", "m.md"),
                       os.path.join(vaults["links2"], "wiki", "to-node-modules.md"))
        except (OSError, NotImplementedError) as exc:
            linked = False
            print(f"SKIP: symlinks not creatable here ({exc}) - the symlink cases did not run")
        config = {n: {"path": p, "role": "recall"} for n, p in vaults.items()}
        config["arch"].update(role="primary", default=True)
        sb.write_config({"vaults": config})
        before = {n: tree_snapshot(p) for n, p in vaults.items()}

        code, res = _recall_json(["--query", "bridge port collision", "--vaults", "arch"])
        check("archived session is never returned", (code, res["results"]), (0, []))
        check_true("archived session is never returned: excluded_dirs >= 1",
                   res.get("excluded_dirs", 0) >= 1)
        code, res = _recall_json(["--query", "bridge port collision", "--vaults", "arch",
                                  "--include-excluded"])
        check("--include-excluded reads the archive", _paths(res), [archived])

        # Review round 1 FIX6: the userIgnoreFilters shape was never checked against a
        # real app.json, so per spec Unknowns #3 only the built-in prefix ships.
        code, res = _recall_json(["--query", "zebra", "--vaults", "filt"])
        check("userIgnoreFilters is not applied: only the built-in prefix ships", _paths(res),
              ["private/n.md", "pub.md", "tmpstuff/n.md"])
        code, res = _recall_json(["--query", "zebra", "--vaults", "broken"])
        check("a broken app.json still applies the built-in prefix",
              (code, _paths(res)), (0, ["keep.md"]))
        code, res = _recall_json(["--query", "zebra", "--vaults", "huge,filt"])
        check("a deeply nested app.json never breaks recall (FIX1)",
              (code, [(r["vault"], r["path"]) for r in res["results"]][:1]),
              (0, [("huge", "keep.md")]))

        code, res = _recall_json(["--query", "quokka", "--vaults", "case"])
        check("archive and kind folders match case-insensitively (FIX3)",
              [(r["path"], r.get("kind")) for r in res["results"]],
              [("wiki/Concepts/c.md", "concept"), ("wiki/Sessions/s.md", "session")])

        if linked:
            code, res = _recall_json(["--query", "narwhal", "--vaults", "links"])
            check("a symlink into the archive or out of the vault is not served (FIX4)",
                  _paths(res), ["wiki/real.md"])
            code, res = _recall_json(["--query", "narwhal", "--vaults", "links",
                                      "--include-excluded"])
            check("--include-excluded still never serves a link out of the vault (FIX4)",
                  sorted(_paths(res)), sorted([archived, "wiki/into-archive.md",
                                               "wiki/real.md"]))

        code, res = _recall_json(["--query", "port", "--vaults", "words"])
        check("terms match whole words, not substrings (N4)", _paths(res), ["b.md"])

        # Review round 2 FIX1: a joined word's parts are words too, in notes and in queries.
        for query, want in (("obsidian vault", "a.md"), ("context", "b.md"), ("recall", "c.md"),
                            ("port collision", "port-collisions-break-the-bridge.md"),
                            ("t-0083", "t.md"), ("vault_recall", "c.md"),
                            ("bridge", "pl.md"), ("sprockets", "pl2.md")):
            code, res = _recall_json(["--query", query, "--vaults", "joined"])
            check_true(f"joined words and plurals match ({query!r} finds {want}): got "
                       f"{_paths(res)}", want in _paths(res))

        # Review round 3: every joined-word and plural rule is a must-match paired with a
        # must-not-match (FIX A: plural forms only by the s/es rule, never a stop word;
        # FIX B: a joined query word is one term, matched whole or as a contiguous run).
        # File names are neutral: a note's file name is its title, and so its words.
        for query, yes, nos in (
                ("notes", ["q00.md"], ["q01.md"]),           # not 'not'
                ("news", ["q02.md"], ["q03.md"]),            # not 'new'
                ("states", ["q04.md"], ["q05.md"]),          # not 'stat'
                ("plan", ["q06.md"], ["q07.md"]),            # not 'planes'
                ("box", ["q08.md"], ["q09.md"]),             # boxes, not boxer
                ("T-0083", ["q10.md"], ["q11.md"]),          # not L-0083
                ("github.com", ["q12.md"], ["q13.md"]),      # not example.com
                ("vault_recall.py", ["q14.md"], ["q15.md", "q16.md"]),  # no scatter
                ("crew-context", ["q17.md"], ["q18.md"]),    # not 'the crew wiki'
                ("port-collision", ["q19.md", "q20.md"], ["q21.md"]),
                ("others", ["q22.md"], ["q23.md"]),              # never a stop word
                # Review round 4: strip just the s too; never a stem under 3; plain-s
                # stem of 3 with an exception list (news); -ies -> y.
                ("releases", ["q24.md"], []), ("caches", ["q25.md"], []),
                ("uses", ["q26.md"], ["q27.md"]),            # not 'us' of us-east-1
                ("logs", ["q28.md"], []), ("tags", ["q29.md"], []),
                ("entries", ["q30.md"], []), ("policies", ["q31.md"], []),
                ("pies", [], ["q32.md"]),                    # no 'py': stem under 3
                ("new", [], ["q33.md"])):                    # the news exception, reversed
            code, res = _recall_json(["--query", query, "--vaults", "pairs"])
            got = _paths(res)
            check(f"{query!r} must match {yes}", [y for y in yes if y in got], yes)
            check(f"{query!r} must not match {nos}", [n for n in nos if n in got], [])
        code, res = _recall_json(["--query", "T-0083 shipped", "--vaults", "pairs"])
        check("a joined query word is one term for the floor", res.get("terms"),
              ["t-0083", "shipped"])

        if linked:
            for extra in ([], ["--include-excluded"]):
                code, res = _recall_json(["--query", "walrus", "--vaults", "links2"] + extra)
                check(f"a symlink into .trash or node_modules is not served {extra} (N2)",
                      _paths(res), ["wiki/real.md"])

        code, res = _recall_json(["--query", "port", "--vaults", "snip"])
        check_in("the snippet is centred on the whole-word match (N5)", "port here",
                 res["results"][0]["snippet"] if res["results"] else "")

        code, res = _recall_json(["--query", "what is the port for this", "--vaults", "floor"])
        check("stop words are not terms", res.get("terms"), ["port"])
        code, res = _recall_json(["--query", "what is the", "--vaults", "floor"])
        check("stop words are not terms: stop words only",
              (code, res.get("terms"), res["results"]), (0, [], []))
        code, res = _recall_json(["--query", "with and from", "--vaults", "floor"])
        check("stop words are not terms: with/and/from", res.get("terms"), [])

        code, res = _recall_json(["--query", "bridge port collision", "--vaults", "floor"])
        check("floor drops a one-word match", _paths(res), ["note-b.md"])
        check("floor drops a one-word match: below_floor", res.get("below_floor"), 1)
        check("floor drops a one-word match: need", res.get("need"), 2)
        check("floor drops a one-word match: matched",
              [r.get("matched") for r in res["results"]], [2])
        code, res = _recall_json(["--query", "bridge port collision", "--vaults", "floor",
                                  "--min-terms", "1"])
        check("floor drops a one-word match: --min-terms 1 keeps both", sorted(_paths(res)),
              ["note-a.md", "note-b.md"])
        code, res = _recall_json(["--query", "port", "--vaults", "floor", "--min-terms", "5"])
        check("floor drops a one-word match: --min-terms is capped at the term count",
              (res.get("need"), len(res["results"])), (1, 2))

        code, res = _recall_json(["--query", "widget", "--vaults", "kinds"])
        check("concept outranks a higher-scoring session", _paths(res),
              ["wiki/concepts/c.md", "wiki/decisions/D-001 - d.md", "wiki/other.md",
               "wiki/sessions/Session - a.md"])
        check("concept outranks a higher-scoring session: kinds",
              [r.get("kind") for r in res["results"]], ["concept", "decision", "other", "session"])

        for spelled in ("crew", "CREW", " crew "):
            code, res = _recall_json(["--query", "gizmo", "--vaults", "proj",
                                      "--project", spelled])
            check(f"stronger matches outrank project boost ({spelled!r})", _paths(res),
                  ["wiki/concepts/p3.md", "wiki/concepts/p2.md", "wiki/concepts/p1.md"])
            check(f"stronger matches outrank project boost ({spelled!r}): labels",
                  [r.get("project") for r in res["results"]], ["other", "none", "match"])
            check("project boost is 1.2 times log(2)", res["results"][2]["score"], 0.83)
        check("no project never hides a note", res["results"][1].get("project"), "none")
        code, res = _recall_json(["--query", "gizmo", "--vaults", "proj"])
        check("without --project every note is none",
              [r.get("project") for r in res["results"]], ["none", "none", "none"])
        check("without --project the order is score", _paths(res)[0], "wiki/concepts/p3.md")
        code, res = _recall_json(["--query", "gizmo", "--vaults", "proj",
                                  "--project", "foo,crew", "--project", "bar"])
        check("--project is comma-separated and repeatable", res.get("project"),
              ["foo", "crew", "bar"])
        check("--project is comma-separated and repeatable: still matches",
              res["results"][2]["project"], "match")

        code, res = _recall_json(["--query", "gadget", "--vaults", "fold", "--project", "crew"])
        check("project by folder", [r.get("project") for r in res["results"]], ["match"])

        code, res = _recall_json(["--query", "vault recall ranking", "--vaults", "dirc",
                                  "--project", "crew"])
        check("the direction's case", _paths(res), ["wiki/concepts/Recall ranking.md"])

        code, res = _recall_json(["--query", "sprocket", "--vaults", "pbeta,palpha",
                                  "--project", "crew"])
        check("vault priority still wins", [(r["vault"], r.get("kind")) for r in res["results"]],
              [("pbeta", "session"), ("palpha", "concept")])

        after = {n: tree_snapshot(p) for n, p in vaults.items()}
        check("recall is still read-only", after, before)


# --- gardener: bound, ack only after write, hosts, lock, owned commits ----------------

PROCESSOR = r'''
import os, sys
vault, ident, mode = sys.argv[1], sys.argv[2], sys.argv[3]
rel = "wiki/daily/" + ident + ".md"
if mode == "existing":
    rel = "wiki/existing.md"   # names a file that is already there, touches nothing
if mode in ("ok", "fail", "misreport", "crash"):
    os.makedirs(os.path.join(vault, "wiki", "daily"), exist_ok=True)
    with open(os.path.join(vault, rel), "w") as fh:
        fh.write("---\nsession_id: " + ident + "\n---\ndigest for " + ident + "\n")
if mode == "misreport":
    rel = "wiki/concepts/somewhere-else.md"   # wrote the daily note, reports another path
if mode == "moved":
    # What happened on 2026-09-23: the note was written under the vault's own
    # <org>/<project> folder (anew/anew), reported there, and Obsidian's
    # auto-note-mover moved it to wiki/concepts/ (first tag #concept) before
    # the processor exited.
    rel = "wiki/concepts/anew/anew/AWS VPN Client checksums its script.md"
    os.makedirs(os.path.join(vault, os.path.dirname(rel)), exist_ok=True)
    with open(os.path.join(vault, rel), "w") as fh:
        fh.write("---\ntags:\n  - concept\nsession_id: " + ident + "\n---\nnote for "
                  + ident + "\n")
    os.replace(os.path.join(vault, rel),
               os.path.join(vault, "wiki", "concepts", os.path.basename(rel)))
if mode == "counted":
    with open(os.path.join(os.path.dirname(vault), "processor-ran"), "a") as fh:
        fh.write(ident + "\n")
if mode == "unrelated":
    # Nothing this item's own work: stands in for Obsidian sync or another
    # plugin touching an unrelated file in the same before/after window.
    os.makedirs(os.path.join(vault, "wiki"), exist_ok=True)
    with open(os.path.join(vault, "wiki", "unrelated.md"), "w") as fh:
        fh.write("touched by something with no relation to this item\n")
if mode == "crash":
    print("Error: Reached max turns (40)")
    sys.stderr.write("boom on stderr\n")
    sys.exit(1)
if mode not in ("nothing", "unrelated"):
    print("GARDENER-WROTE: " + rel)
sys.exit(1 if mode == "fail" else 0)
'''

# Stands in for the `claude` CLI on PATH, so the DEFAULT processor argv is what
# runs. It behaves like crew's hooks did inside the vault unless the argv turns
# every hook off: SessionStart creates `.crew/config.json` in its cwd, and the
# capture hook queues the processor's own session.
FAKE_CLAUDE = r'''
import json, os, re, sys
argv = sys.argv[1:]
settings = {}
if "--settings" in argv:
    settings = json.loads(argv[argv.index("--settings") + 1])
prompt = sys.stdin.buffer.read().decode("utf-8")
match = re.search(r"session_id: ([A-Za-z0-9_.-]+)", prompt)
ident = match.group(1) if match else "unknown"
out = os.environ["FAKE_CLAUDE_RECORD"]
with open(out, "w") as fh:
    json.dump({"argv": argv, "prompt": prompt, "CREW_HOOKS": os.environ.get("CREW_HOOKS"),
               "OBSIDIAN_VAULT_GARDENER": os.environ.get("OBSIDIAN_VAULT_GARDENER")}, fh)
if settings.get("disableAllHooks") is not True:
    os.makedirs(".crew", exist_ok=True)
    with open(os.path.join(".crew", "config.json"), "w") as fh:
        fh.write("{}\n")
os.makedirs(os.path.join("wiki", "daily"), exist_ok=True)
with open(os.path.join("wiki", "daily", "fake.md"), "a") as fh:
    fh.write("---\nsession_id: " + ident + "\n---\ndigest\n")
print("GARDENER-WROTE: wiki/daily/fake.md")
'''


def _claude_stub(bindir, source):
    """A `claude` on PATH: on Windows a claude.cmd launcher, as npm installs."""
    script = os.path.join(bindir, "claude" if os.name == "posix" else "fake_claude.py")
    with open(script, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(f"#!{sys.executable}\n" + source)
    if os.name == "posix":
        os.chmod(script, 0o755)
        return
    with open(os.path.join(bindir, "claude.cmd"), "w", encoding="utf-8", newline="\r\n") as fh:
        fh.write(f'@echo off\n"{sys.executable}" "{script}" %*\n')


# A CLI from before --effort: rejects it, and works without it.
OLD_CLAUDE = r'''
import sys
if "--effort" in sys.argv:
    print("error: unknown option '--effort'", file=sys.stderr)
    raise SystemExit(1)
''' + FAKE_CLAUDE


def _t_old_cli_retries_without_effort():
    with Sandbox() as sb:
        vault, _, _ = _garden_fixture(sb, 1)
        bindir = os.path.join(sb.tmp, "bin")
        os.makedirs(bindir)
        _claude_stub(bindir, OLD_CLAUDE)
        record = os.path.join(sb.tmp, "fake-claude.json")
        saved = {k: os.environ.get(k) for k in ("PATH", "FAKE_CLAUDE_RECORD")}
        os.environ["PATH"] = bindir + os.pathsep + os.environ.get("PATH", "")
        os.environ["FAKE_CLAUDE_RECORD"] = record
        try:
            found = os.path.normcase(shutil.which("claude") or "")
            if not found.startswith(os.path.normcase(bindir)):
                FAILURES.append(f"the stub is not what PATH resolves ({found}) - not run")
                return
            summary = vault_garden.garden_run(vault)
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        got = json.loads(_read_or_none(record) or "{}").get("argv", [])
        check_true("the retry drops --effort and its value",
                   bool(got) and "--effort" not in got and "high" not in got)
        check("the item is acked on the retry", summary["acked"], ["s0"])
        check_in("and the retry is logged", "retrying once without it",
                 _read_or_none(vault_garden.log_path()) or "")


# A CLI that fails for its own reason while its output happens to carry the
# --effort text. FAKE_FAIL_MODE picks where; every call is counted.
QUOTING_CLAUDE = r'''
import os, sys
with open(os.environ["FAKE_CLAUDE_RECORD"], "a") as fh:
    fh.write("call\n")
err = "error: unknown option '--effort'"
mode = os.environ["FAKE_FAIL_MODE"]
if mode == "on-stdout":
    print("the transcript says: " + err)
    print("API Error: overloaded", file=sys.stderr)
elif mode == "inside-stderr":
    print("Error: hook output was: " + err, file=sys.stderr)
elif mode == "with-stdout":
    print("partial answer")
    print(err, file=sys.stderr)
elif mode == "after-other-error":
    print("API Error: overloaded", file=sys.stderr)
    print(err, file=sys.stderr)
elif mode == "did-you-mean":
    if "--effort" in sys.argv:
        print(err, file=sys.stderr)
        print("(Did you mean --error?)", file=sys.stderr)
raise SystemExit(1)
'''


def _t_effort_retry_only_on_the_clis_own_error():
    for mode, calls in (("on-stdout", 1), ("inside-stderr", 1), ("with-stdout", 1),
                        ("after-other-error", 1), ("did-you-mean", 2)):
        with Sandbox() as sb:
            vault, _, _ = _garden_fixture(sb, 1)
            bindir = os.path.join(sb.tmp, "bin")
            os.makedirs(bindir)
            _claude_stub(bindir, QUOTING_CLAUDE)
            record = os.path.join(sb.tmp, "calls.txt")
            saved = {k: os.environ.get(k)
                     for k in ("PATH", "FAKE_CLAUDE_RECORD", "FAKE_FAIL_MODE")}
            os.environ["PATH"] = bindir + os.pathsep + os.environ.get("PATH", "")
            os.environ["FAKE_CLAUDE_RECORD"] = record
            os.environ["FAKE_FAIL_MODE"] = mode
            try:
                found = os.path.normcase(shutil.which("claude") or "")
                if not found.startswith(os.path.normcase(bindir)):
                    FAILURES.append(f"the stub is not what PATH resolves ({found}) - not run")
                    return
                vault_garden.garden_run(vault)
            finally:
                for k, v in saved.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v
            check(f"processor calls when the --effort text is {mode}",
                  len((_read_or_none(record) or "").splitlines()), calls)


# Starts a grandchild that writes `late` after a delay unless it is killed.
TREE = r'''
import subprocess, sys, time
late = sys.argv[1]
subprocess.Popen([sys.executable, "-c",
                  "import time; open(%r, 'w').close(); time.sleep(6); open(%r, 'w').close()"
                  % (late + ".started", late)])
time.sleep(60)
'''


def _t_timeout_kills_the_process_tree():
    with Sandbox() as sb:
        late = os.path.join(sb.tmp, "late")
        bindir = os.path.join(sb.tmp, "bin")
        os.makedirs(bindir)
        _claude_stub(bindir, TREE)
        launcher = os.path.join(bindir, "claude" if os.name == "posix" else "claude.cmd")
        began = time.monotonic()
        ok, _, detail = vault_garden.run_processor([launcher, late], sb.tmp, 3, "p\n")
        check("a hung processor is not ok", ok, False)
        check_in("and is reported as timed out", "timed out", detail)
        check_true("the grandchild had started", os.path.exists(late + ".started"))
        time.sleep(max(0, 11 - (time.monotonic() - began)))
        check_true("the grandchild was killed with its launcher", not os.path.exists(late))


def _t_set_aside_after_three_failures():
    with Sandbox() as sb:
        vault, tdir, proc = _garden_fixture(sb, 1)
        crash = json.loads(_proc(proc, "crash"))
        for attempt in (1, 2):
            summary = vault_garden.garden_run(vault, max_items=1, processor=crash)
            check(f"attempt {attempt} does not set the item aside", summary["set_aside"], [])
        summary = vault_garden.garden_run(vault, max_items=1, processor=crash)
        check("the third failure sets it aside", summary["set_aside"], ["s0"])
        # A second item arrives; items that already failed are tried after fresh ones.
        with open(os.path.join(vault, "inbox", "pending-reflect.hosta.md"), "a",
                  encoding="utf-8") as fh:
            fh.write(_queue_line("s1", os.path.join(tdir, "s0.jsonl"), "2026-09-20 10:01"))
        summary = vault_garden.garden_run(vault, max_items=1,
                                          processor=json.loads(_proc(proc, "ok")))
        check("a set-aside item frees its slot", summary["acked"], ["s1"])
        check("and is still named by the run", summary["set_aside"], ["s0"])
        code, _ = run_cli(["garden-run", "--processor", _proc(proc, "ok")])
        check("garden-run exits non-zero while an item is set aside", code, 1)
        code, _ = run_cli(["drain", "--apply", "--processor", _proc(proc, "ok")])
        check("so does drain --apply", code, 1)
        check_true("it is not acked", "- s0 |" not in _ledger_text(vault))
        _, out = run_cli(["queue"])
        check_in("queue shows it", "s0   [set aside after 3 failures]", out)
        _, out = run_cli(["queue", "--json", "--max", "5"])
        check("queue --json lists it apart", (json.loads(out)["set_aside"],
                                              json.loads(out)["items"]), (["s0"], []))
        _, out = run_cli(["drain"])
        check_in("drain counts it", "1 set aside after 3 failures, 0 unresolved", out)
        os.remove(vault_garden.failures_path(vault))
        os.remove(os.path.join(vault, "wiki", "daily", "s0.md"))  # what the crashes wrote
        summary = vault_garden.garden_run(vault, processor=json.loads(_proc(proc, "ok")))
        check("deleting its lines retries it", summary["acked"], ["s0"])


def _t_unfair_failures_do_not_count():
    with Sandbox() as sb:
        vault, _, _ = _garden_fixture(sb, 1)
        for _ in range(3):
            vault_garden.garden_run(vault, processor=[os.path.join(sb.tmp, "no-such-program")])
        check("a processor that cannot start counts nothing",
              vault_garden.failure_counts(vault), {})
    # pylint: disable=protected-access
    check("a later item's timeout is not counted",
          vault_garden._blames_item("timed out after 3s", False), False)
    check("the first item's timeout is",
          vault_garden._blames_item("timed out after 600s", True), True)


def _t_batch_processor_refuses_cmd_metacharacters():
    with Sandbox() as sb:
        vault, tdir, _ = _garden_fixture(sb, 1)
        # No space in the name, so list2cmdline would not quote it.
        hostile = os.path.join(tdir, "a&md,pwned")
        os.makedirs(hostile)
        transcript = os.path.join(hostile, "evil.jsonl")
        with open(transcript, "w", encoding="utf-8") as fh:
            fh.write("{}\n")
        with open(os.path.join(vault, "inbox", "pending-reflect.hosta.md"), "w",
                  encoding="utf-8") as fh:
            fh.write(_queue_line("evil", transcript))
        bindir = os.path.join(sb.tmp, "bin")
        os.makedirs(bindir)
        ran = os.path.join(sb.tmp, "stub-ran")
        _claude_stub(bindir, f"open({ran!r}, 'w').close()\n")
        launcher = os.path.join(bindir, "claude.cmd")
        saved = shutil.which
        shutil.which = lambda name, *a, **k: launcher if name == "claude" else saved(name, *a, **k)
        try:
            for _ in range(vault_garden.MAX_FAILURES):
                summary = vault_garden.garden_run(vault)
            code, _ = run_cli(["garden-run"])
            drain_code, drain_out = run_cli(["drain", "--apply"])
        finally:
            shutil.which = saved
        check("the item is refused", summary["refused"], ["evil"])
        check("and not run, so not left queued as a failure", summary["failed"], [])
        check("a refusal is not counted", vault_garden.failure_counts(vault), {})
        check_true("the processor never started", not os.path.exists(ran))
        check_true("nothing was injected", not os.path.exists(os.path.join(vault, "pwned")))
        check("garden-run exits non-zero", code, 1)
        check("drain --apply exits non-zero", drain_code, 1)
        check_in("and says why", "cmd.exe would interpret", drain_out)
        item = {"id": "s0", "text": "x", "transcript": transcript}
        check("a non-batch processor is not refused", vault_garden.refused_for_batch(
            [sys.executable, "{transcript}"], vault, item), False)
        for bad in "&|<>^%!()\"":
            check(f"a batch processor refuses {bad!r}", vault_garden.refused_for_batch(
                ["x.BAT", "{transcript}"], vault, dict(item, transcript="a" + bad)), True)


def _t_only_the_first_items_timeout_counts():
    with Sandbox() as sb:
        vault, _, _ = _garden_fixture(sb, 2)
        saved = vault_garden.run_processor
        vault_garden.run_processor = lambda *a, **k: (False, [], "timed out after 3s")
        try:
            vault_garden.garden_run(vault)
        finally:
            vault_garden.run_processor = saved
        check("the run counts the first item's timeout, not the second's",
              vault_garden.failure_counts(vault), {"s0": 1})


def _queue_line(sid, transcript, ts="2026-09-20 10:00"):
    return f"- [ ] {ts} | SessionEnd | session={sid} | cwd=/w | transcript={transcript}\n"


def _garden_fixture(sb, count, host="hosta", legacy=None):
    vault = sb.vault("mem")
    tdir = os.path.join(sb.tmp, "transcripts")
    os.makedirs(tdir, exist_ok=True)
    lines = []
    for n in range(count):
        t = os.path.join(tdir, f"s{n}.jsonl")
        with open(t, "w", encoding="utf-8") as fh:
            fh.write("{}\n")
        lines.append(_queue_line(f"s{n}", t, f"2026-09-20 10:{n:02d}"))
    os.makedirs(os.path.join(vault, "inbox"), exist_ok=True)
    with open(os.path.join(vault, "inbox", f"pending-reflect.{host}.md"), "w",
              encoding="utf-8") as fh:
        fh.write("# queue\n\n" + "".join(lines))
    if legacy is not None:
        with open(os.path.join(vault, "inbox", "pending-reflect.md"), "w",
                  encoding="utf-8") as fh:
            fh.write(legacy)
    sb.write_config({"vaults": {"mem": {"path": vault, "role": "primary", "default": True}},
                     "gardener": {"host": "hosta"}})
    proc = os.path.join(sb.tmp, "proc.py")
    with open(proc, "w", encoding="utf-8") as fh:
        fh.write(PROCESSOR)
    return vault, tdir, proc


def _proc(proc, mode):
    return json.dumps([sys.executable, proc, "{vault}", "{id}", mode])


class _FakeRun:
    """A clock the fake processor advances, so a run's time limit is exercised
    without waiting. `cost` maps an item id to the seconds its processor takes;
    "hang" uses whatever the run has left and reports a timeout."""

    def __init__(self, cost):
        self.now = 0.0
        self.cost = cost
        self.real = vault_garden.run_processor

    def clock(self):
        return self.now

    def run(self, argv, vault, timeout, prompt=None):
        ident = argv[argv.index("ok") - 1] if "ok" in argv else argv[-2]
        cost = self.cost.get(ident, 200)
        if cost == "hang" or cost > timeout:
            self.now += timeout
            return False, [], f"timed out after {int(timeout)}s; "
        self.now += cost
        return self.real(argv, vault, timeout, prompt)


def _limit_run(vault, proc, fake, max_items=5):
    saved = vault_garden.run_processor
    vault_garden.run_processor = fake.run
    try:
        return vault_garden.garden_run(vault, max_items=max_items,
                                       processor=json.loads(_proc(proc, "ok")),
                                       clock=fake.clock)
    finally:
        vault_garden.run_processor = saved


def _t_limit_stop_after_work_is_success():
    with Sandbox() as sb:
        vault, _, proc = _garden_fixture(sb, 4)
        fake = _FakeRun({"s0": 200, "s1": 200, "s2": 250})   # s2 is cut off at 600s
        summary = _limit_run(vault, proc, fake)
        check("two items acked", summary["acked"], ["s0", "s1"])
        check("the third was cut off, the fourth never started, none failed",
              (summary["failed"], vault_garden.failure_counts(vault)), ([], {}))
        check("the limit stop names what is left",
              summary["stopped_on_limit"], {"after_seconds": 600, "left": ["s2", "s3"]})
        check("both stay queued", [i["id"] for i in vault_garden.read_queue(vault)],
              ["s2", "s3"])
        check("a limit stop after useful work is not a failed run",
              vault_garden._run_failed(summary), False)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            vault_garden._print_summary(summary)
        check_in("and the summary says so plainly",
                 "stopped on the run limit after 600s; 2 item(s) left in the queue: s2, s3",
                 out.getvalue())

        orig = vault_garden.garden_run
        fake2 = _FakeRun({"s2": 200, "s3": 200})
        vault_garden.run_processor = fake2.run
        vault_garden.garden_run = lambda *a, **k: orig(*a, clock=fake2.clock, **k)
        try:
            code, out = run_cli(["garden-run", "--processor", _proc(proc, "ok")])
        finally:
            vault_garden.run_processor = fake2.real
            vault_garden.garden_run = orig
        check("garden-run exits 0 when the queue then drains", code, 0)

    with Sandbox() as sb:
        vault, _, proc = _garden_fixture(sb, 6)
        fake = _FakeRun({f"s{n}": 200 for n in range(6)})
        orig = vault_garden.garden_run
        vault_garden.run_processor = fake.run
        vault_garden.garden_run = lambda *a, **k: orig(*a, clock=fake.clock, **k)
        try:
            code, out = run_cli(["drain", "--apply", "--batches", "1",
                                 "--processor", _proc(proc, "ok")])
        finally:
            vault_garden.run_processor = fake.real
            vault_garden.garden_run = orig
        check("drain exits 0 on a limit stop after useful work", code, 0)
        check_in("and prints the limit line", "stopped on the run limit after 600s; "
                 "2 item(s) left in the queue: s3, s4", out)


def _t_limit_stop_real_failures_stay_non_zero():
    with Sandbox() as sb:
        vault, _, proc = _garden_fixture(sb, 3)
        summary = _limit_run(vault, proc, _FakeRun({"s0": "hang"}))
        check("a timeout on the item that had the whole run fails the run",
              (vault_garden._run_failed(summary), [f["id"] for f in summary["failed"]]),
              (True, ["s0"]))
        check("and counts against it", vault_garden.failure_counts(vault), {"s0": 1})

    with Sandbox() as sb:
        vault, _, proc = _garden_fixture(sb, 2)
        summary = vault_garden.garden_run(vault, processor=json.loads(_proc(proc, "crash")))
        check("a processor crash fails the run", vault_garden._run_failed(summary), True)
        summary = vault_garden.garden_run(vault, processor=json.loads(_proc(proc, "nothing")))
        check("a run that distils nothing fails", vault_garden._run_failed(summary), True)

    with Sandbox() as sb:
        vault, _, proc = _garden_fixture(sb, 2)
        fake = _FakeRun({"s0": 100})
        saved = vault_garden.run_processor
        vault_garden.run_processor = lambda argv, v, t, p=None: (
            (False, [], "processor exited 3; boom") if "s0" in argv else fake.run(argv, v, t, p))
        try:
            summary = vault_garden.garden_run(vault, processor=json.loads(_proc(proc, "ok")),
                                              clock=fake.clock)
        finally:
            vault_garden.run_processor = saved
        check("an error exit fails the run even though a later item was fine",
              (summary["acked"], vault_garden._run_failed(summary)), (["s1"], True))

    with Sandbox() as sb:
        vault, _, proc = _garden_fixture(sb, 1)
        fake = _FakeRun({})
        summary = vault_garden.garden_run(vault, processor=json.loads(_proc(proc, "ok")),
                                          clock=fake.clock)
        summary["set_aside"] = ["s9"]
        check("a set-aside item fails the run", vault_garden._run_failed(summary), True)
        summary["set_aside"], summary["refused"] = [], ["s9"]
        check("a refused item fails the run", vault_garden._run_failed(summary), True)
        summary["refused"], summary["stopped_on_limit"] = [], {"after_seconds": 1, "left": ["s9"]}
        summary["acked"] = []
        check("a limit stop that distilled nothing fails the run",
              vault_garden._run_failed(summary), True)


def _t_item_that_cannot_fit_is_not_started():
    with Sandbox() as sb:
        vault, _, proc = _garden_fixture(sb, 2)
        fake = _FakeRun({"s0": 500})           # 100s left: below MIN_START_SECONDS
        summary = _limit_run(vault, proc, fake)
        check("only the first ran", summary["acked"], ["s0"])
        check("the second was not started, not failed, not counted",
              (summary["failed"], vault_garden.failure_counts(vault), summary["not_started"]),
              ([], {}, 1))
        check("it is named as left", summary["stopped_on_limit"]["left"], ["s1"])
        check("and the run succeeds", vault_garden._run_failed(summary), False)
        check("the floor is a named constant", vault_garden.MIN_START_SECONDS, 120)


def _t_oversized_front_item_does_not_starve_the_queue():
    with Sandbox() as sb:
        vault, _, proc = _garden_fixture(sb, 4)
        fake = _FakeRun({"s0": "hang", "s1": 200, "s2": 200, "s3": 200})
        first = _limit_run(vault, proc, fake)
        check("run 1: the oversized item had the whole run and failed",
              ([f["id"] for f in first["failed"]], first["acked"]), (["s0"], []))
        fake.now = 0
        second = _limit_run(vault, proc, fake)
        check("run 2: the small items go first and drain",
              second["acked"], ["s1", "s2", "s3"])
        check("the oversized item is still queued with one failure",
              ([i["id"] for i in vault_garden.read_queue(vault)],
               vault_garden.failure_counts(vault)), (["s0"], {"s0": 1}))
        fake.now = 0
        third = _limit_run(vault, proc, fake)
        fake.now = 0
        fourth = _limit_run(vault, proc, fake)
        check("it is retried alone and set aside after three failures, with a reason",
              (vault_garden.failure_counts(vault), fourth["set_aside"] or third["set_aside"]),
              ({"s0": 3}, ["s0"]))


def _t_garden_bound():
    with Sandbox() as sb:
        vault, _, proc = _garden_fixture(sb, 6)
        check("six queued", len(vault_garden.read_queue(vault)), 6)
        code, out = run_cli(["garden-run", "--processor", _proc(proc, "ok"), "--json"])
        summary = json.loads(out[out.index("{"):])
        check("bounded run exits 0", code, 0)
        check("six queued -> exactly five processed", len(summary["acked"]), 5)
        check("oldest first", summary["acked"], ["s0", "s1", "s2", "s3", "s4"])
        check("one left", [i["id"] for i in vault_garden.read_queue(vault)], ["s5"])
        check("the sixth was not started", summary["not_started"], 1)

        code, out = run_cli(["garden-run", "--max", "50", "--processor", _proc(proc, "ok"),
                             "--json"])
        summary = json.loads(out[out.index("{"):])
        check("--max cannot raise the bound past five (1 left anyway)",
              len(summary["acked"]), 1)
        check("queue empty", vault_garden.read_queue(vault), [])

    with Sandbox() as sb:
        vault, _, proc = _garden_fixture(sb, 9)
        summary = vault_garden.garden_run(vault, max_items=99,
                                          processor=json.loads(_proc(proc, "ok")))
        check("garden_run() itself clamps max_items to five", len(summary["acked"]), 5)


def _t_garden_ack_after_write():
    with Sandbox() as sb:
        vault, _, proc = _garden_fixture(sb, 2)
        code, out = run_cli(["garden-run", "--processor", _proc(proc, "lie"), "--json"])
        summary = json.loads(out[out.index("{"):])
        check("a claimed-but-unwritten file acks nothing", summary["acked"], [])
        check("a lying processor exits 1", code, 1)
        check("both items stay queued", len(vault_garden.read_queue(vault)), 2)
        check_true("no ledger written", not os.path.exists(vault_garden.ledger_path(vault)))

        code, out = run_cli(["garden-run", "--processor", _proc(proc, "fail"), "--json"])
        summary = json.loads(out[out.index("{"):])
        check("a failing processor acks nothing even though it wrote", summary["acked"], [])
        check("items stay queued after a failed write", len(vault_garden.read_queue(vault)), 2)

        code, out = run_cli(["ack", "--id", "s0"])
        check("ack with no written file is refused", code, 1)
        code, out = run_cli(["ack", "--id", "s0", "--wrote", "wiki/nope.md"])
        check("ack naming a missing file is refused", code, 1)
        code, out = run_cli(["ack", "--id", "s0", "--wrote", "../outside.md"])
        check("ack naming a path outside the vault is refused", code, 1)
        empty = os.path.join(vault, "empty.md")
        with open(empty, "w", encoding="utf-8"):
            pass
        code, out = run_cli(["ack", "--id", "s0", "--wrote", "empty.md"])
        check("ack naming an empty file is refused", code, 1)
        code, out = run_cli(["ack", "--id", "s0", "--wrote", "wiki/daily/s0.md"])
        check("ack after a real write succeeds", code, 0)
        check("acked item leaves the queue", [i["id"] for i in vault_garden.read_queue(vault)],
              ["s1"])
        code, out = run_cli(["ack", "--id", "s0", "--wrote", "wiki/daily/s0.md"])
        check("acking twice is refused", code, 1)


def _t_garden_hosts_and_legacy():
    legacy = ("# old\n\n"
              + "- [x] 2026-01-01 09:00 | SessionEnd | session=old-done | cwd=/ | transcript=/x\n"
              + "- [ ] 2026-01-01 09:01 | SessionEnd | session=s1 | cwd=/ | transcript=/x\n"
              + "- [ ] 2026-01-01 09:02 | SessionEnd | session=old-pending | cwd=/ | "
                "transcript=/gone\n")
    with Sandbox() as sb:
        vault, _, proc = _garden_fixture(sb, 2, legacy=legacy)
        ids = [i["id"] for i in vault_garden.read_queue(vault)]
        check("legacy queue still read; checked-off skipped; duplicate id merged",
              sorted(ids), ["old-pending", "s0", "s1"])
        summary = vault_garden.garden_run(vault, processor=json.loads(_proc(proc, "ok")))
        check("a transcript missing on this host is unresolved, not processed",
              summary["unresolved_here"], ["old-pending"])
        check("and does not use up a slot", sorted(summary["acked"]), ["s0", "s1"])

    with Sandbox(host="hostb") as sb:
        _garden_fixture(sb, 1)
        code, out = run_cli(["garden-run", "--processor", "[\"true\"]"])
        check("a non-designated host refuses", code, 1)
        check_in("and names the designated host", "hosta", out)

    with Sandbox() as sb:
        vault, _, proc = _garden_fixture(sb, 1)
        check_true("lock taken", vault_garden.take_lock(vault))
        summary = vault_garden.garden_run(vault, processor=json.loads(_proc(proc, "ok")))
        check("a second concurrent run does nothing", summary.get("locked"), True)
        vault_garden.release_lock(vault)

    with Sandbox() as sb:
        vault, _, proc = _garden_fixture(sb, 3)
        # clock() calls: the run's deadline, item 0's outer per-item check, item
        # 0's post-snapshot check inside _process_item (both still under budget,
        # so it runs), then item 1's outer check - now past it.
        ticks = iter([0, 0, 0, 700, 700, 700])
        summary = vault_garden.garden_run(vault, processor=json.loads(_proc(proc, "ok")),
                                          clock=lambda: next(ticks))
        check("time bound: nothing starts once ten minutes are spent",
              (len(summary["acked"]), summary["not_started"]), (1, 2))


def _t_garden_owned_commit():
    if not shutil.which("git"):
        print("SKIP: git not on PATH - owned-commit case not run")
        return
    with Sandbox() as sb:
        vault, _, proc = _garden_fixture(sb, 1)
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
                   GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")

        def git(*args):
            return subprocess.run(["git", "-C", vault] + list(args), capture_output=True,
                                  text=True, env=env, check=False)
        git("init", "-q")
        git("add", "-A")
        git("commit", "-q", "-m", "base")
        with open(os.path.join(vault, "someone-else.md"), "w", encoding="utf-8") as fh:
            fh.write("staged by another writer\n")
        git("add", "someone-else.md")
        old = {k: os.environ.get(k) for k in env if k.startswith("GIT_")}
        os.environ.update({k: v for k, v in env.items() if k.startswith("GIT_")})
        try:
            summary = vault_garden.garden_run(vault, processor=json.loads(_proc(proc, "ok")),
                                              commit=True)
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        check("commit step succeeded", (summary["commit"] or (None,))[0], True)
        committed = git("show", "--name-only", "--format=", "HEAD").stdout.split()
        check("only the run's own files are committed", sorted(committed),
              sorted(["wiki/daily/s0.md", "inbox/reflected.hosta.md"]))
        staged = git("diff", "--cached", "--name-only").stdout.split()
        check("another writer's staged file is left staged", staged, ["someone-else.md"])


# --- schedule: generated units, never installed --------------------------------------

def _t_schedule():
    with Sandbox() as sb:
        vault = sb.vault("mem")
        sb.write_config({"vaults": {"mem": {"path": vault, "role": "primary"}}})
        home_before = tree_snapshot(sb.home)
        code, out = run_cli(["schedule", "--os", "cron", "--time", "03:15"])
        check("cron unit exits 0", code, 0)
        check_in("cron line at 03:15", "15 3 * * * ", out)
        check_in("cron line runs garden-run", "garden-run", out)
        check_in("cron install is printed, not run", "crontab -", out)
        check_in("cron line carries a PATH (cron's own PATH lacks claude)", "* * * PATH=", out)
        code, out = run_cli(["schedule", "--os", "systemd"])
        check_in("systemd service", "obsidian-gardener.service", out)
        check_in("systemd timer", "OnCalendar=*-*-* 02:23:00", out)
        check_in("systemd persistent", "Persistent=true", out)
        check_in("systemd unit carries a PATH", 'Environment="PATH=', out)
        check_in("systemd enable printed", "systemctl --user enable --now", out)
        code, out = run_cli(["schedule", "--os", "windows"])
        check_in("windows task", "Register-ScheduledTask -TaskName 'Obsidian Gardener'", out)
        check_in("windows daily trigger", "New-ScheduledTaskTrigger -Daily -At '02:23'", out)
        check_in("windows catch-up", "-StartWhenAvailable", out)
        check("printing units wrote nothing under HOME", tree_snapshot(sb.home), home_before)
        code, out = run_cli(["schedule", "--os", "cron", "--time", "25:00"])
        check("bad time is a usage error", code, 2)

        code, out = run_cli(["schedule", "--os", "cron", "--designate"])
        check("designate dry run exits 1", code, 1)
        check("designate dry run writes nothing", tree_snapshot(sb.home), home_before)
        code, out = run_cli(["schedule", "--os", "cron", "--designate", "--apply"])
        check("designate apply exits 0", code, 0)
        check("gardener.host written", sb.config()["gardener"]["host"], "hosta")
        check("vaults block survives", sb.config()["vaults"]["mem"]["role"], "primary")
        code, out = run_cli(["schedule", "--os", "cron", "--designate", "--apply"])
        check_in("designate is idempotent", "Nothing to change", out)


# --- capture: per-host queue, legacy de-duplication ------------------------------------

def _t_capture():
    with Sandbox() as sb:
        vault = sb.vault("mem", {"inbox/pending-reflect.md":
                                 "- [ ] 2026-01-01 00:00 | SessionEnd | session=legacy1 | "
                                 "cwd=/ | transcript=/t\n"})
        sb.write_config({"vaults": {"mem": {"path": vault, "role": "primary",
                                            "default": True}}})
        script = os.path.join(SCRIPTS, "vault_capture.py")

        def capture(sid, trigger="SessionEnd"):
            return subprocess.run([sys.executable, script, trigger],
                                  input=json.dumps({"session_id": sid, "cwd": "/w",
                                                    "transcript_path": "/t.jsonl"}),
                                  capture_output=True, text=True, env=dict(os.environ),
                                  check=False)
        capture("new1")
        capture("new1", "PreCompact")
        capture("legacy1")
        host_file = os.path.join(vault, "inbox", "pending-reflect.hosta.md")
        check_true("capture writes the per-host queue", os.path.isfile(host_file))
        with open(host_file, "rb") as fh:
            data = fh.read()
        check("one entry per session across triggers", data.count(b"session=new1 "), 1)
        check("a session already in the legacy queue is not queued again",
              data.count(b"session=legacy1 "), 0)
        check_true("capture output is LF only", b"\r" not in data)
        with open(os.path.join(vault, "inbox", "pending-reflect.md"), "r",
                  encoding="utf-8") as fh:
            check("legacy queue is not written", fh.read().count("session="), 1)
        os.environ["OBSIDIAN_VAULT_HOST"] = "hostb"
        capture("new2")
        check_true("a second host gets its own file",
                   os.path.isfile(os.path.join(vault, "inbox", "pending-reflect.hostb.md")))


def _t_capture_unknown_session():
    """session_id="?": refuse when there is nothing to distil or dedupe on;
    queue once, not once per invocation, when a transcript is present.

    Sabotage-tested by hand against the pre-fix `already_queued`, which
    returned False unconditionally for sid="?": both cases here go red
    against it - the no-transcript case because it queues a line instead of
    refusing, the with-transcript case because two invocations of the SAME
    transcript+trigger each queue their own line (2, not 1)."""
    with Sandbox() as sb:
        vault = sb.vault("mem")
        sb.write_config({"vaults": {"mem": {"path": vault, "role": "primary",
                                            "default": True}}})
        script = os.path.join(SCRIPTS, "vault_capture.py")
        host_file = os.path.join(vault, "inbox", "pending-reflect.hosta.md")

        def capture(payload, trigger="SessionEnd"):
            return subprocess.run([sys.executable, script, trigger],
                                  input=json.dumps(payload),
                                  capture_output=True, text=True, env=dict(os.environ),
                                  check=False)

        # No usable session id AND no transcript: refuse, log why, queue nothing.
        result = capture({"session_id": "?", "cwd": "/w", "transcript_path": "?"})
        check("an unparseable payload with nothing to dedupe on is not queued",
              os.path.isfile(host_file), False)
        check_in("and the reason is logged on stderr, not swallowed",
                 "no usable session id and no transcript path", result.stderr)

        # A transcript but no session id: queued once, even across two
        # invocations of the same event (the .sh/.ps1 twins on Windows, or a
        # hook that simply fires twice).
        transcript = os.path.join(sb.tmp, "t.jsonl")
        with open(transcript, "w", encoding="utf-8") as fh:
            fh.write("{}\n")
        payload = {"session_id": "?", "cwd": "/w", "transcript_path": transcript}
        capture(payload)
        capture(payload)
        check_true("a transcript with no session id IS queued", os.path.isfile(host_file))
        with open(host_file, "r", encoding="utf-8") as fh:
            data = fh.read()
        check("queued exactly once across two invocations, not twice",
              data.count(transcript), 1)
        check_in("the line still carries session=? (unusable, but not a reason to hide it)",
                 "session=? ", data)


# --- detect / install: three states, never installs on a dry run ------------------------

def _t_detect_install():
    saved = (vault_setup.which, vault_setup.run, vault_setup.exists)
    calls = []

    def fake(which_map, run_map, files):
        vault_setup.which = which_map.get
        vault_setup.exists = lambda p: p in files

        def run(argv, timeout=60):  # pylint: disable=unused-argument
            calls.append(argv)
            return run_map.get(argv[0], (1, ""))
        vault_setup.run = run
    try:
        with Sandbox():
            fake({"snap": "/usr/bin/snap"}, {"snap": (0, "obsidian 1.9")}, {"/snap/bin/obsidian"})
            check("snap install detected", vault_setup.detect("linux")["state"], "installed")
            calls.clear()
            code, out = run_cli(["install-obsidian", "--os", "linux", "--apply"])
            check("already installed: exit 0", code, 0)
            check_in("already installed: says so", "already installed", out)
            check("already installed: no install command run",
                  [c for c in calls if "install" in c], [])

            fake({"snap": "/usr/bin/snap"}, {"snap": (1, "")}, set())
            check("snap probe ran and found nothing -> missing",
                  vault_setup.detect("linux")["state"], "missing")
            calls.clear()
            code, out = run_cli(["install-obsidian", "--os", "linux"])
            check("dry run exits 1", code, 1)
            check_in("dry run prints the exact command", "sudo snap install obsidian --classic",
                     out)
            check("dry run runs no install", [c for c in calls if "install" in c], [])
            calls.clear()
            code, out = run_cli(["install-obsidian", "--os", "linux", "--apply"])
            check("apply runs exactly the printed command",
                  [c for c in calls if "install" in c],
                  [["sudo", "snap", "install", "obsidian", "--classic"]])

            fake({}, {}, set())
            check("no probe could run -> unknown, not missing",
                  vault_setup.detect("linux")["state"], "unknown")
            calls.clear()
            code, out = run_cli(["install-obsidian", "--os", "linux", "--apply"])
            check("unknown refuses to install", code, 1)
            check("unknown ran nothing", calls, [])

            fake({"winget": "winget"}, {"winget": (0, "No installed package found")}, set())
            check("winget without the id -> missing", vault_setup.detect("windows")["state"],
                  "missing")
            code, out = run_cli(["install-obsidian", "--os", "windows"])
            check_in("winget command", "winget install --id Obsidian.Obsidian -e", out)

            fake({"flatpak": "/usr/bin/flatpak"}, {"flatpak": (0, "")}, set())
            check("flatpak info exit 0 -> installed", vault_setup.detect("linux")["state"],
                  "installed")
    finally:
        vault_setup.which, vault_setup.run, vault_setup.exists = saved


def _t_create_vault_and_config_override():
    with Sandbox() as sb:
        target = os.path.join(sb.tmp, "fresh")
        code, out = run_cli(["create-vault", "--name", "fresh", "--path", target])
        check("create-vault dry run exits 1", code, 1)
        check_true("create-vault dry run creates nothing", not os.path.exists(target))
        code, out = run_cli(["create-vault", "--name", "fresh", "--path", target, "--apply"])
        check("create-vault apply exits 0", code, 0)
        check_true(".obsidian created", os.path.isdir(os.path.join(target, ".obsidian")))
        check("named in config", sb.config()["vaults"]["fresh"]["path"], target)
        code, out = run_cli(["create-vault", "--name", "fresh", "--path", target, "--apply"])
        check("create-vault is idempotent", code, 0)
        check_in("and says so", "Nothing to do", out)

        alt = os.path.join(sb.tmp, "alt-config.json")
        os.environ["OBSIDIAN_VAULT_CONFIG"] = alt
        try:
            check("OBSIDIAN_VAULT_CONFIG overrides the path", obsidian_common.config_path(), alt)
            obsidian_common.write_config({"vaults": {}})
            check_true("write_config honours the override", os.path.isfile(alt))
            check_true("and leaves no temp file behind",
                       not [f for f in os.listdir(sb.tmp) if ".tmp-" in f])
        finally:
            os.environ.pop("OBSIDIAN_VAULT_CONFIG", None)


# --- review round 1 regressions ----------------------------------------------------------

def _t_writers_primary_only():
    """An unmounted primary is refused, never replaced by a recall vault."""
    with Sandbox() as sb:
        recall = sb.vault("aaa-recall", {"note.md": "recall only\n"})
        missing = os.path.join(sb.tmp, "unmounted-primary")
        src = os.path.join(sb.tmp, "notes")
        os.makedirs(src)
        with open(os.path.join(src, "n.md"), "w", encoding="utf-8") as fh:
            fh.write("incoming\n")
        sb.write_config({"vaults": {"aaa-recall": {"path": recall, "role": "recall"},
                                    "zzz": {"path": missing, "role": "primary",
                                            "default": True}},
                         "gardener": {"host": "hosta"}})
        before = tree_snapshot(recall)
        check("writer_vault names the primary and no path",
              obsidian_common.writer_vault()[:2], ("zzz", None))

        proc = subprocess.run([sys.executable, os.path.join(SCRIPTS, "vault_capture.py"),
                               "SessionEnd"],
                              input=json.dumps({"session_id": "x1", "cwd": "/w",
                                                "transcript_path": "/t.jsonl"}),
                              capture_output=True, text=True, env=dict(os.environ), check=False)
        check("capture with an unmounted primary still exits 0", proc.returncode, 0)
        check_in("capture says why it wrote nothing", "not available", proc.stderr)
        code, out = run_cli(["import", "--source", src, "--apply"])
        check("import with an unmounted primary is refused", code, 2)
        check_in("import names the unavailable primary", "zzz", out)
        code, _ = run_cli(["garden-run", "--force-host", "--processor", '["true"]'])
        check("garden-run with an unmounted primary is refused", code, 2)
        code, _ = run_cli(["drain", "--apply", "--force-host"])
        check("drain with an unmounted primary is refused", code, 2)
        code, _ = run_cli(["ack", "--id", "x1", "--wrote", "note.md"])
        check("ack with an unmounted primary is refused", code, 2)
        check("the recall vault was not written by any writer", tree_snapshot(recall), before)

        sb.write_config({"vaults": {"aaa": {"path": recall},
                                    "zzz": {"path": missing, "default": True}}})
        check("pre-roles config: an unmounted default is not replaced either",
              obsidian_common.writer_vault()[:2], ("zzz", None))


def _t_garden_ack_needs_a_write():
    """Naming a file that already existed, untouched, proves nothing."""
    with Sandbox() as sb:
        vault, _, proc = _garden_fixture(sb, 1)
        existing = os.path.join(vault, "wiki", "existing.md")
        os.makedirs(os.path.dirname(existing), exist_ok=True)
        with open(existing, "w", encoding="utf-8") as fh:
            fh.write("was already here\n")
        code, out = run_cli(["garden-run", "--processor", _proc(proc, "existing"), "--json"])
        summary = json.loads(out[out.index("{"):])
        check("a no-op processor naming an existing file acks nothing", summary["acked"], [])
        check("and exits 1", code, 1)
        check("the item stays queued", len(vault_garden.read_queue(vault)), 1)
        check_in("the reason says unchanged", "unchanged", json.dumps(summary["failed"]))

        old = 1_600_000_000  # 2020 - before the fixture's 2026-09-20 capture stamp
        os.utime(existing, (old, old))
        code, out = run_cli(["ack", "--id", "s0", "--wrote", "wiki/existing.md"])
        check("manual ack of a file older than the capture is refused", code, 1)
        check_in("and says why", "before this session was captured", out)

        code, out = run_cli(["garden-run", "--processor", _proc(proc, "ok"), "--json"])
        summary = json.loads(out[out.index("{"):])
        check("a processor that really writes is still acked", summary["acked"], ["s0"])


HANG_HOOK = "#!/bin/sh\nsleep 900\n"


def _t_garden_commit_bounded():
    if not shutil.which("git") or os.name != "posix":
        print("SKIP: git or a POSIX shell missing - bounded-commit case not run")
        return
    with Sandbox() as sb:
        vault, _, proc = _garden_fixture(sb, 1)
        env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
        old = {k: os.environ.get(k) for k in env}
        os.environ.update(env)
        try:
            for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "base"]):
                subprocess.run(["git", "-C", vault] + args, capture_output=True, check=False)
            hook = os.path.join(vault, ".git", "hooks", "pre-commit")
            with open(hook, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(HANG_HOOK)
            os.chmod(hook, 0o755)
            started = time.monotonic()
            summary = vault_garden.garden_run(vault, processor=json.loads(_proc(proc, "ok")),
                                              seconds=4, commit=True)
            elapsed = time.monotonic() - started
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        check_true(f"a hanging pre-commit hook is cut off inside the bound ({elapsed:.1f}s)",
                   elapsed < 30)
        check("the commit is reported as not made", (summary["commit"] or (None,))[0], False)
        check_in("and says it timed out", "timed out", (summary["commit"] or ("", ""))[1])
        check_true("git's index.lock is not left behind",
                   not os.path.exists(os.path.join(vault, ".git", "index.lock")))


def _read_or_none(path):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return None


def _t_schedule_quoting():
    """Paths with ' space $(...) ` and % are passed as text, never executed."""
    if os.name != "posix":
        print("SKIP: POSIX shell missing - cron quoting case not run")
        return
    tmp = tempfile.mkdtemp(prefix="obsidian-quote-test-")
    try:
        weird = os.path.join(tmp, "it's a $(touch PWNED1) `touch PWNED2` 50% dir")
        os.makedirs(weird)
        fake_py = os.path.join(weird, "py thon")
        with open(fake_py, "w", encoding="utf-8", newline="\n") as fh:
            fh.write('#!/bin/sh\nprintf \'%s\\n\' "$@" > "$(dirname "$0")/argv.txt"\n')
        os.chmod(fake_py, 0o755)
        script = os.path.join(weird, "vault_ops.py")
        log = os.path.join(weird, "garden log.txt")
        shim = os.path.join(tmp, "shim")
        os.makedirs(shim)
        with open(os.path.join(shim, "crontab"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write('#!/bin/sh\n[ "$1" = "-l" ] && exit 1\ncat > "$CRONTAB_OUT"\n')
        os.chmod(os.path.join(shim, "crontab"), 0o755)

        unit = vault_garden.unit_text("cron", fake_py, script, "03:15", log,
                                      path_env="/usr/bin:/bin")
        command = unit["line"].split(" ", 5)[5].replace("\\%", "%")
        subprocess.run(["sh", "-c", command], cwd=tmp, check=False)
        check("cron line passes each path as one argument",
              (_read_or_none(os.path.join(weird, "argv.txt")) or "").splitlines(),
              [script, "garden-run"])
        check_true("cron line appends to the quoted log path", os.path.isfile(log))

        installed = os.path.join(tmp, "installed-crontab")
        subprocess.run(["sh", "-c", unit["install"][0]], cwd=tmp, check=False,
                       env=dict(os.environ, PATH=shim + os.pathsep + os.environ["PATH"],
                                CRONTAB_OUT=installed))
        check("install writes the line verbatim", _read_or_none(installed), unit["line"] + "\n")
        check_true("nothing in a path was executed at run or install time",
                   not any(n.startswith("PWNED") for n in os.listdir(tmp) + os.listdir(weird)))

        service = vault_garden.unit_text("systemd", fake_py, script, "03:15", log,
                                         path_env="/usr/bin:/bin")["files"]
        text = next(v for k, v in service.items() if k.endswith(".service"))
        check_in("systemd: $ is doubled, so no variable expansion", "$$(touch PWNED1)", text)
        check_in("systemd: % is doubled, so no specifier expansion", "50%% dir", text)

        win = vault_garden.unit_text("windows", fake_py, script, "03:15", log)
        pwsh = shutil.which("pwsh")
        if not pwsh:
            print("SKIP: pwsh not on PATH - PowerShell literal case not run")
            return
        match = re.search(r"-Execute ('(?:[^']|'')*') -Argument ('(?:[^']|'')*')",
                          win["install"][0])
        check_true("windows install carries two PowerShell literals", match is not None)
        if match:
            probe = (f"[Console]::Out.Write({match.group(1)} + [char]10 + "
                     f"{match.group(2)})")
            # Its own startup-profile cache (L-0557): no shared ~/.cache/powershell.
            got = subprocess.run([pwsh, "-NoProfile", "-NonInteractive", "-Command", probe],
                                 cwd=tmp, capture_output=True, text=True, check=False,
                                 env=dict(os.environ,
                                          XDG_CACHE_HOME=os.path.join(tmp, "xdg-cache"))
                                 ).stdout
            check("PowerShell reads -Execute and -Argument back as the exact text",
                  got.split("\n"), [fake_py, subprocess.list2cmdline([script, "garden-run"])])
            check_true("and executed nothing", not any(n.startswith("PWNED")
                                                        for n in os.listdir(tmp)))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _t_import_containment_and_suffix_idempotence():
    with Sandbox() as sb:
        primary = sb.vault("mem", {"imported/notes/clash.md": "ORIGINAL\n"})
        src = os.path.join(sb.tmp, "notes")
        os.makedirs(src)
        with open(os.path.join(src, "clash.md"), "w", encoding="utf-8") as fh:
            fh.write("incoming clash\n")
        sb.write_config({"vaults": {"mem": {"path": primary, "role": "primary",
                                            "default": True}}})

        code, _ = run_cli(["import", "--source", src, "--apply", "--suffix-collisions"])
        check("first suffixed import writes", code, 0)
        snap = tree_snapshot(primary)
        code, out = run_cli(["import", "--source", src, "--apply", "--suffix-collisions",
                             "--json"])
        report = json.loads(out[:out.rindex("}") + 1])
        check("second suffixed import is a no-op", report["counts"], {"already-imported": 1})
        check("...and writes nothing", tree_snapshot(primary), snap)
        check_true("no (imported 2) copy",
                   not os.path.exists(os.path.join(primary, "imported", "notes",
                                                   "clash (imported 2).md")))

        with open(os.path.join(src, "clash.md"), "w", encoding="utf-8") as fh:
            fh.write("incoming clash, edited since\n")
        code, out = run_cli(["import", "--source", src, "--apply", "--suffix-collisions",
                             "--json"])
        report = json.loads(out[:out.rindex("}") + 1])
        check("a changed source is imported again beside the old copy",
              report["counts"], {"write-suffixed": 1})

    if not hasattr(os, "symlink"):
        return
    with Sandbox() as sb:
        primary = sb.vault("mem")
        outside = os.path.join(sb.tmp, "outside")
        os.makedirs(outside)
        os.makedirs(os.path.join(primary, "imported"))
        try:
            os.symlink(outside, os.path.join(primary, "imported", "notes"))
        except OSError:
            print("SKIP: cannot create a symlink here - containment case not run")
            return
        src = os.path.join(sb.tmp, "notes")
        os.makedirs(os.path.join(src, "sub"))
        for rel in ("a.md", os.path.join("sub", "b.md")):
            with open(os.path.join(src, rel), "w", encoding="utf-8") as fh:
                fh.write("x\n")
        sb.write_config({"vaults": {"mem": {"path": primary, "role": "primary",
                                            "default": True}}})
        code, out = run_cli(["import", "--source", src, "--apply", "--json"])
        report = json.loads(out[:out.rindex("}") + 1])
        check("an import through a symlinked dir exits 1", code, 1)
        check("every file is refused as outside-vault", report["counts"], {"outside-vault": 2})
        check("nothing was created outside the vault", os.listdir(outside), [])


def _t_adopt_every_vault_gets_a_role():
    with Sandbox() as sb:
        a = sb.vault("alpha")
        b = sb.vault("beta")
        c = sb.vault("gamma")
        sb.write_config({"vaults": {"alpha": {"path": a}, "beta": {"path": b}}})
        with open(obsidian_common.obsidian_app_json_path(), "w", encoding="utf-8") as fh:
            json.dump({"vaults": {"id-gamma": {"path": c}}}, fh)
        before = sb.config_bytes()
        code, out = run_cli(["adopt", "--role", "alpha=primary", "--apply"])
        check("a primary with other vaults unassigned is refused", code, 2)
        check_in("the unassigned vaults are listed", "beta, gamma", out)
        check("...and nothing is written", sb.config_bytes(), before)
        code, out = run_cli(["adopt", "--role", "alpha=primary", "--role", "beta=recall",
                             "--apply"])
        check("a discovered-only vault left unassigned is refused too", code, 2)
        check_in("and named", "gamma", out)
        sb.write_config({"vaults": {"alpha": {"path": a, "role": "primary", "default": True},
                                    "beta": {"path": b}}})
        code, out = run_cli(["adopt"])
        check("listing a partly assigned config fails", code, 1)
        check_in("and names the gap", "no role", out)


# --- T7: ack by vault snapshot, stderr, dedupe, reconcile, hooks off ------------------

def _ledger_text(vault):
    return _read_or_none(vault_garden.ledger_path(vault)) or ""


def _session_page(vault, sid, name="Session - already distilled 2026-09-23.md"):
    path = os.path.join(vault, "wiki", "sessions", name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(f'---\ntype: session\ntitle: "x"\nsession_id: "{sid}"\n---\n\n# x\n')
    return "wiki/sessions/" + name


def _t_garden_acks_on_what_changed_not_what_was_reported():
    with Sandbox() as sb:
        vault, _, proc = _garden_fixture(sb, 1)
        summary = vault_garden.garden_run(vault, processor=json.loads(_proc(proc, "misreport")))
        check("a processor that reports a different path than it wrote is acked",
              summary["acked"], ["s0"])
        check("the run's written list is what changed, not what was reported",
              summary["written"], ["wiki/daily/s0.md"])
        check_in("the ledger records the file that really changed",
                 "notes=wiki/daily/s0.md", _ledger_text(vault))


def _t_garden_note_moved_by_obsidian_is_acked():
    """The 2026-09-23 item 1 regression: reported wiki/concepts/anew/anew/..., found
    at wiki/concepts/... . No code here builds that path - the anew/anew folder is
    the vault's own <org>/<project> convention - so the fix is to stop trusting it."""
    with Sandbox() as sb:
        vault, _, proc = _garden_fixture(sb, 1)
        os.makedirs(os.path.join(vault, "wiki", "concepts", "anew", "anew"))
        summary = vault_garden.garden_run(vault, processor=json.loads(_proc(proc, "moved")))
        check("a note moved after it was written still acks its item", summary["acked"], ["s0"])
        check("the moved note is what the ledger names",
              summary["written"], ["wiki/concepts/AWS VPN Client checksums its script.md"])
        log = _read_or_none(vault_garden.log_path()) or ""
        check_in("the stale reported path is logged as a hint, verbatim (not doubled)",
                 "reported but not found changed: wiki/concepts/anew/anew/AWS VPN", log)
        check_true("and never with the domain folder doubled again",
                   "anew/anew/anew" not in log + _ledger_text(vault))


def _t_garden_nothing_written_is_not_acked():
    with Sandbox() as sb:
        vault, _, proc = _garden_fixture(sb, 1)
        summary = vault_garden.garden_run(vault, processor=json.loads(_proc(proc, "nothing")))
        check("a processor that writes nothing is not acked", summary["acked"], [])
        reason = json.dumps(summary["failed"])
        check_in("the reason says nothing changed", "no file in the vault was created or changed",
                 reason)
        check_in("and the reason is in the run log",
                 "left queued s0: no file in the vault was created or changed",
                 _read_or_none(vault_garden.log_path()) or "")
        check("the item stays queued", len(vault_garden.read_queue(vault)), 1)


def _t_garden_failed_processor_output_is_captured():
    with Sandbox() as sb:
        vault, _, proc = _garden_fixture(sb, 1)
        summary = vault_garden.garden_run(vault, processor=json.loads(_proc(proc, "crash")))
        check("an exit-1 processor is not acked even though it wrote", summary["acked"], [])
        reason = (summary["failed"] or [{"reason": ""}])[0]["reason"]
        check_in("the exit status is in the reason", "processor exited 1", reason)
        check_in("stderr is in the reason", "stderr: boom on stderr", reason)
        check_in("stdout too - claude -p prints its own errors there",
                 "stdout: Error: Reached max turns (40)", reason)
        check_in("and the log has it", "boom on stderr",
                 _read_or_none(vault_garden.log_path()) or "")


def _t_garden_dedupe_acks_without_processing():
    with Sandbox() as sb:
        vault, _, proc = _garden_fixture(sb, 2)
        page = _session_page(vault, "s0")
        summary = vault_garden.garden_run(vault, processor=json.loads(_proc(proc, "counted")))
        check("the item whose session page exists is acked without the processor",
              summary["deduped"], ["s0"])
        ran = (_read_or_none(os.path.join(sb.tmp, "processor-ran")) or "").split()
        check("the processor ran only for the other item", ran, ["s1"])
        check_in("the ledger names the session page and how", f"notes={page} | by=dedupe",
                 _ledger_text(vault))
        check("s0 left the queue; s1 wrote nothing and stays",
              [i["id"] for i in vault_garden.read_queue(vault)], ["s1"])


def _t_reconcile_dry_run_writes_nothing():
    with Sandbox() as sb:
        vault, _, _ = _garden_fixture(sb, 2)
        page = _session_page(vault, "s1")
        before = tree_snapshot(sb.tmp)
        code, out = run_cli(["reconcile"])
        check("reconcile dry run exits 1 when something is reconcilable", code, 1)
        check_in("and names what it would ack", f"would ack s1  <- {page}", out)
        check("the dry run wrote nothing anywhere under the sandbox", tree_snapshot(sb.tmp),
              before)
        code, out = run_cli(["reconcile", "--apply"])
        check("reconcile --apply exits 0", code, 0)
        check("s1 acked, s0 left", [i["id"] for i in vault_garden.read_queue(vault)], ["s0"])
        check_in("by=reconcile in the ledger", "| by=reconcile", _ledger_text(vault))


def _t_processor_runs_with_hooks_off():
    argv = vault_garden.default_processor("/v", {"id": "abc", "text": "t", "transcript": "?"})
    settings = argv[argv.index("--settings") + 1] if "--settings" in argv else "{}"
    check("the default processor passes --settings with disableAllHooks true",
          json.loads(settings).get("disableAllHooks"), True)
    with Sandbox() as sb:
        vault, _, _ = _garden_fixture(sb, 1)
        bindir = os.path.join(sb.tmp, "bin")
        os.makedirs(bindir)
        _claude_stub(bindir, FAKE_CLAUDE)
        record = os.path.join(sb.tmp, "fake-claude.json")
        saved = {k: os.environ.get(k) for k in ("PATH", "FAKE_CLAUDE_RECORD")}
        os.environ["PATH"] = bindir + os.pathsep + os.environ.get("PATH", "")
        os.environ["FAKE_CLAUDE_RECORD"] = record
        try:
            found = os.path.normcase(shutil.which("claude") or "")
            if not found.startswith(os.path.normcase(bindir)):
                FAILURES.append(f"the stub is not what PATH resolves ({found}) - not run")
                return
            summary = vault_garden.garden_run(vault)
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        seen = json.loads(_read_or_none(record) or "{}")
        check("the real default argv reached the fake claude", seen.get("argv", [])[:1], ["-p"])
        item = {"id": "s0", "text": "x", "transcript": "?"}
        prompt = seen.get("prompt", "").replace("\r\n", "\n")
        check("the whole multi-line prompt arrived on stdin",
              prompt.count("\n"), vault_garden.default_prompt(vault, item).count("\n"))
        check_in("including its last line", "GARDENER-WROTE: <path>", prompt)
        got = seen.get("argv", [])
        for flag, value in (("--model", vault_garden.PROCESSOR_MODEL),
                            ("--effort", "high"),
                            ("--tools", "Read,Write,Edit,Grep,Glob"),
                            ("--allowedTools", "Read,Write,Edit,Grep,Glob"),
                            ("--permission-mode", "acceptEdits"), ("--max-turns", "40")):
            check(f"{flag} survives the launcher",
                  got[got.index(flag) + 1] if flag in got else None, value)
        check_true("--strict-mcp-config reaches claude", "--strict-mcp-config" in got)
        check_true("--add-dir, the last flag, reaches claude", "--add-dir" in got)
        check_true("no argv part holds a newline",
                   not any("\n" in part for part in vault_garden.default_processor(vault, item)))
        check("CREW_HOOKS=off in the processor's environment", seen.get("CREW_HOOKS"), "off")
        check("OBSIDIAN_VAULT_GARDENER=1 in the processor's environment",
              seen.get("OBSIDIAN_VAULT_GARDENER"), "1")
        check_true("no .crew/ is created in the vault",
                   not os.path.exists(os.path.join(vault, ".crew")))
        check("and the item is acked on what it wrote", summary["acked"], ["s0"])


def _t_snapshot_bounds_and_touch():
    with Sandbox() as sb:
        vault = sb.vault("snap", {"wiki/a.md": "a\n", "inbox/q.md": "q\n",
                                  ".obsidian/app.json": "{}", "wiki/b.md": "b\n"})
        before = vault_garden.snapshot(vault)
        check("inbox/ and dot-directories are outside the snapshot",
              sorted(before["files"]), ["wiki/a.md", "wiki/b.md"])
        future = time.time() + 5
        os.utime(os.path.join(vault, "wiki", "a.md"), (future, future))
        after = vault_garden.snapshot(vault, previous=before)
        check("a touch with identical content is not a write",
              vault_garden.changed_files(before, after), [])
        old = vault_garden.MAX_SNAPSHOT_FILES
        vault_garden.MAX_SNAPSHOT_FILES = 1
        try:
            capped = vault_garden.snapshot(vault)
        finally:
            vault_garden.MAX_SNAPSHOT_FILES = old
        check("an over-size vault is reported incomplete, not truncated quietly",
              capped["complete"], False)


# --- T7 fix round: attribution, bounded stream capture, deadline-aware snapshots -------

def _t_garden_unattributed_change_is_not_acked():
    """BLOCK: a processor that exits 0 without writing anything of its own, while
    something else (Obsidian sync, another plugin) touches an unrelated file in
    the same before/after window, must not ack the item - and that unrelated
    file must never be credited to it or committed for it."""
    with Sandbox() as sb:
        vault, _, proc = _garden_fixture(sb, 1)
        summary = vault_garden.garden_run(vault, processor=json.loads(_proc(proc, "unrelated")))
        check("an unrelated vault change does not ack the item", summary["acked"], [])
        check("the unrelated file is never credited as this item's write",
              summary["written"], [])
        reason = json.dumps(summary["failed"])
        check_in("the reason names the identity gate", "none carries this item's identity",
                 reason)
        check("the item stays queued", len(vault_garden.read_queue(vault)), 1)
        check_true("no ledger line was written for it",
                   not os.path.exists(vault_garden.ledger_path(vault)))


def _t_bounded_stream_reader_caps_memory():
    """FIX: stdout/stderr are read into a bounded ring buffer, not accumulated
    whole - a runaway processor cannot grow this process's memory without
    bound just by printing a lot."""
    read_fd, write_fd = os.pipe()
    reader = vault_garden._BoundedStreamReader(os.fdopen(read_fd, "rb"))  # pylint: disable=protected-access
    with os.fdopen(write_fd, "wb") as wf:
        chunk = b"A" * 65536
        for _ in range(20):  # 20 * 64 KiB = 1.25 MiB, well past the cap
            wf.write(chunk)
        wf.write(b"TAIL-MARKER")
    reader.join(timeout=5)
    check_true("the internal buffer never grows past twice the cap",
               len(reader._buf) <= vault_garden.STREAM_CAP_BYTES * 2)  # pylint: disable=protected-access
    text = reader.text()
    check_true("the kept text is capped near STREAM_CAP_BYTES, not the 1.25 MiB written",
               len(text) <= vault_garden.STREAM_CAP_BYTES)
    check_in("and it is the TAIL that survives, not the head", "TAIL-MARKER", text)


def _t_garden_snapshot_reuses_hashes_across_items():
    """FIX: each item's before-snapshot reuses the previous item's after-snapshot,
    so a file whose mtime/size never moved is stat-compared once for the whole
    run, not re-hashed once per item."""
    with Sandbox() as sb:
        vault, _, proc = _garden_fixture(sb, 2)
        os.makedirs(os.path.join(vault, "wiki", "stable"), exist_ok=True)
        for n in range(20):
            with open(os.path.join(vault, "wiki", "stable", f"n{n}.md"), "w",
                     encoding="utf-8") as fh:
                fh.write(f"stable {n}\n")
        calls = []
        real_hash = vault_garden._hash_file

        def counting_hash(full):
            calls.append(full)
            return real_hash(full)

        vault_garden._hash_file = counting_hash
        try:
            summary = vault_garden.garden_run(vault, processor=json.loads(_proc(proc, "ok")))
        finally:
            vault_garden._hash_file = real_hash
        check("both items acked", sorted(summary["acked"]), ["s0", "s1"])
        stable_hashes = [c for c in calls if "stable" in c]
        check("the 20 unchanged files are hashed once across the whole run, "
              "not once per item", len(stable_hashes), 20)


def _t_garden_snapshot_time_counts_against_deadline():
    """FIX: if taking the before-snapshot already spends the run's remaining
    budget, that item's processor never starts - it is not run anyway with
    whatever time happens to be left."""
    with Sandbox() as sb:
        vault, _, proc = _garden_fixture(sb, 1)
        # clock() is called: once for the run's deadline, once by the batch
        # loop's per-item check (still positive - the item is attempted), and
        # once inside _process_item right after the snapshot (already past
        # the deadline the first call set).
        ticks = iter([0, 1, 700])
        summary = vault_garden.garden_run(vault, processor=json.loads(_proc(proc, "counted")),
                                          clock=lambda: next(ticks))
        check("the item is not acked", summary["acked"], [])
        ran = _read_or_none(os.path.join(sb.tmp, "processor-ran"))
        check_true("the processor never ran - the snapshot alone spent the budget",
                   ran is None)
        reason = json.dumps(summary["failed"])
        check_in("the reason names the snapshot as what spent the budget",
                 "spent snapshotting the vault", reason)


for case in (_t_adopt, _t_import, _t_recall, _t_recall_walk, _t_recall_weights, _t_recall_sentences,
             _t_recall_matcher, _t_recall_read, _t_recall_floor, _t_recall_lines, _t_recall_fields,
             _t_recall_blocks, _t_recall_gains, _t_recall_wrapped_blocks, _t_recall_punctuation_run,
             _t_recall_relevance, _t_garden_bound, _t_garden_ack_after_write,
             _t_garden_hosts_and_legacy, _t_garden_owned_commit, _t_schedule, _t_capture,
             _t_capture_unknown_session, _t_detect_install, _t_create_vault_and_config_override,
             _t_writers_primary_only, _t_garden_ack_needs_a_write, _t_garden_commit_bounded,
             _t_schedule_quoting, _t_import_containment_and_suffix_idempotence,
             _t_adopt_every_vault_gets_a_role,
             _t_garden_acks_on_what_changed_not_what_was_reported,
             _t_garden_note_moved_by_obsidian_is_acked, _t_garden_nothing_written_is_not_acked,
             _t_garden_failed_processor_output_is_captured,
             _t_garden_dedupe_acks_without_processing, _t_reconcile_dry_run_writes_nothing,
             _t_processor_runs_with_hooks_off, _t_old_cli_retries_without_effort,
             _t_effort_retry_only_on_the_clis_own_error,
             _t_snapshot_bounds_and_touch,
             _t_garden_unattributed_change_is_not_acked, _t_bounded_stream_reader_caps_memory,
             _t_garden_snapshot_reuses_hashes_across_items,
             _t_garden_snapshot_time_counts_against_deadline, _t_timeout_kills_the_process_tree,
             _t_set_aside_after_three_failures, _t_unfair_failures_do_not_count,
             _t_batch_processor_refuses_cmd_metacharacters,
             _t_only_the_first_items_timeout_counts, _t_limit_stop_after_work_is_success,
             _t_limit_stop_real_failures_stay_non_zero, _t_item_that_cannot_fit_is_not_started,
             _t_oversized_front_item_does_not_starve_the_queue):
    try:
        case()
    except Exception as exc:  # pylint: disable=broad-except
        FAILURES.append(f"{case.__name__} raised {type(exc).__name__}: {exc}")

print(f"RESULT: {len(FAILURES)} failed")
for failure in FAILURES:
    print("FAIL:", failure)
sys.exit(1 if FAILURES else 0)
