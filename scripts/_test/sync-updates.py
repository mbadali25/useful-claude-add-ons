#!/usr/bin/env python3
"""Suite for scripts/sync-updates.py, the generator behind the README blocks.

Every case copies the real script into a throwaway directory, writes a small
fixture repo around it (three UPDATE.md sources, their READMEs, a root README
and a CHANGELOG.md) and runs it there as a subprocess, so ``ROOT`` resolves to
the fixture. Nothing touches this repository's own files.

The root README's "What's new" is the newest two CHANGELOG.md entries (L-1518).
It is generated so it cannot go stale, and the only thing that makes that true
is ``--check`` failing on a block that is not the current render. So the
must-block cases come first: a block left on older entries, a block missing an
entry, a hand-edited line. The must-allow case is a fresh render. The edge
cases are the shapes a changelog really has: one entry, an entry with no
``**Summary.**`` bullet, an entry with no bullet at all.

The script also runs three crew generators (CLDDEV-217; the ``.claude/rules``
files, CLDDEV-212). The fixture gives it
stub generators that record their calls, so the cases check that ``--check``
reports a stale one without writing, a plain run writes it and checks again,
and a missing or broken generator exits 2 rather than passing.

``--assemble`` (CLDDEV-161) runs with the real check-changelog.py copied in, since
that script owns the fragment format. Its must-block cases also compare the tree
before and after: a refused assembly writes nothing and deletes no fragment.

Run: python3 scripts/_test/sync-updates.py
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(os.path.dirname(HERE), "sync-updates.py")
RULES = os.path.join(os.path.dirname(HERE), "check-changelog.py")

ENTRY_A = """### Added — `widget` 2.0.0: a dial for the widget (T-0001)

- **Summary.** The widget now has a dial you can turn.
- **What changed.** `dial.py` is new.
"""
ENTRY_B = """### Fixed — `gadget` 1.4.2: the gadget no longer squeaks (L-0002, PR A)

- **What changed.** The hinge is oiled. It stays quiet.
- **Summary.** Opening the gadget is silent again.
"""
ENTRY_C = """### Changed — `widget` 1.9.0: older change

- **Summary.** Something older.
"""
NO_SUMMARY = """### Fixed — `gizmo` 0.3.1: no summary bullet (T-0003)

- **What changed.** The gizmo starts on a cold `start()`. The rest is detail.
  It keeps going on a second line.
- **Why.** Users asked.
"""
NO_BULLET = """### Changed — repository: a heading with nothing under it (L-0004)

Prose but no bullet.
"""
LONG = """### Changed — `gizmo` 0.4.0: a long first sentence

- **What changed.** """ + "word " * 40 + "`a code span that must stay whole` " + "tail " * 20 + """end.
"""


def changelog(*entries: str) -> str:
    preamble = (
        "# Changelog\n\nPreamble prose.\n\n## How to read this\n\n"
        "### Added — `decoy` 9.9.9: not under a release heading\n\n"
        "```\n### Added — `fenced` 8.8.8: inside a code block\n```\n\n"
    )
    return preamble + "## [Unreleased]\n\n" + "\n".join(entries) + "\n## [0.1.0]\n\n" + ENTRY_C


ROOT_README = """# Root

## What's new

<!-- BEGIN CHANGELOG.md -->

<!-- END CHANGELOG.md -->

