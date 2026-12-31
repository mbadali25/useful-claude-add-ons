#!/usr/bin/env python3
"""Verify that this repo's marketplace is internally consistent.

Every skill under ``skills/`` and every plugin under ``plugin/`` has to be registered in
several places at once, and the install scripts carry their own copies of the catalog.
The rules are written out in CLAUDE.md; this checks them, so a missed registration fails
CI instead of shipping.

The one that is not a bookkeeping rule is ``check_versions``. ``claude plugin update``
decides whether to re-copy a plugin by comparing declared versions, so editing a skill
without bumping its ``version`` leaves every already-installed copy silently stale - the
CLI reports "already at the latest version" and copies nothing. That is not visible from
the repo, only from a machine that installed the older copy, which is exactly the kind of
bug that survives review.

Run it with no arguments from anywhere in the repo. Exit status is 0 when clean, 1 when
anything is wrong.

``--pending-bump`` (L-0511, REPO-03) is for a build branch, which carries no version bump
until land: a version-drift finding prints as ``pending at land: ...`` and does not fail.
Only that one check changes; every other check fails exactly as without the flag. It is
ignored, with a ``note:`` line, when the checked-out branch is ``main``. CI passes it on a
draft pull request only, so a ready pull request and every push to ``main`` run the full
check and a content change with no bump still cannot merge.
"""

from __future__ import annotations

import argparse
import ast
import contextlib
import glob
import json
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from contextvars import ContextVar

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MARKETPLACE = os.path.join(ROOT, ".claude-plugin", "marketplace.json")
SH = os.path.join(ROOT, "scripts", "install-prerequisites.sh")
PS1 = os.path.join(ROOT, "scripts", "install-prerequisites.ps1")

REQUIRED_FIELDS = ("name", "source", "description", "version")

# Hard-coded, not parsed out of LICENSE - the file's own first line, "GNU
# GENERAL PUBLIC LICENSE" / "Version 2, June 1991", is the source of this
# identifier. Re-deriving it from license text is the kind of parsing that
# breaks quietly on a wording change nobody meant to be load-bearing; a
# licence change is rare and deliberate enough to warrant editing this
# constant by hand instead.
EXPECTED_LICENSE = "GPL-2.0-only"


def git(*args: str) -> str:
    """Run git in the repo and return stdout, or '' if it failed."""
    done = subprocess.run(
        ["git", "-C", ROOT, *args], capture_output=True, text=True, check=False
    )
    return done.stdout.strip() if done.returncode == 0 else ""


def read(path: str) -> str:
    """Read a repo file as text."""
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def load_entries() -> list[dict]:
    """Return the marketplace's plugin entries."""
    return json.loads(read(MARKETPLACE))["plugins"]


def on_disk() -> dict[str, str]:
    """Map directory name -> repo-relative path for every skill and plugin directory."""
    found = {}
    for parent in ("skills", "plugin"):
        base = os.path.join(ROOT, parent)
        for name in sorted(os.listdir(base)):
            if os.path.isdir(os.path.join(base, name)):
                found[name] = f"{parent}/{name}"
    return found


def bash_array(text: str, name: str) -> list[str] | None:
    r"""Read a bash array literal, whether it is written on one line or many.

    Anchoring the close on ``^\)`` only works for the multi-line form; ``TEAM_KEYS=("a"
    "b")`` closes on the same line and would otherwise run on to the next array.
    """
    block = re.search(rf"^{name}=\((.*?)\)\s*$", text, re.S | re.M)
    if not block:
        return None
    return [x.strip('"') for x in block.group(1).split()]


def ps_keys(text: str, name: str) -> list[str] | None:
    """Read the Key values out of a PowerShell catalog literal.

    Comment lines are dropped first: a row that has been commented out is not in the
    catalog, but its ``Key = '...'`` still matches, which would hide exactly the kind of
    half-finished edit this is here to catch.
    """
    block = re.search(rf"\$script:{name}\s*=\s*@\((.*?)^\)", text, re.S | re.M)
    if not block:
        return None
    live = "\n".join(
        line for line in block.group(1).splitlines() if not line.lstrip().startswith("#")
    )
    return re.findall(r"Key\s*=\s*'([^']+)'", live)


def check_registration(entries, disk, fail):
    """Every directory is registered, every entry exists, and sources point at it."""
    names = {e["name"] for e in entries}
    for name in sorted(set(disk) - names):
        fail(f"{disk[name]}/ exists but is not registered in marketplace.json")
    for name in sorted(names - set(disk)):
        fail(f"marketplace.json registers '{name}' but no such directory exists")

    for entry in entries:
        name = entry.get("name", "?")
        for field in REQUIRED_FIELDS:
            if not entry.get(field):
                fail(f"{name}: marketplace entry is missing '{field}'")
        source = entry.get("source", "")
        if name in disk and source != f"./{disk[name]}":
            fail(f"{name}: source is '{source}', expected './{disk[name]}'")
        if not os.path.isdir(os.path.join(ROOT, source.lstrip("./"))):
            fail(f"{name}: source '{source}' is not a directory")

    for name, path in sorted(disk.items()):
        nested = os.path.join(ROOT, path, ".claude-plugin", "marketplace.json")
        if os.path.isfile(nested):
            fail(
                f"{name}: {path}/.claude-plugin/marketplace.json makes this directory "
                "look like a second marketplace - the repo root's is the only one"
            )


def check_skill_manifests(entries, fail):
    """Each skill has a SKILL.md whose frontmatter name matches its directory."""
    for entry in entries:
        source = entry["source"].lstrip("./")
        if not source.startswith("skills/"):
            continue
        name = entry["name"]
        skill_md = os.path.join(ROOT, source, "SKILL.md")
        if not os.path.isfile(skill_md):
            fail(f"{name}: {source}/SKILL.md is missing")
            continue
        matter = re.match(r"^---\n(.*?)\n---", read(skill_md), re.S)
        if not matter:
            fail(f"{name}: SKILL.md has no YAML frontmatter")
            continue
        body = matter.group(1)
        declared = re.search(r"^name:\s*(.+?)\s*$", body, re.M)
        if not declared:
            fail(f"{name}: SKILL.md frontmatter has no 'name'")
        elif declared.group(1).strip().strip("\"'") != name:
            fail(
                f"{name}: SKILL.md frontmatter name is "
                f"'{declared.group(1).strip()}', directory is '{name}'"
            )
        if not re.search(r"^description:\s*\S", body, re.M):
            fail(f"{name}: SKILL.md frontmatter has no 'description'")


def check_plugin_manifests(entries, fail):
    """A plugin's own plugin.json agrees with the version the marketplace declares."""
    for entry in entries:
        manifest = os.path.join(
            ROOT, entry["source"].lstrip("./"), ".claude-plugin", "plugin.json"
        )
        if not os.path.isfile(manifest):
            continue
        declared = json.loads(read(manifest)).get("version")
        if declared != entry["version"]:
            fail(
                f"{entry['name']}: plugin.json says version {declared}, "
                f"marketplace.json says {entry['version']}"
            )


def check_argument_hint_frontmatter(fail):
    """Every command's, skill's, and agent's frontmatter parses as YAML.

    ``argument-hint: [a] [b]`` - two bracket groups, unquoted - reads to PyYAML
    as a flow sequence for the first ``[...]`` with the second left over as
    trailing garbage, and it refuses to parse. At runtime that is worse than a
    rejected field: Claude Code loads the file with *empty* frontmatter, so
    ``description``, ``allowed-tools`` and everything else silently vanish
    too, not just ``argument-hint``. ``localgpu`` 0.1.19 and
    ``obsidian-vault`` 0.3.9 shipped exactly this in four files
    (``plugin/localgpu/commands/index.md``, ``plugin/obsidian-vault/commands/
    graph.md``, ``init.md``, ``repair.md``); ``claude plugin validate`` was
    the first thing to notice, not this script.

    Parsing the whole frontmatter block with the same loader Claude Code
    uses - rather than grepping for two ``[...]`` groups - catches the class:
    any frontmatter PyYAML refuses, for any reason, not just this one shape.
    A checker whose parse is weaker than the loader's cannot fail where the
    loader fails; it can only agree with itself.

    Agent files (``plugin/**/agents/**/*.md``, ``skills/**/agents/**/*.md``)
    carry the same risk through a different shape: the ``<example>``
    convention documented by ``plugin-dev``'s own ``plugin-validator.md``
    puts a bare trailing ``Examples:`` in an unquoted plain scalar
    ``description``, which YAML reads as the start of a new mapping key and
    refuses with "mapping values are not allowed here" - dropping ``tools``
    and ``model`` right alongside it. Agents were missing from this check's
    globs entirely until that gap was found while `plugin/crew/agents/*.md`
    (54 files) was about to be touched wholesale; a block scalar
    (``description: |``) carries the identical text without tripping the
    parser, so the fix belongs in each agent file's frontmatter, not in
    loosening this check.

    Two more gaps Codex found in review of the same function, both the same
    class as the one above - a file the check should have scanned, silently
    was not:

    - The globs ended in a literal ``*.md``, matching only files directly
      inside ``commands/`` or ``agents/``. Claude Code namespaces a command
      by its subdirectory (``commands/group/x.md`` -> ``/plugin:group:x``),
      so a nested command file was never scanned at all - not "scanned and
      passed", just skipped. Widened every ``commands`` and ``agents`` glob
      to ``**/*.md`` so any depth matches, mirroring how the ``SKILL.md``
      globs already used ``**`` for the same reason.
    - The closing-delimiter search, ``text.find("\\n---\\n", 4)``, required a
      newline *after* the closing ``---``. A file whose content ends exactly
      at the closing delimiter - no trailing newline, e.g. because it was
      truncated or has no body - has no ``\\n---\\n`` substring anywhere, so
      ``end`` came back ``-1`` and the whole file was skipped rather than
      parsed, regardless of what the frontmatter said. Replaced the fixed
      string search with a regex that also accepts the closing ``---`` at
      end of file.
    """
    try:
        import yaml
    except ImportError as exc:  # pragma: no cover - CI job, not a test
        fail(
            "check_argument_hint_frontmatter needs PyYAML to parse frontmatter "
            "the way the loader does (`pip install pyyaml`) - refusing to "
            "validate with a weaker parser than the thing being validated: "
            f"{exc}"
        )
        return

    paths = sorted(
        set(glob.glob(os.path.join(ROOT, "plugin", "**", "commands", "**", "*.md"), recursive=True))
        | set(glob.glob(os.path.join(ROOT, "skills", "**", "commands", "**", "*.md"), recursive=True))
        | set(glob.glob(os.path.join(ROOT, "plugin", "**", "SKILL.md"), recursive=True))
        | set(glob.glob(os.path.join(ROOT, "skills", "*", "SKILL.md")))
        | set(glob.glob(os.path.join(ROOT, "plugin", "**", "agents", "**", "*.md"), recursive=True))
        | set(glob.glob(os.path.join(ROOT, "skills", "**", "agents", "**", "*.md"), recursive=True))
    )
    # The closing delimiter is normally followed by a blank line and body, but
    # a file can legitimately end right at the closing "---" with no trailing
    # newline - accept both rather than silently skipping the ones that do.
    closing_delim = re.compile(r"\n---(?:\n|\Z)")
    for path in paths:
        text = read(path)
        if not text.startswith("---\n"):
            continue
        match = closing_delim.search(text, 4)
        if not match:
            continue
        end = match.start()
        rel = os.path.relpath(path, ROOT).replace("\\", "/")
        try:
            yaml.safe_load(text[4:end])
        except yaml.YAMLError as exc:
            detail = str(exc).replace("\n", " ")
            fail(f"{rel}: frontmatter is not valid YAML, so this file will not load: {detail}")


def check_license_consistency(entries, fail):
    """Every plugin's declared licence matches the repository's own LICENSE.

    Root `LICENSE` is GNU GPL v2; two plugins shipped `"license": "MIT"` and
    three shipped no `license` key at all, so a consumer reading `plugin.json`
    and a consumer reading `LICENSE` reached different conclusions about the
    same code - MIT into GPL-2 is a lawful direction of copy, so nothing
    upstream was broken, but the plugin's own claim about itself was wrong
    either way: silently permissive where the repo is copyleft, or silently
    unstated where the repo picked a licence on purpose.

    `EXPECTED_LICENSE` is hard-coded rather than parsed out of LICENSE's text -
    licence text is not the kind of thing a checker should be inferring an
    SPDX id from, and a wording change in the file (a typo fix, added boilerplate)
    is not a signal that the project's declared licence changed. Both sides
    only ever move on a human editing them.
    """
    for entry in entries:
        if not entry["source"].startswith("./plugin/"):
            continue
        manifest = os.path.join(
            ROOT, entry["source"].lstrip("./"), ".claude-plugin", "plugin.json"
        )
        if not os.path.isfile(manifest):
            continue
        declared = json.loads(read(manifest)).get("license")
        if declared != EXPECTED_LICENSE:
            fail(
                f"{entry['name']}: plugin.json license is {declared!r}, "
                f"repository LICENSE requires {EXPECTED_LICENSE!r}"
            )


