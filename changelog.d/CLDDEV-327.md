#### Fixed - crew: the killed-gate test no longer fails on a slow runner (CLDDEV-327)

- **Summary.** Test only: the test signalled the verify gate after a fixed 4 s. It now waits, with a
  limit, until the gate has started its slow rule. No gate code changed.
