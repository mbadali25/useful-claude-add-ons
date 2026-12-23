#### Fixed - crew: padding can no longer make the cloud guard outlast its hook timeout (CLDDEV-307)

- **Summary.** The cloud guard now judges a long command in time that grows with its length, so padding after a force push or a destroy cannot keep it busy until the hook is stopped.
- It asked several questions of the whole command once per command on it, so four times the padding cost about sixteen times the time. Those answers are now remembered for the line, in `crew_guards.py` and `crew_dispatch.py`.
- Two new refusals, both could-not-tell: a line whose here-documents or quoting would have to be read over and over, and a wrapper such as `sudo` followed by more than 64 interpreter names. Nothing that was refused before is now allowed.
