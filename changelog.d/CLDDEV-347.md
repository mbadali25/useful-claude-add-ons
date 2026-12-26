#### Fixed - crew: inline python runs in isolated mode

- **Summary.** The short python programs inside crew's shell scripts, the PowerShell promotion gate, `/crew:done` and the Linux installer now run with `-I`, so they use the standard library only, whatever files the repo contains. This includes the checks that look for a working python.
- `resolve-tools.sh` lists a tool name in any script; one outside the Windows code page used to end in "nothing to resolve" and exit 0. When it cannot read the commands in `.crew/verify.json` it now says so and exits 2.
- `test_inline_python_isolated.py` fails when a new inline call lacks `-I`, whatever it imports (CLDDEV-347).