def check_catalogs(entries, fail):
    """Both install scripts list the same keys, in the same order, as the marketplace."""
    skills = [e["name"] for e in entries if e["source"].startswith("./skills/")]
    plugins = [e["name"] for e in entries if e["source"].startswith("./plugin/")]

    shell = read(SH)
    pwsh = read(PS1)

    def keys(var):
        return bash_array(shell, var) or []

    def ps_catalog(var):
        return ps_keys(pwsh, var) or []

    for label, actual, expected in (
        ("SKILL_KEYS (.sh)", keys("SKILL_KEYS"), skills),
        ("PLUGIN_KEYS (.sh)", keys("PLUGIN_KEYS"), plugins),
        ("SkillCatalog (.ps1)", ps_catalog("SkillCatalog"), skills),
        ("PluginCatalog (.ps1)", ps_catalog("PluginCatalog"), plugins),
    ):
        if actual != expected:
            fail(
                f"{label} does not match marketplace.json\n"
                f"      has:      {actual}\n"
                f"      expected: {expected}"
            )


def check_menu_parity(fail):
    """The two install scripts must offer the same menu, in the same order.

    ``--select 3,7`` is positional, so a row present in one script and not the other
    silently means something different on Windows and Linux, and every doc that names an
    item by number is wrong for half the users.
    """
    shell = read(SH)
    pwsh = read(PS1)

    sh_keys = bash_array(shell, "MENU_KEYS") or []
    sh_defaults = re.search(r"^MENU_DEFAULT=\((.*?)\)", shell, re.S | re.M).group(1).split()
    catalog = re.search(r"\$script:Catalog\s*=\s*@\((.*?)^\)", pwsh, re.S | re.M).group(1)
    catalog = "\n".join(
        line for line in catalog.splitlines() if not line.lstrip().startswith("#")
    )
    ps_rows = re.findall(
        r"Key\s*=\s*'([^']+)'\s*;\s*Default\s*=\s*\$(true|false)", catalog
    )
    ps_menu = [k for k, _ in ps_rows]
    ps_defaults = ["1" if d == "true" else "0" for _, d in ps_rows]

    if sh_keys != ps_menu:
        fail(
            "the two install scripts do not offer the same menu\n"
            f"      .sh:  {sh_keys}\n"
            f"      .ps1: {ps_menu}"
        )
    # MENU_NAME is one quoted label per line and its entries contain spaces, so
    # bash_array (which splits on whitespace) can only count it, not read it. Nothing
    # else checks this length: when obsidian-mcp was added to MENU_KEYS and not to
    # MENU_NAME, every label from that row on displayed the NEXT item's text and every
    # check stayed green.
    name_block = re.search(r"^MENU_NAME=\((.*?)^\)", shell, re.S | re.M)
    if not name_block:
        fail("the .sh has no MENU_NAME array")
    else:
        labels = len(re.findall(r'^\s*"', name_block.group(1), re.M))
        if labels != len(sh_keys):
            fail(
                f"MENU_NAME has {labels} labels but MENU_KEYS has {len(sh_keys)} rows "
                "in the .sh - every label from the gap on shows another item's text"
            )
    if len(sh_defaults) != len(sh_keys):
        fail("MENU_DEFAULT has a different length from MENU_KEYS in the .sh")
    elif sh_defaults != ps_defaults:
        differing = [
            f"{k} (.sh {a}, .ps1 {b})"
            for k, a, b in zip(sh_keys, sh_defaults, ps_defaults)
            if a != b
        ]
        fail(f"menu rows are ticked by default in one script and not the other: {differing}")

    catalogues = installer_catalogues(shell, pwsh, fail)
    if catalogues:
        for ours, theirs in zip(catalogues[0].menu, catalogues[1].menu):
            if ours.key == theirs.key and ours.key not in DELIBERATE_LABELS:
                compare_text(f"menu row {ours.key}: the label", ours.name, theirs.name, fail)


# Menu rows whose text differs between the two scripts on purpose, and why.
DELIBERATE_LABELS = {
    "prereqs": "each names its own package set, and root or sudo against Administrator",
}


def compare_text(what: str, shell: str, pwsh: str, fail) -> None:
    """One thing both scripts state, compared as written."""
    if shell != pwsh:
        fail(f"{what} differs between the install scripts\n"
             f"      .sh:  {shell}\n      .ps1: {pwsh}")


def installer_catalogues(shell: str, pwsh: str, fail):
    """Both catalogues as scripts/installer_selection.py reads them, or None.

    That reader refuses text it does not know, so a label it cannot read is a failure
    here and never a row that went uncompared."""
    scripts = os.path.dirname(os.path.abspath(__file__))
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    import installer_selection as reader  # pylint: disable=import-outside-toplevel,import-error
    try:
        return reader.read_sh(shell), reader.read_ps1(pwsh)
    except reader.CatalogueError as error:
        fail(f"the installers' catalogues cannot be compared: {error}")
        return None


def group_specs(shell: str, pwsh: str, bash_var: str, ps_var: str, fail):
    """Each group item's 'plugin@marketplace|source|marketplace-name', from both scripts.

    SKILL_SPEC and SkillCatalog build theirs from the key, so the shared ending is read
    and put back on each key. None, after a failure, where either cannot be read."""
    sh_block = re.search(rf"^{bash_var}_SPEC=\((.*?)^\)", shell, re.S | re.M)
    ps_block = re.search(rf"\$script:{ps_var}\s*=\s*@\((.*?)^\)", pwsh, re.S | re.M)
    sh_specs = re.findall(r'^\s*"([^"]+)"', sh_block.group(1), re.M) if sh_block else []
    ps_specs = re.findall(r"^[^#\n]*?\bSpec\s*=\s*'([^']+)'", ps_block.group(1),
                          re.M) if ps_block else []
    if bash_var == "SKILL":
        sh_end = re.search(r'SKILL_SPEC\+=\("\$\{SKILL_KEYS\[\$_i\]\}(@[^"$]+)"\)', shell)
        ps_end = re.search(r'-NotePropertyName Spec -NotePropertyValue "\$\(\$sk\.Key\)(@[^"$]+)"',
                           pwsh)
        sh_specs = [key + sh_end.group(1) for key in bash_array(shell, "SKILL_KEYS") or []
                    ] if sh_end else []
        ps_specs = [key + ps_end.group(1) for key in ps_keys(pwsh, ps_var) or []
                    ] if ps_end else []
    for name, specs in ((f"{bash_var}_SPEC in the .sh", sh_specs), (f"${ps_var} in the .ps1", ps_specs)):
        if not specs:
            fail(f"no plugin source could be read from {name}")
    return (sh_specs, ps_specs) if sh_specs and ps_specs else None


def check_group_parity(fail):
    """Every sub-picker group has to hold the same entries, in order, in both scripts."""
    shell = read(SH)
    pwsh = read(PS1)

    groups = (
        ("own-skills", "SKILL_KEYS", "SkillCatalog"),
        ("team", "TEAM_KEYS", "TeamCatalog"),
        ("community", "COMMUNITY_KEYS", "CommunityCatalog"),
        ("repo-plugins", "PLUGIN_KEYS", "PluginCatalog"),
        ("skill-sets", "SKILLSET_KEYS", "SkillSetCatalog"),
    )
    for menu_key, bash_var, ps_var in groups:
        sh_keys = bash_array(shell, bash_var)
        if sh_keys is None:
            fail(f"{menu_key}: the .sh has no {bash_var} array")
            continue
        ps_entries = ps_keys(pwsh, ps_var)
        if ps_entries is None:
            fail(f"{menu_key}: the .ps1 has no ${ps_var}")
            continue
        if sh_keys != ps_entries:
            fail(
                f"{menu_key}: {bash_var} and ${ps_var} do not match\n"
                f"      .sh:  {sh_keys}\n"
                f"      .ps1: {ps_entries}"
            )
        if not sh_keys:
            fail(f"{menu_key}: the group is empty, so its sub-picker would show nothing")

        # The Spec strings (plugin, pinned source, marketplace name) must match too: a name
        # that differs in one makes that platform re-add the marketplace on every run.
        specs = group_specs(shell, pwsh, bash_var.removesuffix("_KEYS"), ps_var, fail)
        if specs and specs[0] != specs[1]:
            compare_text(f"{menu_key}: the plugin sources", str(sorted(set(specs[0]) - set(specs[1]))),
                         str(sorted(set(specs[1]) - set(specs[0]))), fail)
        if specs and len(specs[0]) != len(sh_keys):
            fail(f"{menu_key}: {len(sh_keys)} items but {len(specs[0])} plugin sources")

    # What a sub-picker shows, and which of its items start unticked.
    catalogues = installer_catalogues(shell, pwsh, lambda _: None)  # check_menu_parity reports it
    if not catalogues:
        return
    for ours, theirs in zip(catalogues[0].groups, catalogues[1].groups):
        for part in ("menu_key", "noun", "single", "label"):
            compare_text(f"group {ours.menu_key}: the {part}", getattr(ours, part),
                         getattr(theirs, part), fail)
        for one, other in zip(ours.entries, theirs.entries):
            if one.key == other.key:
                compare_text(f"{ours.menu_key} item {one.key}: the label", one.name, other.name, fail)
        off = [[entry.key for entry in group.entries if not entry.on] for group in (ours, theirs)]
        compare_text(f"group {ours.menu_key}: the items off by default", str(off[0]), str(off[1]), fail)
        if theirs.menu_key == "community":
            opt_in = re.search(r"^\$script:CommunityOptIn = @\((.*?)\)", pwsh, re.M)
            listed = re.findall(r"'([^']+)'", opt_in.group(1)) if opt_in else None
            if listed != off[1]:
                fail(f"community: the .ps1 starts {off[1]} unticked but D leaves {listed} unticked")


def check_docs(entries, fail):
    """The catalog tables list every entry."""
    skills = [e["name"] for e in entries if e["source"].startswith("./skills/")]
    plugins = [e["name"] for e in entries if e["source"].startswith("./plugin/")]

    for doc, wanted, link in (
        ("skills/README.md", skills, "{name}"),
        ("plugin/README.md", plugins, "{name}"),
        ("README.md", skills, "skills/{name}"),
        ("README.md", plugins, "plugin/{name}"),
    ):
        text = read(os.path.join(ROOT, doc))
        for name in wanted:
            if f"[`{name}`]({link.format(name=name)})" not in text:
                fail(f"{doc}: no table row linking to '{name}'")


def is_ancestor(older: str, newer: str) -> bool:
    """True when `older` is an ancestor of `newer`, or the same commit."""
    done = subprocess.run(
        ["git", "-C", ROOT, "merge-base", "--is-ancestor", older, newer],
        capture_output=True,
        text=True,
        check=False,
    )
    return done.returncode == 0


_DECLARED: dict[tuple[str, str], dict[str, str] | None] = {}
_BATCH: ContextVar[subprocess.Popen[bytes] | None] = ContextVar("batch", default=None)


def _fallback() -> None:
    """Retry the failed request and all remaining ones through git show."""
    _BATCH.set(None)
    print("  note: git cat-file unavailable - using git show for version drift",
          file=sys.stderr)


