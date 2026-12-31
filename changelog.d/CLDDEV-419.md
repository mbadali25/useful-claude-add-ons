#### Fixed - crew: the scope guard compares files by identity (CLDDEV-419)

- **Summary.** The scope guard now compares files by identity as well as by name when Claude's file tools write to the machine config, the verify trust store, the approval records or a settings file.
- Write, Edit, MultiEdit and NotebookEdit no longer change the files in `.claude/crew/trust-seals/`; crew's own commands still do.
- An edit of a config or settings file is refused only when the same edit under the file's own name would be. Ordinary files are not affected.
- No config key.
