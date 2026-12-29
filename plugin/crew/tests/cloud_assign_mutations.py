"""CLDDEV-387 mutations for assigned and dot-sourced calls, in `sabotage.py`'s tuple shape.

UNWIRED, as `cloud_ops_mutations.py` is and for its reason: `sabotage*.py` is in the review harness and
`cloud_guard.py` is not, so registering them there lands alone. Each anchor is kept unique by
`test_cloud_guard_assigned.py`. To run them:

    cd plugin/crew/tests && python3 -c "import sabotage, cloud_assign_mutations as m; \\
        sabotage.MUTATIONS = m.CLOUD_ASSIGN_MUTATIONS; raise SystemExit(sabotage.main())"
"""
import os

GUARD = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     "hooks", "scripts", "cloud_guard.py")
_T = "tests/test_cloud_guard_assigned.py"
_BLOCK = _T + "::test_must_block"
_ALLOW = _T + "::test_must_allow"

CLOUD_ASSIGN_MUTATIONS = (
    ('cloud guard: an assigned or dot-sourced call not judged', GUARD,
     '                findings.extend(_ps_wrapped_findings(cmd, words, env, variables, depth))\n',
     '                pass\n', _BLOCK),
    ('cloud guard: a dot-sourced call not judged', GUARD,
     '    if token == "." and isinstance(token, _Bare):\n',
     '    if False:\n', _BLOCK),
    ('cloud guard: a quoted value read as a command', GUARD,
     '    if not (isinstance(source, _Bare) or cmd.called or dotted):\n',
     '    if False:\n', _ALLOW),
    ('cloud guard: a dot-sourced script read as the tool it is named for', GUARD,
     '    if low.endswith(".ps1") or (("/" in low or "\\\\" in low) and not low.endswith((".exe", ".cmd"))):\n',
     '    if False:\n', _ALLOW),
    ('cloud guard: assigned help or -WhatIf refused', GUARD,
     '    if _only_shows(head, argv[1:]):\n',
     '    if False:\n', _ALLOW),
    ('cloud guard: an assigned read adds its identity finding', GUARD,
     '    found = [f for f in found if f.destructive and f.rule in _PS_WRAPPED_RULES]\n',
     '    found = list(found)\n', _T + "::test_an_assigned_read_adds_no_identity_finding"),
    ('cloud guard: the --cli-error-format value read as the service', GUARD,
     '        if _ADDED["on"] and arg == "--cli-error-format" and index + 1 < len(args):\n',
     '        if False:\n', _T + "::test_must_block_in_bash"),
    ('cloud guard: help behind --cli-error-format refused', GUARD,
     '    if _ADDED["on"] and "--cli-error-format" in args and _aws_only_prints(args):\n',
     '    if False:\n', _T + "::test_must_allow_in_bash"),
)
