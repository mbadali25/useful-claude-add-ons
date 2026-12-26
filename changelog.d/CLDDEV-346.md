#### Fixed - crew: setup's tool lookup asks WSL about plain tool names only

- **Summary.** On Windows, `resolve-tools.sh` now passes each tool name to WSL as an argument; a word in `.crew/verify.json` that is not a plain tool name is reported as `UNKNOWN` and WSL is not asked about it.
- Tools that are native, in WSL only or missing are reported as before (CLDDEV-346).
