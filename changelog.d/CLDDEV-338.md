#### Changed - crew: promote and the auto-clear dry run start Python without a shell script (CLDDEV-338)

- **Summary.** `/crew:promote` sends its deploy message through `crew_notify.py` itself, and the auto-clear dry run is now `python3 .../crew_auto_clear.py --dry-run --force`, so neither needs the `.sh` file.
- `crew_auto_clear.py` takes the options `auto-clear.sh` takes and gives the same answers; an unknown one is refused with exit 2. The hooks still call it as before.
- `crew_notify.py entry <event>` reads the project from `CLAUDE_PROJECT_DIR`, so it works from any folder in the project.
- The configuration reference names `crew_context_watch.py` and `_promote_gate.py` as the readers of their keys, not the `.sh` files.
- `scripts/measure-crew-hooks.py` labels every row that starts its Python file directly, on every system. It labelled eight of the thirteen, and only on Windows.
- The tests of the cloud, env, role-write and promote guards now start each guard's Python file as the hook dispatcher does. Tests of what the `.sh` files themselves do still run them. No test was removed.
