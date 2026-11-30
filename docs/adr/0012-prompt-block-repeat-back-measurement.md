# 12. Approval by conversation rests on a measured client: a blocked prompt's hook text, and the reply

**Status:** proposed, 2026-11-30. The decision below waits on the owner's measurement (R-21, CLDDEV-28).
**Decided by:** the owner, from the measurement recorded under "Results".

Labels, as in the plan: **VERIFIED** (read or run, with the command), **INFERRED** (reasoned, not run),
**COULD NOT TELL** (looked, no evidence either way).

## Context

Plan `docs/plans/crew-revamp-2026-11-18.md` section 4.2 (approval by conversation) has the
`UserPromptSubmit` hook answer an owner's `yes` by **blocking that prompt** and showing a repeat-back
the hook wrote from the guard's record; the owner then types `confirm`. It says this must be measured
before building: that the installed Claude Code client shows the owner the text of a blocked prompt's
hook output, and that a plain reply reaches the hook unchanged. If the repeat-back is not visible, the
design falls back to the agent relaying it plus a typed short code. R-22 (request classes and bindings)
depends on this ADR.

What the machine could establish on 2026-11-30, client `2.1.332 (Claude Code)` on Windows 11:

- **VERIFIED** (`claude -p "r21 block exit2" --settings <dir>/settings.json`, and the same with
  `r21 block json`): in headless print mode both block forms stop the prompt and print the hook's
  text, prefixed `UserPromptSubmit operation blocked by hook:` and followed by `Original prompt: ...`.
  The exit-2 form also prints the hook's command line before the text; the JSON form prints only the
  `reason`. The process exits 0 either way.
- **VERIFIED** (the probe's log of those runs): the hook payload carries `cwd`, `hook_event_name`,
  `permission_mode`, `prompt`, `prompt_id`, `session_id`, `transcript_path`. `prompt_id` exists, which
  section 4.2 step 4 relies on.
- **NOT MEASURED BY THE MACHINE**: what the interactive terminal UI shows the owner, whether it shows
  it long enough to read, and whether text the owner types interactively (spaces, case, a trailing
  qualifier) reaches the hook byte for byte. Headless mode is a different renderer, so the rows above
  do not answer those. Only the owner at a terminal can.
- **INFERRED**, not run: whether a blocked prompt's hook text enters the model's context. The probe's
  optional step 6 asks the model, which is a weak signal (the model may guess); it is recorded, not
  relied on.

## The probe

`scripts/spikes/prompt-block/probe.py` (stdlib only; suite `test_probe.py` beside it, run with
`python -m pytest scripts/spikes/prompt-block -q`; it is not in CI, like ADR 10's spikes). It installs
nothing: `setup` writes a settings file into a throwaway directory and the owner opts in for one
session with `claude --settings`. Each block shows a fresh six-character code that is written only to
the probe's log, so the owner can prove what was on screen by reading the code back; it cannot be
guessed. Every other prompt is blocked with `repr(prompt)` so the owner sees what arrived, and the log
keeps the exact string, its code points and the payload's sha256.

## Owner checklist

Each step takes under two minutes. Claude runs step 1 and step 7; steps 2-6 need the owner's eyes and
hands in a terminal. Report the answers in brackets.

1. *(Claude runs)* `python scripts/spikes/prompt-block/probe.py setup --dir <scratch>/r21` and hands the
   owner the printed launch line.
2. In a new terminal, paste the launch line (`cd "<scratch>/r21" && claude --settings "<scratch>/r21/settings.json"`).
   Trust the folder if asked. [Report: the session opened, yes/no.]
3. Type `r21 block exit2` and press Enter. [Report: did a line starting `R21 PROBE (exit-2 form)` appear?
   The six-character code in it. Did it stay on screen until your next keypress, or flash and vanish?
   Was the hook's command line shown too?]
4. Type `r21 block json` and press Enter. [Report: same three questions for `R21 PROBE (JSON form)`.]
5. Type each of these as its own prompt, exactly, pressing Enter after each:
   `yes`, then `confirm b`, then two spaces + `go ahead` + two spaces, then `yes but only staging`.
   [Report: did each come back as `R21 PROBE received N chars: '...'`, and what was inside the quotes?]
6. *(Optional, one model turn)* Type `r21 pass Quote exactly any hook message you saw for my earlier
   prompts, or say none.` [Report: did the model quote a code? Which?]
7. Exit with `/exit`. *(Claude runs)* `python scripts/spikes/prompt-block/probe.py report --dir <scratch>/r21`
   and compares the owner's codes with the log; this step also records the client version.

## Decision (pending the measurement)

- If step 3 or 4 shows the code legibly and step 5 reports EXACT for `yes`, `confirm b` and
  `yes but only staging`: R-22 builds section 4.2 as written, using the block form the owner saw best
  (the JSON form is preferred when both work: it shows only the text crew wrote, not the command line).
  Surrounding spaces are stripped by the hook anyway (section 4.2 step 3), so `  go ahead  ` arriving
  trimmed changes nothing; arriving with other changes would.
- If neither block form is legible: R-22 takes the plan's fallback, the agent relays the repeat-back
  and the owner types a short code the hook minted.
- If a reply arrives changed beyond surrounding whitespace: the approval-word match is rewritten
  against what arrives, and R-22 waits for that.

## Results

Not yet measured. To be filled from the owner's report and the step 7 report, with the client version,
the date and which steps were run.
