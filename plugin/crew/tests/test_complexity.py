"""Controls for the operation counts and CPU ratios used by guard tests."""
import gc
import re
import sys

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
