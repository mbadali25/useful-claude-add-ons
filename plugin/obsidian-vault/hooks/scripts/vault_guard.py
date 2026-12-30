#!/usr/bin/env python3
"""PostToolUse guard for an Obsidian vault.

Generalized from a personal ~/.claude/hooks/obsidian-vault-guard.py written for
one vault's own contract. The checks below are the same mechanics, but every
one is now a config toggle under ~/.claude/obsidian/config.json -> "guard",
because a vault's frontmatter contract, ASCII rule and tag vocabulary are that
vault's decision, not this plugin's. The frontmatter and ASCII rules default
OFF: a fresh install must not suddenly reject edits against rules a different
vault chose. checkCanvas is the one exception and defaults ON (see below).
/obsidian-vault:init turns one of the other two on only when it finds the
matching rule stated in the target vault's own CLAUDE.md, and says so when it
does.

  guard.asciiOnly           bool, default false
  guard.requireFrontmatter  bool, default false
  guard.sixKeys             list, default the six below (only checked if
                             requireFrontmatter is true)
  guard.typeKeys            dict, default the four below
  guard.checkCanvas         bool, default true (canvas JSON-shape checks cost
                             nothing to run unconditionally and catch a file
                             that would silently open blank)

Exits 2 with feedback on stderr so Claude fixes it in the same turn. Exits 0
and stays silent for anything outside the vault, or when nothing is configured
to check.
"""
import json
import os
import re
import sys
import traceback
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# CLAUDE.md itself must show the real characters, so it is exempt by design
# whenever asciiOnly is on.
ASCII_EXEMPT_NAMES = {"claude.md"}

# ...and it is not a note either. CLAUDE.md is the agent's instruction file that
# happens to live in the vault; it has no frontmatter and must not grow any, or
# Claude Code reads a YAML header as part of its instructions. Same for the
# READMEs a repo-shaped vault carries. Demanding the six-key contract here is a
# false positive that blocks every legitimate edit to the file, and the only way
# to satisfy it is to damage the file.
#
# These names are excused from HAVING frontmatter, and from nothing else in this
# check: if one of them does carry frontmatter it is still held to the required
# keys, the title/filename match and the updated date. See `fm_optional` in
# `check_note`.
#
# "and from nothing else" is scoped to the note contract on purpose. CLAUDE.md
# is ALSO in ASCII_EXEMPT_NAMES above, so it is excused from the ASCII rule too
# -- by a separate, older decision. An earlier version of this comment claimed
# every exempt name "is still held to the ASCII rule", which is true of
# README/AGENTS/GEMINI and false of CLAUDE.md. The two exemption sets are
# deliberately separate and deliberately not the same size.
FRONTMATTER_EXEMPT_NAMES = {"claude.md", "readme.md", "agents.md", "gemini.md"}

ASCII_MAP = {
    "—": " - ", "–": " - ", "·": "|", "•": "-",
    "→": "->", "←": "<-", "↔": "<->",
    "≤": "<=", "≥": ">=", "≠": "!=", "≈": "~=", "×": "x",
    "…": "...", "‘": "'", "’": "'", "“": '"', "”": '"',
    "─": "-", "│": "|", "├": "+",
    "✅": "[x]", "❌": "[FAIL]", "⚠": "[!]", "⏳": "[WAIT]",
}

DEFAULT_SIX_KEYS = ["type", "title", "created", "updated", "status", "tags"]
DEFAULT_TYPE_KEYS = {
    "concept":  ["complexity", "domain", "aliases", "related", "sources", "claim_ids", "project"],
    "session":  ["session_id", "store", "observation_count", "sources"],
    "source":   ["source_type", "author", "date_published", "url", "source_id", "sha256",
                 "authority", "independence_key", "review_status"],
    "decision": ["decision_id", "decision_status", "date_decided", "deciders",
                 "supersedes", "superseded_by"],
}


def edited_paths(payload):
    ti = payload.get("tool_input") or {}
    out = []
    for key in ("file_path", "path", "notebook_path"):
        if ti.get(key):
            out.append(ti[key])
    for e in ti.get("edits") or []:
        if isinstance(e, dict) and e.get("file_path"):
            out.append(e["file_path"])
    return out


def written_text(payload):
    """Only the bytes this edit introduced, not the file's pre-existing drift."""
    ti = payload.get("tool_input") or {}
    chunks = []
    for key in ("content", "new_string", "new_source"):
        if isinstance(ti.get(key), str):
            chunks.append(ti[key])
    for e in ti.get("edits") or []:
        if isinstance(e, dict) and isinstance(e.get("new_string"), str):
            chunks.append(e["new_string"])
    return "\n".join(chunks) if chunks else None