@contextlib.contextmanager
def _manifest_batch() -> Iterator[None]:
    """Keep one child for both walks, including when a finding raises."""
    try:
        child = subprocess.Popen(
            ["git", "-C", ROOT, "cat-file", "--batch"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
    except OSError:
        _fallback()
        yield
        return

    with child:
        token = _BATCH.set(child)
        try:
            yield
        finally:
            _BATCH.reset(token)
            # A failed flush can leave the same request buffered for close.
            with contextlib.suppress(OSError):
                child.stdin.close()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()  # Popen's context manager reaps it.


def _batch_blob(child: subprocess.Popen[bytes], spec: str) -> str | None:
    """Finish one reply before sending another so neither pipe fills up."""
    # On Windows the git launcher can exit while its child still owns the pipes.
    if child.poll() is not None:
        raise OSError("cat-file exited")
    request = spec.encode("ascii")
    child.stdin.write(request + b"\n")
    child.stdin.flush()
    header = child.stdout.readline()
    if header == request + b" missing\n":
        return None
    match = re.fullmatch(rb"(?:[0-9a-f]{40}|[0-9a-f]{64}) blob ([0-9]+)\n", header)
    if not match:
        raise OSError("unexpected cat-file header")
    size = int(match[1])
    body = child.stdout.read(size)
    if len(body) != size or child.stdout.read(1) != b"\n":
        raise OSError("incomplete cat-file reply")
    return body.decode("utf-8", errors="strict").strip()


def _manifest_blob(commit: str) -> str | None:
    spec = f"{commit}:.claude-plugin/marketplace.json"
    child = _BATCH.get()
    if child is not None:
        try:
            return _batch_blob(child, spec)
        except (OSError, ValueError, OverflowError):
            _fallback()
    return git("show", spec)


def declared_at(commit: str) -> dict[str, str] | None:
    """{name: version} as the manifest declared it at `commit`, or None if unreadable.

    Both walks share one git cat-file --batch reader. Outside the walk, or
    from the first failed exchange onward, git show reads each uncached blob.

    None ends the caller's walk, which narrows the window rather than widening
    it - the one direction that under-checks. It covers an unreadable blob and
    also a manifest whose entries are malformed, which before this was an
    uncaught raise and a loud crash. Both are quiet here. That is survivable
    only because the walk is over committed history, so a malformed manifest in
    it was already rejected by this script when it landed, and because CI sets
    `fetch-depth: 0` for this check by name. Neither is a guarantee; if a
    shallow clone ever reaches this code the walk goes short and silent.

    Cached: the two history walks cover mostly the same commits, and every
    marketplace entry walks them again, so the uncached form fetched and parsed
    the same few dozen blobs some eighty times over and cost three minutes.
    Keyed by ROOT as well as commit because the test suite repoints ROOT at
    throwaway fixtures whose commits can hash identically.
    """
    key = (ROOT, commit)
    if key not in _DECLARED:
        blob = _manifest_blob(commit)
        try:
            _DECLARED[key] = {e["name"]: e["version"] for e in json.loads(blob)["plugins"]}
        except (ValueError, KeyError, TypeError):
            _DECLARED[key] = None
    return _DECLARED[key]


def version_set_at(name: str, version: str, history: list[str]) -> str | None:
    """The oldest commit at which this entry already declared its current version."""
    found = None
    for commit in history:  # newest first
        declared = declared_at(commit)
        if declared is None or declared.get(name) != version:
            break
        found = commit
    return found


def bump_candidates(name: str, version: str, histories: list[list[str]]) -> list[str]:
    """Where this version could have been set, taking the widest window available.

    ``version_set_at`` stops at the first commit whose manifest declares a
    different version, which is only the right answer when the versions along
    the walk are monotonic. They are not across a merge: ``git log -- <path>``
    is ordered by date, so a side branch that forked *before* the bump
    interleaves its still-old manifest in among the newer commits, the walk
    stops there, and the window shrinks to the merge itself - which then diffs
    against its own tree and reports nothing changed. That is how 0.19.29
    shipped a changed ``plugin/crew/`` under an unbumped version.

    So the walk runs over two orderings - by date and by ``--first-parent`` -
    and each answers a shape the other gets wrong. First-parent alone is *not*
    the fix: GitHub Actions checks out ``refs/pull/N/merge`` on a
    ``pull_request`` event, whose first parent is the base branch, so a
    first-parent walk follows ``main`` straight past the PR's own bump and goes
    blind on exactly the diff CI exists to judge.

    Both candidates are kept, then narrowed by ancestry: if one is an ancestor
    of the other it is the older, so it alone is kept and the window is the
    wider of the two. When neither is an ancestor of the other the ordering is
    genuinely unknown, and both are returned so the caller checks both windows.
    "Could not tell which is older" must not collapse into either branch -
    picking one would be a guess wearing the label of a check.
    """
    found = {version_set_at(name, version, h) for h in histories}
    found.discard(None)
    if len(found) < 2:
        return sorted(found)
    return sorted(
        c for c in found if not any(o != c and is_ancestor(o, c) for o in found)
    )


@_manifest_batch()
def check_versions(entries, fail):
    """A plugin whose files changed since its version was last set is stale for users.

    'claude plugin update' compares declared versions, so an edit without a bump never
    reaches a machine that already installed the older copy.
    """
    if not git("rev-parse", "--git-dir"):
        print("  note: not a git checkout - skipping the version-drift check")
        return
    manifest = ".claude-plugin/marketplace.json"
    history = git("log", "--format=%H", "--", manifest).split()
    if not history:
        print("  note: no history for marketplace.json - skipping the version-drift check")
        return
    # See bump_candidates: the date ordering and the first-parent ordering each
    # miss a commit shape the other catches, so both are walked.
    first_parent = git("log", "--first-parent", "--format=%H", "--", manifest).split()

    for entry in entries:
        name, version = entry["name"], entry["version"]
        source = entry["source"].lstrip("./")
        for bump in bump_candidates(name, version, [history, first_parent]):
            changed = subprocess.run(
                ["git", "-C", ROOT, "diff", "--quiet", bump, "HEAD", "--", source],
                check=False,
            )
            if changed.returncode == 1:
                fail(
                    f"{name}: {source}/ has changed since version {version} was set "
                    f"({git('log', '-1', '--format=%h %cs', bump)}), but the version was "
                    "not bumped - 'claude plugin update' compares versions, so every "
                    "already-installed copy stays stale. Bump it in marketplace.json."
                )
                break  # one report per entry; the other window says the same thing


CLAIM_RE = re.compile(r"<!--\s*claim:\s*([a-z0-9-]+(?::[a-z0-9._-]+)?)\s*-->")
CODE_SPAN_RE = re.compile(r"`[^`]*`")
SKILLS_RE = re.compile(r"(\d+)(?:\s+of\s+(\d+))?\s+skills\b")
PLUGIN_SKILLS_RE = re.compile(r"(\d+)\s+(?:bundled\s+)?skills?\b")
PLUGIN_COMMANDS_RE = re.compile(r"(\d+)\s+(?:slash\s+)?commands?\b")
PLUGIN_HOOKS_RE = re.compile(r"(\d+)\s+hook\s+entr(?:y|ies)\b")
VERSION_ROW_RE = re.compile(r"^\|\s*\*\*Version\*\*\s*\|\s*([0-9][0-9.]*)")
MARKDOWN_LINES_RE = re.compile(r"([\d,]+)\s+lines\b")
BIND_WINDOW = 12


def count_crew_markdown_lines() -> int | None:
    """Total lines across every tracked `plugin/crew/*.md` file, recursively.

    Counted with `splitlines()` per file rather than `wc -l` semantics, so a
    file with no trailing newline is not undercounted by one -- the same
    reason `plugin/crew/BUDGETS.md` warns its own figure moves when a
    `plugin/crew/*.md` file is added, removed or resized, including itself.

    Returns None, not 0, if git could not answer -- uses `_tracked_files`
    rather than the shared `git()` helper, which collapses any failure to
    `''`. `''.split()` is `[]`, so a git failure used to total to exactly 0,
    and a claim of "0 plugin/crew Markdown lines" would have passed as
    verified when nothing was actually counted -- the repo's own named
    recurring bug, an unknown collapsing into the safe-looking value. The
    caller must treat None as its own outcome (UNVERIFIED) and never compare
    it as though it were a real count.
    """
    listed = _tracked_files("plugin/crew/*.md")
    if listed is None:
        return None
    return sum(len(read(os.path.join(ROOT, rel)).splitlines()) for rel in listed)


def count_plugin_skills(name: str) -> int:
    """How many bundled skills ``plugin/<name>/skills/`` actually holds.

    Counted the same way a person verifies it by eye - a subdirectory with its
    own ``SKILL.md`` - rather than a raw directory listing, so a stray file or
    an in-progress folder with no ``SKILL.md`` yet does not inflate the count.
    """
    skills_dir = os.path.join(ROOT, "plugin", name, "skills")
    if not os.path.isdir(skills_dir):
        return 0
    return sum(
        1
        for entry in os.listdir(skills_dir)
        if os.path.isfile(os.path.join(skills_dir, entry, "SKILL.md"))
    )


def _tracked_files(pathspec: str) -> list[str] | None:
    """List tracked files under ``pathspec``, or None if git could not answer.

    Deliberately reads git's INDEX, not the working tree - a command or agent
    only counts once it is what actually ships, and ``tracked`` is the
    cheapest available proxy for "shipped" this checker has. That choice is
    kept; what changes here is what a FAILURE to read the index looks like.

    Run with ``-z`` (NUL-separated) and ``core.quotepath=off``: git quotes a
    non-ASCII filename by default (``"caf\\303\\251.md"``, octal-escaped,
    inside literal quote characters) when writing newline-separated output,
    and ``str.endswith(".md")`` on that quoted form is false - a real command
    with a non-ASCII name would silently not count. ``-z`` sidesteps the
    quoting entirely and NUL cannot appear in a filename, so splitting on it
    is unambiguous.

    Returns None - not ``[]`` - when git itself failed to run: no git binary
    on PATH, or ROOT is not inside a git working tree. ``[]`` means git ran
    and truthfully reported zero tracked files; None means "could not tell",
    and the two must never collapse into each other. They did, once: with
    the previous shape (the shared ``git()`` helper, which returns ``''`` on
    any failure) a machine with no git read every plugin's commands/agents
    as zero, and a catalog line claiming "0 commands" would have passed
    unchecked instead of failing loudly - this repo's own named recurring
    bug, an unknown collapsing into the safe-looking value. Every caller of
    this function must treat None as its own outcome and fail, never compare
    it as though it were a real count.
    """
    done = subprocess.run(
        ["git", "-C", ROOT, "-c", "core.quotepath=off", "ls-files", "-z", pathspec],
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode != 0:
        return None
    return [p for p in done.stdout.split("\0") if p]


def count_plugin_hooks(name: str) -> int | None:
    """How many command entries ``plugin/<name>/hooks/hooks.json`` registers
    (L-0772): one per ``{"type": "command", ...}`` object, every event and
    matcher, both flavours. No ``hooks.json`` is a real zero; one that does not
    parse, or is not the documented shape, is None ("could not count"), never
    a zero."""
    path = os.path.join(ROOT, "plugin", name, "hooks", "hooks.json")
    try:
        os.lstat(path)
    except FileNotFoundError:
        return 0
    except OSError:
        return None  # could not look: not proof there is no hooks.json
    if not os.path.isfile(path):
        return None
    try:
        text = read(path)
    except (OSError, UnicodeError):
        return None
    try:
        events = json.loads(text)["hooks"]
        return sum(1 for entries in events.values() for entry in entries
                   for hook in entry["hooks"] if hook.get("type") == "command")
    except (ValueError, KeyError, TypeError, AttributeError):
        return None


def count_plugin_commands(name: str) -> int | None:
    """How many slash commands ``plugin/<name>/commands/`` actually holds.

    Counted from git's index via `_tracked_files`, filtered to ``.md`` files,
    NOT a working-tree directory listing. This is deliberately not the same
    shape as ``ls plugin/<name>/commands | wc -l`` at a prompt: that counts a
    dotfile, an untracked scratch draft, or anything else left lying around
    that never shipped, and a plain ``os.listdir`` also only sees the top
    level. Counted recursively for that second reason - Claude Code loads a
    command in a namespaced subdirectory (``commands/group/x.md``) as
    ``/plugin:group:x``, the exact same as a top-level one (see
    ``check_argument_hint_frontmatter``'s own namespaced-command fixture), so
    it is a real command and must count as one. `git ls-files` walks
    subdirectories without being told to. No plugin in this repo has a
    namespaced command today (checked 2026-09-22: every ``commands/`` here is
    flat), but the count must not silently drop one if that changes.

    Returns None, not 0, if git could not answer - see `_tracked_files`. A
    missing ``commands/`` directory on disk is still a real, countable zero
    and returns 0 as before; only "git could not tell" returns None.
    """
    commands_dir = f"plugin/{name}/commands"
    if not os.path.isdir(os.path.join(ROOT, commands_dir)):
        return 0
    listed = _tracked_files(f"{commands_dir}/")
    if listed is None:
        return None
    return sum(1 for entry in listed if entry.endswith(".md"))


def check_self_claims(entries, fail):
    """Verify the numbers this repo states about itself, where they are marked.

    Prose drifts. `28 skills` in README and INSTALLATION stayed four days behind
    a marketplace that had reached 34, and `plugin/PLUGINS.md`'s crew row sat at
    0.16.22 through 37 releases, because no check compared either to the source
    of truth beside it.

    The check is keyed on an explicit marker and NOT on the shape of the text.
    A bare `N skills` regex cannot tell the marketplace total from a plugin's
    own bundle -- run across this repo it matched 32 places and was right about
    none of them, because `17 skills` (crew's), `3 skills` (obsidian-vault's)
    and `0 skills` are all true sentences about something else. A checker that
    cannot say WHICH thing a number describes has to either accept every number
    or reject correct ones, and both are worse than silence.

    `skills-count` only ever verified the marketplace total, which is why
    crew's own bundle count drifted (17 vs the 18 on disk) through two
    correction passes with nothing catching it -- there was no marker for "a
    plugin's own skills/ count" until `plugin-skills:<name>` was added
    alongside it. Mark a plugin's own figure with that type; `skills-count`
    still means the marketplace total and nothing else. `plugin-commands:<name>`
    is the same idea for a plugin's own commands/ count, added alongside
    `plugin-skills:<name>` for symmetry.
    `plugin-hooks:<name>` (L-0772) is the same idea for the command entries in
    a plugin's own hooks/hooks.json.

    So: an unmarked number is deliberately not checked, and that silence is the
    design rather than a gap. Marking a claim is how an author opts it in.

    A marker binds to the first line at or after it that matches its claim
    type, within BIND_WINDOW lines. Binding forward rather than requiring the
    same line is what lets a claim inside a fenced code block be marked -- an
    HTML comment inside the fence would render as literal text to every reader,
    so the marker goes above the fence and reaches in. A marker that binds to
    nothing is an error, not a skip: a claim whose target was edited away
    should say so rather than quietly passing forever.

    An unrecognised claim type is also an error. A marker naming a type this
    function does not implement would otherwise collapse into "checked" while
    nothing looked at it, which is the exact defect this check exists to catch.
    """
    skills = str(sum(1 for e in entries if e["source"].startswith("./skills/")))
    versions = {}
    for entry in entries:
        source = entry["source"].lstrip("./")
        manifest = os.path.join(ROOT, source, ".claude-plugin", "plugin.json")
        if os.path.isfile(manifest):
            try:
                versions[entry["name"]] = json.loads(read(manifest))["version"]
            except (ValueError, KeyError):
                pass

    for path in sorted(git("ls-files", "*.md").split()):
        lines = read(os.path.join(ROOT, path)).splitlines()
        fenced = False
        for index, line in enumerate(lines):
            if line.lstrip().startswith("```"):
                fenced = not fenced
                continue
            # A marker only counts where it would really be an invisible HTML
            # comment. Inside a fence or a `code span` it renders as literal
            # text to every reader, so it is documentation of the convention --
            # CLAUDE.md describes the syntax -- and not a claim about anything.
            # Scanning it anyway made this checker fail on the very paragraph
            # explaining it, which is how this line came to exist.
            if fenced:
                continue
            for claim in CLAIM_RE.finditer(CODE_SPAN_RE.sub("", line)):
                kind = claim.group(1)
                window = lines[index : index + BIND_WINDOW]

                if kind == "skills-count":
                    found = next(
                        (m for m in (SKILLS_RE.search(w) for w in window) if m), None
                    )
                    if not found:
                        fail(
                            f"{path}:{index + 1}: claim 'skills-count' binds to nothing "
                            f"within {BIND_WINDOW} lines - the number it marked is gone, "
                            "so either restore it or delete the marker"
                        )
                        continue
                    stated = [g for g in found.groups() if g is not None]
                    if any(g != skills for g in stated):
                        fail(
                            f"{path}:{index + 1}: claims {'/'.join(stated)} skills, "
                            f"but marketplace.json registers {skills}"
                        )

                elif kind.startswith("plugin-skills:"):
                    name = kind.split(":", 1)[1]
                    plugin_names = {
                        e["name"] for e in entries if e["source"].startswith("./plugin/")
                    }
                    if name not in plugin_names:
                        fail(
                            f"{path}:{index + 1}: claim names plugin '{name}', which has "
                            "no entry with source ./plugin/ in marketplace.json"
                        )
                        continue
                    found = next(
                        (m for m in (PLUGIN_SKILLS_RE.search(w) for w in window) if m), None
                    )
                    if not found:
                        fail(
                            f"{path}:{index + 1}: claim 'plugin-skills:{name}' binds to "
                            f"nothing within {BIND_WINDOW} lines - the number it marked is "
                            "gone, so either restore it or delete the marker"
                        )
                        continue
                    actual = count_plugin_skills(name)
                    if int(found.group(1)) != actual:
                        fail(
                            f"{path}:{index + 1}: claims {found.group(1)} skills for plugin "
                            f"'{name}', but plugin/{name}/skills/ has {actual}"
                        )

                elif kind.startswith("plugin-commands:"):
                    name = kind.split(":", 1)[1]
                    plugin_names = {
                        e["name"] for e in entries if e["source"].startswith("./plugin/")
                    }
                    if name not in plugin_names:
                        fail(
                            f"{path}:{index + 1}: claim names plugin '{name}', which has "
                            "no entry with source ./plugin/ in marketplace.json"
                        )
                        continue
                    found = next(
                        (m for m in (PLUGIN_COMMANDS_RE.search(w) for w in window) if m),
                        None,
                    )
                    if not found:
                        fail(
                            f"{path}:{index + 1}: claim 'plugin-commands:{name}' binds to "
                            f"nothing within {BIND_WINDOW} lines - the number it marked is "
                            "gone, so either restore it or delete the marker"
                        )
                        continue
                    actual = count_plugin_commands(name)
                    if actual is None:
                        fail(
                            f"{path}:{index + 1}: could not verify plugin '{name}' "
                            f"commands count - git could not answer for "
                            f"plugin/{name}/commands/ (no git binary, or ROOT is not "
                            "a git working tree)"
                        )
                        continue
                    if int(found.group(1)) != actual:
                        fail(
                            f"{path}:{index + 1}: claims {found.group(1)} commands for "
                            f"plugin '{name}', but plugin/{name}/commands/ has {actual}"
                        )

                elif kind.startswith("plugin-hooks:"):
                    name = kind.split(":", 1)[1]
                    plugin_names = {
                        e["name"] for e in entries if e["source"].startswith("./plugin/")
                    }
                    if name not in plugin_names:
                        fail(
                            f"{path}:{index + 1}: claim names plugin '{name}', which has "
                            "no entry with source ./plugin/ in marketplace.json"
                        )
                        continue
                    found = next(
                        (m for m in (PLUGIN_HOOKS_RE.search(w) for w in window) if m),
                        None,
                    )
                    if not found:
                        fail(
                            f"{path}:{index + 1}: claim 'plugin-hooks:{name}' binds to "
                            f"nothing within {BIND_WINDOW} lines - the number it marked is "
                            "gone, so either restore it or delete the marker"
                        )
                        continue
                    actual = count_plugin_hooks(name)
                    if actual is None:
                        fail(
                            f"{path}:{index + 1}: could not verify plugin '{name}' hook "
                            f"entries - plugin/{name}/hooks/hooks.json does not parse "
                            "as the documented shape"
                        )
                        continue
                    if int(found.group(1)) != actual:
                        fail(
                            f"{path}:{index + 1}: claims {found.group(1)} hook entries for "
                            f"plugin '{name}', but plugin/{name}/hooks/hooks.json has "
                            f"{actual}"
                        )

                elif kind == "crew-markdown-lines":
                    found = next(
                        (m for m in (MARKDOWN_LINES_RE.search(w) for w in window) if m), None
                    )
                    if not found:
                        fail(
                            f"{path}:{index + 1}: claim 'crew-markdown-lines' binds to "
                            f"nothing within {BIND_WINDOW} lines - the number it marked is "
                            "gone, so either restore it or delete the marker"
                        )
                        continue
                    actual = count_crew_markdown_lines()
                    if actual is None:
                        fail(
                            f"{path}:{index + 1}: UNVERIFIED - could not verify "
                            "'crew-markdown-lines' - git could not answer for "
                            "plugin/crew/*.md (no git binary, or ROOT is not a git "
                            "working tree)"
                        )
                        continue
                    stated = int(found.group(1).replace(",", ""))
                    if stated != actual:
                        fail(
                            f"{path}:{index + 1}: claims {found.group(1)} plugin/crew "
                            f"Markdown lines, but plugin/crew/*.md currently totals {actual}"
                        )

                elif kind.startswith("plugin-version:"):
                    name = kind.split(":", 1)[1]
                    if name not in versions:
                        fail(
                            f"{path}:{index + 1}: claim names plugin '{name}', which has "
                            "no entry with a readable plugin.json in marketplace.json"
                        )
                        continue
                    found = next(
                        (m for m in (VERSION_ROW_RE.match(w) for w in window) if m), None
                    )
                    if not found:
                        fail(
                            f"{path}:{index + 1}: claim 'plugin-version:{name}' binds to "
                            f"no '| **Version** |' row within {BIND_WINDOW} lines"
                        )
                        continue
                    if found.group(1) != versions[name]:
                        fail(
                            f"{path}:{index + 1}: catalog says {name} is "
                            f"{found.group(1)}, but {name}/.claude-plugin/plugin.json "
                            f"says {versions[name]}"
                        )

                elif kind.startswith(CONSISTENCY_KINDS):
                    check_consistency_claim(path, index, lines, kind, entries, fail)

                else:
                    fail(
                        f"{path}:{index + 1}: unknown claim type '{kind}'. A marker this "
                        "checker does not implement would otherwise read as verified "
                        "while nothing checked it. Implement it or remove the marker."
                    )


# --- L-0713: release-time consistency claims ------------------------------
#
# Three more marker kinds, keyed the same way as every claim above: an author
# opts a statement in with `<!-- claim: <kind>:<arg> -->`, and an unmarked line
# is never read. Each one compares a statement with the thing it describes:
#
# - `crew-config-file:<name>` - the bound line is the first at or after the
#   marker naming `.crew/config.json` or `.crew/crew.json`, and EVERY such
#   name on it must be `.crew/<name>` (say the other file on another line); `<name>` must be the file crew's repo
#   config readers open, read from the code (the default of
#   `crew_common.repo_config_file`'s `name` parameter, by `ast`, never imported).
# - `plugin-command-table:<plugin>` - the Markdown table starting within the
#   window: the `/<plugin>:<command>` in each row's first cell, as a set, must
#   equal the tracked `plugin/<plugin>/commands/**.md` files.
# - `eval-roster:<plugin>` - the table starting within the window lists each
#   eval case (first cell) and the agent it exercises (second cell): the cases
#   must equal the tracked `plugin/<plugin>/evals/<case>/case.yaml` folders,
#   and each agent must be a tracked `plugin/<plugin>/agents/<agent>.md`. With
#   no table, a line saying "no eval cases" binds instead, and is true only
#   when the folder holds none.
#
# Anything the checker cannot read (no crew_common.py, git not answering) is
# its own UNVERIFIED failure, never a pass.
CONSISTENCY_KINDS = ("crew-config-file:", "plugin-command-table:", "eval-roster:")
CONFIG_FILE_RE = re.compile(r"\.crew/((?:config|crew)\.json)")
CREW_COMMON = ("plugin", "crew", "hooks", "scripts", "crew_common.py")
COMMAND_CELL_RE = r"/{plugin}:([a-z0-9][a-z0-9:-]*)"
TICKED_RE = re.compile(r"`([^`]+)`")
NO_EVALS_RE = re.compile(r"\bno eval cases\b", re.I)


def active_repo_config_name() -> str | None:
    """The `.crew/` file name every repo-config reader opens, from the code, or
    None when crew_common.py cannot be read or no longer says."""
    try:
        tree = ast.parse(read(os.path.join(ROOT, *CREW_COMMON)))
    except (OSError, SyntaxError, ValueError):
        return None
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "repo_config_file":
            names = [a.arg for a in node.args.args]
            defaults = node.args.defaults
            offset = len(names) - len(defaults)
            for position, default in enumerate(defaults):
                if names[offset + position] == "name" and isinstance(default, ast.Constant) \
                        and isinstance(default.value, str):
                    return default.value
    return None


def _table_rows(lines: list[str], index: int) -> list[list[str]] | None:
    """The rows (cells) of the first Markdown table starting within the window
    at `index`, read to its end even past the window; None when there is none."""
    start = next((i for i in range(index, min(index + BIND_WINDOW, len(lines)))
                  if lines[i].lstrip().startswith("|")), None)
    if start is None:
        return None
    rows = []
    for line in lines[start:]:
        if not line.lstrip().startswith("|"):
            break
        cells = re.split(r"(?<!\\)\|", line.strip().strip("|"))
        rows.append([c.strip() for c in cells])
    return rows


def _tracked_names(pathspec: str, pattern: str) -> set[str] | None:
    """The first group of `pattern` over every tracked file under `pathspec`;
    None when git could not answer (never an empty set standing in for that)."""
    listed = _tracked_files(pathspec)
    if listed is None:
        return None
    found = set()
    for rel in listed:
        match = re.fullmatch(pattern, rel)
        if match:
            found.add(match.group(1))
    return found


def check_consistency_claim(path, index, lines, kind, entries, fail):
    """One `crew-config-file:`, `plugin-command-table:` or `eval-roster:` marker."""
    where = f"{path}:{index + 1}"
    kind, arg = kind.split(":", 1)
    if kind == "crew-config-file":
        truth = active_repo_config_name()
        if truth is None:
            fail(f"{where}: UNVERIFIED - could not read which file crew's repo config "
                 f"readers open ({'/'.join(CREW_COMMON)}: repo_config_file's `name` default)")
            return
        if arg != truth:
            fail(f"{where}: claims the active repo config is .crew/{arg}, but "
                 f"crew_common.repo_config_file opens .crew/{truth}")
            return
        for line in lines[index:index + BIND_WINDOW]:
            named = set(CONFIG_FILE_RE.findall(CLAIM_RE.sub("", line)))
            if named:
                for other in sorted(named - {arg}):
                    fail(f"{where}: the marked line names .crew/{other} beside the "
                         f"config, but the active repo config is .crew/{arg} - a marked "
                         "line names only that file")
                return
        fail(f"{where}: claim 'crew-config-file:{arg}' binds to nothing within "
             f"{BIND_WINDOW} lines - restore the statement or delete the marker")
        return

    plugins = {e["name"] for e in entries if e["source"].startswith("./plugin/")}
    if arg not in plugins:
        fail(f"{where}: claim names plugin '{arg}', which has no entry with source "
             "./plugin/ in marketplace.json")
        return
    rows = _table_rows(lines, index)

    if kind == "plugin-command-table":
        if rows is None:
            fail(f"{where}: claim 'plugin-command-table:{arg}' binds to no table within "
                 f"{BIND_WINDOW} lines")
            return
        actual = _tracked_names(f"plugin/{arg}/commands/",
                                rf"plugin/{re.escape(arg)}/commands/(.+)\.md")
        if actual is None:
            fail(f"{where}: UNVERIFIED - git could not list plugin/{arg}/commands/")
            return
        actual = {name.replace("/", ":") for name in actual}
        cell = re.compile(COMMAND_CELL_RE.format(plugin=re.escape(arg)))
        listed = {m.group(1) for row in rows for m in [cell.search(row[0])] if m}
        for name in sorted(actual - listed):
            fail(f"{where}: the command table has no row for /{arg}:{name}, which "
                 f"plugin/{arg}/commands/ ships")
        for name in sorted(listed - actual):
            fail(f"{where}: the command table lists /{arg}:{name}, which has no file "
                 f"under plugin/{arg}/commands/")
        return

    cases = _tracked_names(f"plugin/{arg}/evals/",
                           rf"plugin/{re.escape(arg)}/evals/([^/]+)/case\.yaml")
    agents = _tracked_names(f"plugin/{arg}/agents/",
                            rf"plugin/{re.escape(arg)}/agents/([^/]+)\.md")
    if cases is None or agents is None:
        fail(f"{where}: UNVERIFIED - git could not list plugin/{arg}/evals/ or agents/")
        return
    if rows is None:
        if any(NO_EVALS_RE.search(line) for line in lines[index:index + BIND_WINDOW]):
            if cases:
                fail(f"{where}: says there are no eval cases, but plugin/{arg}/evals/ "
                     f"holds {', '.join(sorted(cases))}")
            return
        fail(f"{where}: claim 'eval-roster:{arg}' binds to no table and no 'no eval "
             f"cases' line within {BIND_WINDOW} lines")
        return
    listed = {}
    for row in rows:
        ticked = [TICKED_RE.search(c) for c in row[:2]]
        if len(ticked) == 2 and all(ticked):
            listed[ticked[0].group(1)] = ticked[1].group(1)
    for case in sorted(cases - set(listed)):
        fail(f"{where}: the eval roster has no row for {case}, which "
             f"plugin/{arg}/evals/ holds")
    for case in sorted(set(listed) - cases):
        fail(f"{where}: the eval roster lists {case}, which plugin/{arg}/evals/ "
             "does not hold")
    for case, agent in sorted(listed.items()):
        if agent not in agents:
            fail(f"{where}: eval {case} exercises agent '{agent}', but "
                 f"plugin/{arg}/agents/{agent}.md does not exist")


# Which marketplace entry's own JSON `description` states which counts.
#
# A JSON string cannot carry an invisible `<!-- claim: ... -->` comment the
# way a .md file can - it would render as literal text in the menu. So this
# table is the opt-in mechanism for `description` prose instead of a marker:
# adding a plugin here is how an author says "check this entry's description",
# and the silence rule is unchanged - an entry not listed here is deliberately
# not checked, the same as an unmarked number in a .md file.
#
# Each value names which phrases to look for, by kind. "commands" means a
# single "N slash commands" phrase, checked with `count_plugin_commands` -
# git's tracked-file index under plugin/<name>/commands/, recursively, not a
# directory listing; see that function's docstring. "skills" means a single
# "N bundled skills" phrase, checked with the same `count_plugin_skills` the
# plugin-skills: .md marker uses. An entry must be a ./plugin/ one - a skill
# has no commands/ or skills/ directory of its own, only a plugin bundles
# other things - and a kind this table does not implement fails loudly
# rather than being silently skipped, the same "unknown claim type" rule
# check_self_claims applies to a .md marker.
DESCRIPTION_CLAIMS: dict[str, tuple[str, ...]] = {
    "crew": ("commands", "skills"),
}

DESCRIPTION_COMMANDS_RE = re.compile(r"(\d+)\s+slash commands\b")
DESCRIPTION_SKILLS_RE = re.compile(r"(\d+)\s+bundled skills\b")

# kind -> (phrase regex, human phrase for messages, disk counter)
DESCRIPTION_CLAIM_KINDS = {
    "commands": (DESCRIPTION_COMMANDS_RE, "slash commands", count_plugin_commands),
    "skills": (DESCRIPTION_SKILLS_RE, "bundled skills", count_plugin_skills),
}


def check_description_claims(entries, fail):
    """Verify the counts DESCRIPTION_CLAIMS opts in, embedded in a plugin's own
    marketplace `description` string.

    `check_self_claims` cannot reach this text - it scans tracked *.md files
    for an HTML comment, and `.claude-plugin/marketplace.json:229` is neither
    markdown nor commentable. Left unchecked, that description drifted twice
    in the same direction ("27 slash commands, 19 bundled skills" against 28
    and 20 on disk) while every marker-checked .md site stayed correct, because
    nothing was pointed at it. This function is that opt-in, kept explicit
    rather than inferred: it only ever looks at an entry named in
    DESCRIPTION_CLAIMS, for exactly the kinds listed there.
    """
    by_name = {entry["name"]: entry for entry in entries}
    for name, kinds in DESCRIPTION_CLAIMS.items():
        entry = by_name.get(name)
        if entry is None:
            fail(
                f"DESCRIPTION_CLAIMS names plugin '{name}', which has no entry "
                "in marketplace.json"
            )
            continue
        if not entry["source"].startswith("./plugin/"):
            fail(
                f"DESCRIPTION_CLAIMS names '{name}', whose source is "
                f"'{entry['source']}', not ./plugin/ - description claims only "
                "apply to plugin entries"
            )
            continue
        description = entry.get("description", "")
        for kind in kinds:
            if kind not in DESCRIPTION_CLAIM_KINDS:
                fail(
                    f"DESCRIPTION_CLAIMS lists unknown kind '{kind}' for plugin "
                    f"'{name}'. A kind this checker does not implement would "
                    "otherwise read as verified while nothing checked it. "
                    "Implement it or remove it from the table."
                )
                continue
            pattern, phrase, counter = DESCRIPTION_CLAIM_KINDS[kind]
            matches = list(pattern.finditer(description))
            if not matches:
                fail(
                    f"marketplace.json: plugin '{name}' description has no "
                    f"'{phrase}' phrase, but DESCRIPTION_CLAIMS expects one"
                )
                continue
            if len(matches) > 1:
                fail(
                    f"marketplace.json: plugin '{name}' description has "
                    f"{len(matches)} '{phrase}' phrases, expected exactly one"
                )
                continue
            stated = int(matches[0].group(1))
            actual = counter(name)
            if actual is None:
                fail(
                    f"marketplace.json: could not verify plugin '{name}' {kind} "
                    f"count - git could not answer for plugin/{name}/{kind}/ (no "
                    "git binary, or ROOT is not a git working tree)"
                )
                continue
            if stated != actual:
                fail(
                    f"marketplace.json: plugin '{name}' description claims "
                    f"{stated} {phrase}, but plugin/{name}/{kind}/ has {actual}"
                )


def count_plugin_agents(name: str) -> int | None:
    """How many agents ``plugin/<name>/agents/`` actually holds.

    Same rule as ``count_plugin_commands``: git's index via `_tracked_files`,
    filtered to ``.md``, counted recursively - not a working-tree
    ``os.listdir``. Returns None, not 0, if git could not answer.
    """
    agents_dir = f"plugin/{name}/agents"
    if not os.path.isdir(os.path.join(ROOT, agents_dir)):
        return 0
    listed = _tracked_files(f"{agents_dir}/")
    if listed is None:
        return None
    return sum(1 for entry in listed if entry.endswith(".md"))


# The two install scripts' own catalog labels - PLUGIN_NAME in the .sh,
# `Name = '...'` in the .ps1 - are bash/PowerShell string literals, not
# markdown or JSON, so neither can carry a `<!-- claim: ... -->` marker any
# more than marketplace.json's `description` can. CATALOG_CLAIM_KINDS reuses
# the flexible md-marker regexes (PLUGIN_COMMANDS_RE, PLUGIN_SKILLS_RE) -
# these catalog lines have always read "26 commands", never "26 slash
# commands", so the phrase DESCRIPTION_COMMANDS_RE pins to would never match
# here and must not be reused for this file.
PLUGIN_AGENTS_RE = re.compile(r"(\d+)\s+agents?\b")

CATALOG_CLAIM_KINDS = {
    "agents": (PLUGIN_AGENTS_RE, "agents", count_plugin_agents),
    "commands": (PLUGIN_COMMANDS_RE, "commands", count_plugin_commands),
    "skills": (PLUGIN_SKILLS_RE, "skills", count_plugin_skills),
}

# (file, plugin name, kinds to check) - the same opt-in contract as
# DESCRIPTION_CLAIMS: a triple listed here is checked, and a count in
# scripts/install-prerequisites.{sh,ps1} that is not named here is
# deliberately not checked, same as an unmarked number anywhere else. Both
# files carry the identical label text for crew (CLAUDE.md: the two install
# scripts are a matched pair), so both are listed and must agree with the
# same disk counts.
CATALOG_CLAIMS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (SH, "crew", ("agents", "commands")),
    (PS1, "crew", ("agents", "commands")),
)


def _catalog_name_text(text: str, name: str) -> list[str]:
    """Pull every catalog label out of an install script's text whose row
    key is exactly ``name`` - plural, and the caller decides what zero or
    more than one of them means.

    Every ``PLUGIN_NAME``/``Name`` entry is written ``<key>    - <label>`` -
    the key, padding spaces, a dash - whether quoted with ``"`` in the .sh or
    ``'`` in the .ps1, and in both files the key starts immediately after the
    opening quote character. That is what is anchored on
    (``(?<=['\"])<name>\\b``), not a bare substring search for ``name``
    anywhere in the file: a bare search over-matches two different ways, both
    reproduced against this repo's real ``install-prerequisites.sh``.
    ``name="widget"`` searched against a file that also has a
    ``"superwidget    - ..."`` row matches PARTWAY THROUGH that row - the
    substring ``widget`` inside ``superwidget``, immediately followed by the
    same padding-and-dash shape, reads as if it were widget's own row.
    ``name="vault"`` matches partway through ``obsidian-vault``'s OWN row for
    the same reason - a hyphen is a non-word character, so a bare `\\b`
    boundary alone does not save it - and separately matches the unrelated
    ``claude-memories-vault`` skill's row. Anchoring on "immediately after an
    opening quote" rules out all three: neither ``widget`` inside
    ``superwidget`` nor ``vault`` inside ``obsidian-vault`` or
    ``claude-memories-vault`` sits right after an opening quote - only each
    key's own, real opening quote does.

    The quote-lookbehind is used rather than a line-start anchor
    (``^\\s*"<name>``) because it is the shape both files actually share: the
    .sh array element opens ITS LINE with the quote, but the .ps1 ``Name =
    '...'`` field does not - "the character right before the key is the
    opening quote" is true in both, "the key starts the line" is only true
    in the .sh.

    The captured text excludes three characters, not one: both quote
    characters (``'`` and ``"``) - already excluded before this fix, since
    the row's own closing quote is what normally ends the capture - and now
    also ``\\n`` (``[^'\"\\n]*``, was ``[^'\"]*``). The newline exclusion
    only matters when a row's closing quote is missing or malformed: without
    it, the capture would run forward past the current line looking for the
    next quote character ANYWHERE later in the file, potentially swallowing
    a different row's key and label whole. This is what "fails closed" means
    here - with the newline excluded, a malformed row simply stops matching
    at its own line ending (producing no match, or a truncated one the
    0-matches / ambiguous-match checks in `check_catalog_claims` then catch),
    rather than silently matching past it into unrelated text.
    """
    pattern = re.compile(rf"(?<=['\"]){re.escape(name)}\b\s+-\s[^'\"\n]*")
    return pattern.findall(text)


def check_catalog_claims(entries, fail):
    """Verify the counts CATALOG_CLAIMS opts in, embedded in each install
    script's own catalog label for a plugin.

    Scoped to the one plugin's own label text (`_catalog_name_text`), not the
    whole file: matching against the whole script would let a count phrase
    on some OTHER plugin's row satisfy or corrupt this one's check as the
    catalog grows, defeating "exactly one match required". `_catalog_name_text`
    can itself find zero, one, or more than one row for a given key - a
    duplicate or accidentally-merged row is exactly the ambiguity "exactly
    one match required" exists to catch - so that count is checked here the
    same way a phrase count is checked further down.
    """
    by_name = {entry["name"]: entry for entry in entries}
    for path, name, kinds in CATALOG_CLAIMS:
        rel = os.path.relpath(path, ROOT)
        entry = by_name.get(name)
        if entry is None:
            fail(
                f"CATALOG_CLAIMS names plugin '{name}' for {rel}, which has "
                "no entry in marketplace.json"
            )
            continue
        if not entry["source"].startswith("./plugin/"):
            fail(
                f"CATALOG_CLAIMS names '{name}' for {rel}, whose source is "
                f"'{entry['source']}', not ./plugin/ - catalog claims only "
                "apply to plugin entries"
            )
            continue
        if not os.path.isfile(path):
            fail(f"CATALOG_CLAIMS names {rel}, which does not exist")
            continue
        labels = _catalog_name_text(read(path), name)
        if not labels:
            fail(
                f"{rel}: no catalog label found for plugin '{name}' - "
                f"expected \"{name}    - ...\" (or the .ps1 single-quoted form)"
            )
            continue
        if len(labels) > 1:
            fail(
                f"{rel}: plugin '{name}' matches {len(labels)} catalog rows, "
                "expected exactly one - a duplicate or accidentally merged row"
            )
            continue
        label = labels[0]
        for kind in kinds:
            if kind not in CATALOG_CLAIM_KINDS:
                fail(
                    f"CATALOG_CLAIMS lists unknown kind '{kind}' for plugin "
                    f"'{name}' in {rel}. A kind this checker does not "
                    "implement would otherwise read as verified while "
                    "nothing checked it. Implement it or remove it from the "
                    "table."
                )
                continue
            pattern, phrase, counter = CATALOG_CLAIM_KINDS[kind]
            matches = list(pattern.finditer(label))
            if not matches:
                fail(
                    f"{rel}: plugin '{name}' catalog label has no '{phrase}' "
                    f"phrase, but CATALOG_CLAIMS expects one"
                )
                continue
            if len(matches) > 1:
                fail(
                    f"{rel}: plugin '{name}' catalog label has "
                    f"{len(matches)} '{phrase}' phrases, expected exactly one"
                )
                continue
            stated = int(matches[0].group(1))
            actual = counter(name)
            if actual is None:
                fail(
                    f"{rel}: could not verify plugin '{name}' {kind} count - "
                    f"git could not answer for plugin/{name}/{kind}/ (no git "
                    "binary, or ROOT is not a git working tree)"
                )
                continue
            if stated != actual:
                fail(
                    f"{rel}: plugin '{name}' catalog label claims {stated} "
                    f"{phrase}, but plugin/{name}/{kind}/ has {actual}"
                )


POLICY_MARKER = "crew-ignore-policy:list"
POLICY_GITIGNORE = ".gitignore"
# Forward slashes throughout: these are compared against `git ls-files`, which
# emits POSIX separators on every platform. os.path.join would produce
# backslashes here on Windows and the required-source check would report the
# shipped template as missing its marker on Windows only.
POLICY_TEMPLATE = "plugin/crew/skills/crew-setup/SKILL.md"
# The two files that IMPLEMENT the check necessarily contain the marker string
# and example paths, and scanning them makes the checker fail on its own
# docstring. Excluded by path rather than by a cleverer marker rule, because a
# rule that tried to tell a definition from a declaration is one more thing that
# can be wrong.
POLICY_SELF = ("scripts/check-marketplace.py", "scripts/_test/crew-ignore-policy.py")
# CHANGELOG.md is append-only history and must NOT be bound to the current
# policy. It became a marked source by accident - the 0.19.46 entry describes
# this check and names its marker - and it passed only because the policy it
# describes happens to be today's. The next entry to record a CHANGE to the list
# would state the OLD list, correctly, and fail a gate for being accurate about
# the past. History is not a declaration of present policy.
POLICY_HISTORY = ("CHANGELOG.md",)
_UNIGNORE_RE = re.compile(r"!\.crew/([A-Za-z0-9_.*-]+/?)")


def _unignored(text: str) -> set[str]:
    """The `!.crew/<path>` set a file declares, with trailing slashes normalised.

    `!.crew/codemap/` in a .gitignore and `!.crew/codemap` in prose are the same
    claim about the same directory, and a set comparison that failed on the
    slash would fail correct lines.
    """
    return {name.rstrip("/") for name in _UNIGNORE_RE.findall(text)}


def _active_rules(block: str) -> list[str]:
    """The lines of a gitignore block that git actually obeys.

    Comments and blank lines are not rules. Extracting over the raw block made
    three separate mutations invisible, each of which breaks the policy while
    leaving prose that still describes it: commenting out a negation, deleting a
    rule whose explanatory comment above it still names the path, and deleting
    the active `.crew/*` while its comment kept the substring alive. A checker
    that reads a comment as an effective rule is checking the documentation of
    the policy rather than the policy.

    Returned **verbatim**, not stripped. Leading whitespace is significant to
    git and this was got wrong once: `.strip()` made `!.crew/endpoints.json` and
    ` !.crew/endpoints.json` identical, so a genuinely broken exception was
    repaired by the checker and then verified in its repaired form. Measured -
    with the leading space, git leaves `.crew/endpoints.json` IGNORED while
    `.crew/verify.json` on the next line is correctly un-ignored.

    Only a line whose FIRST character is `#` is a comment, which is also
    measured rather than assumed: git treats `  # foo` as a pattern matching a
    file of that name, so stripping before the comment test would drop a line
    git obeys.
    """
    rules = []
    for line in block.replace("\r\n", "\n").split("\n"):
        if not line.strip() or line.startswith("#"):
            continue
        rules.append(line)
    return rules


def _git_canonical(rule: str) -> str:
    """A rule reduced to the form git compares, for PRESENCE checks only.

    The probe always sees the original line. This is for asking "is there a
    `.crew/*` rule here", where an exact string match is wrong in one direction
    and `.strip()` is wrong in the other - which is exactly how this check failed
    twice. Round 2: `.strip()` made a leading space vanish, a false PASS on a
    broken rule. Round 3: verbatim comparison rejected `.crew/* `, a false FAIL
    on a correct one. Git treats the two ends differently, so the fix is neither.

    Measured against git, not taken from the documentation:

    - a trailing SPACE is stripped (`.crew/* ` ignores `.crew/config.json`)
    - a trailing TAB is **not** - `.crew/*\\t` matched nothing. The docs say
      "trailing spaces", and they mean spaces. Stripping all trailing whitespace
      here would accept a rule git does not honour.
    - a backslash-escaped trailing space is literal, so `.crew/*\\ ` is a rule
      about a path ending in a space and matched nothing
    - a leading space is significant
    - a trailing `\\r` (a CRLF file) is removed
    """
    if rule.endswith("\r"):
        rule = rule[:-1]
    while rule.endswith(" "):
        backslashes = len(rule[:-1]) - len(rule[:-1].rstrip("\\"))
        if backslashes % 2:
            break        # escaped: the space is part of the pattern
        rule = rule[:-1]
    return rule


def _ignore_behaviour(rules: list[str], exceptions: set[str]) -> list[str]:
    """Ask git what these rules actually do, instead of reading them.

    Every textual assertion here has a mutation that satisfies the text and
    breaks the behaviour - ordering above all, since a `.crew/*` written BELOW
    the negations suppresses all of them while every "is the path present"
    check still passes. So the rules are written into a throwaway repo and
    `git check-ignore` is asked directly. That is the same program that will
    decide this in the real repo, which is the only opinion that counts.

    Returns a list of behaviour descriptions that are wrong, empty when right.

    **Every way this probe can fail to answer is its own finding.** An earlier
    version read any non-zero status as "not ignored", which merged git's 1
    ("checked, not ignored") with its 128 ("fatal, no answer"), and discarded
    the `git init` status entirely. Mocking either produced an empty finding
    list and a clean report - the recurring bug this repo names, an unknown
    wearing the label of a check that happened. `git check-ignore` documents
    0 = ignored, 1 = not ignored, 128 = error; anything that is not 0 or 1 is
    reported as UNVERIFIABLE rather than resolved either way.

    The probe repo is also isolated from this machine, and the two halves of
    that isolation were measured rather than assumed - they are not equally
    load-bearing, and saying so is the point.

    **The environment scrub is load-bearing, demonstrated.** With `GIT_WORK_TREE`
    inherited from the caller, `git init` in the temp directory exits 128
    (`GIT_WORK_TREE ... not allowed without specifying GIT_DIR`) and the probe
    can answer nothing. Stripping `GIT_*` fixes it; that exact pair was run both
    ways.

    **The `-c core.excludesFile=` flags are insurance, and no case was found
    where they change a verdict.** They were added for a global excludes file
    that ignores `.crew/verify.json`, and then the test showed the verdict is the
    same with and without them - because a repository `.gitignore` outranks both
    `core.excludesFile` and `info/exclude` in git's precedence order, so nothing
    at those layers can overturn a rule under test here. Kept because they cost
    nothing, documented as unproven because the alternative is a comment claiming
    a guarantee nobody checked.
    """
    probes = {".crew/config.json": True, ".crew/.approved-production-abc1234": True}
    for name in sorted(exceptions):
        probe = (f".crew/{name}INDEX.md" if name.endswith("/")
                 else f".crew/{name}")
        probes[probe] = False

    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("GIT_", "XDG_"))}
    # An empty value is what git documents for "no file", and NOSYSTEM covers
    # /etc/gitconfig, which GIT_CONFIG_SYSTEM alone does not reliably suppress
    # on older git.
    env.update({"GIT_CONFIG_GLOBAL": "", "GIT_CONFIG_SYSTEM": "",
                "GIT_CONFIG_NOSYSTEM": "1", "HOME": "", "USERPROFILE": ""})
    base = ["git", "-c", "core.excludesFile=", "-c", "core.attributesFile="]

    with tempfile.TemporaryDirectory() as tmp:
        started = subprocess.run([*base, "-C", tmp, "init", "-q"],
                                 capture_output=True, text=True,
                                 check=False, env=env)
        if started.returncode != 0:
            detail = (started.stderr or started.stdout or "").strip().splitlines()
            return ["UNVERIFIABLE: could not create the probe repository "
                    f"(git init exited {started.returncode}"
                    + (f": {detail[-1]}" if detail else "")
                    + "). Nothing about these rules was checked."]
        with open(os.path.join(tmp, ".gitignore"), "w",
                  encoding="utf-8", newline="\n") as handle:
            handle.write("\n".join(rules) + "\n")
        wrong = []
        for probe, want_ignored in sorted(probes.items()):
            done = subprocess.run([*base, "-C", tmp, "check-ignore", "-q", "--", probe],
                                  capture_output=True, text=True,
                                  check=False, env=env)
            if done.returncode not in (0, 1):
                detail = (done.stderr or "").strip().splitlines()
                wrong.append(
                    f"UNVERIFIABLE: `git check-ignore` exited {done.returncode} for "
                    f"{probe}, which is neither 0 (ignored) nor 1 (not ignored)"
                    + (f" - {detail[-1]}" if detail else "")
                    + ". Whether this path is ignored is UNKNOWN, not clean"
                )
                continue
            is_ignored = done.returncode == 0
            if is_ignored != want_ignored:
                wrong.append(
                    f"{probe} is {'ignored' if is_ignored else 'NOT ignored'} "
                    f"but must be {'ignored' if want_ignored else 'tracked'}"
                )
        return wrong


