"""Structural validation for crew's commands, agents and skills.

    python hooks/scripts/_test/validate-prompts.py

Checks what a machine can check: that frontmatter parses, that every named tool
exists, that referenced agents and plugin paths resolve, that a read-only agent
holds no write tools, and that a command spawning a subagent is permitted to.

It does NOT check whether the prompts produce good work. They are instructions
to a model, and only a live session on a real ticket exercises that - which is
what setup phase 7 is for. Passing this file means the wiring is sound, not
that the crew is any good.

Exits 1 if anything failed, so it can gate a commit.
"""

import ast
import glob
import os
import re
import sys

try:
    import yaml
except ImportError as exc:  # pragma: no cover - CI job, not a test
    # Fail LOUDLY rather than falling back to the line-splitting parser this
    # file used to ship. A degraded parse here is indistinguishable from a
    # clean run: it reports passes for files the loader will refuse. If this
    # fires in CI, the workflow is missing its `pip install pyyaml`.
    sys.stderr.write(
        "validate-prompts.py needs PyYAML to parse frontmatter the way the "
        "loader does.\nInstall it (`pip install pyyaml`) and re-run. Refusing "
        "to validate with a weaker parser than the thing being validated.\n"
    )
    raise SystemExit(1) from exc

os.chdir(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))

PASSED = []
FAILED = []


def ok(msg):
    """Record a passing check."""
    PASSED.append(msg)


def bad(msg):
    """Record a failing check."""
    FAILED.append(msg)


def frontmatter(path):
    """Return (frontmatter dict, body). The dict is None when there is none.

    This parses YAML, and it did not used to. The old version split each line
    on the first `:` and kept the halves, which accepts text the loader
    rejects: `commands/pm.md` shipped an unquoted `argument-hint:` whose value
    was a bracketed, nested flow sequence, PyYAML refused it at the `|`, and
    Claude Code therefore did not load `/crew:pm` at all -- while this script
    reported 293 passes and zero failures.

    A validator whose parse is WEAKER than the loader's cannot fail where the
    loader fails; it can only agree with itself. That is this repo's named bug
    class -- a check placed where the evidence has already been dropped -- in
    the one script whose whole job is to catch exactly this.
    """
    with open(path, encoding="utf-8") as handle:
        text = handle.read()
    if not text.startswith("---\n"):
        return None, text
    end = text.index("\n---\n", 3)
    raw = text[4:end]
    try:
        fields = yaml.safe_load(raw)
    except yaml.YAMLError as exc:
        detail = str(exc).replace("\n", " ")
        bad(f"{path}: frontmatter is not valid YAML, so this file will not "
            f"load: {detail}")
        return {}, text[end + 5:]
    if fields is None:
        fields = {}
    if not isinstance(fields, dict):
        bad(f"{path}: frontmatter parsed as {type(fields).__name__}, not a "
            f"mapping. It must be `key: value` pairs.")
        return {}, text[end + 5:]
    # Every later check indexes this like a string map and compares with `in`.
    # A value that is legitimately a list or bool would otherwise raise inside
    # an unrelated check and read as that check failing.
    return {str(k): v if isinstance(v, str) else str(v)
            for k, v in fields.items()}, text[end + 5:]


AGENTS = {os.path.basename(f)[:-3] for f in glob.glob("agents/*.md")}
COMMANDS = {os.path.basename(f)[:-3] for f in glob.glob("commands/*.md")}
SKILLS = {os.path.basename(os.path.dirname(f)) for f in glob.glob("skills/*/SKILL.md")}
# A plugin workflow (workflows/<name>.js) is run as /crew:<name>, so a command may name it.
WORKFLOWS = {os.path.basename(f)[:-3] for f in glob.glob("workflows/*.js")}

# Roles that are deliberately NOT on the default tier. Anything absent from this
# map must declare `sonnet`; see check_agents for why each exception exists.
# `reviewer` (qa-reviewer until crew 1.0) was the only one until `explorer`
# joined it (owner decision, 2026-09-24): it maps unfamiliar code for every
# other role, and with the `localgpu` semantic index disabled or unavailable
# it has only Read/Grep/Glob, so a wrong map is inherited by everything built
# on it -- see CHANGELOG.md's 1.0.9 entry and README's model-tiers section.
#
# `session-relay` (L-0797) is the other direction: a transport-only relay with
# no judgement to exercise, pinned to the full id `claude-haiku-5-5` (Haiku 5.5,
# owner decision 2026-10-16) to keep message passing cheap. The id is accepted for
# this one agent only: no general `claude-*` pass.
MODEL_TIER = {"reviewer": "opus", "explorer": "opus", "session-relay": "claude-haiku-5-5"}

