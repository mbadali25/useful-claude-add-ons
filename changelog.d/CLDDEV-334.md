#### Fixed - crew: promote-gate.sh judges a PowerShell deploy when OS is not Windows_NT

- **Summary.** `promote-gate.sh` now applies the promotion checks to a declared deploy sent through the PowerShell tool when the `OS` variable is not `Windows_NT`.
- **Fixed.** The script handed every PowerShell call to `promote-gate.ps1`, which answers 0 unless `OS` is `Windows_NT`. It now does so only when `OS` has that value, and otherwise judges the call with `_promote_gate.py --language powershell` (CLDDEV-334).
- **Now refused.** With no PowerShell on PATH, or no `promote-gate.ps1`, the call was read as Bash. That reading still counts, and the PowerShell reading must pass as well. Off Windows, a Bash call with a field equal to `PowerShell` is read both ways too, so it can now be refused.
- **Now allowed.** On WSL with the Windows `powershell.exe` on PATH, every matched deploy was refused as not being in a git repository. It is now judged by its own checks, and allowed when they are met.
- **Not changed.** On Windows, `promote-gate.ps1` judges a PowerShell call as before. The dispatcher does not select this gate for a PowerShell call on other systems yet. No config key.