def _policy_block(relative: str, text: str) -> str | None:
    """The region of a required source whose ORDER is load-bearing.

    `.gitignore` is that region entire: one stanza, read top to bottom by git.
    A markdown source is not - `crew-setup/SKILL.md` is five hundred lines of
    prose around a fenced block, and only the block is what a consuming repo
    copies. Searching the whole document for the last `!.crew/` would let one
    sentence written BELOW §3c - exactly the edit this policy invites - push the
    last negation past `.crew/.approved-*` and fail a correct template. Returns
    None when a markdown source ships no block at all, which is its own failure
    rather than a silent pass.
    """
    if not relative.endswith(".md"):
        return text
    fence = re.search(r"```gitignore\n(.*?)```", text, re.S)
    return fence.group(1) if fence else None


CONFIG_REFERENCE = os.path.join("docs", "guides", "crew", "src", "config_reference.py")


def check_config_reference(fail, root=ROOT):
    """crew's generated configuration reference is current (T-0048).

    `docs/guides/crew/src/configuration-reference.md` and `plugin/crew/CONFIG.md`
    (generated whole since L-0725) are rendered from the code by
    `config_reference.py`; this runs its `--check` and fails once per stale
    file, naming the regenerate command.

    Run as a SUBPROCESS rather than imported: the generator imports crew's
    modules, and an in-process import would reuse whichever `crew_state` this
    interpreter loaded first -- the wrong tree's defaults, compared as current.
    Anything but a clean exit 0 or a stale list is a failure carrying the
    generator's own message: a check that could not run compared nothing, and
    must never read as a pass.
    """
    script = os.path.join(root, CONFIG_REFERENCE)
    if not os.path.isfile(script):
        fail(f"{CONFIG_REFERENCE} is missing, so the crew configuration reference "
             "was not checked")
        return
    try:
        done = subprocess.run([sys.executable, "-I", script, "--check"],
                              capture_output=True, text=True, check=False, timeout=180)
    except (OSError, subprocess.TimeoutExpired) as exc:
        fail(f"{CONFIG_REFERENCE} --check did not run: {exc}")
        return
    if done.returncode == 0:
        return
    stale = [line for line in done.stdout.splitlines() if line.startswith("stale: ")]
    if done.returncode == 1 and stale:
        for line in stale:
            fail(f"crew configuration reference {line}")
        return
    detail = (done.stderr.strip() or done.stdout.strip() or "no output").splitlines()
    fail(f"{CONFIG_REFERENCE} --check exited {done.returncode}: " + " | ".join(detail[-5:]))


