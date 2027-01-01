#### Fixed - crew: the cloud guard allows harmless `php -r` one-liners again (CLDDEV-381)

- **Summary.** A short `php -r` command that only reads, calculates or prints passes the cloud guard again, when crew can check every word of the code and of the line it is on.
- Since crew 2.0.333 every piece of PHP code on a command line was refused. The code may now use 113 listed functions and a closed set of words and operators; anything else is refused as before, and so is the same code inside `bash -c`, behind `sudo`, `env` or `xargs`, or on the PowerShell tool.
- Python code that calls `re.compile` next to code that builds a string is no longer refused, when `re` comes from a plain `import re` and is only read from.
- The refusal "not a plain literal" now also names the program crew stopped on.
- No config key. The list is in the configuration reference, "A short proven list for `php -r` passes again".
