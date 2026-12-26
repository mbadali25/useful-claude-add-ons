#### Fixed - crew: the PowerShell promotion gate reads a command the same with or without a leading byte order mark

- **Summary.** On Windows PowerShell with a UTF-8 console, the promotion gate now judges a command by its own text and no longer misreads its first word.
- **Fixed.** Windows PowerShell can put a byte order mark in front of the text it pipes to a program. `_promote_dispatch.py` and `_promote_github.py` took it as part of the first word, so the gate's answer could differ from the one PowerShell 7 gives. Both now drop that one mark before reading (CLDDEV-343).
- **Now allowed there, as elsewhere.** A dispatch of a workflow no deploy declares, and a `gh api` read, were refused as unreadable.
- **Now refused.** A PowerShell command that itself starts with a byte order mark, by `promote-gate.ps1` and by `_promote_gate.py --language powershell`, in a repository that declares environments.
- **Not changed.** The character anywhere but the start of the command is still part of the word it sits in. No config key.
