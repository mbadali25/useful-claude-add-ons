#### Fixed - crew: two timing tests no longer fail on a slow CI runner

- **Summary.** Two crew tests that failed on slow CI runners now judge the code and not the runner; no installed behaviour changes.
- CLDDEV-350, tests only. `test_stalled_origin` held the whole query to 12 s, so slow process starts counted as the query's own time (17.0 s on a Windows runner). The starts and the waits the budget allowed are now taken out, and what is left may take the 4 s budget plus what the starts took. A 6 s delay in the query, which the old limit let through, now fails.
- CLDDEV-322, tests only. The large quoted JSON test sat at about 5 of 6 allowed CPU units, so a busy runner put it over (6.07). New tests count the lines run and the characters regexes read, which are the same on every machine, with limits 10% above today's. The CPU limit is now 12 units and stays as a backstop: the fault it guards against reads 48 or more.