def in_vault(p, vault):
    try:
        return os.path.normcase(os.path.abspath(p)).startswith(
            os.path.normcase(vault) + os.sep)
    except Exception:
        return False


def check_ascii(path, text, issues):
    if os.path.basename(path).lower() in ASCII_EXEMPT_NAMES:
        return
    bad = {}
    for i, ch in enumerate(text):
        if ord(ch) > 0x7F:
            bad.setdefault(ch, text[:i].count("\n") + 1)
    if not bad:
        return
    parts = []
    for ch, line in sorted(bad.items(), key=lambda kv: kv[1])[:8]:
        sub = ASCII_MAP.get(ch)
        replacement = f"'{sub}'" if sub else "drop it"
        parts.append(f"  near line {line}: U+{ord(ch):04X} -> {replacement}")
    plural = "" if len(bad) == 1 else "s"
    issues.append(
        f"NON-ASCII introduced into a vault configured as ASCII-only "
        f"({len(bad)} distinct char{plural}):\n" + "\n".join(parts)
    )


def parse_frontmatter(text):
    m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n", text, re.S)
    if not m:
        return None
    fm, key = {}, None
    for raw in m.group(1).split("\n"):
        line = raw.rstrip("\r")
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if re.match(r"^\s+-\s", line) and key:
            if not isinstance(fm.get(key), list):
                fm[key] = [] if fm.get(key) in ("", None) else [fm[key]]
            fm[key].append(line.split("-", 1)[1].strip())
            continue
        km = re.match(r"^([A-Za-z0-9_]+)\s*:\s*(.*)$", line)
        if km:
            key = km.group(1)
            fm[key] = km.group(2).strip()
    return fm


def check_note(path, text, issues, advisory, six_keys, type_keys, root,
               notes_glob, fm_optional=False):
    rel = os.path.relpath(path, root).replace("\\", "/")
    if notes_glob and not rel.startswith(notes_glob):
        return
    if "/templates/" in rel:
        return
    fm = parse_frontmatter(text)
    if fm is None:
        # `fm_optional` names the ONE check an exempt basename is excused from:
        # having frontmatter at all. Codex found the first version of this
        # skipped the whole function, which also dropped the required-keys,
        # title-matches-filename and updated-date checks -- while the comment
        # beside it claimed the exemption was "frontmatter-only". A guarantee
        # written narrower than the code it describes is the same defect class
        # as a guard that fails open while looking like it checked.
        #
        # So a CLAUDE.md with no frontmatter is silent, and a note that happens
        # to be called README.md and DOES carry frontmatter is still held to
        # every other rule.
        if not fm_optional:
            issues.append("NO FRONTMATTER. Required keys: " + ", ".join(six_keys))
        return

    missing = [k for k in six_keys if k not in fm or fm[k] in ("", None)]
    if missing:
        issues.append("MISSING required frontmatter: " + ", ".join(missing))

    ntype = fm.get("type")
    ntype = (ntype if isinstance(ntype, str) else "").strip().strip('"')
    absent = [k for k in type_keys.get(ntype, []) if k not in fm]
    if absent:
        missing_keys = ", ".join(f"'{k}:'" for k in absent)
        advisory.append(f"type: {ntype} has no {missing_keys}")

    def scalar(k):
        v = fm.get(k)
        return v.strip().strip('"') if isinstance(v, str) else ""

    title = scalar("title")
    stem = os.path.splitext(os.path.basename(path))[0]
    if title and title != stem:
        issues.append(f"title: {title!r} does not match filename {stem!r} - they must be identical")

    today = date.today().isoformat()
    upd = scalar("updated")
    if upd and upd != today:
        issues.append(f"updated: {upd} but you just edited it - bump to {today}")


def _wrong_shape(issues, what):
    issues.append(f"CANVAS HAS THE WRONG SHAPE: {what}. Obsidian cannot show it as a canvas.")


def _objects(data, key, issues):
    """data[key] as a list of objects; anything else is named and left out."""
    value = data.get(key) or []
    if not isinstance(value, list):
        _wrong_shape(issues, f"'{key}' is not a list")
        return []
    out = [v for v in value if isinstance(v, dict)]
    if len(out) != len(value):
        _wrong_shape(issues, f"'{key}' holds an entry that is not an object")
    return out