# T-0041: crew verifies before it states. The rule is a phrase every agent and
# the always-loaded best-practices skill carries, so a prompt rewrite that drops
# it fails here instead of shipping a role that fills gaps with likely values.
RULE_PHRASE = "Verify before you state"
NOT_VERIFIED = "**Not verified"
# Checked by DEFAULT: every agents/*.md, so a new agent nobody listed still
# needs the rule. `reviewer` is the one exemption, by name: it is review
# harness (`HARNESS` in scripts/check-tooling-pr.py), which lands alone
# (T-0087), so its share of T-0041 is a harness follow-up. Remove it from
# RULE_EXEMPT in that follow-up's commit.
RULE_EXEMPT = {"reviewer": "review harness (T-0087); its rule edit lands as a harness follow-up"}
# Agents whose report is free-form prose end with a **Not verified** section.
# Not `reviewer`: its output is the machine contract review_verdict.py parses
# (READ| / SEVERITY|file:line|... / CLEAN), so an extra section would be an
# unparseable line and spend the round as INCOMPLETE.
NOT_VERIFIED_AGENTS = ("explorer", "researcher", "security")
NOT_VERIFIED_COMMANDS = ("done.md", "debug.md")

KNOWN_TOOLS = {
    "Read", "Write", "Edit", "MultiEdit", "Bash", "PowerShell", "Grep", "Glob",
    "Agent", "Task", "Skill", "WebSearch", "WebFetch", "ToolSearch", "NotebookEdit",
    # Real Claude Code tools. The 0.20 PM used both (SendMessage to resume a
    # held id, ListAgents to reap idle roles); crew 1.0 deleted it, but a
    # tool that exists is still a valid name to grant.
    "ListAgents", "SendMessage",
    # A crew SUBAGENT cannot prompt -- `AskUserQuestion` is documented as
    # unavailable in agents spawned via the Task tool, and a subagent blocking
    # on a prompt would stall a dispatch nobody is watching. So a role that
    # needs a decision ends its report with a `**Decision needed:**` block, and
    # the main session RENDERS it. That renderer is a command, not an agent,
    # which is why this name belongs here: `/crew:brainstorm` carries it in
    # `allowed-tools`, and without it the command is told to ask and has no
    # tool to ask with -- it does not error, it quietly does something else.
    "AskUserQuestion",
}

# An MCP tool's name is `mcp__<server>__<tool>`, and which servers exist is a
# property of the machine, not of this repository -- there is no list here to
# check against. Validating the shape still catches the mistake this check is
# for (a typo in a name, or a tool invented wholesale), while letting an agent
# name a real MCP tool it needs. Refusing them outright would push authors to
# describe the tool in prose instead, which produces exactly the failure this
# suite exists to catch: an instruction with no route to execute.
MCP_TOOL = re.compile(r"^mcp__[A-Za-z0-9_-]+__[A-Za-z0-9_-]+$")


# A SCOPED grant -- `Bash(python3 *)` -- is REFUSED, and the refusal is the
# point. The form parses, and other plugins ship it: dotnet-pilot's
# dnp-architect carries `Bash(dotnet:*)`. It is NOT ENFORCED. Measured
# 2026-09-22 by dispatching that agent and running `ls /` and `whoami`, neither
# of which is a dotnet command: both ran, no denial, no prompt. Whole-tool
# grants ARE enforced -- an agent with no `Bash` in its list reports having no
# shell tool at all -- so removing a NAME works and narrowing one does not.
#
# Accepting the scoped form would let a crew agent declare a restriction that
# does nothing while reading, in review, as though it restricted something.
# That is this repo's named recurring bug: an unknown collapsing into the
# safe-looking value. So it is rejected with the reason attached.
SCOPED_TOOL = re.compile(r"^([A-Za-z][A-Za-z0-9_]*)\((.+)\)$")


def unknown_tools(tools):
    """The names in a comma-separated `tools:` value that nothing recognises."""
    unknown = []
    for raw in tools.split(","):
        name = raw.strip()
        if not name:
            continue
        scoped = SCOPED_TOOL.match(name)
        if scoped:
            unknown.append(
                f"{name} (scoped tool specifiers are NOT enforced by the "
                f"runtime - use plain '{scoped.group(1)}' and say in the file "
                f"that it is not narrowed)")
            continue
        if name in KNOWN_TOOLS or MCP_TOOL.match(name):
            continue
        unknown.append(raw.strip())
    return unknown