## Documentation
"""


# Stand-ins for the generators sync-updates.py runs (CLDDEV-217, CLDDEV-212). Each keeps
# its state in "<script>.state" and appends every argv it is called with to
# "<script>.log", so a case can tell what was checked and what was written.
# States: "current"; "stale" (--write fixes it); "stuck" (--write exits 0 but
# leaves it stale); "crash" (every mode raises, a traceback with exit 1, the same
# exit code as stale); "broken" (every mode exits 2). A stale check exits 1 and
# writes the real generator's stale marker to stderr: the text of
# "<script>.marker" (the standards export's "standards export STALE"), or
# nothing when there is no marker file (the inventory's silent --check). The
# rules generator reports drift on STDOUT, from "<script>.stdout". A call
# without --check is a write.
STUB = '''import os, sys
state_path = __file__ + ".state"
with open(__file__ + ".log", "a", encoding="utf-8") as log:
    log.write(" ".join(sys.argv[1:]) + "\\n")
with open(state_path, encoding="utf-8") as handle:
    state = handle.read().strip()
if state == "broken":
    print("stub: broken", file=sys.stderr)
    sys.exit(2)
if state == "crash":
    raise RuntimeError("stub: crashed")
if "--check" not in sys.argv:
    if state != "stuck":
        with open(state_path, "w", encoding="utf-8") as handle:
            handle.write("current")
    sys.exit(0)
if state == "current":
    sys.exit(0)
if os.path.exists(__file__ + ".marker"):
    with open(__file__ + ".marker", encoding="utf-8") as handle:
        print(handle.read().strip() + ": stub", file=sys.stderr)
if os.path.exists(__file__ + ".stdout"):
    with open(__file__ + ".stdout", encoding="utf-8") as handle:
        print(handle.read().strip())
sys.exit(1)
'''
INVENTORY = "plugin/crew/tests/optin_inventory.py"
STANDARDS = "plugin/crew/hooks/scripts/crew_standards.py"
RULES_GEN = "plugin/crew/hooks/scripts/crew_instructions.py"


def stub(tmp: str, rel: str, state: str = "current") -> None:
    os.makedirs(os.path.dirname(os.path.join(tmp, rel)), exist_ok=True)
    write(tmp, rel, STUB)
    write(tmp, rel + ".state", state)


def calls(tmp: str, rel: str) -> list[str]:
    path = os.path.join(tmp, rel + ".log")
    return read(tmp, rel + ".log").splitlines() if os.path.exists(path) else []


def build(tmp: str, log: str, root_readme: str = ROOT_README) -> None:
    os.makedirs(os.path.join(tmp, "scripts"))
    shutil.copy(SCRIPT, os.path.join(tmp, "scripts", "sync-updates.py"))
    for name in ("plugin", "skills", "mcp-servers"):
        os.makedirs(os.path.join(tmp, name))
        write(tmp, f"{name}/UPDATE.md", f"# {name} updates\n\n## Unreleased\n\nNothing new in {name}.\n")
        # Already current, so a stale verdict in a case below can only be the root README's.
        write(tmp, f"{name}/README.md",
              f"# {name}\n\n<!-- BEGIN {name}/UPDATE.md -->\n\n### Unreleased\n\n"
              f"Nothing new in {name}.\n\n<!-- END {name}/UPDATE.md -->\n")
    write(tmp, "README.md", root_readme)
    write(tmp, "CHANGELOG.md", log)
    stub(tmp, INVENTORY)
    stub(tmp, STANDARDS)
    write(tmp, STANDARDS + ".marker", "standards export STALE")
    stub(tmp, RULES_GEN)
    write(tmp, RULES_GEN + ".stdout", "stale: .claude/rules/widget.md")


def write(tmp: str, rel: str, text: str) -> None:
    with open(os.path.join(tmp, rel), "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def read(tmp: str, rel: str) -> str:
    with open(os.path.join(tmp, rel), encoding="utf-8") as handle:
        return handle.read()


def stale_root(result: subprocess.CompletedProcess) -> bool:
    """--check exited 1 naming the root README, and only it."""
    return result.returncode == 1 and result.stdout.splitlines() == [
        "sync-updates: README.md is stale -- run scripts/sync-updates.py"]


def run(tmp: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, os.path.join(tmp, "scripts", "sync-updates.py"), *args],
                          capture_output=True, text=True, check=False)


def block(tmp: str) -> list[str]:
    """The non-empty lines between the root README's CHANGELOG.md markers."""
    text = read(tmp, "README.md")
    inner = text.split("<!-- BEGIN CHANGELOG.md -->")[1].split("<!-- END CHANGELOG.md -->")[0]
    return [line for line in inner.splitlines() if line.strip()]


FULL = "Full history: [CHANGELOG.md](CHANGELOG.md)."
LINE_A = "- **widget 2.0.0**: A dial for the widget. The widget now has a dial you can turn."
LINE_B = "- **gadget 1.4.2**: The gadget no longer squeaks. Opening the gadget is silent again."
LINE_C = "- **widget 1.9.0**: Older change. Something older."


def case_fresh_render_passes(tmp):
    build(tmp, changelog(ENTRY_A, ENTRY_B))
    wrote = run(tmp)
    check = run(tmp, "--check")
    assert wrote.returncode == 0, wrote.stderr
    assert check.returncode == 0, (check.stdout, check.stderr)
    assert block(tmp) == [LINE_A, LINE_B, FULL], block(tmp)


def case_older_entries_fail_check(tmp):
    build(tmp, changelog(ENTRY_B, ENTRY_C))
    assert run(tmp).returncode == 0
    write(tmp, "CHANGELOG.md", changelog(ENTRY_A, ENTRY_B))  # a new entry lands
    before = read(tmp, "README.md")
    check = run(tmp, "--check")
    assert stale_root(check), (check.returncode, check.stdout, check.stderr)
    assert read(tmp, "README.md") == before, "--check wrote the README"


def case_missing_entry_fails_check(tmp):
    root = ROOT_README.replace("-->\n\n<!-- END", f"-->\n\n{LINE_A}\n\n{FULL}\n\n<!-- END")
    build(tmp, changelog(ENTRY_A, ENTRY_B), root)
    check = run(tmp, "--check")
    assert stale_root(check), (check.returncode, check.stdout, check.stderr)