def check_canvas(path, text, issues, advisory, root):
    try:
        data = json.loads(text)
    except Exception as e:
        issues.append(f"CANVAS DOES NOT PARSE AS JSON ({e}). It will open blank with no error.")
        return
    if not isinstance(data, dict):
        _wrong_shape(issues, "the top level is not an object")
        return
    nodes = _objects(data, "nodes", issues)
    ids = [n.get("id") for n in nodes]
    if any(isinstance(i, (list, dict)) for i in ids):
        _wrong_shape(issues, "a node id is a list or an object")
        ids = [i for i in ids if not isinstance(i, (list, dict))]
    dupes = {i for i in ids if i and ids.count(i) > 1}
    if dupes:
        issues.append("duplicate node ids: " + ", ".join(sorted(str(i) for i in dupes)))
    idset = set(ids)
    for e in _objects(data, "edges", issues):
        for end in ("fromNode", "toNode"):
            if isinstance(e.get(end), (list, dict)):
                _wrong_shape(issues, f"an edge's {end} is a list or an object")
            elif e.get(end) and e[end] not in idset:
                issues.append(f"edge {e.get('id', '?')} references missing node id {e[end]!r}")
    for n in nodes:
        if n.get("type") == "file" and n.get("file"):
            if not isinstance(n["file"], str):
                _wrong_shape(issues, "a file node's 'file' is not text")
            elif not os.path.exists(os.path.join(root, n["file"].replace("/", os.sep))):
                advisory.append(f"file node {n.get('id', '?')} points at a missing note: {n['file']}")
    advisory.append("a canvas holds no facts - anything stated only here needs a note")


def _stand_down(message):
    """A check that could not run: the error stream (debug logging only) and
    systemMessage, which the user sees. Exit 0."""
    sys.stderr.write(message + "\n")
    print(json.dumps({"systemMessage": message}))
    return 0


def _not_checked(what):
    return ("obsidian-vault vault_guard.py: the guard did not complete the check"
            f"{what} - NOT checked against the vault contract.")