SPAWNABLE = "|".join(sorted(AGENTS)) or "$^"
PLUGIN_PATH = re.compile(r"\$\{CLAUDE_PLUGIN_ROOT\}/([A-Za-z0-9_\-./]+)")


def check_plugin_paths(name, body):
    """Every ${CLAUDE_PLUGIN_ROOT} path a file names must exist."""
    for match in PLUGIN_PATH.finditer(body):
        path = match.group(1).rstrip(".,`)")
        if not os.path.exists(path):
            bad(f"{name}: names missing path {path}")


def check_commands():
    """Frontmatter, tool names, subagent permission, referenced paths."""
    print(f"=== COMMANDS ({len(COMMANDS)}) ===")
    for path in sorted(glob.glob("commands/*.md")):
        name = os.path.basename(path)
        fields, body = frontmatter(path)
        if fields is None:
            bad(f"{name}: no YAML frontmatter")
            continue

        desc = fields.get("description", "")
        if not desc:
            bad(f"{name}: no description")
        elif len(desc) > 120:
            bad(f"{name}: description is {len(desc)} chars; keep it to one line")
        else:
            ok(f"{name}: description")

        tools = fields.get("allowed-tools", "")
        if not tools:
            bad(f"{name}: no allowed-tools")
        else:
            unknown = unknown_tools(tools)
            if unknown:
                bad(f"{name}: unknown tool(s) {unknown}")
            else:
                ok(f"{name}: allowed-tools")

        for match in re.finditer(r"`?crew:([a-z-]+)`?", body):
            target = match.group(1)
            if target in COMMANDS or target in SKILLS or target in AGENTS or target in WORKFLOWS:
                continue
            bad(f"{name}: references crew:{target}, which is not an agent, command or skill")

        check_plugin_paths(name, body)

        # (?<!/) excludes a SLASH-COMMAND reference: `/crew:pm` is an
        # instruction to the human or a pointer to another command, not a
        # subagent dispatch. Several names are both an agent and a command
        # (pm, plan, review), so without this a file that only mentions
        # `/crew:pm` is told to declare the Agent tool it never uses.
        if re.search(rf"(?<!/)crew:({SPAWNABLE})", body):
            if "Agent" not in tools:
                bad(f"{name}: spawns a subagent but allowed-tools has no Agent")
            else:
                ok(f"{name}: Agent permitted for the subagents it spawns")

        if len(body.strip()) < 200:
            bad(f"{name}: body is only {len(body.strip())} chars")


def check_agents():
    """Name matches filename, no unsupported keys, read-only means read-only."""
    print(f"=== AGENTS ({len(AGENTS)}) ===")
    for path in sorted(glob.glob("agents/*.md")):
        name = os.path.basename(path)
        fields, body = frontmatter(path)
        if fields is None:
            bad(f"{name}: no YAML frontmatter")
            continue

        if fields.get("name") != name[:-3]:
            bad(f"{name}: name '{fields.get('name')}' does not match the filename")
        else:
            ok(f"{name}: name matches filename")

        if fields.get("description"):
            ok(f"{name}: description")
        else:
            bad(f"{name}: no description")

        for key in fields:
            if key not in ("name", "description", "tools", "model"):
                bad(f"{name}: unsupported frontmatter key '{key}' - silently ignored")

        tools = fields.get("tools", "")
        unknown = unknown_tools(tools)
        if unknown:
            bad(f"{name}: unknown tool(s) {unknown}")
        else:
            ok(f"{name}: tools")

        model = fields.get("model", "inherit")
        if model not in ("inherit", "opus", "sonnet", "haiku", "fable") and model != MODEL_TIER.get(name[:-3]):
            bad(f"{name}: unrecognised model '{model}'")
        elif model != MODEL_TIER.get(name[:-3], "sonnet"):
            # The tiering is a design decision, not a default: reviewer is the
            # same-family fallback and the model tier is the only compensation
            # left when Codex is absent, and every other role has a narrow brief
            # a fast model does well. `inherit` is not an option for any of them
            # - it silently makes the tier depend on whoever spawned the agent.
            bad(f"{name}: model '{model}' should be "
                f"'{MODEL_TIER.get(name[:-3], 'sonnet')}'")
        else:
            ok(f"{name}: model")

        readonly = "read-only" in fields.get("description", "").lower()
        if readonly or "Read-only" in body[:400]:
            for write_tool in ("Write", "Edit"):
                if write_tool in tools:
                    bad(f"{name}: described as read-only but holds {write_tool}")

        if len(body.strip()) < 200:
            bad(f"{name}: body is only {len(body.strip())} chars")