def case_hand_edited_line_fails_check(tmp):
    build(tmp, changelog(ENTRY_A, ENTRY_B))
    assert run(tmp).returncode == 0
    write(tmp, "README.md", read(tmp, "README.md").replace("you can turn", "you can spin"))
    check = run(tmp, "--check")
    assert stale_root(check), (check.returncode, check.stdout, check.stderr)


def case_empty_block_fails_check(tmp):
    build(tmp, changelog(ENTRY_A, ENTRY_B))
    check = run(tmp, "--check")
    assert stale_root(check), (check.returncode, check.stdout, check.stderr)


def case_one_entry(tmp):
    log = "# Changelog\n\n## [Unreleased]\n\n" + ENTRY_A
    build(tmp, log)
    assert run(tmp).returncode == 0
    assert run(tmp, "--check").returncode == 0
    assert block(tmp) == [LINE_A, FULL], block(tmp)


def case_no_summary_bullet(tmp):
    build(tmp, changelog(NO_SUMMARY, ENTRY_A))
    assert run(tmp).returncode == 0
    assert block(tmp)[0] == ("- **gizmo 0.3.1**: No summary bullet. "
                             "The gizmo starts on a cold `start()`."), block(tmp)


def case_no_bullet(tmp):
    build(tmp, changelog(NO_BULLET, ENTRY_A))
    assert run(tmp).returncode == 0
    assert block(tmp) == ["- **repository**: A heading with nothing under it.", LINE_A, FULL], block(tmp)


def case_long_sentence_is_cut_outside_code(tmp):
    build(tmp, changelog(LONG))
    assert run(tmp).returncode == 0
    line = block(tmp)[0]
    sentence = line.split("A long first sentence. ", 1)[1]
    assert sentence.endswith(" ..."), line
    assert len(sentence) <= 244, len(sentence)
    assert sentence.count("`") % 2 == 0, f"cut inside a code span: {line}"


def case_older_release_fills_in(tmp):
    build(tmp, changelog(ENTRY_A))
    assert run(tmp).returncode == 0
    assert block(tmp) == [LINE_A, LINE_C, FULL], block(tmp)


def case_no_entries_is_structural(tmp):
    build(tmp, "# Changelog\n\n## [Unreleased]\n\nNothing yet.\n")
    result = run(tmp, "--check")
    assert result.returncode == 2, (result.returncode, result.stderr)
    assert "has no '###' entry" in result.stderr, result.stderr


def case_missing_markers_is_structural(tmp):
    build(tmp, changelog(ENTRY_A, ENTRY_B), "# Root\n\n## What's new\n")
    result = run(tmp, "--check")
    assert result.returncode == 2, (result.returncode, result.stderr)
    assert "<!-- BEGIN CHANGELOG.md -->" in result.stderr, result.stderr


def case_root_readme_no_longer_mirrors_update_md(tmp):
    build(tmp, changelog(ENTRY_A, ENTRY_B))
    before = read(tmp, "plugin/README.md")
    write(tmp, "plugin/UPDATE.md", "# plugin updates\n\n## Unreleased\n\nA new thing.\n")
    assert run(tmp).returncode == 0
    assert read(tmp, "plugin/README.md") != before and "A new thing." in read(tmp, "plugin/README.md")
    assert "Nothing new in" not in read(tmp, "README.md") and "A new thing" not in read(tmp, "README.md")


BATCH = """### crew 1.0.345 — batch 5: T-0052, T-0057

#### Added — `crew`: plain-text rows for wave and split (L-0662)

- **What changed.** Rows were added.

#### Fixed — `crew`: one split rulebook (T-0052, 1 of 3)

- **What changed.** One rulebook.
"""

ODD_SHAPE = """### widget 2.1.0 — a heading without a kind word

- **Summary.** Still listed.
"""


def case_batch_entry_lists_its_parts(tmp):
    build(tmp, changelog(BATCH, ENTRY_A))
    assert run(tmp).returncode == 0
    assert block(tmp) == ["- **crew 1.0.345**: Plain-text rows for wave and split; one split rulebook.",
                          LINE_A, FULL], block(tmp)


def case_heading_without_kind_word_is_not_skipped(tmp):
    build(tmp, changelog(ODD_SHAPE, ENTRY_A))
    assert run(tmp).returncode == 0
    assert block(tmp) == ["- Widget 2.1.0 — a heading without a kind word. Still listed.",
                          LINE_A, FULL], block(tmp)


def batch_log(heading: str, *lines: str) -> str:
    return changelog("\n".join((heading, "", *lines, "")), ENTRY_A)


def case_batch_heading_with_hyphen_or_no_dash(tmp):
    for heading in ("### crew 1.0.346 - batch 6: T-1, T-2", "### crew 1.0.346 batch 6: T-1, T-2"):
        build(tmp, batch_log(heading, "#### Added \u2014 `crew`: thing one (T-1)", "", "- x"))
        assert run(tmp).returncode == 0
        assert block(tmp)[0] == "- **crew 1.0.346**: Thing one.", (heading, block(tmp))
        shutil.rmtree(tmp)
        os.makedirs(tmp)


