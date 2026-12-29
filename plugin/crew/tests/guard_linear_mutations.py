"""CLDDEV-307 mutations (a guard that reads a padded line in linear time), in `sabotage.py`'s tuple shape.

UNWIRED, as `arith_shift_mutations.py` is and for its reason: `sabotage*.py` is in the review harness and
the guards changed here are not. Run it with `sabotage.py`'s own machinery:

    cd plugin/crew/tests && python3 -c "import sabotage, guard_linear_mutations as m; \
        sabotage.MUTATIONS = m.GUARD_LINEAR_MUTATIONS; raise SystemExit(sabotage.main())"

Each entry names the case that has to go red.
"""
import os

_S = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks", "scripts")
CLOUD = os.path.join(_S, "cloud_guard.py")
GUARDS = os.path.join(_S, "crew_guards.py")
DISPATCH = os.path.join(_S, "crew_dispatch.py")
_T = "tests/test_guard_linear.py::"
_WORK = _T + "test_padding_costs_linear_work"
_KNOWN = _T + "test_a_variable_counts_only_where_the_line_has_set_it"
_CACHED = "@functools.lru_cache(maxsize=_LINE_CACHE)\n"


def _uncached(target, name, test):
    """`name` reads the whole line again for every command on it."""
    return (f"guard linear: {name} is not remembered", target,
            f"{_CACHED}def {name}(", f"def {name}(", test)


GUARD_LINEAR_MUTATIONS = (
    _uncached(GUARDS, "_verb_on_line", _WORK + "[run-time-words]"),
    _uncached(GUARDS, "interpreted_on_line", _WORK + "[python]"),
    _uncached(GUARDS, "_changes_directory", _WORK + "[relative-programs]"),
    _uncached(GUARDS, "_written_names", _WORK + "[distinct-run-time-directories]"),
    _uncached(GUARDS, "_ps_verb_on_line", _T + "test_powershell_padding_costs_linear_work[variables]"),
    _uncached(DISPATCH, "_dispatch_mentions", _T + "test_the_dispatch_gate_costs_linear_work[run-time-words]"),
    ("guard linear: every command clears every written place again", GUARDS,
     "    at = resolved.cleared.get(top, 0)\n", "    at = 0\n", _WORK + "[relative-after-a-directory-change]"),
    ("guard linear: a variable is known before it is set", GUARDS,
     "return name in self.values and self.first[name] < self.index", "return name in self.values",
     _KNOWN + "[used-before-it-is-set]"),
    ("guard linear: a name inside a longer word taints nothing", GUARDS,
     "            if run[-size:] in names:\n", "            if run in names:\n",
     _KNOWN + "[set-inside-a-longer-word]"),
    ("guard linear: a line may be read over and over", CLOUD,
     "    if _READING[\"left\"] < 0:\n", "    if _READING[\"left\"] < -3_000_000:\n",
     _T + "test_a_line_that_fans_out_is_refused_not_read_for_ever"),
    ("guard linear: finds inside one another are read without a limit", GUARDS,
     "_NESTED_FINDS = 32\n", "_NESTED_FINDS = 10 ** 9\n",
     _T + "test_finds_inside_one_another_are_refused_not_read_for_ever[as-written]"),
    ("guard linear: a wrapper's interpreters are read without a limit", GUARDS,
     "_WRAPPED_RUNNERS = 64\n", "_WRAPPED_RUNNERS = 10_000\n",
     _T + "test_a_wrapper_with_too_many_runners_is_refused"),
    ("guard linear: each word in front is cut off with a copy of the rest", CLOUD,
     "        while lead < size:\n", "        while lead < min(size, 1):\n",
     _T + "test_a_long_run_of_words_in_front_is_judged_inside_the_deadline[! ]"),
    ("guard linear: each lookup option is cut off with a copy of the rest", GUARDS,
     "    while end < len(words) and _LOOKUP_OPTS_RE.match(words[end]):\n        end += 1\n",
     "    rest = words[end:]\n    while rest and _LOOKUP_OPTS_RE.match(rest[0]):\n"
     "        rest, end = rest[1:], end + 1\n",
     _T + "test_lookup_options_are_read_in_linear_time"),
    ("guard linear: each open bracket is searched to the end of the word", GUARDS,
     "    return \"\".join(kept)\n\n\ndef _glob_names",
     "    return re.sub(r\"\\[[^\\]]*\\]|[*?]\", \"\", stem)\n\n\ndef _glob_names",
     _T + "test_a_long_run_of_open_brackets_is_judged_quickly[path]"),
    ("guard linear: a pattern that opens no class is handed to fnmatch", GUARDS,
     "            return False\n        at = pattern.find(", "            break\n        at = pattern.find(",
     _T + "test_a_long_run_of_open_brackets_is_judged_quickly[name-test-letters]"),
)