def main():
    # Imported here, not at the top, so `run()` contains a failing import too.
    import obsidian_common  # pylint: disable=import-outside-toplevel

    try:
        raw = sys.stdin.buffer.read()
    except Exception as e:
        return _stand_down(
            "obsidian-vault vault_guard.py: NOT checked: could not read the "
            f"hook payload from stdin ({type(e).__name__}: {e})")

    # Explicit UTF-8, not `json.load(sys.stdin)`. `sys.stdin` decodes with
    # whatever the process's locale says - PYTHONUTF8=1 (set by the wrappers
    # as a backstop, see vault-guard.sh) normally forces UTF-8 there
    # too, but this is the layer that stays correct even if that env var is
    # ever unset, overridden by PYTHONIOENCODING, or the hook is ever invoked
    # some other way. Without it, a non-ASCII note edited under a non-UTF-8
    # console codepage (the ANSI default on Windows) decodes as mojibake
    # rather than raising - `check_ascii` still fires, but names the wrong
    # character, and `check_note`'s title/filename comparison can silently
    # mismatch on text that was never actually different.
    #
    # `errors="surrogateescape"`, not the strict default a bare `.decode()`
    # uses: measured (2026-09-22) that `sys.stdin`'s OWN default errors
    # handler is 'strict' whenever the process is not already in UTF-8 mode
    # - true for the plain default AND for a genuine `en_US.utf8` locale
    # with no PYTHONUTF8 set, and only 'surrogateescape' once PYTHONUTF8=1
    # (or an equivalent) is in effect. A first version of this fix used the
    # strict default, so one invalid UTF-8 byte anywhere in an edit's
    # content raised, was caught by a bare `except Exception: return 0`
    # below, and ALLOWED the write in total silence on the one hook that can
    # block - an unknown collapsing into the safe-looking value, on exactly
    # the byte that most needed a verdict. surrogateescape never raises: an
    # invalid byte survives as a lone surrogate codepoint, which
    # `check_ascii`'s `ord(ch) > 0x7F` still catches (so the write is still
    # blocked - it just names a synthetic codepoint instead of a real
    # character), and this is now correct in EVERY environment, not only
    # the ones where PYTHONUTF8 happens to be set.
    #
    # Decode lives INSIDE this try, not before it: `errors="surrogateescape"`
    # cannot raise today, so this changes nothing about the case above (the
    # invalid byte still reaches `check_ascii` as a real content check, not
    # a bailout) - but it means a future regression of the `errors=` kwarg
    # degrades to the SAME loud "NOT checked" stand-down below instead of an
    # uncaught traceback, which is what a bare `.decode("utf-8")` outside any
    # try produces (confirmed by sabotaging exactly that in
    # _test/test_vault_guard_sh.sh).
    try:
        payload = json.loads(raw.decode("utf-8", errors="surrogateescape"))
    except Exception as e:
        # A hook payload Claude Code itself did not produce as valid,
        # decodable JSON is an infrastructure condition, not a vault-content
        # one - and this branch never used to say so; it returned 0 in
        # silence, the same "unknown collapsing into the safe-looking value"
        # CLAUDE.md names. Failing OPEN here (not exit 2) rather than closed
        # matches the guard's own established philosophy stated in
        # vault-guard.sh's header: PostToolUse fires after the write has
        # already landed, so exit 2 cannot prevent anything, only report a
        # specific violation - and there is no file path or content to name
        # one against when the payload itself did not parse. Blocking every
        # subsequent turn on a payload the guard cannot even read would not
        # tell the agent what to fix; a loud stand-down does what every
        # other "cannot verify" case in this plugin already does.
        return _stand_down(
            "obsidian-vault vault_guard.py: NOT checked: hook payload did "
            f"not parse as JSON ({type(e).__name__}: {e})")

    vault = obsidian_common.resolve_vault_path()
    if not vault:
        return 0

    cfg = obsidian_common.read_config()
    guard_cfg = cfg.get("guard") if isinstance(cfg.get("guard"), dict) else {}
    ascii_only = guard_cfg.get("asciiOnly") is True
    require_fm = guard_cfg.get("requireFrontmatter") is True
    check_canvas_shape = guard_cfg.get("checkCanvas") is not False
    six_keys = guard_cfg.get("sixKeys") or DEFAULT_SIX_KEYS
    type_keys = guard_cfg.get("typeKeys") or DEFAULT_TYPE_KEYS
    notes_glob = guard_cfg.get("notesPrefix", "")  # e.g. "wiki/" - "" checks every note

    if not (ascii_only or require_fm or check_canvas_shape):
        return 0

    added = written_text(payload)
    blocking, notes, unchecked = [], [], []

    for path in edited_paths(payload):
        if not in_vault(path, vault) or not os.path.isfile(path):
            continue
        ext = os.path.splitext(path)[1].lower()
        if ext not in (".md", ".canvas", ".base"):
            continue
        rel = os.path.relpath(path, vault).replace("\\", "/")
        issues, advisory = [], []
        # Contained per file: one crash must not lose what the other files of
        # the same edit were found to violate.
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                text = fh.read()
            if ascii_only:
                check_ascii(path, added if added is not None else text, issues)
            if ext == ".md" and require_fm:
                check_note(path, text, issues, advisory, six_keys, type_keys, vault,
                           notes_glob,
                           fm_optional=(os.path.basename(path).lower()
                                        in FRONTMATTER_EXEMPT_NAMES))
            elif ext == ".canvas" and check_canvas_shape:
                check_canvas(path, text, issues, advisory, vault)
        except Exception:  # one file  pylint: disable=broad-exception-caught
            traceback.print_exc()
            unchecked.append(rel)

        if issues:
            blocking.append("%s\n%s" % (rel, "\n".join("- " + i for i in issues)))
        if advisory:
            notes.append("%s\n%s" % (rel, "\n".join("- " + a for a in advisory)))

    warning = _not_checked(" on " + ", ".join(unchecked)) if unchecked else ""

    if blocking:
        msg = ("Obsidian vault contract violations - fix these before moving on:\n\n"
               + "\n\n".join(blocking))
        if notes:
            msg += "\n\nAlso worth fixing while you are in these files:\n\n" + "\n\n".join(notes)
        if warning:
            msg += "\n\n" + warning  # exit 2: stdout JSON is ignored
        sys.stderr.write(msg + "\n")
        return 2

    out = {}
    if warning:
        sys.stderr.write(warning + "\n")
        out["systemMessage"] = warning
    if notes:
        out["hookSpecificOutput"] = {
            "hookEventName": "PostToolUse",
            "additionalContext": "Obsidian vault - not blocking, but worth fixing:\n\n"
                                 + "\n\n".join(notes),
        }
    if out:
        print(json.dumps(out))
    return 0


def _utf8_output():
    """What the wrapper's PYTHONUTF8=1 does for output, for a launcher that
    does not set it. An explicit PYTHONIOENCODING still wins, as it does there."""
    if os.environ.get("PYTHONIOENCODING") and not sys.flags.ignore_environment:
        return
    for stream, errors in ((sys.stdout, "strict"), (sys.stderr, "backslashreplace")):
        try:
            stream.reconfigure(encoding="utf-8", errors=errors)
        except (AttributeError, ValueError):
            pass


def run():
    """The entry point. Exits 0 or 2 and nothing else by its own doing: a check
    that crashes stands down loudly, the policy vault-guard.sh applies to any
    other status (and still does, for an interpreter that dies or never starts).
    PostToolUse treats every status but 2 as non-blocking."""
    try:
        _utf8_output()
        status = main()
    except Exception:  # pylint: disable=broad-exception-caught
        traceback.print_exc()
        try:
            _stand_down(_not_checked("") + " Standing down, exit 0.")
        except Exception:  # pylint: disable=broad-exception-caught
            pass  # a stream that cannot be written must not become a crash
        status = 0  # stand down
    return status


if __name__ == "__main__":
    sys.exit(run())