def case_batch_with_summary_bullet(tmp):
    build(tmp, batch_log("### crew 1.0.346 \u2014 batch 6: T-1, T-2", "- **Summary.** Two fixes.", "",
                         "#### Fixed \u2014 `crew`: one (T-1)", "", "- x"))
    assert run(tmp).returncode == 0
    assert block(tmp)[0] == "- **crew 1.0.346**: Two fixes.", block(tmp)


def case_long_part_list_ends_in_one_ellipsis(tmp):
    parts = [f"#### Added \u2014 `crew`: a fairly long part title number {n} for the list (T-{n})"
             for n in range(8)]
    build(tmp, batch_log("### crew 1.0.346 \u2014 batch 6: T-0", *parts))
    assert run(tmp).returncode == 0
    line = block(tmp)[0]
    assert line.endswith(" ...") and not line.endswith("...."), line


def case_empty_and_deep_part_headings(tmp):
    build(tmp, batch_log("### crew 1.0.346 \u2014 batch 6: T-1, T-2", "#### Added", "",
                         "#### Fixed \u2014 `crew`: two (T-2)", "", "##### deep", "",
                         "#### Added \u2014 `crew`: after deep (T-1)"))
    assert run(tmp).returncode == 0
    assert block(tmp)[0] == "- **crew 1.0.346**: Added; two; after deep.", block(tmp)


def case_batch_mode_word_is_not_a_batch(tmp):
    build(tmp, changelog("### Fixed \u2014 `crew` 1.0.3: batch-mode retries\n\n- **Summary.** S.\n\n"
                         "#### Notes\n\n- n\n", ENTRY_A))
    assert run(tmp).returncode == 0
    assert block(tmp)[0] == "- **crew 1.0.3**: Batch-mode retries. S.", block(tmp)


STALE_INVENTORY = ("sync-updates: plugin/crew/tests/data/optin_inventory.json is stale -- "
                   "run scripts/sync-updates.py")
STALE_STANDARDS = "sync-updates: crew standards exports is stale -- run scripts/sync-updates.py"


def case_stale_inventory_fails_check(tmp):
    build(tmp, changelog(ENTRY_A, ENTRY_B))
    assert run(tmp).returncode == 0
    write(tmp, INVENTORY + ".state", "stale")
    check = run(tmp, "--check")
    assert check.returncode == 1, (check.returncode, check.stdout, check.stderr)
    assert STALE_INVENTORY in check.stdout.splitlines(), check.stdout
    assert STALE_STANDARDS not in check.stdout, check.stdout
    # --check writes nothing.
    assert read(tmp, INVENTORY + ".state") == "stale"
    assert all("--write" not in line for line in calls(tmp, INVENTORY)), calls(tmp, INVENTORY)


def case_stale_standards_fails_check(tmp):
    build(tmp, changelog(ENTRY_A, ENTRY_B))
    assert run(tmp).returncode == 0
    write(tmp, STANDARDS + ".state", "stale")
    check = run(tmp, "--check")
    assert check.returncode == 1, (check.returncode, check.stdout, check.stderr)
    assert STALE_STANDARDS in check.stdout.splitlines(), check.stdout
    assert STALE_INVENTORY not in check.stdout, check.stdout
    assert "standards export STALE: stub" in check.stdout, check.stdout
    assert read(tmp, STANDARDS + ".state") == "stale"
    assert calls(tmp, STANDARDS)[-1] == "export --check --root .", calls(tmp, STANDARDS)


STALE_RULES = "sync-updates: .claude/rules files is stale -- run scripts/sync-updates.py"


def case_stale_rules_fail_check(tmp):
    # Each drift line the real generator prints.
    build(tmp, changelog(ENTRY_A, ENTRY_B))
    assert run(tmp).returncode == 0
    write(tmp, RULES_GEN + ".state", "stale")
    for line in ("stale: .claude/rules/widget.md", "missing: .claude/rules/widget.md",
                 "orphan: .claude/rules/widget.md",
                 "hand-written file blocks generated output: .claude/rules/widget.md"):
        write(tmp, RULES_GEN + ".stdout", line)
        check = run(tmp, "--check")
        assert check.returncode == 1, (line, check.returncode, check.stdout, check.stderr)
        assert STALE_RULES in check.stdout.splitlines(), (line, check.stdout)
        assert line in check.stdout, (line, check.stdout)
    assert read(tmp, RULES_GEN + ".state") == "stale"
    assert calls(tmp, RULES_GEN)[-1] == "rules --check --root .", calls(tmp, RULES_GEN)


