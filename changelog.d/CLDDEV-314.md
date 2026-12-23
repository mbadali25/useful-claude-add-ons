#### Security - crew: the scope guard reads a trust key or path that a program builds from pieces (CLDDEV-314)

- **Summary.** A Python, node or PowerShell program that writes a file is now refused when it builds the name of crew's auto-owner setting, the machine's crew config or the verify trust store from pieces, such as `os.path.join(home, '.claude', 'crew', 'config.json')`.
- Pieces are followed through comments, variables, `join()`, path parts, formats and character codes. More writers are recognised: `Path` replace, rename, touch and unlink; `os.remove` and `os.truncate`; from-imports; a subprocess or `os.system` that copies; node's `fs` and PowerShell's file commands.
- The new reading is asked last, only about a command every other trust rule allows, so it can only refuse. A program that builds the config's path to read it and writes some other file is refused too, as it already was when it spelled the path out.
- Not covered: function arguments, slices, base64 and other decoders, names read from a file, `getattr`, and writers not listed in `scope_data.py`. The guard is a tripwire, not a sandbox.
