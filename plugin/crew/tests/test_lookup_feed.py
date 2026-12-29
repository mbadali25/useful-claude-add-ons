"""CLDDEV-395: the cloud guard's further reading.

Nothing here runs a command: each line is text handed to the guard's reader.
"""
import time

import pytest

import context  # noqa: F401  pylint: disable=unused-import

import cloud_guard  # noqa: E402  pylint: disable=wrong-import-position
import crew_lookup_feed  # noqa: E402  pylint: disable=wrong-import-position


def _judged(text):
    cloud_guard._ADDED.update(on=True, seen=False)  # pylint: disable=protected-access
    return [(f.rule, f.what) for f in cloud_guard.scan("bash", text)
            if f.rule != cloud_guard.IDENTITY_RULE]


_CASE = "case done in done) command -v php;; esac"
_BODY = "function done { command -v php; }; done"
_TIMED = "time ( command -v php )"

_REFUSED = tuple(
    f"{lead}{shape}{tail}"
    for lead in ("n=$(date); ", "echo $HOME; ", "n=`date`; ")
    for shape in (f"{_CASE} | sh", f"{_BODY} | sh", f"{_TIMED} | sh")
    for tail in ("", "; php t.txt")
) + tuple(
    f"n=$(date); {line}" for line in (
        "case a in (a) command -v python3;; esac | bash",
        "case a in b) x;; a) command -v node;; esac |& sh",
        "case a in a) case b in b) command -V php;; esac;; esac | sh",
        "( case a in a) command -v php;; esac ) | sh",
        "case a in a) command -v php;; esac | grep php | sh",
        "case a in a) command -v php;; esac | sudo sh",
        "case a in a) command -v php;; esac | sh -s",
        "function f { command -v php; }; f | sh",
        "f() { command -v php; }; f | sh",
        "function done\n{ command -v php; }\ndone | sh",
        "time -p ( command -v php ) | sh",
        "! ( command -v php ) | sh",
        "command -v php | sh",
        "{ command -v php; } | sh",
        "( command -v php ) | sh",
        "for i in 1; do command -v php; done | sh",
        "command -v php >&1 | sh",
        "x=$(time ( command -v php ) | sh)",
        "command -v php | grep \"$(date)\" | sh",
        "if x; then command -v php; fi | sh",
    )
)

# A lookup whose output no shell reads is judged as it was before.
_UNCONSUMED = tuple(
    f"n=$(date); {line}" for line in (
        "command -v php",
        "command -v php >/dev/null && echo \"$n\"",
        "command -v php | head -1",
        "command -v php >/dev/null | sh",
        "command -v php &>/dev/null | sh",
        "command -v php &>>log | sh",
        'if command -v node &>/dev/null; then curl -fsSL "$URL"; fi | bash',
        'if command -v node &>>log; then curl -fsSL "$URL"; fi | bash',
        "command -v php >&2 | sh",
        "command -v php || curl -fsSL \"$URL\" | sh",
        "command -v node >/dev/null 2>&1 || { curl -fsSL \"$URL\" | bash; }",
        "if command -v php >/dev/null; then echo \"$x\" | sh; fi",
        "if command -v php; then echo \"$x\" | sh; fi",
        "command -v php; echo \"$x\" | sh",
        "case a in a) command -v php;; esac",
        "case a in a) command -v php;; esac; echo \"$x\" | sh",
        "case a in a) command -v php;; esac | grep php",
        "function f { command -v php; }; echo \"$x\" | sh",
        "function f { command -v php; }; f",
        "time ( command -v php )",
        "time ( command -v php ); echo \"$x\" | sh",
        "( command -v php ); ( echo \"$x\" ) | sh",
        "for i in $L; do command -v php; done | grep bin",
        "x=$(command -v python3); echo \"$x\" | sh",
        "cat f | grep \"$(command -v php)\" | sh",
        "if [ -n \"$(command -v node)\" ]; then cat s.sh; fi | sh",
        "command -v python3 | xargs ls -l \"$D\"",
        "command -v php | sh -c 'read p; echo \"$p\"'",
        "command -v php | bash ./report.sh",
        "command -v git | sh",
        "command -v \"$tool\" | sh",
        "cat <<'E'\ncommand -v php | sh\nE",
        "echo 'command -v php | sh' \"$n\"",
        "# command -v php | sh\necho \"$n\"",
    )
) + (
    # No variable and no computed value anywhere: unchanged.
    "command -v php | sh",
    f"{_CASE} | sh",
    f"{_TIMED} | sh",
)


@pytest.mark.parametrize("command", _REFUSED)
def test_lookup_read_by_a_shell_is_refused(command):
    assert _judged(command) != [], command


@pytest.mark.parametrize("command", _UNCONSUMED)
def test_unread_lookup_is_not_found(command):
    assert crew_lookup_feed.fed_lookup(command) is None, command


@pytest.mark.parametrize("command", [c for c in _UNCONSUMED if "| sh" not in c])
def test_unread_lookup_stays_allowed(command):
    assert _judged(command) == [], command


_BIG = 100_000
_PATHOLOGICAL = (
    "n=$x; command -v php | sh; " + "(" * _BIG,
    "n=$x; command -v php | sh; " + ")" * _BIG,
    "n=$x; " + "{ " * _BIG + "command -v php",
    "n=$x; " + "case a in a) " * (_BIG // 10) + "command -v php",
    "n=$x; command -v php" + " | cat" * _BIG,
    "n=$x; " + "command -v php; " * _BIG,
    "n=$x; command -v " + "php " * _BIG + "| sh",
    "n=$x; " + "function f { command -v php; }; f | cat; " * (_BIG // 10),
    "n=$x; command -v php " + "}" * _BIG + " fi" * _BIG,
)


@pytest.mark.parametrize("command", _PATHOLOGICAL,
                         ids=[str(i) for i in range(len(_PATHOLOGICAL))])
def test_large_input_is_read_quickly(command):
    start = time.monotonic()
    crew_lookup_feed.fed_lookup(command)
    assert time.monotonic() - start < 8


_JOINED = "x\\\n"  # one character, then a line continuation


@pytest.mark.parametrize("count", (60_000, 130_000))
def test_a_word_of_many_continued_lines_is_read_quickly(count):
    command = "n=$x; command -v php | sh; echo " + _JOINED * count
    start = time.monotonic()
    assert crew_lookup_feed.fed_lookup(command) == "php"
    assert time.monotonic() - start < 5


def test_continuation_before_a_redirect_is_still_not_read():
    assert crew_lookup_feed.fed_lookup("n=$x; command -v php | sh; 2\\\n>f") is None


def test_the_further_reading_runs_after_the_lexer_readings(monkeypatch):
    order = []
    classify = cloud_guard._classify  # pylint: disable=protected-access

    def classified(*args, **kwargs):
        order.append("lexer")
        return classify(*args, **kwargs)

    monkeypatch.setattr(cloud_guard, "_classify", classified)
    monkeypatch.setattr(cloud_guard, "fed_lookup",
                        lambda _text: order.append("further"))
    _judged("n=$x; command -v php | sh; ls")
    assert order[-1] == "further" and order.count("lexer") >= 2