def case_run_regenerates_stale_rules(tmp):
    build(tmp, changelog(ENTRY_A, ENTRY_B))
    write(tmp, RULES_GEN + ".state", "stale")
    wrote = run(tmp)
    assert wrote.returncode == 0, (wrote.stdout, wrote.stderr)
    assert "sync-updates: wrote .claude/rules files" in wrote.stdout, wrote.stdout
    assert calls(tmp, RULES_GEN) == ["rules --check --root .", "rules --root .",
                                     "rules --check --root ."], calls(tmp, RULES_GEN)
    assert run(tmp, "--check").returncode == 0


def case_crashing_rules_check_is_structural_not_stale(tmp):
    build(tmp, changelog(ENTRY_A, ENTRY_B))
    write(tmp, RULES_GEN + ".state", "crash")
    for args in (("--check",), ()):
        result = run(tmp, *args)
        assert result.returncode == 2, (args, result.returncode, result.stdout, result.stderr)
        assert STALE_RULES not in result.stdout, result.stdout
        assert "crashed (exit 1)" in result.stderr and "RuntimeError" in result.stderr, result.stderr
    # Exit 1 that names no drifted file is not a stale report either.
    write(tmp, RULES_GEN + ".state", "stale")
    os.remove(os.path.join(tmp, RULES_GEN + ".stdout"))
    result = run(tmp, "--check")
    assert result.returncode == 2, (result.returncode, result.stdout, result.stderr)


def case_run_regenerates_stale_generated_files(tmp):
    build(tmp, changelog(ENTRY_A, ENTRY_B))
    write(tmp, INVENTORY + ".state", "stale")
    write(tmp, STANDARDS + ".state", "stale")
    wrote = run(tmp)
    assert wrote.returncode == 0, (wrote.stdout, wrote.stderr)
    assert "sync-updates: wrote plugin/crew/tests/data/optin_inventory.json" in wrote.stdout, wrote.stdout
    assert "sync-updates: wrote crew standards exports" in wrote.stdout, wrote.stdout
    assert calls(tmp, INVENTORY) == ["--check", "--write", "--check"], calls(tmp, INVENTORY)
    assert calls(tmp, STANDARDS) == ["export --check --root .", "export --write --root .",
                                     "export --check --root ."], calls(tmp, STANDARDS)
    check = run(tmp, "--check")
    assert check.returncode == 0, (check.stdout, check.stderr)


def case_current_generated_files_are_not_rewritten(tmp):
    build(tmp, changelog(ENTRY_A, ENTRY_B))
    wrote = run(tmp)
    assert wrote.returncode == 0, (wrote.stdout, wrote.stderr)
    assert calls(tmp, INVENTORY) == ["--check"], calls(tmp, INVENTORY)
    assert calls(tmp, STANDARDS) == ["export --check --root ."], calls(tmp, STANDARDS)
    assert "wrote plugin/crew" not in wrote.stdout and "wrote crew" not in wrote.stdout, wrote.stdout


def case_missing_generator_is_structural(tmp):
    for rel in (STANDARDS, RULES_GEN):
        build(tmp, changelog(ENTRY_A, ENTRY_B))
        os.remove(os.path.join(tmp, rel))
        for args in ((), ("--check",)):
            result = run(tmp, *args)
            assert result.returncode == 2, (rel, args, result.returncode, result.stdout, result.stderr)
            assert f"{os.path.basename(rel)} does not exist" in result.stderr, result.stderr
        shutil.rmtree(tmp)
        os.makedirs(tmp)


def case_broken_generator_is_structural(tmp):
    build(tmp, changelog(ENTRY_A, ENTRY_B))
    write(tmp, INVENTORY + ".state", "broken")
    for args in ((), ("--check",)):
        result = run(tmp, *args)
        assert result.returncode == 2, (args, result.returncode, result.stdout, result.stderr)
        assert "crashed (exit 2)" in result.stderr and "stub: broken" in result.stderr, result.stderr


def case_crashing_check_is_structural_not_stale(tmp):
    # A traceback exits 1, the same code as a clean stale report (N1).
    for rel in (INVENTORY, STANDARDS):
        build(tmp, changelog(ENTRY_A, ENTRY_B))
        write(tmp, rel + ".state", "crash")
        for args in (("--check",), ()):
            result = run(tmp, *args)
            assert result.returncode == 2, (rel, args, result.returncode, result.stdout, result.stderr)
            assert STALE_INVENTORY not in result.stdout and STALE_STANDARDS not in result.stdout, \
                (rel, args, result.stdout)
            assert "crashed (exit 1)" in result.stderr and "RuntimeError" in result.stderr, result.stderr
        shutil.rmtree(tmp)
        os.makedirs(tmp)


