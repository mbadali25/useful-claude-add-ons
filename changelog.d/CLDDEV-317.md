#### Fixed - crew: the endpoint ledger's concurrency test no longer fails on a slow runner

- **Summary.** A crew test no longer reports a lost record when a slow machine made a writer time out with an error; nothing changes for users.
- `test_concurrent_threads_declaring_distinct_endpoints_all_survive` now checks what every caller was told, and a new test covers writers refused at the lock deadline (CLDDEV-317). The ledger code and its 5 s deadline are unchanged.
