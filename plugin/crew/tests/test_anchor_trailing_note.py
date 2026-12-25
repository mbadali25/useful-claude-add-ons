"""CLDDEV-140: a codemap `anchor:` line may carry a note after the sha.

`anchor: AI-Software@c08cfe6 (origin/main tip)` read as unanchored because the
pattern ended at `\\s*$`, so `knowledgeBehind` listed every map as behind.
Both copies of the pattern (`crew_freshness._ANCHOR_RE`, which crew_state and
crew_refresh_check use, and `crew_context._ANCHOR_RE`) are held to the same
cases. Group 1 stays the sha, so callers using `.group(1)` / `.span(1)` work.
"""
import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_context
import crew_freshness
import crew_state

SHA7 = "c08cfe6"
SHA40 = "c08cfe6" + "0123456789abcdef0123456789abcdef0"[:33]

SHA64 = SHA40 + "0123456789abcdef01234567"

PATTERNS = [
    pytest.param(crew_freshness._ANCHOR_RE, id="crew_freshness"),
    pytest.param(crew_context._ANCHOR_RE, id="crew_context"),
]

MATCH = [
    (f"anchor: {SHA7}", SHA7),
    (f"anchor: {SHA40}", SHA40),
    (f"anchor: {SHA64}", SHA64),
    (f"anchor: repo@{SHA64} (SHA-256 repo)", SHA64),
    (f"anchor: {SHA7} (origin/main tip)", SHA7),
    (f"anchor: AI-Software@{SHA7} (origin/main tip)", SHA7),
    (f"anchor: repo@{SHA7}", SHA7),
    (f"anchor: {SHA7}, re-checked", SHA7),
    (f"ANCHOR: {SHA7.upper()}", SHA7.upper()),
    (f"# map\nanchor: {SHA7} (note)\n\nbody", SHA7),
]

# DOCUMENTED LIMITATION, not a goal. Ending at `\b` means a 7+ character
# all-hex word that is followed by prose parses as a sha. A bare
# `anchor: defaced` already matched before CLDDEV-140; the trailing-note change
# only extends that to `anchor: defaced the file`. A note that starts with a
# non-hex word, or sits on its own line, is unaffected.
KNOWN_TRADEOFF = [
    ("anchor: defaced the file", "defaced"),
    ("anchor: deadbeefcafe-not-a-sha", "deadbeefcafe"),
]

NO_MATCH = [
    "anchor: zzzzzzz",                  # non-hex
    "anchor: c08cf",                    # too short
    "anchor: c08cfe6zz (note)",         # hex run glued to non-hex
    "anchor: " + "a" * 41,              # too long for a sha
    "anchor: " + "a" * 63,              # neither length
    "anchor: " + "a" * 65,              # past SHA-256
    "see the anchor: c08cfe6 above",    # word mid-sentence
    "  anchor: c08cfe6",                # not at line start
    "anchor:\nc08cfe6 (next line)",     # sha on another line
    "anchor: not a sha (c08cfe6)",      # sha only inside the note
    "anchor-note: c08cfe6",
]


@pytest.mark.parametrize("pattern", PATTERNS)
@pytest.mark.parametrize("text,sha", MATCH)
def test_anchor_line_matches(pattern, text, sha):
    found = pattern.search(text)
    assert found, f"{text!r} read as unanchored"
    assert found.group(1) == sha
    assert text[slice(*found.span(1))] == sha


@pytest.mark.parametrize("pattern", PATTERNS)
@pytest.mark.parametrize("text", NO_MATCH)
def test_not_an_anchor_line(pattern, text):
    assert not pattern.search(text), f"{text!r} wrongly read as an anchor"


@pytest.mark.parametrize("pattern", PATTERNS)
@pytest.mark.parametrize("text,sha", KNOWN_TRADEOFF)
def test_known_tradeoff_hex_word_then_prose_reads_as_sha(pattern, text, sha):
    """Pins the accepted limitation above so a change to it is deliberate."""
    found = pattern.search(text)
    assert found and found.group(1) == sha


def test_crew_state_reexport_is_the_same_pattern():
    assert crew_state._ANCHOR_RE is crew_freshness._ANCHOR_RE


# --- CLDDEV-280: the other places that read an id, SHA-1 or SHA-256 ----------

OTHER_SHORT = [
    pytest.param(crew_state._HANDOFF_HEAD_RE, "head: {}", id="handoff-head"),
    pytest.param(crew_freshness._DIAGRAM_ANCHOR_RE, "%% Generated from repo@{} on x",
                 id="diagram-anchor"),
]


@pytest.mark.parametrize("pattern,line", OTHER_SHORT)
@pytest.mark.parametrize("length,ok", [(7, True), (40, True), (64, True),
                                       (41, False), (63, False), (65, False)])
def test_short_id_patterns_accept_7_to_40_or_64(pattern, line, length, ok):
    found = pattern.search(line.format("a" * length))
    assert bool(found) is ok
    if ok:
        assert found.group(1) == "a" * length


@pytest.mark.parametrize("length,ok", [(7, True), (40, True), (64, True),
                                       (41, False), (63, False), (65, False)])
def test_built_at_commit_accepts_7_to_40_or_64(length, ok):
    text = b'"built_at_commit": "' + b"a" * length + b'"'
    assert bool(crew_freshness._BUILT_AT_RE.search(text)) is ok
