#### Changed - crew: the diagram renderer's logic is Python

- **Summary.** `crew-diagrams/scripts/render.sh` is run the same way and prints the same lines, and its logic now lives in `render_diagrams.py` beside it.
- **Needs Python 3.6 or later.** Without one, `render.sh` says so and exits 1 before rendering anything. It did not need Python before.
- **Fixed.** When a finished picture could not be moved over the old one, the script printed `ok` and recorded a source hash that vouched for the old picture. It now reports `FAIL` and exits 1.
- **Fixed.** The source hash no longer depends on `sha256sum` or `shasum` being installed, and an absolute Git Bash directory renders with `MSYS_NO_PATHCONV=1` set.
- The suite runs the old script and the new one in the same directory and compares exit code, output, files and every `mmdc` call (CLDDEV-332).