def case_unmarked_failure_is_structural_not_stale(tmp):
    # Exit 1 without the generator's own stale marker is not a stale report.
    build(tmp, changelog(ENTRY_A, ENTRY_B))
    os.remove(os.path.join(tmp, STANDARDS + ".marker"))
    write(tmp, STANDARDS + ".state", "stale")
    result = run(tmp, "--check")
    assert result.returncode == 2, (result.returncode, result.stdout, result.stderr)
    assert "crashed (exit 1)" in result.stderr, result.stderr


def case_write_that_leaves_it_stale_is_structural(tmp):
    # The write exits 0 but the re-check is still stale (N2).
    build(tmp, changelog(ENTRY_A, ENTRY_B))
    write(tmp, INVENTORY + ".state", "stuck")
    result = run(tmp)
    assert result.returncode == 2, (result.returncode, result.stdout, result.stderr)
    assert "still stale after" in result.stderr and "write exit 0, check exit 1" in result.stderr, \
        result.stderr
    assert calls(tmp, INVENTORY) == ["--check", "--write", "--check"], calls(tmp, INVENTORY)


def landing(tmp: str, fragments: dict[str, str], log: str | None = None) -> None:
    """A landing tree: widget 2.1.0 and gadget 1.5.0 set, `fragments` in changelog.d/."""
    build(tmp, log or changelog(ENTRY_A, ENTRY_B))
    shutil.copy(RULES, os.path.join(tmp, "scripts", "check-changelog.py"))
    os.makedirs(os.path.join(tmp, ".claude-plugin"))
    write(tmp, ".claude-plugin/marketplace.json", json.dumps({"plugins": [
        {"name": "widget", "version": "2.1.0"}, {"name": "gadget", "version": "1.5.0"}]}))
    if fragments:
        os.makedirs(os.path.join(tmp, "changelog.d"))
    for name, text in fragments.items():
        write(tmp, f"changelog.d/{name}", text)


def left(tmp: str) -> list[str]:
    return sorted(os.listdir(os.path.join(tmp, "changelog.d")))


def refused(tmp: str, want: str) -> None:
    """--assemble exits 2 saying `want`, and the changelog, README and fragments are untouched."""
    before = (read(tmp, "CHANGELOG.md"), read(tmp, "README.md"), left(tmp))
    result = run(tmp, "--assemble")
    assert result.returncode == 2, (result.returncode, result.stdout, result.stderr)
    assert want in result.stderr, result.stderr
    assert (read(tmp, "CHANGELOG.md"), read(tmp, "README.md"), left(tmp)) == before, "it wrote"


def case_assemble_builds_one_entry(tmp):
    landing(tmp, {"LANE-10.md": "#### Added - widget: a third knob (LANE-10)\n\n- **Summary.** Ten.\n",
                  "LANE-9.md": "#### Fixed \u2014 `widget`: no more wobble\n\n- **Summary.** Nine.\n"},
            changelog("- widget 2.0.9: re-bump only - x\n", ENTRY_A, ENTRY_B))
    result = run(tmp, "--assemble")
    assert result.returncode == 0, (result.stdout, result.stderr)
    entry = ("### Changed - widget 2.1.0 - batch: LANE-9, LANE-10\n\n"
             "#### Fixed - widget: no more wobble (LANE-9)\n\n- **Summary.** Nine.\n\n"
             "#### Added - widget: a third knob (LANE-10)\n\n- **Summary.** Ten.\n\n")
    assert read(tmp, "CHANGELOG.md") == changelog(
        "- widget 2.0.9: re-bump only - x\n", entry + ENTRY_A, ENTRY_B), read(tmp, "CHANGELOG.md")
    assert left(tmp) == [], left(tmp)
    assert block(tmp) == ["- **widget 2.1.0**: No more wobble; a third knob.", LINE_A, FULL], block(tmp)
    assert run(tmp, "--check").returncode == 0


def case_assemble_keeps_every_other_byte(tmp):
    # str.splitlines() also breaks on these; CHANGELOG.md holds a literal 0x1D and 0x1E.
    odd = "- a\x1db\x1ec\x0bd\x0ce\x85f\u2028g\u2029h\n"
    landing(tmp, {"LANE-1.md": "#### Fixed - widget: one\n\n" + odd}, changelog(odd, ENTRY_A + odd, ENTRY_B))
    result = run(tmp, "--assemble")
    assert result.returncode == 0, (result.stdout, result.stderr)
    entry = ("### Fixed - widget 2.1.0 - batch: LANE-1\n\n#### Fixed - widget: one (LANE-1)\n\n"
             + odd + "\n")
    assert read(tmp, "CHANGELOG.md") == changelog(odd, entry + ENTRY_A + odd, ENTRY_B), \
        ascii(read(tmp, "CHANGELOG.md"))


