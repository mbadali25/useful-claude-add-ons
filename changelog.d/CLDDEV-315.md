#### Fixed - crew: guard timing tests no longer turn main red on a busy or slow-memory CI machine (CLDDEV-315)

- **Summary.** Nothing changes for users: crew's guard speed tests now measure the guard and not the machine, so main no longer goes red without a slow guard.
- Timing tests of the guards run in the test process go through `plugin/crew/tests/complexity.py`: CPU time instead of a wall clock, pytest's own objects kept out of garbage collection, cold guard caches for every run, and another try only when a run is over its limit. No limit in seconds and no growth limit changed.
- The PowerShell member-chain budget has its own unit, a regex that needs the same match memory. That memory costs about 5 times as much on Windows as on Linux, so the old unit read 1.4 on Linux and 5.7 on a Windows Xeon for the same guard. Its limit goes down from 6 to 4 of the new unit.
