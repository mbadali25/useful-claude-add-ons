#### Fixed - crew: the scope guard reads a git listing or a printed header beside a config read

- **Summary.** Reading crew's machine config on the same line as `git branch --show-current`, `git worktree list`, `git remote -v`, `git rev-list --count` or a `printf` header is no longer refused as a trust change.
- Only listing forms with every word on a fixed list. A branch name, `git fetch`, `git -c`, `printf -v`, a `%n` format, a redirect or any script on the line is judged as before.
- Issue #931, in part: a config read beside `crew_config.py` or another script is still refused.