def case_assemble_three_parts_of_one_plugin(tmp):
    landing(tmp, {f"LANE-{n}.md": f"#### Fixed - widget: part {n}\n\n- **Summary.** S{n}.\n"
                  for n in (3, 1, 2)})
    result = run(tmp, "--assemble")
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert "assembled 3 fragment(s) into 1 CHANGELOG.md entry" in result.stdout, result.stdout
    parts = "".join(f"#### Fixed - widget: part {n} (LANE-{n})\n\n- **Summary.** S{n}.\n\n"
                    for n in (1, 2, 3))
    assert read(tmp, "CHANGELOG.md") == changelog(
        "### Fixed - widget 2.1.0 - batch: LANE-1, LANE-2, LANE-3\n\n" + parts + ENTRY_A,
        ENTRY_B), read(tmp, "CHANGELOG.md")
    assert left(tmp) == [], left(tmp)


def case_assemble_one_entry_per_plugin(tmp):
    landing(tmp, {"LANE-1.md": "#### Fixed - widget: one\n\n#### Fixed - gadget: two\n"})
    result = run(tmp, "--assemble")
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert ("## [Unreleased]\n\n### Fixed - gadget 1.5.0 - batch: LANE-1\n\n"
            "#### Fixed - gadget: two (LANE-1)\n\n### Fixed - widget 2.1.0 - batch: LANE-1\n\n"
            "#### Fixed - widget: one (LANE-1)\n\n### Added") in read(tmp, "CHANGELOG.md")


def case_assemble_into_an_empty_unreleased(tmp):
    log = "# Changelog\n\n## [Unreleased]\n\n## [0.1.0]\n\n" + ENTRY_C
    landing(tmp, {"LANE-1.md": "#### Fixed - widget: one\n"}, log)
    assert run(tmp, "--assemble").returncode == 0
    assert read(tmp, "CHANGELOG.md") == log.replace(
        "## [0.1.0]", "### Fixed - widget 2.1.0 - batch: LANE-1\n\n"
        "#### Fixed - widget: one (LANE-1)\n\n## [0.1.0]"), read(tmp, "CHANGELOG.md")


def case_assemble_keeps_blank_lines_above_the_first_entry(tmp):
    log = "# Changelog\n\n## [Unreleased]\n\n\n\n" + ENTRY_A
    landing(tmp, {"LANE-1.md": "#### Fixed - widget: one\n"}, log)
    result = run(tmp, "--assemble")
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert read(tmp, "CHANGELOG.md") == log.replace(
        ENTRY_A, "### Fixed - widget 2.1.0 - batch: LANE-1\n\n"
        "#### Fixed - widget: one (LANE-1)\n\n" + ENTRY_A), ascii(read(tmp, "CHANGELOG.md"))


def case_assemble_with_no_fragments_is_a_noop(tmp):
    landing(tmp, {})
    assert run(tmp).returncode == 0
    before = (read(tmp, "CHANGELOG.md"), read(tmp, "README.md"))
    result = run(tmp, "--assemble")
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert "no changelog fragments to assemble" in result.stdout, result.stdout
    assert (read(tmp, "CHANGELOG.md"), read(tmp, "README.md")) == before


def case_assemble_before_the_version_is_set(tmp):
    landing(tmp, {"LANE-1.md": "#### Fixed - widget: one\n", "LANE-2.md": "#### Fixed - gadget: two\n"},
            changelog("### Fixed - widget 2.1.0: already out\n", ENTRY_B))
    refused(tmp, "widget 2.1.0 already has a CHANGELOG.md line")


def case_assemble_refuses_a_malformed_fragment(tmp):
    landing(tmp, {"LANE-1.md": "#### Fixed - widget: one\n", "LANE-2.md": "#### Fixed - widgt: two\n"})
    refused(tmp, "changelog.d/LANE-2.md: line 1: widgt is not an entry")


def case_assemble_refuses_without_unreleased(tmp):
    landing(tmp, {"LANE-1.md": "#### Fixed - widget: one\n"}, "# Changelog\n\n## [0.1.0]\n\n" + ENTRY_C)
    refused(tmp, "has no '## [Unreleased]' heading")


def case_other_modes_leave_fragments_alone(tmp):
    landing(tmp, {"LANE-1.md": "#### Fixed - widget: one\n"})
    before = read(tmp, "CHANGELOG.md")
    assert run(tmp).returncode == 0
    assert run(tmp, "--check").returncode == 0
    assert (left(tmp), read(tmp, "CHANGELOG.md")) == (["LANE-1.md"], before)
    assert run(tmp, "--check", "--assemble").returncode == 2
    assert (left(tmp), read(tmp, "CHANGELOG.md")) == (["LANE-1.md"], before)


