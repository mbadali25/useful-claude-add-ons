#### Fixed - obsidian-vault: one launcher for the four vault hooks (CLDDEV-360)

- **Summary.** A vault hook that could not run is now reported, and no longer refuses your edit or a compaction.
- With `MSYS_NO_PATHCONV=1` set on Windows, every edit was reported as a violation and compaction was refused, because
  Python's own exit code for "cannot open the file" was read as the guard's. The guard now answers with codes of its
  own, and only a violation it found can block.
- The hooks force-killed a running helper process on every call, which could end the hook itself on Windows. Nothing is
  killed now unless it hangs.
- With no Python 3.8 or later, the session start says so once, in a message you can see.
- `vault-hook.sh` and `vault_hook.py` replace `vault-guard.sh`, `bridge-status.sh` and `vault-capture.sh`. A setting or
  script of your own that names one of those three needs the new name.
- The README says that Claude Code gives session-end hooks 1.5 seconds, and which variable raises it.

#### Changed - crew: the process reaper knows the vault hook launcher (CLDDEV-360)

- **Summary.** An orphaned vault hook is still recognised as a hook process after the vault plugin renamed its scripts.
