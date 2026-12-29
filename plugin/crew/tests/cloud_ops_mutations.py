"""CLDDEV-377 mutations for the added AWS operations, in `sabotage.py`'s tuple shape.

UNWIRED, as `arith_shift_mutations.py` is and for its reason: `sabotage*.py` is in the review harness and
`cloud_guard.py` is not, so registering them there lands alone. Each anchor is kept unique by
`test_cloud_guard_aws_ops.py`. To run them:

    cd plugin/crew/tests && python3 -c "import sabotage, cloud_ops_mutations as m; \\
        sabotage.MUTATIONS = m.CLOUD_OPS_MUTATIONS; raise SystemExit(sabotage.main())"
"""
import os

GUARD = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     "hooks", "scripts", "cloud_guard.py")
_T = "tests/test_cloud_guard_aws_ops.py"
_BLOCK = _T + "::test_must_block"
_ALLOW = _T + "::test_must_allow"

CLOUD_OPS_MUTATIONS = (
    ('cloud guard: aws batch-delete-* no longer destructive', GUARD,
     '_AWS_BATCH_PREFIX = "batch-delete-"',
     '_AWS_BATCH_PREFIX = "batch-delete-x"', _BLOCK),
    ('cloud guard: ec2 deregister-image no longer destructive', GUARD,
     '    ("ec2", "deregister-image"), ',
     '    ', _BLOCK),
    ('cloud guard: ec2 release-address no longer destructive', GUARD,
     ' ("ec2", "release-address"),\n',
     '\n', _BLOCK),
    ('cloud guard: ec2 release-hosts no longer destructive', GUARD,
     '    ("ec2", "release-hosts"), ',
     '    ', _BLOCK),
    ('cloud guard: kms schedule-key-deletion no longer destructive', GUARD,
     ' ("kms", "schedule-key-deletion")))',
     '))', _BLOCK),
    ('cloud guard: aws skeleton destructive', GUARD,
     '"--generate-cli-skeleton"',
     '"--generate-cli-skeleton-x"', _ALLOW),
    ('cloud guard: a quoted cmdlet name read as a call', GUARD,
     '            found = [f for f in found if f.cloud != "awsps"]\n',
     '            pass\n', _ALLOW),
    ('cloud guard: a called quoted cmdlet read as a string', GUARD,
     'not (cmd.called or cmd.after_amp):',
     'True:', _BLOCK),
    ('cloud guard: a quoted cmdlet after a single & read as a string', GUARD,
     '            state["cur"].after_amp = True\n',
     '            pass\n', _BLOCK),
    ('cloud guard: AWS -WhatIf after -- still exempt', GUARD,
     '        if plain == "--" or plain.startswith("--%"):\n',
     '        if False:\n', _BLOCK),
    ('cloud guard: AWS PowerShell removals no longer recognised', GUARD,
     '    if _ADDED["on"] and head in _AWSPS_REMOVES:\n',
     '    if head in ():\n', _BLOCK),
    ('cloud guard: AWS PowerShell -WhatIf destructive', GUARD,
     '        if _awsps_runs_nothing(args):\n',
     '        if False:\n', _ALLOW),
    ('cloud guard: aws <operation> help destructive', GUARD,
     '    return helps == 1\n',
     '    return False\n', _ALLOW),
    ('cloud guard: a global switch before help not read', GUARD,
     '        elif arg not in _AWS_HELP_SWITCHES:\n',
     '        elif True:\n', _ALLOW),
    ("cloud guard: a global flag's value before help not read", GUARD,
     '            index += 1 if inline else 2\n',
     '            index += 1\n', _ALLOW),
    ('cloud guard: any flag beside help exempt', GUARD,
     '        elif arg not in _AWS_HELP_SWITCHES:\n',
     '        elif not arg.startswith("-") and arg != "i":\n', _BLOCK),
    ('cloud guard: AWS -WhatIf given as a value still exempt', GUARD,
     '                and not (index and _awsps_takes_next(args[index - 1]))):\n',
     '                ):\n', _BLOCK),
    ('cloud guard: a quoted trailing comma still a list', GUARD,
     '        return isinstance(word, (_Bare, _Listing))\n',
     '        return True\n', _ALLOW),
    ('cloud guard: a comma after a quoted value not a list', GUARD,
     '        return isinstance(word, (_Bare, _Listing))\n',
     '        return isinstance(word, _Bare)\n', _BLOCK),
    ('cloud guard: a quoted -Name: still takes the next word', GUARD,
     '    return isinstance(word, _Bare) and plain.startswith("-") and plain.endswith(":")\n',
     '    return plain.endswith(":")\n', _ALLOW),
    ('cloud guard: AWS -WhatIf:$false beside -WhatIf exempt', GUARD,
     '        if name in _PS_WHATIF and colon and value != "$true":\n',
     '        if False:\n', _BLOCK),
    ('cloud guard: a shortened -WhatIf not read', GUARD,
     '_PS_WHATIF = frozenset(("-wi", "-wh", "-wha", "-what", "-whati", "-whatif"))',
     '_PS_WHATIF = frozenset(("-whatif",))', _ALLOW),
    ('cloud guard: -WhatIf: $true written apart not read', GUARD,
     '            value = args[index + 1].lower() if index + 1 < len(args) else ""\n',
     '            pass\n', _ALLOW),
    ('cloud guard: the verdict without the additions is not asked', GUARD,
     '    return _stricter(base, full)\n',
     '    return full\n',
     _T + "::test_an_added_question_does_not_skip_the_second_read"),
    ('cloud guard: aws --help destructive', GUARD,
     'a == "--help" or ', '', _ALLOW),
)
