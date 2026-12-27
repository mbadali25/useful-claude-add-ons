#### Changed - crew: the installers use the shared Python selection when run from a clone (CLDDEV-336)

- **Summary.** Run from a clone of this repository with Python present, both installers now work out a flag-driven selection with the same Python code; from a single downloaded file or without Python nothing changes.
- The interactive menu is not routed, and each installer keeps its own selection code as the fallback; `INSTALL_SHELL_SELECTION=1` forces it.
- One difference when routed: `install-prerequisites.sh` reads a number such as `08` as 8 instead of stopping with an error.
- Repository tooling only: nothing in the installed crew plugin changed (CLDDEV-336).
