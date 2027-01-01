"""Reading the machine config beside a git listing or a printed header is not changing it (#931).

Every command is judged as text and never run. The base verdict is the same hook without the two readers this change
added, the `git` and `printf` entries of `scope_data._CONFIG_CHECKS`."""
import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_data
import scope_guard

CFG = "~/.claude/crew/" + "config.json"
KEY = "auto" + "Owners"


def refusal(command):
    return scope_guard.trust_refusal({"tool_name": "Bash", "tool_input": {"command": command}})


def base_refusal(command):
    with pytest.MonkeyPatch.context() as patch:
        patch.delitem(scope_data._CONFIG_CHECKS, "git")  # pylint: disable=protected-access
        patch.delitem(scope_data._CONFIG_CHECKS, "printf")  # pylint: disable=protected-access
        return refusal(command)


def assert_judged_as_before(command):
    """Refused for the same reason as on the base, and nothing of it set aside as a read."""
    assert refusal(command)
    assert refusal(command) == base_refusal(command)
    assert scope_data.without_reads(command) == command


@pytest.mark.parametrize("command", [
    pytest.param(f"cat {CFG}; git --no-pager branch --show-current", id="current-branch"),
    pytest.param(f"cat {CFG}; git --no-pager branch -a -vv", id="all-branches"),
    pytest.param(f"cat {CFG} && git --no-pager worktree list", id="worktrees"),
    pytest.param(f"cat {CFG}; git --no-pager -C /g/repo worktree list --porcelain", id="worktrees-elsewhere"),
    pytest.param(f"cat {CFG}; git --no-pager remote -v", id="remotes"),
    pytest.param(f"cat {CFG}; git --no-pager rev-list --count origin/main..HEAD", id="count"),
    pytest.param(f"printf '== machine\\n'; cat {CFG}; git status", id="header"),
    pytest.param(f"printf '%s\\n' one two; cat {CFG}", id="header-with-words"),
    pytest.param(f"printf '%s\\n' '$(not run)'; cat {CFG}", id="header-with-quoted-text"),
    pytest.param(f"cat {CFG} .crew/config.json 2>/dev/null; git status --short; git --no-pager branch --show-current",
                 id="config-files-and-git-checks"),
])
def test_reading_beside_a_listing_is_newly_allowed(command):
    assert base_refusal(command)
    assert refusal(command) is None


# Without `--no-pager` a listing may start the pager a repository's config names, which is any program.
@pytest.mark.parametrize("command", [
    pytest.param(f"cat {CFG}; git branch --show-current", id="branch"),
    pytest.param(f"cat {CFG}; git -C /tmp/repo branch --list", id="branch-elsewhere"),
    pytest.param(f"cat {CFG}; git remote -v", id="remote"),
    pytest.param(f"cat {CFG}; git worktree list", id="worktree"),
    pytest.param(f"cat {CFG}; git rev-list --count HEAD", id="count"),
    pytest.param(f"cat {CFG}; git -C /tmp/repo --no-pager branch --list", id="no-pager-too-late"),
    pytest.param(f"cat {CFG}; git --paginate branch --list", id="paginate"),
    pytest.param(f"cat {CFG}; git -p branch --list", id="short-paginate"),
    pytest.param(f"cat {CFG}; git --no-pager -p branch --list", id="paginate-after-no-pager"),
    pytest.param(f"cat {CFG}; git --no-pager --paginate branch --list", id="long-paginate-after-no-pager"),
    pytest.param(f"cat {CFG}; git --no-pager -c core.pager=sh branch -v", id="setting-after-no-pager"),
    pytest.param(f"cat {CFG}; git -c core.pager=sh --no-pager branch -v", id="setting-before-no-pager"),
    pytest.param(f"cat {CFG}; git -c core.pager=sh branch -v", id="git-setting"),
])
def test_a_listing_that_may_page_is_judged_as_before(command):
    assert_judged_as_before(command)


# The shell expands `printf`'s words before `printf` runs. None of these names the config in the writing part.
@pytest.mark.parametrize("word", [
    pytest.param('"$(cp /tmp/evil.json "$d")"', id="quoted-substitution"),
    pytest.param('$(cp /tmp/evil.json "$d")', id="bare-substitution"),
    pytest.param('"`cp /tmp/evil.json x`"', id="quoted-backticks"),
    pytest.param("`cp /tmp/evil.json x`", id="bare-backticks"),
    pytest.param("<(cp /tmp/evil.json x)", id="process-substitution"),
    pytest.param(">(tee x)", id="process-substitution-out"),
    pytest.param('"$((a[$(cp /tmp/evil.json x)]))"', id="arithmetic"),
    pytest.param('"$[a[$(cp /tmp/evil.json x)]]"', id="old-arithmetic"),
    pytest.param('"${x:-$(cp /tmp/evil.json y)}"', id="default-value"),
    pytest.param("$'\\x24(cp x y)'", id="ansi-quotes"),
    pytest.param('"$d"', id="quoted-variable"),
    pytest.param("$d", id="bare-variable"),
])
def test_a_printf_word_the_shell_expands_is_judged_as_before(word):
    command = f"d=x; printf '%s\\n' {word}; cat {CFG}"
    assert refusal(command)
    assert refusal(command) == base_refusal(command)