def check_crew_ignore_policy(fail):
    """The `.crew/` un-ignore list is one set, stated in several places at once.

    The policy: `.crew/*` is ignored and a NAMED list is un-ignored. The list
    lives in `.gitignore` (which is what git actually obeys, so it is the
    authority here), is shipped to consuming repos by `crew-setup/SKILL.md` §3c,
    and is restated in prose by several docs. Those had drifted into stating
    three different policies at once - `.gitignore` re-admitted two paths while a
    comment fifty lines below it asserted that "the whole of crew's state ... is
    local to each machine and never committed".

    **A file opts in with the `crew-ignore-policy:list` marker**, the same
    discipline `check_self_claims` uses for numbers: a file that carries it must
    state the WHOLE list, and an unmarked file is deliberately not checked.
    `TODO.md` and `commands/review.md` each mention one or two paths in passing,
    and a checker that read "two mentions" as "a declaration" would fail them for
    being correctly narrow. That silence is asserted by
    `scripts/_test/crew-ignore-policy.py`.

    **Six files carry the marker today**, and naming them is the point - the
    scope of this check is exactly that set, not "every file that mentions
    `.crew/`": `.gitignore` and `crew-setup/SKILL.md` (required, below),
    `CLAUDE.md`, `plugin/crew/README.md`, `crew-setup/phases.md` and
    `crew-verification/SKILL.md`. The codemap under `.crew/codemap/` restates the
    list and is deliberately OUT of scope: it is a derived map with its own
    `anchor:` staleness mechanism, and a generated artefact that fails this gate
    would be fixed by regenerating it, not by editing it. So the list can still
    drift in an unmarked file. What cannot happen is the failure this was written
    for - the authority and the shipped template disagreeing with each other and
    with the docs, silently.

    The marker carries a colon because a bare hyphenated word is also a legal
    FILENAME, and `.github/workflows/marketplace.yml` names this check's own test
    file in a `run:` line. The first version flagged the workflow for declaring a
    policy it was only citing.

    Three ways this could pass while checking nothing, each made its own failure:

    1. **An empty extraction.** A doc that stops using the backticked `!.crew/x`
       form yields an empty set, and empty == empty is a pass. A marked file that
       declares nothing therefore fails.
    2. **Every marker deleted.** `.gitignore` and the shipped template are
       required to carry one, so the check cannot be silenced by removing them.
    3. **A trailing slash on `.crew/`.** `.crew/` stops git descending into the
       directory at all, and nothing can be re-included from a directory git
       never entered - every negation below it silently does nothing while the
       file still reads as though the policy were in force.
    """
    sources: dict[str, set[str]] = {}
    # Carrying the marker and successfully DECLARING a list are two different
    # facts, and collapsing them made the no-fenced-block case report "does not
    # carry the marker" about a file that plainly does - a wrong answer wearing
    # the label of a different check. Tracked separately so each failure says
    # the thing that is actually true.
    marked: set[str] = set()
    for relative in sorted(set(git("ls-files").splitlines()) | {POLICY_GITIGNORE}):
        relative = relative.replace("\\", "/")
        if relative in POLICY_SELF or relative in POLICY_HISTORY:
            continue
        path = os.path.join(ROOT, *relative.split("/"))
        if not os.path.isfile(path):
            continue
        try:
            with open(path, encoding="utf-8", errors="replace") as handle:
                text = handle.read()
        except OSError:
            continue
        if POLICY_MARKER not in text:
            continue
        marked.add(relative)
        if relative not in (POLICY_GITIGNORE, POLICY_TEMPLATE):
            # A prose doc states the list in a sentence, so the whole file is
            # the declaration. Order is meaningless in prose and is not checked.
            sources[relative] = _unignored(text)
            continue

        body = _policy_block(relative, text)
        if body is None:
            fail(
                f"{relative}: carries the {POLICY_MARKER} marker but has no ```gitignore "
                "fenced block. The shipped template is the block, not the prose around "
                "it - without one there is nothing for a consuming repo to copy."
            )
            continue
        # ACTIVE rules only, everywhere below. A commented-out negation is not a
        # negation, and reading one as effective is how three mutations that each
        # break the policy produced zero failures.
        rules = _active_rules(body)
        # Presence is asked of the CANONICAL form (git strips a trailing
        # space, keeps a leading one); the probe below still sees the
        # originals, so a rule that is broken rather than merely untidy is
        # caught there instead of being normalised away.
        canonical = [_git_canonical(rule) for rule in rules]
        # Kept with the trailing slash for the behavioural probe (a directory
        # needs a path INSIDE it to probe), and without it for set comparison.
        declared_raw = {name for rule in rules for name in _UNIGNORE_RE.findall(rule)}
        declared = {name.rstrip("/") for name in declared_raw}
        sources[relative] = declared
        if ".crew/" in canonical:
            fail(
                f"{relative}: ignores `.crew/` with a trailing slash. Git refuses to "
                "descend into it, so every `!.crew/...` negation below is silently "
                "dead. Write `.crew/*`."
            )
        if ".crew/*" not in canonical:
            fail(
                f"{relative}: has no active `.crew/*` rule, so there is no base ignore "
                "for the un-ignore list to carve out of. A comment mentioning it is "
                "not a rule."
            )
        if ".crew/.approved-*" not in canonical:
            fail(
                f"{relative}: has no active `.crew/.approved-*` rule. `.crew/*` already "
                "covers the marker, so this is belt-and-braces - but it is the entry a "
                "consuming repo would have to keep if it ever narrowed the base ignore, "
                "and it documents WHY the marker must never be trackable."
            )
        # The behavioural check. It subsumes every ordering question - including
        # a `.crew/*` written BELOW the negations, which suppresses all three
        # while satisfying every "is this line present" assertion above.
        for wrong in _ignore_behaviour(rules, declared_raw):
            fail(f"{relative}: git disagrees with the stated policy - {wrong}.")

    for required in (POLICY_GITIGNORE, POLICY_TEMPLATE):
        if required not in marked:
            fail(
                f"{required} does not carry the `{POLICY_MARKER}` marker. It is a "
                "required source: without it this check has nothing to compare against "
                "and would pass by finding nothing."
            )

    canonical = sources.get(POLICY_GITIGNORE)
    if not canonical:
        fail(
            f"{POLICY_GITIGNORE} declares no `!.crew/...` paths. The un-ignore list "
            "cannot be read, so nothing below was compared - this is a failure, not a "
            "repo with an empty list."
        )
        return

    for relative, declared in sorted(sources.items()):
        if relative == POLICY_GITIGNORE:
            continue
        if not declared:
            fail(
                f"{relative}: carries the `{POLICY_MARKER}` marker but declares no "
                "`!.crew/...` path. An empty declaration compares equal to nothing and "
                "would pass silently."
            )
            continue
        if declared != canonical:
            missing = sorted(canonical - declared)
            extra = sorted(declared - canonical)
            detail = []
            if missing:
                detail.append("omits " + ", ".join(f"!.crew/{n}" for n in missing))
            if extra:
                detail.append("adds " + ", ".join(f"!.crew/{n}" for n in extra))
            fail(
                f"{relative}: states a different `.crew/` un-ignore list than "
                f"{POLICY_GITIGNORE} - {'; '.join(detail)}. The list is one set; change "
                "it in one place and every place that states it has to follow."
            )


