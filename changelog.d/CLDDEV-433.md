#### Changed - crew: new repos get a Python regression runner and diagram case

- **Summary.** Setup now writes `_verify/run-all.py` and `cases/diagrams-render.py` instead of the shell versions, so the regression suite no longer depends on which shell starts it.
- Repos that already have `_verify/run-all.sh` or `diagrams-render.sh` need do nothing. Setup, its tool check and the standards audit read both names.
- `_verify/smoke.sh` is unchanged and stays bash.
- Arguments, output and exit codes are those of the old scripts, with these differences:
  - `.py` files in `_verify/cases/` now run as cases, unless the name starts with `_`. The old runner ignored them and said nothing.
  - Cases and diagrams run in byte order of the file name in every locale.
  - An exported `PASS`, `FAIL` or `SKIP` reaches the cases unchanged.
  - The text on stderr for a missing `--env` value, an unknown command or a missing temp folder is different. Bash's own warnings no longer appear.
  - On Windows, `kill` and `timeout` end the runner at once, and its `cleanup()` does not run. Ctrl+C does run it. Git Bash sometimes hangs on that key and holds the suite up, as it did with the old runner.
  - On Windows, Git Bash rewrites values that look like POSIX paths when it starts Python. The template's README gives the setting that stops it.
- An old `_verify/run-all.sh` does not run a copied `diagrams-render.py` by itself. The troubleshooting guide gives the line to add.
