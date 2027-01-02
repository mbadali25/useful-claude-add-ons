"""Controls for the operation counts and CPU ratios used by guard tests."""
import ast
import gc
import pathlib
import re
import sys
import time
import types

import pytest

import complexity
import context  # noqa: F401  pylint: disable=unused-import
import env_guard
import scope_guard


def linear(n):
    for _ in range(n):
        pass


def quadratic(n):
    for _ in range(n):
        linear(n)


def test_count_growth_distinguishes_linear_and_quadratic():
    assert 3.9 <= complexity.count_growth(linear, int, 250) <= 4.1
    assert complexity.count_growth(quadratic, int, 100) >= 14


def test_line_events_are_repeatable_and_limited_to_selected_files():
    def run():
        linear(100)

    files = {linear.__code__.co_filename}
    first = complexity.line_events(run, files)
    assert first > 0
    assert complexity.line_events(run, files) == first
    assert complexity.line_events(run, set()) == 0


def test_line_events_restores_previous_tracer_even_on_error():
    def tracer(*_args):
        return None

    def fail():
        raise ValueError

    previous = sys.gettrace()
    try:
        sys.settrace(tracer)
        complexity.line_events(lambda: linear(10), set())
        assert sys.gettrace() is tracer
        with pytest.raises(ValueError):
            complexity.line_events(fail, {fail.__code__.co_filename})
        assert sys.gettrace() is tracer
    finally:
        sys.settrace(previous)


def test_regex_reads_counts_what_each_call_reads():
    module = types.SimpleNamespace(DOTS=re.compile(r"\."), plain="x")
    dots, text = module.DOTS, "ab.cd.ef"
    for call, reads in [
            (lambda: module.DOTS.search(text), 3), (lambda: module.DOTS.search(text, 3), 3),
            (lambda: module.DOTS.search("abcd"), 4), (lambda: module.DOTS.match(text), 8),
            (lambda: module.DOTS.sub("", text), 8), (lambda: module.DOTS.split(text, 1), 8),
            (lambda: module.DOTS.findall(text), 8), (lambda: re.sub("b", "", text), 8),
            (lambda: re.search("c", text), 4), (lambda: re.sub(module.DOTS, "", text), 8)]:
        assert complexity.regex_reads(call, [module]) == reads
    assert module.DOTS is dots and isinstance(re.compile("zz"), re.Pattern)


def test_regex_reads_puts_everything_back_after_an_error():
    module = types.SimpleNamespace(DOTS=re.compile(r"\."))
    dots, compiled = module.DOTS, re._compile  # pylint: disable=protected-access
    with pytest.raises(ZeroDivisionError):
        complexity.regex_reads(lambda: 1 / 0, [module])
    assert module.DOTS is dots and re._compile is compiled  # pylint: disable=protected-access


@pytest.mark.wallclock
def test_cpu_growth_sees_quadratic_string_search():
    def search(scale):
        n = 16_000 * scale
        word = "a" * n
        for _ in range(n):
            word.find("b")

    assert complexity.cpu_growth(search) > 8.0


@pytest.mark.wallclock
def test_cpu_growth_catches_unbounded_opener_reads(monkeypatch):
    # Reduced version of the Bash glued-openers case, scaling both dimensions.
    monkeypatch.setattr(scope_guard, "_OPENED_CHARS", 10**12)

    def run(scale):
        command = "echo " + ("(" * (16 * scale) + " ") * 31 + "a" * (5000 * scale) + " v*.[p]y $X"
        scope_guard.trust_refusal({"tool_name": "Bash", "tool_input": {"command": command}})

    assert complexity.cpu_growth(run) > 8.0


@pytest.mark.wallclock
def test_cpu_growth_catches_old_program_glob(monkeypatch):
    # The expression removed in b27ef4513.
    pattern = re.compile(r"[*?]|\[[^\]]*\]|\{[^{}]*(?:,|\.\.)[^{}]*\}")
    monkeypatch.setattr(env_guard, "_is_glob_word", pattern.search)
    assert complexity.cpu_growth(lambda scale: env_guard.findings("x" + "[" * (5000 * scale), "bash")) > 8.0


@pytest.mark.wallclock
def test_cpu_growth_catches_reading_every_code_split(monkeypatch):
    monkeypatch.setattr(env_guard, "_CODE_RUN_LIMIT", 10**12)
    assert complexity.cpu_growth(
        lambda scale: env_guard.findings("python3 -" + "c" * (1000 * scale) + " 0; env", "bash")
    ) > 8.0


@pytest.mark.wallclock
def test_cpu_growth_leaves_out_the_sessions_own_garbage_collection():
    """A full collection that lands in the larger size walked every object pytest holds, and read
    as 16 times the work of the smaller one (PR 922, `lone-quote`)."""
    session = [[number] for number in range(1_500_000)]

    def workload(size):
        sum(range(400_000 * size))
        if size > 1:
            gc.collect()
    assert complexity.cpu_growth(workload) <= 8.0
    assert len(session) == 1_500_000 and gc.get_freeze_count() == 0