def check_command_backtick_spans(fail):
    """No command file holds a ``double-backtick`` span containing a backtick.

    Claude Code pairs SINGLE backticks when it scans a command file, so a
    double-backtick span with a literal backtick inside re-pairs into spans
    nobody wrote, and the text between them is handed to bash before the
    command runs.

    Measured, not theorised. `plugin/crew/commands/verify.md:140` documented
    the shell metacharacters with the backtick among them:

        `` ( ) $ ; & | < > ` " ' \\ { } * ? [ ] ~ # ! ``, a newline, or a tab.
        No exception, not even `2>&1` ...

    Re-pairing made `, a newline, or a tab. No exception, not even ` a span of
    its own, and `/crew:verify` died with

        /bin/bash: line 1: ,: command not found

    before it ran a single rule. An earlier repair of the same file looked for
    a BANG adjacent to a closing delimiter and reported 0 of 54 files carrying
    it - true, and the wrong pattern, so this survived the fix that was
    supposed to catch it. The bang was never the mechanism; an unbalanced
    backtick count is.

    The container is not the rule; PARITY is. Moving the list into a fenced
    block looked like the fix and was not - a fence is three backticks, the
    literal one inside the list paired with one of them, and the file was left
    with an ODD count (251) and an unterminated span. So this checks both: no
    re-pairing span, and an even backtick count per file.
    """
    hits = []
    for path in sorted(glob.glob(os.path.join(ROOT, "plugin/*/commands/*.md"))
                       + glob.glob(os.path.join(ROOT, "skills/*/commands/*.md"))):
        rel = os.path.relpath(path, ROOT)
        with open(path, encoding="utf-8") as fh:
            text = fh.read()

        total = text.count("`")
        if total % 2:
            hits.append(
                f"{rel}: {total} backticks - an ODD count leaves an "
                f"unterminated span, so every span after the stray one is "
                f"paired wrongly and the prose between two of them is handed "
                f"to bash. Never write a literal backtick in a command file; "
                f"name it (U+0060) instead.")

        for m in re.finditer(r"``[^`\n]*`[^`\n]*``", text):
            line = text[:m.start()].count("\n") + 1
            hits.append(f"{rel}:{line}: double-backtick span contains a "
                        f"backtick, so it re-pairs and the text after it is "
                        f"executed: {m.group(0)[:60]!r}")
    for h in hits:
        fail(h)


