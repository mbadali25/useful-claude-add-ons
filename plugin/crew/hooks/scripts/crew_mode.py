"""Machine-owned operating mode. Other layers may request guided only."""
import argparse
import json
import re
import sys

import crew_config
import crew_config_files
import crew_ticket

MODES = ("guided", "directive")
_TOKEN = re.compile(r"\bmode:\s*(\S+)")
_ONLY_MACHINE = ("only the machine file may set directive; a repo, ticket or run "
                 "may set guided only")


def _ignored(source, value, why):
    return {"source": source, "value": value if isinstance(value, str) else repr(value),
            "why": why}


def _read(path, layer, ignored):
    try:
        # regular: a FIFO at a config path must read as unreadable, never
        # block (`crew_config --explain` calls this; CLDDEV-39 CI).
        data, _ = crew_config_files.read_strict(path, allow_empty=True, regular=True)
    except crew_config_files.Unreadable as exc:
        if exc.kind != "absent":
            ignored.append(_ignored(layer, "unreadable", str(exc)))
        return None
    except (ValueError, TypeError, RecursionError) as exc:
        ignored.append(_ignored(layer, "unreadable", str(exc)))
        return None
    return data.get("mode")


def resolve(root, ticket_text=None, run_flag=None, global_path=None):
    """Resolve raw layers in order, keeping the first effective narrower."""
    ignored = []
    path = crew_config.GLOBAL_CONFIG_PATH if global_path is None else global_path
    machine = _read(path, "machine", ignored)
    mode, source = "guided", "default"
    if machine in MODES:
        mode, source = machine, "machine"
    elif machine is None:
        machine = "unreadable" if ignored else "absent"
    else:
        ignored.append(_ignored("machine", machine, f"expected one of {MODES}"))

    try:
        repo_path = crew_config.repo_config_path(root)
    except TypeError as exc:
        ignored.append(_ignored("repo", "unreadable", str(exc)))
        repo = None
    else:
        repo = _read(repo_path, "repo", ignored)
    ticket = None
    if isinstance(ticket_text, str):
        token = _TOKEN.search(crew_ticket.header_line(ticket_text))
        if token:
            ticket = token.group(1)
    elif ticket_text is not None:
        ignored.append(_ignored("ticket", "unreadable", "expected ticket text"))
    for layer, value in (("repo", repo), ("ticket", ticket), ("run", run_flag)):
        if value == "guided":
            if mode != "guided":
                mode, source = "guided", layer
        elif value is not None:
            why = _ONLY_MACHINE if value == "directive" else f"expected one of {MODES}"
            ignored.append(_ignored(layer, value, why))
    return {"mode": mode, "source": source, "machine": machine, "ignored": ignored}


def _show(args):
    ticket = None
    problem = None
    if args.ticket is not None:
        try:
            raw = crew_config_files.read_regular_bytes(args.ticket)
        except (OSError, ValueError) as exc:
            problem = str(exc)
        else:
            try:
                ticket = raw.decode("utf-8-sig", errors="strict")
            except UnicodeError as exc:
                problem = str(exc)
    result = resolve(args.root, ticket, args.run)
    if problem:
        result["ignored"].append(_ignored("ticket", "unreadable", problem))
    if args.json:
        print(json.dumps(result))
    else:
        print(f"mode: {result['mode']} (source: {result['source']})")
        for item in result["ignored"]:
            print(f"ignored {item['source']} {ascii(item['value'])}: {ascii(item['why'])}")
    return 0


def _ensure(args):
    updates = {"mode": "guided"}
    try:
        snapshot = crew_config.global_snapshot()
        data, _, digest = snapshot
        if args.apply and args.expect != digest:
            print("machine file changed; nothing written", file=sys.stderr)
            return 3
        if "mode" in data:
            print(f"mode already set ({ascii(data['mode'])}); nothing to write")
            return 0
        if args.apply:
            _, changes = crew_config.write_global_config(updates, expect=args.expect)
            # The writer short-circuits a no-op before taking its lock. We
            # saw an absent key, so a no-op means another writer set it.
            if not changes:
                print("machine file changed; nothing written", file=sys.stderr)
                return 3
        else:
            _, changes = crew_config.plan_global_write(updates, snapshot=snapshot)
    except crew_config.GlobalWriteConflict as exc:
        print(str(exc), file=sys.stderr)
        return 3
    except crew_config.GlobalWriteRefused as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print("wrote:" if args.apply else "would write (dry run):", crew_config.GLOBAL_CONFIG_PATH)
    print(f"digest: {digest}")
    crew_config.print_changes(changes)
    return 0


def main(argv=None):
    """Inspect a run or seed an absent machine key after owner approval."""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)
    show = commands.add_parser("show")
    show.add_argument("--root", default=".")
    show.add_argument("--ticket")
    show.add_argument("--run")
    show.add_argument("--json", action="store_true")
    show.set_defaults(action=_show)
    ensure = commands.add_parser("ensure-machine")
    ensure.add_argument("--apply", action="store_true")
    ensure.add_argument("--expect")
    ensure.set_defaults(action=_ensure)
    args = parser.parse_args(argv)
    if args.action is _ensure and args.apply != (args.expect is not None):
        parser.error("--apply and --expect DIGEST must be used together")
    return args.action(args)


if __name__ == "__main__":
    sys.exit(main())
