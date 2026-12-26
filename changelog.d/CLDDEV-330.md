#### Changed - crew: setup's platform report is one Python file

- **Summary.** `platform.sh` and `platform.ps1` are run the same way and print the same JSON, each with its own fields, and the work now lives in `platform_facts.py` beside them.
- **Needs Python 3.6 or later.** Without one, both say so, print no JSON and exit 1. They did not need Python before.
- **Fixed.** In Git Bash with grep 3.0, `platform.sh` always said `"crlfDetected": false` for a script with Windows line endings. It now says true.
- **Fixed.** Under WSL without `WSL_DISTRO_NAME`, a quoted `ID` in `/etc/os-release` (`ID="rhel"`) made the report invalid JSON.
- **Fixed.** `crew-setup/platform.md` said both scripts emit the same fields. It now lists what each one looks for (CLDDEV-332).