VERIFYING_DOC = "VERIFYING.md"


def verifying_doc_paths(text: str) -> tuple[list[tuple[int, str]], int | None]:
    """(line, path) for every repository path VERIFYING.md names, and the line
    of a fence that never closes (None when every fence closes): everything
    after a forgotten closer would otherwise go unchecked.

    A path is a token inside a backtick span or a fenced block, or a relative
    link target, that contains a `/` and is not absolute (`/dev/null`,
    `/crew:verify`), and holds nothing but path characters (so a URL, a
    `<placeholder>`, a glob or a `$VAR` is skipped), plus a bare root doc named
    like `AGENTS.md`. Every such token is checked: filtering on "its first
    segment exists" would wave through the likeliest typo, a misspelt
    top-level directory. Known limits: reference-style links, HTML `href`,
    spans that wrap across lines and fences inside a blockquote are not read;
    any `Name.md` token is taken as a root doc, so a bare `SKILL.md` must exist
    at the root; and `scripts/...` is read as `scripts`.
    """
    found: list[tuple[int, str]] = []

    def take(line: int, token: str) -> None:
        token = token.strip("\"'(),;:").rstrip(".")
        if re.fullmatch(r"[A-Z][A-Za-z_-]*\.md", token):  # a root doc: `AGENTS.md`
            found.append((line, token))
            return
        if "/" not in token or token.startswith(("/", "-")):
            return
        if not re.fullmatch(r"[A-Za-z0-9_.\-/]+", token):
            return
        found.append((line, token.rstrip("/")))

    fence = None  # the opening run (```` or ~~~), so only a matching one closes it
    opened = None
    for number, line in enumerate(text.splitlines(), 1):
        # A backtick fence's info string holds no backtick (CommonMark), so
        # a line opening with an inline ```span``` is not a fence.
        opener = re.match(r"\s*(?:[-*+]\s+|\d+[.)]\s+)?(`{3,}(?!.*`)|~{3,})", line)
        if opener and fence is None:
            fence, opened = opener.group(1), number
            continue
        if fence is not None:
            if re.fullmatch(r"\s*" + re.escape(fence[0]) + "{" + str(len(fence)) + r",}\s*", line):
                fence = None
                continue
            for token in line.split("#", 1)[0].split():
                take(number, token)
            continue
        for span in re.findall(r"`([^`\n]+)`", line):
            for token in span.split():
                take(number, token)
        for target in re.findall(r"\]\(([^)\s]+)", line):
            take(number, target.split("#", 1)[0])
    return found, (opened if fence is not None else None)