def _burn(seconds):
    end = time.process_time() + seconds
    while time.process_time() < end:
        pass


def _tenth():
    """A unit of 0.1 s of CPU, whatever the machine: a burn of 0.2 s costs 2 of it."""
    _burn(0.1)


def test_cpu_units_reports_a_run_that_is_slow_every_time():
    runs = []
    result, units = complexity.cpu_units(lambda: runs.append(1) or _burn(0.2) or "read", 1, unit=_tenth)
    assert (result, len(runs)) == ("read", 3) and units >= 1


def test_cpu_units_forgives_one_slow_run_and_stops_at_the_first_quick_one():
    pauses = [0.3, 0, 0]
    units = complexity.cpu_units(lambda: _burn(pauses.pop(0)), 1, unit=_tenth)[1]
    assert units < 1 and pauses == [0]


def test_cpu_units_does_not_count_time_spent_waiting():
    """What a wall clock counted for the other test workers (main e343b9aac: 2.15 s for a 0.04 s read)."""
    assert complexity.cpu_units(lambda: time.sleep(0.4), 2, tries=1, unit=_tenth)[1] < 2


@pytest.mark.parametrize("slower", [1, 3])
def test_cpu_units_reads_the_same_on_a_slower_machine(slower):
    """What seconds did not (PR 925: 6.6 s against a limit of 6 on one CI runner, 3.8 s on another)."""
    units = complexity.cpu_units(lambda: _burn(0.3 * slower), 0, unit=lambda: _burn(0.1 * slower))[1]
    assert 2 < units < 4.5


def test_every_sample_starts_with_cold_guard_caches():
    """A second run answered from an `lru_cache` would make a slow guard look quick."""
    cache = scope_guard._opaque_dynamic_import  # pylint: disable=protected-access
    misses = []

    def read():
        cache("echo cold")
        misses.append(cache.cache_info().misses)
        _burn(0.05)

    complexity.cpu_units(read, 0, unit=_tenth)
    assert misses == [1, 1, 1]


def test_a_slow_first_fill_of_a_plain_cache_is_slow_in_every_run(monkeypatch):
    """`_RUNNER_WORDS` is a dict, not an `lru_cache`: left warm, the second try hid the cost that
    every real hook pays."""
    basename = scope_guard._basename  # pylint: disable=protected-access
    monkeypatch.setattr(scope_guard, "_basename", lambda token: _burn(0.2) or basename(token))
    units = complexity.cpu_units(
        lambda: scope_guard._is_runner("a-cold-word"), 1, unit=_tenth)[1]  # pylint: disable=protected-access
    assert units >= 1


def _plain_caches(source):
    """Module-level names that start as an empty dict and that a function stores an item in."""
    tree = ast.parse(source)
    empty = set()
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None \
                and ast.unparse(node.value) in ("{}", "dict()"):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            empty |= {target.id for target in targets if isinstance(target, ast.Name)}
    stored = set()
    for function in ast.walk(tree):
        if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for node in ast.walk(function):
                if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store):
                    stored.add(ast.unparse(node.value))
                elif isinstance(node, ast.Attribute) and node.attr == "setdefault":
                    stored.add(ast.unparse(node.value))
    return empty & stored


def test_every_plain_cache_of_the_scripts_is_cleared():
    found = set()
    for path in pathlib.Path(scope_guard.__file__).parent.glob("*.py"):
        caches = _plain_caches(path.read_text(encoding="utf-8"))
        if path.name == "verify_match.py":
            # The gate runs this program once per run. No guard imports it.
            assert caches == {"cost"}
        else:
            found |= caches
    assert found == complexity.PLAIN_CACHES


@pytest.mark.wallclock
def test_wall_seconds_counts_time_spent_waiting():
    assert complexity.wall_seconds(lambda: time.sleep(0.3)) >= 0.25


@pytest.mark.wallclock
def test_the_deep_match_unit_still_sees_a_guard_that_reads_a_chain_too_often(monkeypatch):
    """Constant slowness, which growth cannot see: every member chain matched 30 times over.

    The match is a seventh of the guard's time on Linux, so 10 times over read 3.87 to 4.01 there,
    on the limit itself. 30 times over read 8.44 at least, on Python 3.11 to 3.13."""
    pattern = scope_guard._PS_METHOD_RE  # pylint: disable=protected-access

    class Slow:
        """The pattern, 30 times slower."""
        @staticmethod
        def match(word):
            return [pattern.match(word) for _ in range(30)][-1]

    command = "echo " + ("(" * 256 + " ") * 31 + "$a" + ".b" * 75_000 + " v*.[p]y $X"

    def judge():
        scope_guard.trust_refusal({"tool_name": "PowerShell", "tool_input": {"command": command}})

    assert complexity.cpu_budget(judge, unit=complexity.deep_match_calibration) <= 4.0
    monkeypatch.setattr(scope_guard, "_PS_METHOD_RE", Slow)
    assert complexity.cpu_budget(judge, unit=complexity.deep_match_calibration) > 4.0
