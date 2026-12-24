"""CLDDEV-270: setup ignores `.crew/` in Phase 0, and Phase 0's platform-only
config still counts as a new repo in Phase 1, so it gets `scope.mode: auto`.

Pins the instruction text in `skills/crew-setup/phases.md`; no setup run.
"""
import os

PHASES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "skills", "crew-setup", "phases.md")


def _phase(number):
    with open(PHASES, encoding="utf-8") as fh:
        text = fh.read()
    body = text.split(f"\n## Phase {number} ", 1)[1].split("\n## Phase ", 1)[0]
    return " ".join(body.split())


def test_phase_0_ignores_crew_before_writing_its_config():
    phase = _phase(0)
    assert "`.crew/*` comes BEFORE the negations" in phase
    assert phase.index("Ignore `.crew/` first") < phase.index("in `.crew/config.json`")


def test_phase_1_treats_a_platform_only_config_as_new():
    phase = _phase(1)
    assert ("A config is new when `.crew/config.json` is absent, or holds nothing "
            "but the `platform` block") in phase
    assert "never add or change `scope` on an existing file" in phase