def check_skills():
    """Name matches directory, supported keys only, referenced paths exist."""
    print(f"=== SKILLS ({len(SKILLS)}) ===")
    total = 0
    for path in sorted(glob.glob("skills/*/SKILL.md")):
        directory = os.path.basename(os.path.dirname(path))
        fields, body = frontmatter(path)
        if fields is None:
            bad(f"{directory}: no frontmatter")
            continue

        if fields.get("name") != directory:
            bad(f"{directory}: name '{fields.get('name')}' does not match the directory")
        else:
            ok(f"{directory}: name matches directory")

        desc = fields.get("description", "")
        if not desc:
            bad(f"{directory}: no description")
        total += len(desc)

        for key in fields:
            if key not in ("name", "description", "license", "allowed-tools"):
                bad(f"{directory}: unsupported frontmatter key '{key}'")

        check_plugin_paths(directory, body)
    return total


# L-0637: the main session is the hub; lanes never message a peer. A subagent's
# SendMessage goes out under its parent's address and the reply lands in the
# parent's conversation, so only the relay may hold bridge tools, and the
# wave's lane prompt (crew_wave.lane_prompt, rendered from this source file)
# never names one. MCP_TOOL recognises AI Connect names.
BRIDGE_TOOLS = ("SendMessage", "ListAgents", "mcp__ai-connect__peer_send")
# L-0797: the one carve-out. The owner's rule is that every peer message goes
# through ONE relay subagent, so the relay is granted the bridge tools; the hub
# rule still holds because the main session dispatches it and owns its replies.
# Keyed by agent name, with the reason; an entry is a reviewed decision.
BRIDGE_ALLOWED = {
    "session-relay": "the sole relay for AI Connect and internal messages (CLDDEV-213)",
}
LANE_PROMPT_SOURCE = "hooks/scripts/crew_wave.py"


def check_bridge_tools():
    """Only the relay may hold bridge tools; the lane prompt names none."""
    print("=== BRIDGE TOOLS ===")
    for path in sorted(glob.glob("agents/*.md")):
        name = os.path.basename(path)
        fields, _ = frontmatter(path)
        granted = [raw.strip() for raw in str((fields or {}).get("tools", "")).split(",")]
        held = [tool for tool in BRIDGE_TOOLS if tool in granted]
        if held and name[:-3] in BRIDGE_ALLOWED:
            ok(f"{name}: bridge tools allowed - {BRIDGE_ALLOWED[name[:-3]]}")
        elif held:
            bad(f"{name}: grants {', '.join(held)} - the main session is the hub; an agent never "
                "messages another session (L-0637)")
        else:
            ok(f"{name}: no bridge tool")
    text = _text(LANE_PROMPT_SOURCE)
    if text is not None:
        named = [tool for tool in BRIDGE_TOOLS if tool in text]
        if named:
            bad(f"{LANE_PROMPT_SOURCE}: the lane prompt's source names {', '.join(named)} - a lane "
                "returns a question for another session to the main session (L-0637)")
        else:
            ok(f"{LANE_PROMPT_SOURCE}: the lane prompt names no bridge tool")


def _text(path):
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read()
    except OSError as exc:
        bad(f"{path}: could not read it ({exc.strerror}), so the verification "
            "rule could not be checked")
        return None


def check_verification_rule():
    """T-0041: the rule, and a **Not verified** report section, are present."""
    print("=== VERIFICATION RULE ===")
    # Listed here, at call time, and joined with "/": glob would hand back
    # `agents\x.md` on Windows and miss the reviewer exemption below.
    rule_files = [f"agents/{n}" for n in sorted(os.listdir("agents")) if n.endswith(".md")]
    rule_files.append("skills/crew-best-practices/SKILL.md")
    for path in rule_files:
        name = os.path.basename(path)[:-3]
        if path.startswith("agents/") and name in RULE_EXEMPT:
            # Printed, not just counted: an exemption nobody sees is never removed.
            print(f"   {path}: exempt from '{RULE_PHRASE}' - {RULE_EXEMPT[name]}")
            ok(f"{path}: exempt by name")
            continue
        text = _text(path)
        if text is None:
            continue
        if RULE_PHRASE in text:
            ok(f"{path}: carries '{RULE_PHRASE}'")
        else:
            bad(f"{path}: missing '{RULE_PHRASE}' - every agent and "
                "crew-best-practices carry the verify-before-you-state rule (T-0041)")
    reports = [f"agents/{a}.md" for a in NOT_VERIFIED_AGENTS]
    reports += [f"commands/{c}" for c in NOT_VERIFIED_COMMANDS]
    for path in reports:
        text = _text(path)
        if text is None:
            continue
        if NOT_VERIFIED in text:
            ok(f"{path}: report has a Not verified section")
        else:
            bad(f"{path}: report has no '{NOT_VERIFIED}' section - say what was "
                "not verified instead of omitting it (T-0041)")


