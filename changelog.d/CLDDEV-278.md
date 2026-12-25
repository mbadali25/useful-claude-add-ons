#### Fixed - crew: a contended lock on Windows is waited for, not "Permission denied" (CLDDEV-278)

- **Summary.** When several sessions compete for one crew lock file on Windows, they now wait for it up to the usual limit instead of failing with "Permission denied"; a folder that cannot be written still fails at once.
