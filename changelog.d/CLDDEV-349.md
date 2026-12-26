#### Fixed - crew: three tests no longer fail on a busy CI runner

- **Summary.** Three crew tests that failed on unrelated pull requests when the CI runner was slow no longer depend on how fast it is; nothing crew does at run time changed.
- CLDDEV-349, tests only. `test_stalled_origin` counted git's and ssh's start against the 4 s it gives the stall, so on two busy Windows runners the query ended before ssh had connected. Each wait now starts once the connection is there. The test also checks that no wait is given more than the budget has left, that the whole query ends within 12 s of its start, and that git's transport child ends.
- The `n^1.5` case of `test_the_numbered_range_time_checks_see_a_planted_cost` compared CPU times whose honest reading can be under its 6.5 line (6.44 on CI). It now counts the characters matched. The two quadratic cases still use the CPU clock.
- `test_a_clean_worktree_deploys_while_the_main_checkout_is_dirty[ps1]` was the first PowerShell start on its runner, 1.9 to 17.6 s from a cold disk against 1.0 to 1.8 s afterwards, and the gate allows itself 16 s from its own start. One gate run now comes first, and the judged run is still held to 16 s.
