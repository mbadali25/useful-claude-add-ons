#### Added - crew: visio.py builds the Visio diagram that visio.ps1 builds (CLDDEV-433)

- **Summary.** Visio diagrams are now built by a Python script that says so and exits 1 when nothing was saved. It has not been run against real Visio yet, so `visio.ps1` is still there if it fails.
- `visio.py` makes the same Visio calls as `visio.ps1` and takes the same options (`-Detect`, `-InputJson`, `-Output`) or `--detect`, `--input-json`, `--output`. It needs Python 3.8 or later and no extra package.
- Three cases where `visio.ps1` printed `wrote ...` without a good file are fixed in `visio.py`: an output name without a folder is saved in the current folder; invalid JSON is an error and not an empty drawing; a failed save or a missing stencil is an error, and Visio is closed.
- Other differences: JSON is read as UTF-8 or UTF-16, never in the machine's own code page; an edge without `from` or `to` is skipped and named; a node without an id or a label is drawn without an error; one node or edge given as an object counts as 1; an input name with brackets is found.
