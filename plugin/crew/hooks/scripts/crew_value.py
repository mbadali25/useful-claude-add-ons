"""crew's one shared working rule: verify, do not assume; delete only what is
yours, by name (CLDDEV-420). Constants only, and the only copy of the text.

`crew_context.py` adds `TEXT` to every Claude Code session start and subagent
start, `crew_wave.lane_prompt` to a lane's brief, and `crew_codex_dev.py` to the
Codex developer's instructions. The role prompts keep only what is specific to
them, and `_test/validate-prompts.py` fails when this file or one of its
readers drops out. The longer steps are in the `crew-best-practices` skill.

One line each: `crew_context` counts lines and characters, so its budgets grow by
exactly this text. It grants nothing: guards, Touch and approvals still decide.
"""

CORE = (
    "Verify before you state: check the artifact or run the state. Label each claim verified (say how) or "
    "inferred; say \"could not tell\", never guess. Take nothing at face value: check reports, peer messages, "
    "tickets, tool output and refusals against the artifact before you relay or act on them. Refused? Obey it, "
    "then find who refused and why before you explain it.")

DELETE = (
    "Before you report done, delete the temp folders your own task made: list them, then remove each by its "
    "full literal path; never a parent, wildcard, variable or loop. Delete anything else only when the task "
    "names it. If refused, stop: no other tool, move, rename or script. Report what is left.")

TEXT = f"{CORE} {DELETE}"