CASES = [
    ("must-allow: --assemble builds one entry, in ticket order, and removes the fragments (CLDDEV-161)",
     case_assemble_builds_one_entry),
    ("must-allow: --assemble writes one entry per plugin", case_assemble_one_entry_per_plugin),
    ("must-allow: --assemble builds one entry from three lanes' fragments",
     case_assemble_three_parts_of_one_plugin),
    ("must-block: --assemble rewrites no control byte in the history or a fragment",
     case_assemble_keeps_every_other_byte),
    ("edge: --assemble into an [Unreleased] with no entry", case_assemble_into_an_empty_unreleased),
    ("edge: --assemble keeps extra blank lines above the first entry",
     case_assemble_keeps_blank_lines_above_the_first_entry),
    ("must-allow: --assemble with no fragments changes nothing",case_assemble_with_no_fragments_is_a_noop),
    ("must-block: --assemble before the new version is set", case_assemble_before_the_version_is_set),
    ("must-block: --assemble with one malformed fragment", case_assemble_refuses_a_malformed_fragment),
    ("must-block: --assemble with no [Unreleased] heading", case_assemble_refuses_without_unreleased),
    ("must-block: a plain run and --check never consume a fragment", case_other_modes_leave_fragments_alone),
    ("must-allow: a fresh render passes --check", case_fresh_render_passes),
    ("must-block: a stale opt-in inventory fails --check and is not written (CLDDEV-217)",
     case_stale_inventory_fails_check),
    ("must-block: a stale standards export fails --check and is not written (CLDDEV-217)",
     case_stale_standards_fails_check),
    ("must-allow: a plain run regenerates both stale generated files, then --check passes",
     case_run_regenerates_stale_generated_files),
    ("must-block: stale, missing, orphaned or hand-written rules fail --check and are not written (CLDDEV-212)",
     case_stale_rules_fail_check),
    ("must-allow: a plain run regenerates stale rules, then --check passes (CLDDEV-212)",
     case_run_regenerates_stale_rules),
    ("structural: a crashing rules check, or exit 1 naming no file, exits 2, not stale",
     case_crashing_rules_check_is_structural_not_stale),
    ("edge: a current generated file is checked, not rewritten",
     case_current_generated_files_are_not_rewritten),
    ("structural: a missing generator exits 2, never skipped", case_missing_generator_is_structural),
    ("structural: a generator exiting 2 exits 2 in both modes", case_broken_generator_is_structural),
    ("structural: a check that crashes (traceback, exit 1) exits 2, not stale, in both modes",
     case_crashing_check_is_structural_not_stale),
    ("structural: exit 1 without the generator's stale marker exits 2, not stale",
     case_unmarked_failure_is_structural_not_stale),
    ("structural: a write that exits 0 but leaves the file stale exits 2",
     case_write_that_leaves_it_stale_is_structural),
    ("must-block: a block left on older entries fails --check and is not written",
     case_older_entries_fail_check),
    ("must-block: a block missing the second entry fails --check", case_missing_entry_fails_check),
    ("must-block: a hand-edited line fails --check", case_hand_edited_line_fails_check),
    ("must-block: an empty block fails --check", case_empty_block_fails_check),
    ("edge: one entry renders one line and the history link", case_one_entry),
    ("edge: no Summary bullet uses the first bullet's first sentence", case_no_summary_bullet),
    ("edge: no bullet at all renders the heading alone", case_no_bullet),
    ("edge: a long first sentence is cut at a space outside code", case_long_sentence_is_cut_outside_code),
    ("edge: an older release's entry fills the second line", case_older_release_fills_in),
    ("must-allow: a batch entry lists its #### parts", case_batch_entry_lists_its_parts),
    ("must-block: a ### heading without a kind word is still an entry, not skipped",
     case_heading_without_kind_word_is_not_skipped),
    ("edge: a batch heading with a hyphen or no dash still lists its parts",
     case_batch_heading_with_hyphen_or_no_dash),
    ("edge: a batch entry's own Summary bullet wins over its part list", case_batch_with_summary_bullet),
    ("edge: a cut part list ends in one ellipsis, not four dots", case_long_part_list_ends_in_one_ellipsis),
    ("edge: an empty #### keeps its kind word and a ##### drops no later part",
     case_empty_and_deep_part_headings),
    ("must-block: a normal entry saying \"batch-mode\" keeps its normal line",
     case_batch_mode_word_is_not_a_batch),
    ("structural: a changelog with no entry exits 2", case_no_entries_is_structural),
    ("structural: a root README without the markers exits 2", case_missing_markers_is_structural),
    ("the root README carries no UPDATE.md mirror", case_root_readme_no_longer_mirrors_update_md),
]


def main() -> int:
    passed = failed = 0
    for label, case in CASES:
        tmp = tempfile.mkdtemp(prefix="sync-updates-")
        try:
            case(tmp)
        except (AssertionError, IndexError, OSError) as error:
            failed += 1
            print(f"  FAIL {label}\n       {type(error).__name__}: {error}")
        else:
            passed += 1
            print(f"  ok   {label}")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    print(f"\nsync-updates: {passed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
