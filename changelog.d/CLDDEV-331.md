#### Fixed - crew: the docs say what crew needs on Windows

- **Summary.** On Windows crew needs Git for Windows and Claude Code 2.1.299 or later, because older versions let a tool call through when a guard hook could not start.
- The README, sections 3 and 25 of the reference and ADR 0009 said Claude Code itself needs Git Bash and that a hook that cannot start is a non-blocking error. Neither is true any more. Documentation only (CLDDEV-331).