def check_verifying_doc(fail):
    """Every repository path VERIFYING.md names exists.

    The page tells people and agents which commands prove a change. A command
    naming a script that was renamed or removed is worse than no page: it
    fails the first time someone follows it, and they stop trusting the rest.
    """
    path = os.path.join(ROOT, VERIFYING_DOC)
    if not os.path.isfile(path):
        # Required because something links to it; a root nothing points at
        # (every other suite's fixture) has no page to keep honest. Deleting
        # the page together with both links is therefore silent, by design.
        linking = [doc for doc in ("README.md", "AGENTS.md")
                   if os.path.isfile(os.path.join(ROOT, doc))
                   and VERIFYING_DOC in read(os.path.join(ROOT, doc))]
        if linking:
            fail(f"{VERIFYING_DOC}: missing - {' and '.join(linking)} link to it")
        return
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    found, unclosed = verifying_doc_paths(text)
    if unclosed is not None:
        fail(f"{VERIFYING_DOC}:{unclosed}: a fence opens here and never closes, so nothing "
             "after it is checked")
    for line, rel in found:
        if not os.path.exists(os.path.join(ROOT, rel)):
            fail(f"{VERIFYING_DOC}:{line}: names `{rel}`, which does not exist")


def load_crew_diagrams():
    """crew's crew_diagrams module, from THIS checkout's plugin/crew (never
    ROOT's: a fixture root has no plugin to import from), loaded once."""
    scripts = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "plugin", "crew", "hooks", "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    import crew_diagrams  # pylint: disable=import-outside-toplevel,import-error
    return crew_diagrams


def check_diagram_embeds(fail):
    """Every generated diagram section in a README matches its `.mmd` (T-0035).

    crew_diagrams.py writes each diagram between `crew-diagrams` markers in the
    README nearest its anchors. A section that differs from what `embed`
    writes now -- a hand edit, a source changed and not re-embedded -- shows
    readers a diagram the source no longer says. Malformed markers and an
    unreadable source fail too: could-not-tell is never a pass. A README not
    embedded yet is not a failure (adoption is one `embed` run).
    """
    result = load_crew_diagrams().check(ROOT)
    fix = "run `python3 plugin/crew/hooks/scripts/crew_diagrams.py embed --root .`"
    for why in result["unknown"]:
        fail(f"diagram embeds: cannot be judged - {why}")
    for why in result["problems"]:
        fail(f"diagram embeds: {why} - fix the markers by hand; embed refuses them")
    for item in result["drift"]:
        named = f" ({', '.join(item['diagrams'])})" if item["diagrams"] else ""
        fail(f"{item['readme']}: generated diagram section {item['reason']}{named} - {fix}")


def check_hook_commands(entries, fail):
    r"""Every shell-form hook command survives the shell that will actually run it.

    Two failures this catches, both of which shipped in crew and were invisible from the
    repo because they only reproduce on Windows:

    ``${CLAUDE_PLUGIN_ROOT}`` in a ``shell: powershell`` command is substituted as a
    PowerShell *environment reference*, not as a literal path. Inside single quotes
    PowerShell does not expand it, so ``&`` is handed the token verbatim and the hook dies
    with "is not recognized as a name of a cmdlet". The path has to be double-quoted.

    ``& script.ps1`` inside PowerShell's ``-Command`` does not propagate the script's exit
    code - a guard's ``exit 2`` arrives as 1, which Claude Code reports as a non-blocking
    error and lets the command through. Every PowerShell entry has to end by re-raising it
    with ``; exit $LASTEXITCODE``.

    Bash entries get the same double-quote rule, for paths with spaces.
    """
    for entry in entries:
        path = os.path.join(ROOT, entry["source"].lstrip("./"), "hooks", "hooks.json")
        if not os.path.isfile(path):
            continue
        where = f"{entry['name']}: hooks/hooks.json"
        for event, matchers in json.loads(read(path)).get("hooks", {}).items():
            for matcher in matchers:
                for hook in matcher.get("hooks", []):
                    command = hook.get("command", "")
                    if hook.get("type") != "command" or "args" in hook:
                        continue  # exec form: no shell re-parses it, so no quoting bug
                    if "${CLAUDE_PLUGIN_ROOT}" in command and (
                        "\"${CLAUDE_PLUGIN_ROOT}" not in command
                    ):
                        fail(
                            f"{where}: {event} hook does not double-quote "
                            f"${{CLAUDE_PLUGIN_ROOT}} - {command!r}"
                        )
                    if hook.get("shell") == "powershell" and not command.rstrip().endswith(
                        "exit $LASTEXITCODE"
                    ):
                        fail(
                            f"{where}: {event} PowerShell hook does not end with "
                            f"'; exit $LASTEXITCODE', so its exit code is swallowed and a "
                            f"blocking exit 2 blocks nothing - {command!r}"
                        )


# Every tracked file that carries a one-line install command, and the link in it.
PINNED_FILES = ("README.md", "docs/guides/exchange-mailbox/Running-a-Mailbox-Job.json")
PIN_RE = re.compile(r"raw\.githubusercontent\.com/mbadali25/useful-claude-add-ons/([^/\s]+)/"
                    r"(scripts/install-prerequisites\.(?:sh|ps1))")


def install_pin_notes() -> list[str]:
    """What the one-line install would download, against the scripts here.

    Notes, never failures: a change to an installer can only be pinned after it merges.
    """
    notes = []
    for name in PINNED_FILES:
        try:
            links = sorted(set(PIN_RE.findall(read(os.path.join(ROOT, name)))))
        except OSError:
            links = []
        if not links:
            notes.append(f"could not tell which installer {name} links to: no install link found")
        for commit, script in links:
            if not re.fullmatch(r"[0-9a-f]{40}", commit):
                notes.append(f"{name} links {script} at '{commit}', which is not a full commit id")
                continue
            done = subprocess.run(["git", "-C", ROOT, "diff", "--quiet", commit, "--", script],
                                  capture_output=True, check=False)
            if done.returncode == 1:
                notes.append(f"{name} installs {script} from {commit[:9]}, which differs from the "
                             "one here - re-pin the link once this has merged")
            elif done.returncode:
                notes.append(f"could not tell whether {name}'s {script} is current: commit "
                             f"{commit[:9]} is not available here")
    return notes


def pending_bump_applies(requested: bool) -> bool:
    """Whether --pending-bump takes effect: asked for, and the checked-out branch
    is not `main`. A detached HEAD (a CI merge ref) is not `main`."""
    if not requested:
        return False
    if git("symbolic-ref", "--quiet", "--short", "HEAD") == "main":
        print("  note: --pending-bump is ignored on branch main - version drift fails here")
        return False
    return True


def report(skills: int, plugins: int, problems: list[str], pending: list[str]) -> int:
    """Print the summary; exit 1 on any problem. A pending-at-land line never fails."""
    print(f"marketplace: {skills} skills, {plugins} plugins")
    for line in pending:
        print(f"pending at land: {line}")
    if problems:
        print(f"\n{len(problems)} problem(s):")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    print("all checks passed")
    return 0


def main(argv: list[str] | None = None) -> int:
    """Run every check and report."""
    parser = argparse.ArgumentParser(description="Check the marketplace is consistent.")
    parser.add_argument("--pending-bump", action="store_true",
                        help="report version drift as pending at land (a build branch, REPO-03); "
                             "ignored on branch main")
    args = parser.parse_args(argv)
    problems: list[str] = []
    pending: list[str] = []
    entries = load_entries()
    disk = on_disk()

    def fail(message: str) -> None:
        problems.append(message)

    drift = pending.append if pending_bump_applies(args.pending_bump) else fail
    check_registration(entries, disk, fail)
    check_skill_manifests(entries, fail)
    check_plugin_manifests(entries, fail)
    check_argument_hint_frontmatter(fail)
    check_license_consistency(entries, fail)
    check_catalogs(entries, fail)
    check_menu_parity(fail)
    check_group_parity(fail)
    check_docs(entries, fail)
    check_hook_commands(entries, fail)
    check_command_backtick_spans(fail)
    check_versions(entries, drift)
    check_self_claims(entries, fail)
    check_config_reference(fail)
    check_description_claims(entries, fail)
    check_catalog_claims(entries, fail)
    check_crew_ignore_policy(fail)
    check_verifying_doc(fail)
    check_diagram_embeds(fail)

    skills = sum(1 for e in entries if e["source"].startswith("./skills/"))
    plugins = len(entries) - skills
    for note in install_pin_notes():
        print(f"  note: {note}")
    return report(skills, plugins, problems, pending)


if __name__ == "__main__":
    sys.exit(main())
