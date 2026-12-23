#### Fixed - crew: the environment guard reads a subshell that looks like arithmetic (CLDDEV-305)

- **Summary.** With `guards.envGuard` on, `echo "$((env); echo)"` and similar commands that print the environment from a subshell are now refused.
- Bash runs `$((` and `((` as a subshell when the inner parenthesis does not close straight onto the outer one. The guard skipped the text as arithmetic; it now judges the commands in it.
- A `)` from a subshell, a function or a `case` pattern inside a quoted `$( )` no longer hides the commands after it (`echo "$( (true); env)"`).
- Nothing that was refused before is now allowed. Ordinary arithmetic stays allowed; arithmetic with a parenthesis inside a quote, an escape or a `${ }` can now be refused.