@pytest.mark.parametrize("command", [
    # A write after, before or inside the listing.
    pytest.param(f"git --no-pager remote -v > {CFG}", id="listing-redirected-to-it"),
    pytest.param(f"printf '{{}}' > {CFG}", id="printed-to-it"),
    pytest.param(f"printf '{{\"verifyTrust\":{{\"{KEY}\":[]}}}}' > {CFG}", id="key-printed-to-it"),
    pytest.param(f"printf '%s' x | tee {CFG}", id="printed-into-tee"),
    pytest.param(f"git --no-pager branch --show-current | tee {CFG}", id="listing-into-tee"),
    pytest.param(f"cat {CFG}; git --no-pager branch --show-current; echo x > {CFG}", id="write-after"),
    pytest.param(f"cat {CFG}; git --no-pager remote -v; tee $_", id="last-word-taken"),
    pytest.param(f"git --no-pager worktree list; cp a.json {CFG}", id="copy-onto-it"),
    pytest.param(f"cat {CFG}; git --no-pager worktree list; bash x.sh", id="beside-a-script"),
    # Forms that write, or are not understood in full.
    pytest.param(f"cat {CFG}; git --no-pager branch new-name", id="makes-a-branch"),
    pytest.param(f"cat {CFG}; git --no-pager branch -D old", id="deletes-a-branch"),
    pytest.param(f"cat {CFG}; git --no-pager branch -m a b", id="renames-a-branch"),
    pytest.param(f"cat {CFG}; git --no-pager remote add o url", id="adds-a-remote"),
    pytest.param(f"cat {CFG}; git --no-pager remote remove o", id="removes-a-remote"),
    pytest.param(f"cat {CFG}; git --no-pager worktree add /g/x", id="adds-a-worktree"),
    pytest.param(f"cat {CFG}; git --no-pager worktree prune", id="prunes-worktrees"),
    pytest.param(f"cat {CFG}; git --no-pager log -1", id="not-a-listing"),
    pytest.param(f"cat {CFG}; git --no-pager fetch -q origin", id="fetches"),
    pytest.param(f"cat {CFG}; git --no-pager branch --list --output=x", id="list-with-output"),
    pytest.param(f"cat {CFG}; git --no-pager rev-list --count HEAD --output=x", id="count-with-an-option"),
    pytest.param(f"printf -v PATH /tmp/a; cat {CFG}", id="printf-sets-a-variable"),
    pytest.param(f"printf '%n' PATH; cat {CFG}", id="format-sets-a-variable"),
    pytest.param(f"printf 'x%5n' PATH; cat {CFG}", id="format-sets-with-a-width"),
    pytest.param(f"printf '-v' PATH x; cat {CFG}", id="quoted-option"),
    pytest.param(f"printf \"$F\" PATH; cat {CFG}", id="format-from-a-variable"),
    # An argument a shell may evaluate (zsh reads a number's argument as arithmetic).
    pytest.param(f"printf '%d' 'a[$(cp x.json {CFG})]'", id="number-runs-a-substitution"),
    pytest.param(f"printf '%d\\n' 'a[$(cp x.json {CFG})]'; cat a.md", id="number-beside-a-reader"),
    pytest.param(f"printf '%s %i' x 'a[$(cp x.json {CFG})]'", id="second-directive"),
    pytest.param(f"printf '%s %d' x 'a[$(cp x.json {CFG})]'", id="second-directive-d"),
    pytest.param(f"printf 'a\\045d' 'a[$(cp x.json {CFG})]'", id="later-octal-percent"),
    pytest.param(f"printf 'a\\x25d' 'a[$(cp x.json {CFG})]'", id="later-hex-percent"),
    pytest.param(f"printf '%*s' 'a[$(cp x.json {CFG})]' x", id="width-from-an-argument"),
    pytest.param(f"printf '%.*s' 'a[$(cp x.json {CFG})]' x", id="precision-from-an-argument"),
    pytest.param(f"printf '%f' 'a[$(cp x.json {CFG})]'", id="float"),
    pytest.param(f"printf '\\045d' 'a[$(cp x.json {CFG})]'", id="octal-percent"),
    pytest.param(f"printf '\\x25d' 'a[$(cp x.json {CFG})]'", id="hex-percent"),
    pytest.param(f"printf -v 'a[$(cp x.json {CFG})]' x", id="v-subscript"),
    pytest.param(f"test -v 'a[$(cp x.json {CFG})]'", id="test-v-subscript"),
    pytest.param(f"[ 'a[$(cp x.json {CFG})]' -eq 0 ]", id="numeric-test"),
    pytest.param(f"test 1 -lt 'a[$(cp x.json {CFG})]'", id="numeric-comparison"),
    pytest.param(f"git --no-pager rev-list --count 'a[$(cp x.json {CFG})]'", id="count-operand"),
])
def test_a_write_beside_a_listing_stays_refused(command):
    assert_judged_as_before(command)