# CLDDEV-420: the one shared text, who must read it, and the wording each
# prompt adds of its own. Compared with whitespace collapsed, so re-wrapping a
# paragraph is not a failure and dropping it is.
VALUE_SOURCE = "hooks/scripts/crew_value.py"
VALUE_READERS = {
    "hooks/scripts/crew_context.py": ("crew_value.TEXT",),
    LANE_PROMPT_SOURCE: ("crew_value.CORE", "crew_value.DELETE"),
    "hooks/scripts/crew_codex_dev.py": ("crew_value.CORE", "crew_value.DELETE"),
}
VALUE_WORDING = {
    "agents/explorer.md": ("A report or refusal is a claim to check",),
    "agents/researcher.md": ("A report or refusal is a claim to check",),
    "agents/security.md": ("A report or refusal is a claim to check",),
    "commands/spec.md": ("Each line says `verified` (how) or `inferred`; an inferred one is also an Unknown",),
    "commands/implement.md": ("label each claim in the report verified (how) or inferred",
                              "check it against the diff before you relay it"),
    "commands/handoff.md": ("says how it was checked, or \"as reported, not checked\"",),
    "skills/crew-context/SKILL.md": ("how checked, or \"as reported, not checked\"",),
    "skills/crew-best-practices/SKILL.md": ("remove the temp and test folders your own task made",
                                            "Remove each one by its full literal path",
                                            "Never a parent folder, a wildcard, a variable, a relative path or a loop",
                                            "No other tool, move, rename or script to get past it"),
}


def _value_constants():
    """CORE, DELETE and TEXT as the shipped file defines them, else None (reported)."""
    source = _text(VALUE_SOURCE)
    if source is None:
        return None
    names = {}
    try:
        exec(compile(source, VALUE_SOURCE, "exec"), names)  # pylint: disable=exec-used
    except Exception as exc:  # pylint: disable=broad-except
        bad(f"{VALUE_SOURCE}: does not load ({exc.__class__.__name__}: {exc}), so no session gets the shared rule")
        return None
    return [names.get(name) for name in ("CORE", "DELETE", "TEXT")]


def check_shared_value():
    """CLDDEV-420: crew_value.py holds one line of text, its readers use it, and
    each prompt keeps its own share of the wording."""
    print("=== SHARED VALUE ===")
    texts = _value_constants()
    if texts is not None:
        if not all(isinstance(text, str) and text.strip() and "\n" not in text for text in texts):
            bad(f"{VALUE_SOURCE}: CORE, DELETE and TEXT must each be one non-empty line of text")
        elif texts[2] != f"{texts[0]} {texts[1]}" or RULE_PHRASE not in texts[0]:
            bad(f"{VALUE_SOURCE}: TEXT must be CORE and DELETE on one line, and CORE must open the "
                f"'{RULE_PHRASE}' rule")
        else:
            ok(f"{VALUE_SOURCE}: {len(texts[2])} characters on one line")
    for path, names in VALUE_READERS.items():
        text = _text(path)
        if text is None:
            continue
        # Code only: a name left behind in a docstring or comment delivers nothing.
        used = {f"{node.value.id}.{node.attr}" for node in ast.walk(ast.parse(text))
                if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)}
        missing = [name for name in names if name not in used]
        if missing:
            bad(f"{path}: does not use {', '.join(missing)}, so its readers lose the shared rule")
        else:
            ok(f"{path}: uses the shared rule")
    for path, phrases in VALUE_WORDING.items():
        text = _text(path)
        if text is None:
            continue
        flat = " ".join(text.split())
        for phrase in phrases:
            if phrase in flat:
                ok(f"{path}: says '{phrase}'")
            else:
                bad(f"{path}: missing '{phrase}' (CLDDEV-420)")


def main():
    """Run every check and report."""
    check_commands()
    check_agents()
    description_chars = check_skills()
    check_verification_rule()
    check_shared_value()
    check_bridge_tools()

    print()
    print(f"PASS: {len(PASSED)} checks")
    print(f"FAIL: {len(FAILED)}")
    for failure in FAILED:
        print(f"   - {failure}")
    print()
    print("always-loaded skill description cost: "
          f"{description_chars} chars (~{description_chars // 4} tokens)")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
