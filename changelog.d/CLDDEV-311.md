#### Fixed - crew: the environment guard judges `((env))` handed to sh, dash or ash (CLDDEV-311)

- **Summary.** With the environment guard on, `dash -c '((env))'` and `{ : ${x:-{}; env; }` are now refused; both print the environment and were allowed.
- dash and ash have no `(( ))` command and run the text as a subshell. The guard now reads a `((` as commands in text handed to any shell but bash, zsh, ksh and mksh, and in text for `watch`, `ssh`, `su -c`, `wsl` and `$SHELL -c`, whose shell is not known.
- A `${ }` now ends where bash ends it: a plain `{`, a quoted brace or, in sh, an apostrophe inside it no longer hides the commands after it, and `${x:-<(env)}` is judged.
- Nothing that was refused before is now allowed. Some arithmetic handed to sh, such as `sh -c '((x*2>3))'`, can now be refused, and so can `${ }` nested more than 40 deep with no parenthesis in the command.
