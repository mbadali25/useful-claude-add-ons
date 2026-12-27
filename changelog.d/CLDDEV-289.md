#### Fixed - crew: a scope guard timing test no longer runs beside other test workers

- **Summary.** Nothing changes for users: the scope guard decides as before, and a timing test that failed on a busy CI runner now runs on its own.
- The case `backticks-comments-and-quotes-Bash` of `test_scope_guard_parsed_spellings.py` costs 8 to 10 of its
  12 units on an idle machine, and read 15.07 on Windows CI beside other workers. It keeps that limit and moves
  to the serial `wallclock` set.
- A new test counts the lines the rule runs for the same text, which load does not change. It fails on one
  extra reading of the text, which the time limit does not catch.
