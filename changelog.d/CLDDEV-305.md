#### Fixed - crew: the environment guard reads a subshell that looks like arithmetic (CLDDEV-305)

- **Summary.** With `guards.envGuard` on, `echo "$((env); echo)"` and similar commands that print the environment from a subshell are now refused.
- Bash runs `$((` and `((` as a subshell when the inner parenthesis does not close straight onto the outer one. The guard skipped the text as arithmetic; it now judges the commands in it.
- A `)` from a subshell, a function or a `case` pattern inside a quoted `$( )` no longer hides the commands after it (`echo "$( (true); env)"`).
- A here-document body, and the text inside `${ }`, is read with its quotes as written, so a `)` in quotes there no longer hides a command. A body the guard cannot read is refused as could-not-tell instead of being let through.
- Nothing that was refused before is now allowed. Ordinary arithmetic stays allowed; arithmetic with a parenthesis inside a quote, an escape or a `${ }`, or with a word that starts with `#`, can now be refused. So can `${ }` nested more than 40 deep.
