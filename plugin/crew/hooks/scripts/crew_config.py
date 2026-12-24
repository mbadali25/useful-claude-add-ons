"""Owns the single definition of a fresh `.crew/config.json`.

Three things read this module and must never disagree with each other:

  * `templates/config.template.json`, the file `/crew:init` copies down when
    setting up a new repo. A committed test (`test_crew_config.py`) asserts
    the template equals `default_config()` byte-for-byte, so drift between
    "what setup writes" and "what this module produces" fails CI instead of
    surfacing months later on someone else's machine.
  * `crew_platform.heal_config`, which calls this when `.crew/` exists but
    `config.json` does not, or is not readable as a config.
  * `skills/crew-setup/SKILL.md`, whose inline JSON is prose for a human
    reading the skill and is a COPY of this module's output, not a second
    definition of it.

The `pm` and `graph` blocks are not hand-copied here either. `pm` comes from
`crew_state.PM_DEFAULTS` -- the same object the SessionStart brief merges a
config's `pm` block onto -- and `graph` comes from `crew_upgrade.GRAPH_BLOCK`,
the same object `/crew:upgrade` merges a v1 config's `graph` block onto. A
freshly created repo and a freshly upgraded one must land on identical
defaults; sourcing both blocks from the modules that already own them is what
makes that true by construction rather than by two authors remembering to
keep three copies in sync.

## Global + repo config layering

This module also owns `resolve_config`, the one place that answers "what is
the EFFECTIVE config" once a machine-global file enters the picture. Three
layers, lowest precedence first: `default_config()`, the machine-global file
at `GLOBAL_CONFIG_PATH` (`~/.claude/crew/config.json`), and the repo's own
`.crew/config.json` -- repo overrides global overrides built-in defaults,
merged recursively with `crew_state.merge_defaults`, the same policy
`crew_upgrade.upgrade_config` uses.

Since 0.16.0 the global layer is PRUNED before it is merged: `filter_global`
keeps only the keys `default_global_config()` models, so a repo-only key
sitting in `~/.claude/crew/config.json` takes effect nowhere. It used to be
inherited by every repo that did not override it, which made setting a vault
path or a `tracker` globally a reasonable-looking mistake that failed
silently. `inspect_global` reports what was dropped.

Only readers that want SETTINGS should call `resolve_config`; use
`crew_config.layered_state`, below, for a full crew-state read.

`schema` is exempted STRUCTURALLY inside `resolve_config` itself, not by
caller discipline -- see that function's docstring. It is a fact about the
repo file's own layout version, not a setting: merging it would make an
unmigrated v1 repo (no `schema` key at all) look current the moment any
global file exists, since both the built-in-defaults layer and a careless
global file can carry the current schema number.

`crew_platform.heal_config` and the `platform-sync` writer are the other
thing that bypasses this module's layering -- they touch only the repo file,
always. The global file is never read for a decision about what to WRITE.

## Writing the global file

`write_global_config` is the one place in crew that writes outside the
repository, and it is reached only from `/crew:config` -- a guided flow that
shows the plan first, because `~/.claude/crew/config.json` is the user's own
configuration and a setup tool that quietly reaches into `~/.claude` is worse
than the problem it fixes. Three properties it enforces in code rather than
in prose: it MERGES (an unknown key in an existing file survives), it refuses
any path outside `default_global_config()` (so a repo fact cannot be written
into a file every repo reads, and `graph.obsidian.confirmed` stays
un-grantable), and it marks a widening of `pm.authority` on both the dry run
and the write.

`explain_config` answers the question the incident behind this work could
not: for every globally-settable key, what is the effective value and WHICH
layer decided it. `inspect_global` is the reporting-only view `/crew:upgrade`
prints.

`model_report` is the third reporting view and the one `/crew:model` prints:
per ROLE, which provider and model back it, which family that speaks as,
whether the self-review guard is barring it, and which fallback is armed.
"""
# pylint: disable=too-many-lines  # over 3400 after T-0088; the split is a T-0088 follow-up ticket
import argparse
import collections
import copy
import fnmatch
import functools
import hashlib
import json
import os
import re
import shutil
import sys
import time

import crew_backup
import crew_common
import crew_config_files
import crew_dropped
import crew_guard_notes
import crew_gitallow
import crew_humanonly
import crew_preprod
import crew_state

sys.path.insert(0, os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    os.pardir, os.pardir, "skills", "crew-graph", "scripts",
))
import crew_upgrade  # pylint: disable=wrong-import-position

# A module attribute, not a baked-in constant used directly everywhere, so a
# test can point it at a scratch file instead of the real machine-wide one.
# Re-exported, not redefined. Canonical in `crew_state` for the same reason the
# provider tuples below are: `crew_upgrade` needs the path and must not import
# this module. Two definitions of one path is how a migration ends up reading a
# different file from the one the resolver merges.
GLOBAL_CONFIG_PATH = crew_state.GLOBAL_CONFIG_PATH


# The provider names crew RECOGNISES, split by what the role decides.
#
# Canonical in `crew_state`, not here: `crew_state.resolve_role`'s read-side
# guard needs to know which names are legitimate, and `crew_state` must not
# import this module (see this module's own docstring), so the tuples live
# where the guard can see them and this module aliases them rather than
# keeping a second copy that could drift. See `crew_state`'s comment above
# `DEV_PROVIDERS` for the reasoning behind the split. Kept under these same
# names because `/crew:model`'s CLI, this module's own callers, and the test
# suite already spell it `crew_config.DEV_PROVIDERS` / `crew_config.
# QA_PROVIDERS`.
#
# Not silently dropped -- `validate_providers` raises and names the key,
# because crew's gates fail OPEN against a provider name nothing resolves,
# and an unrecognised name in `qa.order` is a rung the selector walks past
# without a word. `resolve_role` and `order_candidates` enforce the same
# refusal on the READ side, so a hand-edited config -- one `/crew:model`
# never wrote -- cannot reach the review gate through the one path
# `validate_providers` does not sit in front of.
DEV_PROVIDERS = crew_state.DEV_PROVIDERS
QA_PROVIDERS = crew_state.QA_PROVIDERS

# Providers that are a CLI on PATH, and so have a meaningful `which()` answer. `claude` is an
# in-session subagent, not a binary. `localgpu` is a binary but is deliberately NOT on PATH -- see
# `localgpu_which`. `kimi` on PATH is presence only; `kimi_probe.py` says whether it can review.
PATH_PROVIDERS = ("codex", "copilot", "kimi")


def localgpu_which(which=None):
    """Absolute path to the `localgpu` CLI, or None.

    Needed as its own resolver because a bare `which("localgpu")` answers
    False on a correctly installed machine. The bootstrap installs the console
    script into `$LOCALGPU_HOME/venv`, and nothing puts that directory on
    PATH -- by design, so the venv's Python is never shadowed.

    A plain PATH probe would therefore report the provider missing on exactly
    the machines where it works, and `order_candidates` would mark it
    ineligible with `NOT ON PATH` -- a fall-through that reads like a
    configuration error and is not one.

    PATH is still checked first: someone who has put it on PATH deliberately
    should not be overridden by a guess at the install root.
    """
    which = which or shutil.which
    found = which("localgpu")
    if found:
        return found
    home = os.environ.get("LOCALGPU_HOME")
    if not home:
        home = (os.path.join(os.environ.get("LOCALAPPDATA", ""), "localgpu")
                if os.name == "nt"
                else os.path.join(os.path.expanduser("~"), ".local", "share",
                                  "localgpu"))
    candidates = (
        os.path.join(home, "venv", "Scripts", "localgpu.exe"),
        os.path.join(home, "venv", "bin", "localgpu"),
    )
    for candidate in candidates:
        if os.path.isfile(candidate):
            return candidate
    return None


class ProviderError(ValueError):
    """A provider name is not usable where the config puts it."""


def validate_providers(cfg):
    """Raise if a config names a provider the role may not use.

    Returns the config unchanged when it is clean, so a caller can wrap a read
    in it. Raises `ProviderError` naming the offending key and why -- never
    warns and continues, and never silently rewrites the value.

    The QA checks are the load-bearing ones. `dev` is checked too, but a bad
    `dev.provider` degrades loudly at dispatch; a bad `qa.provider` degrades
    into a green light.
    """
    qa = crew_state.dict_or_empty(cfg.get("qa"))
    dev = crew_state.dict_or_empty(cfg.get("dev"))

    qa_provider = qa.get("provider")
    # Built once each: the accepted-name lists appear in five messages below,
    # and formatting them at each site is what made this block ten separate
    # pylint C0209 findings.
    qa_names = ", ".join(f"`{p}`" for p in QA_PROVIDERS)
    dev_names = ", ".join(f"`{p}`" for p in DEV_PROVIDERS)

    if qa_provider not in (None, "auto") and qa_provider not in QA_PROVIDERS:
        raise ProviderError(
            f"qa.provider = {qa_provider!r} is not a QA provider. QA accepts "
            f"{qa_names}. A weaker model does not review, it agrees, and its "
            "output is indistinguishable from a real pass -- that is refused "
            "here whether the name is a typo or a real provider crew simply "
            "does not dispatch a reviewer to.")

    order = qa.get("order")
    if order is not None and not isinstance(order, list):
        raise ProviderError(f"qa.order = {order!r} is not a list of QA providers ({qa_names}) or null.")
    for name in order or []:
        if name not in QA_PROVIDERS:
            raise ProviderError(
                f"qa.order contains {name!r}, which is not a QA provider. QA "
                f"accepts {qa_names}. A name here that nothing resolves is not "
                "an error at review time -- it is a rung the selector walks "
                "past in silence, leaving the gate reporting green.")

    dev_provider = dev.get("provider")
    if dev_provider is not None and dev_provider not in DEV_PROVIDERS:
        raise ProviderError(
            f"dev.provider = {dev_provider!r} is not a dev provider. "
            f"dev accepts {dev_names}.")

    for kind, block, allowed, label, names, tail in (
            ("dev", dev, DEV_PROVIDERS, "dev", dev_names, ""),
            ("qa", qa, QA_PROVIDERS, "QA", qa_names, " A pin is evaluated AFTER the family "
             "guard, so a pin here would not merely add a reviewer -- it would name one.")):
        table = block.get("roles")
        if table is not None and not isinstance(table, dict):
            raise ProviderError(f"{kind}.roles = {table!r} is not an object of role pins "
                                "(or null); every pin under it is dropped on read.")
        for role, pin in (table or {}).items():
            if pin is not None and not isinstance(pin, dict):
                raise ProviderError(f"{kind}.roles.{role} = {pin!r} is not a pin object "
                                    "or null; it is ignored on read.")
            provider = (pin or {}).get("provider")
            if provider is not None and provider not in allowed:
                raise ProviderError(f"{kind}.roles.{role}.provider = {provider!r} is not a "
                                    f"{label} provider. {label} accepts {names}.{tail}")

    return cfg


RELAY_TRANSPORTS = ("auto", "ai-connect", "internal")


def _relay_transport(cfg):
    """Return the effective transport even for a malformed relay block."""
    value = _dig(cfg, ("relay", "transport"))
    return value if value in RELAY_TRANSPORTS else "auto"


def default_config():
    """A fresh, current `.crew/config.json`, as a plain dict.

    Every call builds a new object. A caller that goes on to `json.dump` it,
    or to stamp platform facts into it, must not be able to corrupt a shared
    default for the next caller in the same process -- the same rule
    `crew_upgrade.upgrade_config` follows for its own `GRAPH_BLOCK`.

    Key order matches `skills/crew-setup/SKILL.md`'s prose template, so a
    diff against the committed template file is a diff of VALUES, not of
    reordered keys.
    """
    return {
        "schema": crew_state.SCHEMA_CURRENT,
        "mode": None,
        "qa": copy.deepcopy(crew_state.QA_DEFAULTS),
        "dev": copy.deepcopy(crew_state.DEV_DEFAULTS),
        "secondOpinion": {
            "provider": "none",
            "mode": "cli",
            "model": None,
        },
        "tracker": "files",
        # `cloudId` is cached by `/crew:jira-sync` (commands/jira-sync.md:25)
        # and was read by nothing and declared by nothing until 0.19.10. An
        # undeclared key still WORKS -- `merge_defaults` carries a repo-layer
        # key it has never heard of straight through -- but it is invisible to
        # `leaf_paths`, so it appeared in no key listing, and `is_global_path`
        # returns False for any path absent from the global template, which
        # made it silently un-settable in the global layer. Declaring it is
        # what makes the key set the file's own answer rather than a guess.
        "jira": {"project": None, "cloudId": None},
        "obsidian": {
            "vaultPath": None,
            "boardDir": None,
        },
        # `inject` and `recall` are the context hook's (crew_context.py,
        # crew_recall.py). Repo-only on purpose: that hook reads the repo's
        # file and nothing else, so a machine-global value would be accepted
        # and then do nothing. `inject` is on by default since 1.0.0; see
        # crew_context.inject_enabled.
        "memory": {"mode": "repo", "vaultPath": None},
        "verifyGate": True,
        "context": copy.deepcopy(crew_state.CONTEXT_DEFAULTS),
        # T-0006. In both layers, but only the MACHINE layer can arm it:
        # `crew_resume.settings` reads `true` from the global file alone and
        # treats a repo value as a veto (`false`) or nothing. Declared here so
        # a repo can say `false` and `leaf_paths` can see the key.
        "resume": copy.deepcopy(crew_state.RESUME_DEFAULTS),
        # crew 1.3.9: the owner's opt-out of the two human-only rules. Both
        # layers; `crew_humanonly.resolve` is its reader (a tracked repo file
        # never opts out, a `true` anywhere vetoes, a `false` needs a double
        # confirmation). Nothing in the hooks acts on it yet.
        "humanOnly": copy.deepcopy(crew_state.HUMAN_ONLY_DEFAULTS),
        # crew 1.3.19. Where this repo's git worktrees go: a directory OUTSIDE the
        # repo. In both layers (a person's habit first, a repo may differ); null is
        # ~/.claude/crew/worktrees. Read by `crew_worktrees.resolve`.
        "worktrees": copy.deepcopy(crew_state.WORKTREES_DEFAULTS),
        # crew 1.3.41. How long the promote gate may run before it gives up and blocks. In
        # both layers (a slow host is a fact of the machine; a repo may differ); null
        # derives it from the guard's hook timeout. Read by `_promote_gate.py`.
        "promote": copy.deepcopy(crew_state.PROMOTE_DEFAULTS),
        # crew 1.3.158. The Stop row's verify budget, read by verify-gate.sh. REPO ONLY: a
        # rule's price is a fact about the checkout, so `default_global_config` omits `verify`.
        # Writes are bounded by `crew_state.STOP_BUDGET_BOUNDS` (`value_allowed`).
        "verify": copy.deepcopy(crew_state.VERIFY_DEFAULTS),
        # crew 1.3.50. The orphan reaper (crew_reaper.py): off by default, dry run when on.
        # Declared in both layers; the reader takes the machine file only.
        "reaper": copy.deepcopy(crew_state.REAPER_DEFAULTS),
        "emergency": {
            "standDown": True,
            "maxTtlMinutes": 480,
        },
        "relay": {"transport": "auto"},
        # `provider` is null, not "none": a repo that leaves it null inherits the
        # machine-global provider (`null_shadows`), and an explicit repo "none" is
        # a deliberate opt-out that wins. crew_notify.py reads this block (T-0051).
        "notify": {
            "provider": None,
            "tokenEnv": None,
            "chatId": None,
            "events": ["blocker", "deploy", "question"],
        },
        # Left nulled deliberately -- the platform-sync SessionStart hook
        # fills these in on first run and repairs them on every later one.
        # Hand-writing a value here only means it gets overwritten.
        "platform": {
            "os": None,
            "wsl": None,
            "shell": None,
            "windowsHostIp": None,
        },
        # T-0040. Which shell crew's jobs run in on Windows (`crew_shell.py`).
        # A preference, not in `platform.*`, which platform-sync rewrites every
        # SessionStart. Not `route` (prompt routing, `crew_route.py`) either.
        # Modes: `auto`, `wsl`, `powershell`, `gitbash`. `mode` is null here so
        # a repo that chose nothing inherits the machine's value
        # (`without_null_shadows`, review round 2); unset everywhere,
        # `crew_shell.mode` reads it as `auto`.
        "pm": copy.deepcopy(crew_state.PM_DEFAULTS),
        "graph": copy.deepcopy(crew_upgrade.GRAPH_BLOCK),
        # Present on BOTH sides. A repo may narrow what the machine allows --
        # see `crew_state.effective_ratcheted` -- and a key that exists only
        # globally would fail `is_global_path`'s rule that every
        # globally-settable key is a real repo key.
        "install": copy.deepcopy(crew_state.INSTALL_DEFAULTS),
        # Same rule, same ratchet, seven more keys (the six command/production
        # guards plus `roleWrites`). Both layers, because a repo
        # that may only NARROW still has to be able to say so.
        "guards": copy.deepcopy(crew_state.GUARD_BLOCK_DEFAULTS),
        # REPO ONLY, and the asymmetry is the design. `guards.prodDatabase`
        # and `guards.prodServer` say how much of production crew may reach,
        # which is a machine fact and ratchets; `production.databases` and
        # `production.hosts` say WHAT production IS, which is a fact about
        # this checkout. filter_global prunes and reports both globs.
        # Only hours and windows belong to the machine file.
        "production": copy.deepcopy(crew_state.PRODUCTION_DEFAULTS),
        # REPO ONLY, for `production`'s reason: which AWS profile/region and
        # Azure subscription THIS checkout's commands are pinned to is a fact
        # about the checkout. Read by `cloud_guard.py` alone.
        "cloud": copy.deepcopy(crew_state.CLOUD_DEFAULTS),
        # T-0005, read by `cloud_guard.py` alone. `nonProd` is REPO ONLY for
        # `production`'s reason -- which workspaces are non-production is a
        # fact about this checkout -- and `prodUnattended` is in both layers
        # because it ratchets: production runs unattended only when the repo
        # AND the machine owner both said `true`. T-0009's `workflows` map is
        # REPO ONLY too: which workflow file deploys where is a fact about
        # this checkout.
        "environments": copy.deepcopy(crew_state.ENVIRONMENTS_DEFAULTS),
        # R-05: the machine-owned tier map, an open table written WHOLE
        # (`_OPAQUE_TABLES`). Both layers, but a repo entry may only narrow, and
        # `resolve_config` drops the repo copy (`_without_repo_tiers`): consumers
        # read `crew_tiers.resolve`, never this merged value. Report-only.
        "tiers": copy.deepcopy(crew_state.TIERS_DEFAULTS),
        # `/crew:change`. Both layers, like `install` and `guards` and for the
        # same two reasons: `requireForProduction` ratchets across them, and a
        # key that existed only globally would fail `is_global_path`'s rule
        # that every globally-settable key is a real repo key. The ratchet runs
        # the other way round here -- a repo may turn the requirement ON and
        # never off -- which is a property of the tier ORDER in
        # `crew_state.CHANGE_REQUIREMENTS`, not of a second mechanism.
        "change": copy.deepcopy(crew_upgrade.CHANGE_BLOCK),
        # T-0066: commit trailers crew reports (`crew_trailers.py --check`,
        # run by `/crew:done`; nothing refuses them yet). Both layers, combined by
        # UNION in `crew_trailers.forbidden`, never by precedence -- a cloned
        # repo's `[]` must not disarm the machine owner's list. The list is
        # the switch: `[]` means off.
        "git": {"forbiddenTrailers": []},
        # crew 1.0 T3: the plan-approval + scope guard and the Stop-time
        # completion audit (scope_guard.py, completion_audit.py). `off` by
        # default -- a new blocking hook starts disarmed. `auto` is `report`
        # for the first ten tickets, then `block` (crew_ticket.effective_mode).
        # REPO ONLY: it is read from `.crew/config.json` and nothing else.
        # `allowCliApproval` false: only an approval the user typed as
        # `/crew:approve <id>` satisfies the guard (crew_ticket.accepted).
        "scope": {"mode": "off", "allowCliApproval": False},
        # `/crew:autopilot` (T-0004). `off` by default: a driver that runs
        # phase commands in-session starts disarmed, and only the exact
        # string `plan` arms it (crew_autopilot.settings). Every key with a
        # `crew_state.PERSONAL_KEYS` row is PERSONAL since T-0050: settable in
        # the machine-global file too, combined per key (the stricter of the
        # layers that set it wins; a silent layer imposes nothing).
        # `maxAutoReplans`, `sleep` and T-0011's `ship`, `knownFailures` and
        # `ciTimeoutMinutes`, and T-0029's `maxLanes` and `reviewPolicy`, are
        # `crew_state.REPO_ONLY_AUTOPILOT`.
        # This block is the defaults layer and the prune shape;
        # `template_config` omits the personal keys, so a new repo's file
        # does not shadow the owner's global values. A key added here without
        # a row (or a place in `crew_state.REPO_ONLY_AUTOPILOT`) fails a test.
        "autopilot": copy.deepcopy(crew_state.AUTOPILOT_DEFAULTS),
        # The branch ticket branches are cut from (T-0061). `null` means
        # origin/HEAD's target, then origin/main, then main. REPO ONLY, read
        # from the resolved repo config by `scope_base.read_base_branch`.
        "tickets": {"baseBranch": None},
        # Plain-text lifecycle routing (T-0023). `false` by default: only the
        # JSON value `true` arms the one context line `crew_route.decide`
        # adds (crew_route.settings). In BOTH layers: which way a person
        # likes to drive the lifecycle is theirs, not the checkout's -- but a
        # repo file written from the template carries this `false`, and the
        # repo layer wins, so a machine-wide `true` reaches only repos whose
        # file leaves the key out.
        "route": {"enabled": False},
    }


@functools.lru_cache(maxsize=1)
def _default_template():
    """ONE `default_config()`, shared, for readers that only walk its shape.

    NEVER mutate it and never hand it to a caller that might: it is the same
    object on every call, which is the whole point. `_shape` runs once per
    dotted key a planner judges, and building the `/crew:config` menu probes
    every offered choice through a planner, so a fresh deep copy per lookup
    was ~50,000 copies for one menu - 93% of a profiled `menu_spec` call.
    `default_config()` reads only module constants, so one build is current
    for the life of the process. Writers keep calling `default_config()`.
    A test that monkeypatches one of those constants must call
    `_default_template.cache_clear()`, or these readers keep the old shape."""
    return default_config()


def default_global_config():
    """A fresh `~/.claude/crew/config.json`, as a plain dict.

    Deliberately NOT `default_config()`, and since 0.16.0 this function is no
    longer only a template: it is the SHAPE the global layer is pruned to
    before it is merged, so anything absent here takes effect nowhere. See
    `filter_global`.

    A global file answers "what is true of this machine and this person"; a
    repo file answers "what is true of this project", and most of the repo
    shape is the second kind. `tracker`, `jira.project`, `obsidian.boardDir`,
    `graph.out`, `verify`, `tier`, `roles` and `platform.*` are facts about
    one checkout. They are omitted, and a global file that carries one anyway
    is now IGNORED rather than inherited -- `inspect_global` reports it,
    because a key that quietly does nothing is worse than one that is
    refused out loud.

    `schema` is omitted for a stronger reason: it is not a setting at all,
    and `resolve_config` exempts it structurally so a global file can never
    make an unmigrated repo look current. A template that shipped it would be
    handing every user the exact value that exemption exists to ignore, which
    reads as a bug in the exemption rather than as the no-op it actually is.
    The exemption stays even though the filter now also drops `schema`: two
    independent guards on the one value a wrong answer would hide.

    What is left is the set whose right answer really is a property of the
    machine or the person:

      * `pm` -- the WHOLE block, not just `authority`. `authority` is the key
        the guided-setup work exists for: a global file with no `pm` block
        silently resolved every repo to `report-only`, a default nobody
        chose. Its siblings are the same kind of fact. How many roles one
        pass may dispatch (`maxDispatches`) is a property of the machine
        doing the dispatching, and how chatty the PM is (`enabled`, `mode`,
        `quietLines`, `maxLines`) is a property of the person reading it --
        neither is a fact about a checkout. `maxDispatches` was inherited
        globally before 0.16.0 and a committed test said so; briefly
        filtering it out was a removal of working capability, and the user
        ruled on 2026-09-05 to put it back.
      * `qa` and `dev` -- which reviewer and which implementer CLI are
        installed here, which model each may use, the per-role pins and the
        declared `fallback`. Provider availability is a machine fact; a repo
        cannot know whether `codex` is on PATH. Global is the DEFAULT, not a
        lock: a repo that wants a different reviewer still overrides it.
      * `secondOpinion` -- same reasoning: a CLI and a key that live on this
        machine.
      * `notify` -- the person's own chat, not the project's.
      * `memory` -- BOTH keys. `mode` is here alongside `vaultPath` because
        the user ruled in 2026-09-05's global/repo split that memory is a
        property of the person, not of the checkout: someone who keeps their
        memory in a vault keeps it there everywhere, and making them say so
        once per repo is the friction that produced the split. An earlier
        draft of this docstring argued the opposite and is gone rather than
        left contradicting the code.
      * `docs` -- which doc-builder brand this person's documents come out
        in. A theme is a standing answer about who is writing, the same shape
        of fact as `notify`'s chat: someone with a house brand wants it on
        every repo without saying so once per checkout. A repo with its own
        client brand still overrides it, which is why it is in both layers
        rather than only this one.
      * `bitbucket` -- whether a pull request has to pass the merge gate, and
        which preset. A person who works this way works this way everywhere;
        `mergeGate.branch` stays null in both layers because the branch is
        resolved from the API per repo, so a global value for it would be the
        one key here that genuinely IS a fact about a checkout.
      * `github` -- the same two keys for the GitHub twin, minus `preset`,
        which is not copied because it binds to nothing (docs/crew/config-rationale.md).
      * `guards` -- all four. The strongest machine fact on this list after
        `install`: it is the machine owner saying which dangerous commands
        crew may run HERE. Like `install.policy` and unlike everything else
        above, a repo cannot override these UPWARD -- see
        `crew_state.effective_ratcheted`, and `resolve_ratcheted` below.
      * `autopilot` -- the PERSONAL keys only (`crew_state.PERSONAL_KEYS`,
        T-0050): how far the owner lets autopilot run is a standing answer
        by the person, so it is set once here. Each key combines per key:
        the stricter of the layers that set it wins, and a layer that is
        silent imposes nothing (`crew_state.effective_personal`). Neither
        template spells these keys (`template_config`), so no template
        default shadows the owner's choice.

    `qa.roles` and `dev.roles` are empty dicts, which `leaf_paths` treats as
    LEAVES -- so the whole per-role table is one settable path and a pin for
    a role this release has never heard of still resolves. That is deliberate:
    the role ladder is open, and a filter that only admitted four hardcoded
    role names would silently drop the fifth.

    Key order follows `default_config()` so a diff between the two templates
    reads as "what the global one leaves out" rather than as a reordering.
    """
    return {
        "mode": "guided",
        "qa": copy.deepcopy(crew_state.QA_DEFAULTS),
        "dev": copy.deepcopy(crew_state.DEV_DEFAULTS),
        "secondOpinion": {
            "provider": "none",
            "mode": "cli",
            "model": None,
        },
        "memory": {"mode": "repo", "vaultPath": None},
        "relay": {"transport": "auto"},
        "notify": {
            "provider": None,
            "tokenEnv": None,
            "chatId": None,
            "events": ["blocker", "deploy", "question"],
        },
        "pm": copy.deepcopy(crew_state.PM_DEFAULTS),
        # `context.autoClear` and NOTHING ELSE under `context`. How a terminal
        # is driven to accept a keystroke is a fact about the machine, in the
        # same sense provider availability is: `crew_platform.py:384-393`
        # validates `method` against what THIS platform can actually deliver
        # and reports a method it cannot honour. Someone with two machines
        # would otherwise set it per repo forever, for every repo.
        #
        # The siblings stay repo-only and are refused by name, which is
        # measured rather than assumed -- see `test_autoclear_is_global_and_
        # its_siblings_are_not`. `_prune` and `is_global_path` both descend
        # structurally, so naming `context` here grants exactly the
        # `autoClear` leaves and nothing beside them.
        "context": {"autoClear": copy.deepcopy(crew_state.AUTOCLEAR_DEFAULTS)},
        # T-0006's auto-resume switch. The one place it can be switched ON
        # (`crew_resume.settings`): it starts work in this machine's session,
        # so, like `autoClear.enabled`, it is the machine owner's answer.
        "resume": copy.deepcopy(crew_state.RESUME_DEFAULTS),
        # crew 1.3.9: the owner's human-only opt-out is the owner's answer
        # first of all, so the machine file is where it normally lives.
        "humanOnly": copy.deepcopy(crew_state.HUMAN_ONLY_DEFAULTS),
        # crew 1.3.19: where worktrees go is a habit of the person and the machine
        # first; a repo file may still name its own.
        "worktrees": copy.deepcopy(crew_state.WORKTREES_DEFAULTS),
        # crew 1.3.41: how long the promote gate may run is a fact about THIS machine's
        # speed first; a repo file may still name its own.
        "promote": copy.deepcopy(crew_state.PROMOTE_DEFAULTS),
        # crew 1.3.50: the orphan reaper acts on THIS machine's processes, so the machine file is
        # the only one its reader takes.
        "reaper": copy.deepcopy(crew_state.REAPER_DEFAULTS),
        # How much crew may do about a skill it needs and cannot find. This is
        # a machine fact in the strongest sense on this list: it is the machine
        # owner saying how much they trust crew to run commands HERE. It was
        # the only key whose global value a repo cannot override upward --
        # see `crew_state.effective_ratcheted`.
        "install": copy.deepcopy(crew_state.INSTALL_DEFAULTS),
        # The seven guards, and the strongest case on this list for the
        # ratchet rather than precedence. `guards.forcePush` decides whether a
        # command that destroys history on a remote runs without a word,
        # `guards.prodDatabase` whether crew may write to a production
        # database, and `guards.roleWrites` whether a dispatched role may
        # write outside its declared scope; the repo file asking for any of
        # them arrived inside a clone written by someone else. Note what is
        # NOT here: `production.*`, the patterns the first two match against,
        # which is a repo fact.
        "guards": copy.deepcopy(crew_state.GUARD_BLOCK_DEFAULTS),
        # `environments.prodUnattended` and NOTHING ELSE: whether this machine
        # lets crew write to production with nobody attending is the owner's
        # answer, and it ratchets. `environments.nonProd` is absent on
        # purpose, so `filter_global` prunes and reports a global list --
        # one repo's `staging` must never become every repo's.
        "environments": {
            "prodUnattended": crew_state.ENVIRONMENTS_DEFAULTS["prodUnattended"]},
        # R-05: the tier map. THIS layer is its authority; a repo entry may only
        # narrow it (`crew_tiers`).
        "tiers": copy.deepcopy(crew_state.TIERS_DEFAULTS),
        # The whole `change` block, and every key in it earns the global layer
        # on its own terms. `requester` and `implementor` are the person:
        # somebody who files changes under one name files them under that name
        # in every repo. `sdpTemplate`, `jiraIssueType` and `category` are
        # facts about the DESK this person files into, which is per-machine and
        # per-organisation rather than per-checkout -- a repo with its own
        # category still overrides them, which is why they are in both layers
        # rather than only this one. `requireForProduction` is the machine
        # owner's standing answer about change control, and it is the one key
        # here whose two layers do not combine by precedence: see
        # `crew_state.CHANGE_REQUIREMENTS` and `resolve_ratcheted`.
        "change": copy.deepcopy(crew_upgrade.CHANGE_BLOCK),
        # T-0066: the owner's forbidden commit trailers. Both layers, combined
        # by UNION in `crew_trailers.forbidden`, never by precedence; `[]`
        # means off.
        "git": {"forbiddenTrailers": []},
        # T-0050: the owner's personal autopilot defaults, every key that has
        # a `crew_state.PERSONAL_KEYS` row. They do not resolve by precedence:
        # `resolve_config` combines the two layers per key (the stricter of
        # the layers that set it wins, a silent layer imposes nothing), so a
        # global `approval: self` is the default for every repo that says
        # nothing and never widens one that said `human`.
        "autopilot": {
            key: copy.deepcopy(value)
            for key, value in crew_state.AUTOPILOT_DEFAULTS.items()
            if f"autopilot.{key}" in crew_state.PERSONAL_KEYS
        },
        # T-0023's routing switch, settable machine-wide (see the comment in
        # `default_config()` for why a repo file can still veto it).
        "route": {"enabled": False},
        # T-0040. Which shell is fast is a fact about the machine (Git Bash's
        # per-fork cost differs 16-21x between two of the owner's hosts), so
        # the shell route is settable here; a repo may still override it.
        # T-0044. Which cloud identity an unattended run holds. In THIS layer
        # only and absent from `default_config()`: `crew_unattended.py` reads
        # it from the machine file alone, `resolve_config` drops a repo copy
        # and `explain_config` reports one as ignored. `nonProd` is an open
        # table (one leaf), like `dev.roles`.
        "unattendedCloud": copy.deepcopy(crew_state.UNATTENDED_CLOUD_DEFAULTS),
        "production": copy.deepcopy(crew_state.PRODUCTION_MACHINE_DEFAULTS),
        "verifyTrust": copy.deepcopy(crew_state.VERIFY_TRUST_MACHINE_DEFAULTS),
        # CLDDEV-171. The owner's one-run approval route (`/crew:allow-run`). In THIS layer
        # only and absent from `default_config()`, like `unattendedCloud`: `crew_runapproval`
        # reads it from the machine file alone, and `classes: []` is off.
        "approvals": copy.deepcopy(crew_state.APPROVALS_DEFAULTS),
    }


# T-0050. The personal keys a config file can hold: every `PERSONAL_KEYS` row
# whose path is a leaf of `default_config()`. A row for a key this release's
# shape does not carry yet is simply not a path here.
def _is_leaf_of(cfg, dotted):
    node = cfg
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return False
        node = node[part]
    return not isinstance(node, dict)


PERSONAL_PATHS = tuple(dotted for dotted in crew_state.PERSONAL_KEYS
                       if _is_leaf_of(default_config(), dotted))


def _without_paths(cfg, paths):
    """`cfg` minus each dotted path in `paths`, dropping a block left empty.
    Builds a new object; `cfg` is not mutated."""
    out = copy.deepcopy(cfg)
    for dotted in paths:
        parts = dotted.split(".")
        chain = [out]
        for part in parts[:-1]:
            node = chain[-1].get(part) if isinstance(chain[-1], dict) else None
            if not isinstance(node, dict):
                break
            chain.append(node)
        else:
            chain[-1].pop(parts[-1], None)
            for depth in range(len(chain) - 1, 0, -1):
                if not chain[depth]:
                    chain[depth - 1].pop(parts[depth - 1], None)
    return out


def template_config():
    """What a NEW `.crew/config.json` holds: `default_config()` minus the
    personal keys and relay transport, a block left empty dropped.

    The committed `templates/config.template.json`, crew-setup's inline copy
    and `crew_platform.heal_config` all equal this, not `default_config()`.
    A repo file that spells a personal key at its default would hold the
    owner's global value down (`autopilot.mode: off` is the strictest tier,
    so a global `plan` could never reach a repo initialised from it).
    `default_config()` stays the defaults layer and the shape every reader
    walks."""
    return _without_paths(default_config(), PERSONAL_PATHS + ("relay.transport",))


def global_template_config():
    """`default_global_config()` minus personal keys: the committed
    `templates/global.template.json`. The global file may set them, and the
    walkthrough asks about each; a template that spelled them would set the
    owner's personal defaults to crew's on a copy."""
    return _without_paths(default_global_config(), PERSONAL_PATHS)


# R-05 (D8): top-level open tables written WHOLE, never descended into. A target
# name in `tiers` may hold `.` (`workflow:deploy.yml`), so a dotted path under it
# would split into the wrong levels when read back. `--set tiers=<the whole map>`
# is the write form, and `leaf_paths` stops here, so every walker built on it
# (the profile, `_diff_changes`, `merged_problems`) sees `tiers` as one leaf.
_OPAQUE_TABLES = ("tiers",)


def leaf_paths(node, prefix=()):
    """Every dotted path to a non-dict value in `node`, in declaration order.

    A list is a leaf: `qa.order` and `notify.events` are single settings that
    are replaced wholesale, not blocks to descend into. So is a top-level
    `_OPAQUE_TABLES` map (R-05), whole.
    """
    out = []
    for key, value in node.items():
        here = prefix + (key,)
        if isinstance(value, dict) and value and not (not prefix and key in _OPAQUE_TABLES):
            out.extend(leaf_paths(value, here))
        else:
            out.append(".".join(here))
    return out


def null_shadows(repo_cfg, global_cfg, defaults=None):
    """Paths where the repo layer holds an explicit `null` over a global value.

    `/crew:init` writes `templates/config.template.json`, which spells out
    EVERY key including the ones whose default is `null`. `merge_defaults`
    treats that null as a supplied value, so it beat the machine-global layer
    and the global file did nothing for any repo that had been initialised --
    which is every managed repo. Measured on this template: `memory.vaultPath`,
    `qa.codex.model`, `notify.chatId` and `secondOpinion.model` all resolved
    to `None` with a global value set.

    That is `_layer_supplies`' own rule, one case wider: an empty dict
    "mentions a key without deciding its value", and so does a null. The
    docstring there already argues it for `{}`; this is the same argument for
    `None`.

    Deliberately NARROW -- only where the global layer actually supplies
    something. A repo null with no global value underneath is left alone, so
    `context.reserveTokens: null` still means "off" rather than silently
    becoming the 100000 default. That case is real and documented in the
    README, and a blanket "null means unset" would have broken it.

    Not fixed inside `merge_defaults`: `crew_upgrade.upgrade_config` shares
    that function, and changing null semantics there would rewrite users'
    files on migration rather than only resolving them for a read.
    """
    if defaults is None:
        defaults = default_config()
    out = []
    for dotted in leaf_paths(default_global_config()):
        parts = tuple(dotted.split("."))
        # The repo must actually hold the key, and hold it as null. `_MISSING`
        # means the key is absent, which already inherits and needs no help.
        if (_dig(repo_cfg, parts) is not None
                or dotted in _PRODUCTION_MACHINE_PATHS + _VERIFY_TRUST_MACHINE_PATHS):
            # A machine-only key cannot shadow anything. Keep even
            # a repo null for the ignored-value diagnostic.
            continue
        # And the global must decide a real value there -- `_layer_supplies`
        # rather than a bare `_dig`, so a scalar-over-dict or an empty dict is
        # judged by the same rules the merge itself applies.
        if not _layer_supplies(global_cfg, parts, defaults):
            continue
        if _dig(global_cfg, parts) in (None, _MISSING):
            continue
        out.append(dotted)
    return out


def without_null_shadows(repo_cfg, global_cfg, defaults=None):
    """`repo_cfg` with every `null_shadows` leaf removed. Does not mutate.

    Both `resolve_config` and the `/crew:config` source column run this, so
    the value the run uses and the layer the report names cannot disagree --
    the failure this module already carries scar tissue for.
    """
    shadows = null_shadows(repo_cfg, global_cfg, defaults)
    if not shadows:
        return repo_cfg
    out = copy.deepcopy(repo_cfg)
    for dotted in shadows:
        parts = dotted.split(".")
        node = out
        for part in parts[:-1]:
            node = node.get(part) if isinstance(node, dict) else None
            if not isinstance(node, dict):
                break
        if isinstance(node, dict):
            node.pop(parts[-1], None)
    return out


def _prune(node, template, prefix=()):
    """`node` kept only where `template` has a matching key. Returns
    `(kept, ignored)`, `ignored` being the dotted paths that were dropped."""
    kept, ignored = {}, []
    for key, value in node.items():
        here = prefix + (key,)
        if not isinstance(template, dict) or key not in template:
            ignored.append(".".join(here))
            continue
        sub = template[key]
        if isinstance(sub, dict) and sub and isinstance(value, dict):
            inner, dropped = _prune(value, sub, here)
            kept[key] = inner
            ignored.extend(dropped)
        else:
            # A template LEAF -- including an empty dict such as `dev.roles`,
            # which is an open table whose keys crew does not enumerate. The
            # supplied subtree is kept verbatim. A scalar landing where the
            # defaults hold a block is kept too: `merge_defaults` discards it
            # and `_layer_supplies` already reports that correctly, so
            # dropping it here would only move the same no-op earlier and
            # report it as the wrong kind of mistake.
            kept[key] = value
    return kept, ignored


def filter_global(global_cfg):
    """The global layer, pruned to the keys a global file may actually set.

    Returns `(kept, ignored)`. This is the 2026-09-05 global/repo split, in
    code: **a repo-only key in the global file takes effect NOWHERE.** Before
    it, a global `tracker` or `graph.obsidian.dir` was inherited by every repo
    that did not override it, so setting a vault path once quietly gave every
    repository on the machine a board that did not describe it. That is a
    reasonable-looking mistake that failed silently, which is the worst
    combination available.

    The shape it prunes to is `default_global_config()` -- the same object
    `plan_global_write` refuses paths against, so the invariant holds in one
    sentence: **what the global file may WRITE is exactly what the global
    layer may SUPPLY.** Two rules, one definition.

    `ignored` is not decoration. `inspect_global` prints it, and
    `/crew:upgrade` and `/crew:config` read it out, because a key that
    silently does nothing is worse than one that is refused out loud.
    """
    kept, ignored = _prune(global_cfg, default_global_config())
    # L-0725: the twelve legacy `guards.<name>` keys are no longer template
    # keys, but an unmigrated machine file still holds them and they are READ
    # (as aliases for `guards.overrides.<name>`). Re-admit them, so a
    # narrowing the owner wrote is never pruned and reported as "does nothing".
    block = global_cfg.get("guards") if isinstance(global_cfg, dict) else None
    if isinstance(block, dict) and isinstance(kept.get("guards"), dict):
        for name in crew_state.ALL_GUARD_NAMES:
            if name in block:
                kept["guards"][name] = block[name]
                if f"guards.{name}" in ignored:
                    ignored.remove(f"guards.{name}")
    return kept, ignored


def is_global_path(dotted):
    """True when `dotted` is a path a global file may set.

    Agrees with `filter_global` by construction, including on the open tables:
    a path stops being checked once it reaches a template LEAF, so
    `dev.roles.developer.provider` is allowed because `dev.roles` is one.
    """
    node = default_global_config()
    for part in dotted.split("."):
        if not isinstance(node, dict):
            return True          # already under a leaf; the rest is its business
        if not node:
            return True          # an open table, e.g. `dev.roles`
        if part not in node:
            return False
        node = node[part]
    return True


def read_global_config(path=None):
    """The machine-global crew config, or `{}` when absent, malformed, or not
    a JSON object.

    `path` defaults to `GLOBAL_CONFIG_PATH`; pass it explicitly in a test
    rather than monkeypatching the module attribute mid-call, since
    `resolve_config` reads the attribute itself and a stale local reference
    would not see a patch applied after import.

    Never raises. `resolve_config` is reached from a SessionStart hook by way
    of `crew_state.collect`, and a broken global file must look exactly like
    no global file at all -- the same reasoning `crew_upgrade.
    _read_config_strict` documents for "absent" on the repo side. This read
    never backs up or rewrites a broken global file; the writers that do
    write it (`write_global_config`, `--rebuild --global`, `--restore`) each
    back it up first (`crew_backup`, T-0050). A reader for whom "broken" must
    not look like "absent" asks `layer_state`, or reads the file itself as
    `crew_autopilot._unreadable_machine_autopilot` does for the personal keys.
    """
    text = crew_state.read_text(GLOBAL_CONFIG_PATH if path is None else path)
    if text is None:
        return {}
    try:
        parsed = json.loads(text)
    except (ValueError, RecursionError) as exc:
        # RecursionError: a deeply nested file. "Never raises" covers it, so
        # `explain_config` reaches `crew_tiers`, which names the file unreadable.
        crew_state.record_config_error("machine-global config", exc)
        return {}
    return parsed if isinstance(parsed, dict) else {}


def provider_problems(cfg):
    """Provider problems in `cfg` as a list of strings. Never raises.

    The read-side counterpart to `validate_providers`. `resolve_config`
    promises never to raise -- a malformed config must not wedge the session
    hook -- so the read path reports and lets the caller decide how loud to
    be, while `plan_global_write` refuses outright.

    An empty list means clean. It is deliberately a list of the SAME messages
    the exception carries, so a user sees identical wording whether the
    problem was caught on the way in or noticed on the way out.

    Called from `model_report`, which is the actually-exercised read path --
    `/crew:model` and `commands/review.md` step 1 both run through it. A
    reporter with no caller is the same defect in a new coat: `resolve_role`
    now bars an illegitimate `qa` provider outright on its own, so this
    function's job is narrower than it was -- naming the config-level
    problem in one place, in `validate_providers`' own words, rather than
    leaving a reader to infer it from which rows came back BARRED.
    """
    try:
        validate_providers(cfg)
    except ProviderError as exc:
        return [str(exc)]
    return []


def resolve_config(root):
    """The effective config for the repo at `root` -- see the module
    docstring's "Global + repo config layering" section for the precedence
    rule.

    The global layer is PRUNED by `filter_global` before it is merged, so a
    repo-only key sitting in the machine-global file takes effect nowhere
    rather than being inherited by every repo that does not override it. What
    survives the prune is still only a DEFAULT: the repo layer overrides it as
    it always did.

    `schema` is exempted STRUCTURALLY, not by caller discipline: it always
    comes from the repo file's own raw value, present or absent, exactly as
    `crew_state.load_config` reports it -- global can never supply it, and
    neither can the built-in-defaults layer, which otherwise always carries
    `SCHEMA_CURRENT`. Reading `schema` from an earlier draft of this
    function's result meant a global config carrying `{"schema": 2}` would
    leak into an unmigrated v1 repo's resolved config and hide the fact that
    it needs `/crew:upgrade` -- correct only for as long as every caller
    remembered to read the repo file directly instead. This function now
    enforces it once, here, so no caller can get it wrong.

    Never raises: `crew_state.load_config` and `read_global_config` each
    already collapse "malformed" to "absent" on their own, so a broken file
    at either layer contributes nothing to the merge rather than failing the
    whole resolution.
    """
    repo_cfg = crew_state.load_config(root)
    global_cfg, _ = filter_global(read_global_config())
    # A repo null does not shadow a global value -- see `null_shadows`. The
    # /crew:init template spells out every nullable key, so without this the
    # machine-global layer was inert for every repo crew had ever set up.
    repo_cfg = without_null_shadows(repo_cfg, global_cfg)
    repo_cfg = _without_repo_tiers(_without_machine_only(repo_cfg))
    merged = crew_state.merge_defaults(default_config(), global_cfg)
    merged = crew_state.merge_defaults(merged, repo_cfg)
    # Keep the nullable template value when unset. A hand-edited repo must
    # never inject a wider operating mode into the generic merged view.
    if repo_cfg.get("mode") not in (None, "guided"):
        merged["mode"] = global_cfg.get("mode")
    if not isinstance(merged.get("relay"), dict):
        merged["relay"] = {}
    merged["relay"]["transport"] = _relay_transport(merged)
    if "schema" in repo_cfg:
        merged["schema"] = repo_cfg["schema"]
    else:
        merged.pop("schema", None)
    # T-0050: the personal keys do not resolve by precedence. Each is
    # recomputed from the two raw layers by `effective_personal`.
    for dotted in PERSONAL_PATHS:
        parts = dotted.split(".")
        block = merged.get(parts[0])
        if isinstance(block, dict) and len(parts) == 2:
            block[parts[1]] = copy.deepcopy(
                _personal_row(repo_cfg, global_cfg, dotted)["effective"])
    return merged


def _personal_row(repo_cfg, global_cfg, dotted):
    """`{"path", "effective", "repo", "global", "heldDownBy"}` for one personal
    key from two already-read layers (the repo after `without_null_shadows`,
    the global after `filter_global`). An absent value and a `null` are both
    None: silent."""
    parts = tuple(dotted.split("."))
    repo_value = _dig(repo_cfg, parts)
    global_value = _dig(global_cfg, parts)
    repo_value = None if repo_value is _MISSING else repo_value
    global_value = None if global_value is _MISSING else global_value
    default = _dig(_default_template(), parts)
    effective, held = crew_state.effective_personal(
        dotted, repo_value, global_value,
        None if default is _MISSING else default)
    return {"path": dotted, "effective": effective, "repo": repo_value,
            "global": global_value, "heldDownBy": held}


def resolve_personal(root, dotted, path=None):
    """The value in force at the personal key `dotted` for the repo at `root`,
    and where it came from: `{"path", "effective", "repo", "global",
    "heldDownBy"}`, the shape `resolve_ratcheted` returns. `repo` and
    `global` are the raw layer values (None when silent). `heldDownBy` names
    the layer whose stricter value beat the other's wider one. Raises
    KeyError for a key with no `PERSONAL_KEYS` row."""
    if dotted not in crew_state.PERSONAL_KEYS:
        raise KeyError(f"{dotted} is not a personal key")
    global_cfg, _ = filter_global(read_global_config(path))
    repo_cfg = without_null_shadows(crew_state.load_config(root), global_cfg)
    return _personal_row(repo_cfg, global_cfg, dotted)


def resolve_ratcheted(root, dotted, path=None):
    """The value in force at `dotted` for the repo at `root`, and its source.

    Returns `{"path", "effective", "repo", "global", "heldDownBy"}`.

    The one resolver for every ratcheted key -- `install.policy` and all four
    `guards.*`. There was one of these per key, and a second copy is how the
    two come to disagree: CLAUDE.md's lesson is that one mechanism can be wrong
    while two can disagree, and then only one of them gets fixed.

    **Deliberately NOT routed through `resolve_config`.** Every other key in
    crew resolves by precedence -- the repo answers and the global layer answers
    only where the repo is silent -- and that rule is wrong here, in the one
    direction that costs something. A repo config travels inside a clone written
    by someone else; the global file is this machine's owner. Under precedence a
    cloned repo carrying `install.policy: auto`, or `guards.forcePush: allow`,
    would override a machine owner who chose `manual` or `block` -- a repo
    author granting themselves the right to run commands, or to destroy history
    on a remote, on a stranger's machine.

    So the two layers are read raw and combined by
    `crew_state.effective_ratcheted`, which takes the LOWER rank. Neither layer
    can widen what the other allows.

    `heldDownBy` names the layer that is doing the narrowing, or None when both
    agree. It exists because of the rule `default_global_config` states for the
    keys it refuses: a value that quietly does nothing is worse than one refused
    out loud. A user who sets `auto` in a repo and sees crew keep asking needs to
    be told that their machine-global `manual` is why -- otherwise the key looks
    broken and the next step is to go looking for the bug.

    Raises `KeyError` for a key that does not ratchet, from
    `crew_state.effective_ratcheted`. Falling back to precedence would be the
    ratchet silently not happening, which is the failure it exists to prevent.
    """
    _tiers, normalise, rank = crew_state.ratchet_spec(dotted) or (
        None, None, None)
    parts = dotted.split(".")
    guard = parts[1] if (len(parts) == 2 and parts[0] == "guards"
                         and parts[1] in crew_state.ALL_GUARD_NAMES) else None
    unmigrated, conflicts = [], []
    if guard is not None:
        # L-0725: a guard's per-layer value is its profile, override and any
        # legacy key together (`crew_state.layer_guard_state`). The machine
        # file is read raw, not through `filter_global`, because the pruning
        # shape no longer lists the twelve legacy names and an unmigrated
        # machine layer must keep its narrowing, never be dropped.
        repo_state = crew_state.layer_guard_state(
            crew_state.load_config(root), guard)
        global_state = crew_state.layer_guard_state(
            read_global_config(path), guard)
        repo_value, global_value = repo_state["value"], global_state["value"]
        for layer, state in (("repo", repo_state), ("global", global_state)):
            if state["legacy"]:
                unmigrated.append(layer)
            if state["conflict"]:
                conflicts.append(layer)
    else:
        repo_value = _dig(crew_state.load_config(root), parts)
        global_cfg, _ = filter_global(read_global_config(path))
        global_value = _dig(global_cfg, parts)
        repo_value = None if repo_value is _MISSING else repo_value
        global_value = None if global_value is _MISSING else global_value

    effective = crew_state.effective_ratcheted(dotted, repo_value, global_value)

    held = None
    if rank(repo_value) > rank(effective):
        held = "global"
    elif rank(global_value) > rank(effective):
        held = "repo"
    row = {
        "path": dotted,
        "effective": effective,
        "repo": normalise(repo_value),
        "global": normalise(global_value),
        "heldDownBy": held,
    }
    if guard is not None:
        row["unmigrated"] = unmigrated
        row["conflicts"] = conflicts
    return row


def resolve_install_policy(root, path=None):
    """`resolve_ratcheted` for `install.policy`. Kept as its own name.

    A thin wrapper on purpose -- see `crew_state.effective_install_policy` for
    the same decision one layer down. The `"path"` key is dropped so the shape
    this function has always returned is byte-identical to what its callers and
    its tests already read.
    """
    row = resolve_ratcheted(root, "install.policy", path)
    return {key: value for key, value in row.items() if key != "path"}


def install_plan_for(root, name, path=None):
    """`crew_state.install_plan` for `name`, under the policy in force here.

    This is the function crew actually calls when a skill it routes to is not
    installed. It is the only place the two halves meet, and neither half can be
    skipped: the policy comes from `resolve_install_policy` (so a repo cannot
    widen it) and the command comes from `crew_state.INSTALLABLE` (so no config
    value can name one).
    """
    resolved = resolve_install_policy(root, path)
    plan = crew_state.install_plan(name, resolved["effective"])
    plan["heldDownBy"] = resolved["heldDownBy"]
    plan["repoPolicy"] = resolved["repo"]
    plan["globalPolicy"] = resolved["global"]
    return plan


def layer_state(path, cloud=False, environments=False):
    """One config FILE, classified as `"absent"`, `"ok"` or `"corrupt"` --
    the one rule every caller that needs to distinguish "nobody set this"
    from "something here is unreadable" derives from, for EITHER config
    layer (the repo's `.crew/config.json`, or the machine-global file at
    `GLOBAL_CONFIG_PATH`).

    Deliberately NOT the same collapse `crew_state.load_config` /
    `read_global_config` make for every ratcheted key's ordinary read path
    -- `{}` for "absent, malformed, or not a dict" is right there, because
    those keys have always failed OPEN on a bad config file (see
    `read_global_config`'s own docstring, "a broken global file must look
    exactly like no global file at all"). `guards.roleWrites` cannot
    inherit that collapse: unlike those keys, it can BLOCK a tool call, and
    an armed role-write guard going silently permissive because the file
    that armed it got corrupted is CLAUDE.md's own named recurring bug --
    "the unknown collapsing into the safe-looking value" -- happening to
    the one guard in this file that can least afford it.

    Reported in three rounds, 2026-09-19, and this function is the single
    rule that now answers all of them instead of one bespoke check per
    round: (1) with no global override, replacing a repo's
    `guards.roleWrites: block` config with invalid JSON, or with
    `{"guards": 42}`, made the effective policy resolve as if the key had
    never been set; (2) a `.crew/config.json` that is a DIRECTORY (so it
    cannot even be opened) read the same as "absent" through the first
    fix's `text is None` check, because that check could not tell "no such
    file" from "a file that exists but cannot be read at all" apart; (3)
    `{"guards": null}` -- an EXPLICIT JSON null, not a missing key --
    reads as `parsed.get("guards") is None` exactly like a config that
    never mentioned `guards` at all, so the first fix's `guards is not
    None` test let a corrupt, explicit `null` through as if it were a
    clean, unset key.

    Classification, in order:
      * `"absent"` -- nothing at `path` at all (`read_text` returns `None`
        AND the path does not exist on disk in any form). Every repo or
        machine that has never set `guards.roleWrites` is here, and
        CLAUDE.md's new-hook rule requires that to stay permissive.
      * `"corrupt"` -- `path` exists in SOME form but is not the shape this
        key needs to trust: unreadable at all (a directory, a permissions
        error -- `read_text` returns `None` but the path DOES exist);
        readable but not valid JSON; valid JSON but not an object; or an
        object whose `guards` key IS PRESENT (`"guards" in parsed`, not
        `parsed.get("guards") is not None` -- the distinction that closes
        the explicit-`null` gap) and is not itself an object.
      * `"ok"` -- everything else: absent `guards` key, or a `guards`
        object (whatever VALUE `roleWrites` holds inside it -- a malformed
        VALUE there is `crew_guards.normalise_role_writes`'s job, not
        this function's; duplicating it here would be two mechanisms for
        one rule).

    `cloud=True` -- the cloud guard's read, and only its -- also classifies
    a present `cloud` block that `cloud_block_problem` rejects as
    `"corrupt"`. Off by default so a malformed `cloud` block cannot arm
    `roleWrites`, which never reads it. `environments=True` does the same
    for a present `environments` block `environments_block_problem` rejects.

    Never touches `load_config`, `read_global_config`, `resolve_ratcheted`
    or any of the other eight ratcheted keys, which keep their existing
    fail-open behaviour on a bad file exactly as before -- this is a
    second, narrower read of the SAME file, not a change to the shared one.
    """
    text = crew_state.read_text(path)
    if text is None:
        if os.path.lexists(path):
            # Present in some form (a directory, a permissions error, an
            # embedded NUL Python rejects before touching disk, or a
            # DANGLING symlink -- see below) but `read_text` could not
            # read it as text at all -- "corrupt", not "absent".
            #
            # `os.path.lexists`, not `os.path.exists() or os.path.isdir()`
            # (the first draft of this fix): `exists` FOLLOWS a symlink to
            # check the TARGET, so a symlink at the config path whose
            # target has been moved or deleted -- a config the operator
            # once pointed somewhere, now pointing nowhere -- reports
            # `exists() == False` and `isdir() == False`, both of which
            # this check already asked, and both answered "absent". A
            # dangling link is not absent: something IS configured at
            # this path, and it cannot be read, which is exactly what
            # "corrupt" means. `lexists` checks the link itself, not what
            # it points at, so it is true for a dangling link the same as
            # for a real file or directory -- one check replaces both of
            # the first draft's. Reported and fixed 2026-09-19.
            return "corrupt"
        return "absent"
    try:
        parsed = json.loads(text)
    except ValueError:
        return "corrupt"
    if not isinstance(parsed, dict):
        return "corrupt"
    if "guards" in parsed and not isinstance(parsed["guards"], dict):
        return "corrupt"
    if cloud and "cloud" in parsed and cloud_block_problem(parsed["cloud"]):
        return "corrupt"
    if environments and "environments" in parsed \
            and environments_block_problem(parsed["environments"]):
        return "corrupt"
    return "ok"


def cloud_block_problem(block):
    """Why a PRESENT `cloud` block cannot be read as identity pins, or `""`.

    The one rule for "is this a `cloud` block", shared by `layer_state(...,
    cloud=True)` and `cloud_guard.cloud_pins`. `"cloud": null`, a string, or
    any of the three keys holding something other than a list of non-blank
    strings is a malformed block -- never "nothing pinned", which would let a
    read-only command through in the one repo whose owner tried to pin it.
    """
    if not isinstance(block, dict):
        return "`cloud` is not an object"
    for key in crew_state.CLOUD_DEFAULTS:
        value = block.get(key, [])
        if not isinstance(value, list) or not all(
                isinstance(v, str) and v.strip() for v in value):
            return f"`cloud.{key}` is not a list of glob strings"
    return ""


def _unattended_target_problem(where, entry, need_named):
    """Why one `{profile, identity, region}` entry cannot be read, or `""`."""
    if not isinstance(entry, dict):
        return f"`{where}` is not an object"
    for key in ("profile", "identity", "region"):
        value = entry.get(key)
        if value is None:
            if need_named and key in ("profile", "identity"):
                return f"`{where}.{key}` must be named"
            continue
        if not isinstance(value, str) or not value.strip():
            return f"`{where}.{key}` is not a non-blank string"
    ident = entry.get("identity")
    if isinstance(ident, str) and not ident.endswith("/"):
        return (f"`{where}.identity` must end in `/` (an assumed-role ARN "
                "prefix exactly as STS prints it)")
    # One named role, never a whole account: `.../assumed-role/` alone would
    # let any role's session through.
    if isinstance(ident, str) and not _ROLE_PREFIX.fullmatch(ident):
        return (f"`{where}.identity` must name one role: "
                "`arn:<partition>:sts::<account>:assumed-role/<role name>/`")
    return ""


_ROLE_PREFIX = re.compile(r"arn:[a-z-]+:sts::[0-9]{12}:assumed-role/[^/\s]+/")


def unattended_cloud_block_problem(block):
    """Why a PRESENT machine-layer `unattendedCloud` block cannot be read, or `""`.

    T-0044. A malformed block is never "nothing named, so use the ambient
    credentials" -- `crew_unattended.py` refuses the launch on any problem
    named here. A provider other than `aws` is the provider seam: named, and
    refused as not implemented.
    """
    if not isinstance(block, dict):
        return "`unattendedCloud` is not an object"
    for provider in block:
        if provider not in crew_state.UNATTENDED_CLOUD_PROVIDERS:
            return (f"`unattendedCloud.{provider}`: provider not implemented "
                    "(only `aws` is)")
    aws = block.get("aws", {})
    if not isinstance(aws, dict):
        return "`unattendedCloud.aws` is not an object"
    for key in aws:
        if key not in ("readOnly", "nonProd"):
            return f"`unattendedCloud.aws.{key}` is not a known key"
    problem = _unattended_target_problem(
        "unattendedCloud.aws.readOnly", aws.get("readOnly", {}), False)
    if problem:
        return problem
    non_prod = aws.get("nonProd", {})
    if not isinstance(non_prod, dict):
        return "`unattendedCloud.aws.nonProd` is not a map of environment names"
    for name, entry in non_prod.items():
        problem = _unattended_target_problem(
            f"unattendedCloud.aws.nonProd.{name}", entry, True)
        if problem:
            return problem
    return ""


def environments_block_problem(block):
    """Why a PRESENT `environments` block cannot be read, or `""`.

    `cloud_block_problem`'s rule for T-0005's block: `nonProd` must be a list
    of non-blank glob strings and `prodUnattended`, when present, a JSON bool.
    A malformed block is never "nothing is nonProd" -- `cloud_guard` reads
    it as "no environment can be classified", which nothing allows
    unattended.

    T-0009's `workflows`, when present, must be an object mapping a non-blank
    workflow glob to either `input:<name>` (a GitHub input name: a letter or
    `_`, then letters, digits, `_` or `-`) or a non-blank fixed environment
    name. A malformed map is never "no workflow listed": `cloud_guard` reads
    every dispatch as an unknown environment while it stands.
    """
    if not isinstance(block, dict):
        return "`environments` is not an object"
    value = block.get("nonProd", [])
    if not isinstance(value, list) or not all(
            isinstance(v, str) and v.strip() for v in value):
        return "`environments.nonProd` is not a list of glob strings"
    if "prodUnattended" in block \
            and not isinstance(block["prodUnattended"], bool):
        return "`environments.prodUnattended` is not true or false"
    if "preProduction" in block:
        pre_problem = crew_preprod.problem(block["preProduction"])
        if pre_problem:
            return pre_problem
    workflows = block.get("workflows", {})
    if not isinstance(workflows, dict):
        return "`environments.workflows` is not an object"
    for key, source in workflows.items():
        if not key.strip():
            return "`environments.workflows` has a blank workflow key"
        if not isinstance(source, str) or not source.strip():
            return (f"`environments.workflows[{key!r}]` is not `input:<name>` "
                    "or an environment name")
        if source.startswith("input:") \
                and not _WORKFLOW_INPUT_RE.match(source[len("input:"):]):
            return (f"`environments.workflows[{key!r}]` names no input "
                    "(`input:<name>`)")
    return ""


def global_environments_problem(path=None):
    """Why the machine-global layer's `environments` block cannot be read, or
    `""` when it is absent or reads. `cloud_guard.environments_config` joins
    it to the repo layer's problem (T-0009 review round 3): the global layer
    answers `environments.prodUnattended`, and a malformed one is "could not
    tell" -- never the block's absence, which is what `read_global_config`'s
    collapse would make it. An unreadable file is `resolve_mode`'s already."""
    path = GLOBAL_CONFIG_PATH if path is None else path
    if layer_state(path, environments=True) != "corrupt":
        return ""
    parsed = read_global_config(path)
    detail = environments_block_problem(parsed["environments"]) \
        if "environments" in parsed else "the file cannot be read"
    return f"the machine-global config: {detail}"


# A GitHub `workflow_dispatch` input name, as `input:<name>` spells it.
_WORKFLOW_INPUT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*$")


def environments_findings(root):
    """What `--check` says about the repo's `environments` block. Warnings.

    `.crew/verify.json` stays `promote-gate.sh`'s list of environments and
    `environments.nonProd` the cloud guard's, so the two can disagree: a
    `nonProd` glob that covers an environment promote-gate makes a human
    approve is a contradiction worth a line, not a refusal -- neither file
    is wrong on its own.
    """
    cfg = crew_state.load_config(root)
    block = cfg.get("environments") if isinstance(cfg, dict) else None
    if block is None:
        return []
    problem = environments_block_problem(block)
    if problem:
        return [problem + "; the cloud guard reads every environment as "
                "unknown until it is fixed"]
    globs = [g.strip() for g in block.get("nonProd", [])]
    text = crew_state.read_text(os.path.join(root, ".crew", "verify.json"))
    try:
        envs = json.loads(text).get("environments", {}) if text else {}
    except (ValueError, AttributeError):
        envs = {}
    out = []
    for name, env_cfg in envs.items() if isinstance(envs, dict) else ():
        if not isinstance(env_cfg, dict) or not env_cfg.get("requireHuman"):
            continue
        hits = [g for g in globs
                if fnmatch.fnmatch(str(name).lower(), g.lower())]
        if hits:
            out.append(f"environments.nonProd `{hits[0]}` classifies "
                       f"`{name}` as nonProd, but .crew/verify.json gives it "
                       "requireHuman: true -- the cloud guard would let "
                       "terraform write to it unattended")
    return out


def resolve_guard(root, name, path=None):
    """`resolve_ratcheted` for one guard. `name` is a bare key, e.g. `forcePush`.

    Raises `KeyError` for a name that is not a guard, from
    `crew_state.effective_ratcheted`. Fail-closed is the CALLER's job and the
    CLI does it -- a raise here is a programming error, and swallowing it into
    `block` would hide a typo'd guard name forever behind a policy that looks
    deliberate.
    """
    return resolve_ratcheted(root, f"guards.{name}", path)


# Which branch a force push is aimed at, for the line `ask` and `allow` print
# before acting. The design note left this open and recommended honouring the
# configured value everywhere -- so `allow` really does allow `main` -- with
# the compensating requirement that the target is NAMED. That is this.
#
# `unknown` is its own answer and never collapses into a branch name. A refspec
# crew cannot parse is exactly the case where a reader most needs to be told
# that crew could not tell, and substituting a plausible-looking `main` is the
# "unknown wearing the label of a check that happened" failure this repo keeps
# rediscovering.
_PUSH_ARGS_RE = re.compile(r"\bgit\s+(?:-\S+\s+(?:[^-]\S*\s+)?)*push\b"
                           r"((?:[^;&|]|&[0-9])*)")


def push_target(command):
    """The branch a `git push` in `command` is aimed at, or `"unknown"`.

    Deliberately crude and deliberately honest. It reads the LAST non-flag
    token of the push, drops a leading `+` (a force refspec) and everything
    before a `:` (`local:remote` -- the remote side is the one being written),
    and answers `unknown` when there is no such token, which is the extremely
    common `git push --force` with the branch taken from the upstream config.
    """
    match = _PUSH_ARGS_RE.search(command)
    if match is None:
        return "unknown"
    tokens = [t for t in match.group(1).split() if not t.startswith("-")]
    # tokens[0] is the remote (`origin`); anything after it is a refspec.
    if len(tokens) < 2:
        return "unknown"
    ref = tokens[-1].lstrip("+")
    if ":" in ref:
        ref = ref.split(":", 1)[1]
    return ref or "unknown"


def guard_marker(root, name, command):
    """The one-shot approval marker path for THIS guard and THIS command.

    Keyed on a digest of the command, not on the guard alone, and that is the
    whole design. A PreToolUse hook has no interactive stdin, so "stop for a
    yes at that moment" can only be expressed as a file; a marker naming only
    the guard would be a standing grant -- approve one force push and every
    later one runs unasked, which is `allow` wearing `ask`'s label.

    Same shape and same directory as `promote-gate.sh:154`'s
    `.crew/.approved-<env>-<sha>`, because it is the same problem and the repo
    should not grow a second scheme for it.
    """
    digest = hashlib.sha256(command.encode("utf-8", "replace")).hexdigest()[:16]
    return os.path.join(
        root, ".crew", f"{crew_state.GUARD_APPROVAL_PREFIX}{name}-{digest}")


def _approval_age(marker):
    """Seconds since `marker` was created, or None when there is no approval.

    None covers absent, unreadable and every other OSError, because an approval
    crew cannot read is not an approval: this is the fail-closed direction, and
    the caller turns None back into `ask`.
    """
    try:
        return time.time() - os.path.getmtime(marker)
    except OSError:
        return None


def _approval_is_live(marker):
    """True when `marker` is an approval from THIS moment, not from some day.

    `abs()` is deliberate. A marker dated in the future is not a fresher
    approval; it is a clock that disagrees or a timestamp somebody set by hand,
    and either way crew cannot say when the yes was given. An approval that
    cannot be dated is not one, so it expires the same as a stale one.
    """
    age = _approval_age(marker)
    return age is not None and abs(age) <= crew_state.GUARD_APPROVAL_TTL


def _log_guard(root, row):
    """Append one tab-separated row to `.crew/guard.log`. Best effort.

    Never raises: a hook that dies because it could not write its own audit
    line would turn a logging failure into a blocked command, which is a worse
    outcome than a missing row. The caller has already printed to stderr.

    `.crew/` IS NEVER CREATED HERE, whatever the decision was. This is the
    line that used to call `os.makedirs` on it, and that is not a logging
    detail: the next SessionStart resolves its root from bare `.crew/`
    presence -- the "No candidate has a *readable* config" loop in
    `crew_platform.main` -- and `heal_config` then writes a full default
    `config.json` into it. So ONE allowed `ssh` in a plain repo adopted that
    repo into crew, and the opt-in promise `heal_config` states in capitals
    ("a directory with no `.crew/` is not a crew repository and must not be
    colonized") was gone before it was ever consulted.

    The caller used to skip only REFUSALS in a repo with no `.crew/`, which is
    the half that never fires: a refusal is rare, and an ordinary allowed
    command -- every `ssh` and every `psql` reaches the production guards -- is
    the one each session runs. The rule lives here now, at the creation site,
    and covers every decision: write into a `.crew/` that exists, never make
    one. An unmanaged repo loses the row, which is the cheaper loss of the two.
    """
    try:
        path = os.path.join(root, crew_state.GUARD_LOG_PATH)
        if not os.path.isdir(os.path.dirname(path)):
            return
        with open(path, "a", encoding="utf-8") as handle:
            handle.write("\t".join(row) + "\n")
    except OSError:
        pass


# Which `production` key each production guard reads. One mapping, because
# two copies of it is how a guard comes to read the other guard's key.
PROD_DECL_KEYS = {"prodDatabase": "databases", "prodServer": "hosts"}

# The five states a `production.<key>` declaration can be in. Four of them
# used to be one value -- `[]` -- and that collapse is what
# `production_declaration` exists to undo. Spelled as constants rather than
# bare strings so a caller comparing against a typo fails at the name.
PROD_DECL_DECLARED = "declared"      # a list with at least one usable glob
PROD_DECL_ABSENT = "absent"          # nobody said what production is
PROD_DECL_EMPTY = "empty"            # the empty set, declared on purpose
PROD_DECL_MALFORMED = "malformed"    # something is there and is not globs
PROD_DECL_UNREADABLE = "unreadable"  # the file is there and crew cannot read it

ProductionDeclaration = collections.namedtuple(
    "ProductionDeclaration", ("state", "patterns", "detail"))


def production_declaration(root, name):
    """WHAT this repo declared as production for one guard, in FIVE states.

    Returns `ProductionDeclaration(state, patterns, detail)`. `state` is one of
    the `PROD_DECL_*` constants above, `patterns` holds every usable glob found
    (so a malformed list carrying three good entries and one integer still
    matches its three), and `detail` is a phrase naming what could not be read,
    for the refusal message. `detail` is "" for the three states that are not a
    failure to read.

    Only `absent` and `empty` mean "no production target was declared".
    `malformed` and `unreadable` mean crew DOES NOT KNOW what this repo's
    production is -- and until this function existed all four answered `[]`,
    which `crew_guards.prod_decision` reads as "nothing declared, so nothing
    matches, so allow". `"hosts": "prod-web-*"` -- a string where a list
    belongs, the single most likely way to write this key wrong -- therefore
    disabled the host restriction completely, at every level including
    `prodServer: none`, while the config still read as though production had
    been declared. That is this repo's named bug class: an unknown collapsing
    into the safe-looking value, in the guard whose whole job is to refuse.

    The read is deliberately NOT `crew_state.load_config`, and not
    `crew_common.read_text` either. `load_config` returns `{}` for absent, for
    unparseable and for not-an-object alike; `read_text` returns None for both
    absent and unreadable, because it catches `OSError` wholesale. Building on
    either one would reimplement the collapse one layer down. Hence the open
    right here, with `FileNotFoundError` split from every other `OSError`.

    REPO LAYER ONLY, which is enforced by never reading the global layer at
    all rather than by a rule in prose: a `production` block in a
    machine-global file must reach no repo. `filter_global` already prunes it
    and reports it; this is what makes that report true.
    """
    key = PROD_DECL_KEYS[name]
    path = crew_common.repo_config_file(root, "config.json")
    try:
        with open(path, encoding="utf-8-sig", errors="replace") as handle:
            raw = handle.read()
    except (FileNotFoundError, NotADirectoryError):
        # Absent, and `NotADirectoryError` belongs here rather than below
        # because it is `.crew` ITSELF not being a directory -- a plain file
        # named `.crew`, which is not a crew repo at all: `crew_platform.main`
        # resolves a root by looking for a `.crew/` DIRECTORY, so no config can
        # exist under that name and none ever did. Treating it as unreadable
        # would block every `ssh` in a repo that never opted in, which is the
        # false refusal `test_unmanaged_repo_is_left_untouched.py` exists to
        # prevent.
        #
        # Both names, because the two platforms raise DIFFERENT ones for the
        # same tree and only one of them was caught. Measured on this exact
        # fixture (`.crew` written as a file, then `open(".crew/config.json")`):
        # POSIX raises `NotADirectoryError`, Windows raises `FileNotFoundError`
        # -- so the guard allowed on Windows and blocked on Linux for one repo
        # state, and the local run was green while CI was red. A guard whose
        # answer depends on the OS has no answer.
        return ProductionDeclaration(PROD_DECL_ABSENT, [], "")
    except (OSError, ValueError) as exc:
        # Everything that is not "it is not there": a directory in place of the
        # config FILE (`PermissionError` on Windows, `IsADirectoryError` on
        # POSIX -- so the split is on the two names above, never on a subclass
        # of this side), a permissions denial, an unreadable mount.
        # `ValueError` covers a path python rejects before touching the disk
        # (an embedded NUL).
        return ProductionDeclaration(
            PROD_DECL_UNREADABLE, [],
            f"`.crew/config.json` exists and could not be read "
            f"({type(exc).__name__})")
    try:
        cfg = json.loads(raw)
    except ValueError as exc:
        return ProductionDeclaration(
            PROD_DECL_MALFORMED, [],
            f"`.crew/config.json` does not parse as JSON ({exc})")
    if not isinstance(cfg, dict):
        return ProductionDeclaration(
            PROD_DECL_MALFORMED, [],
            f"`.crew/config.json` holds a JSON {type(cfg).__name__}, not an "
            f"object")
    if "production" not in cfg:
        return ProductionDeclaration(PROD_DECL_ABSENT, [], "")
    block = cfg["production"]
    if not isinstance(block, dict):
        return ProductionDeclaration(
            PROD_DECL_MALFORMED, [],
            f"`production` is a {type(block).__name__}, not an object")
    if key not in block:
        return ProductionDeclaration(PROD_DECL_ABSENT, [], "")
    declared = block[key]
    if not isinstance(declared, list):
        return ProductionDeclaration(
            PROD_DECL_MALFORMED, [],
            f"`production.{key}` is a {type(declared).__name__}, not a list "
            f"of glob strings")
    patterns = [p for p in declared if isinstance(p, str) and p.strip()]
    if len(patterns) != len(declared):
        # A list that is PARTLY globs. The entries crew could read are kept
        # and still match, and the state is still `malformed`, because the
        # entries it could not read are each a production target that may or
        # may not be there -- exactly the thing a `block` level is about.
        return ProductionDeclaration(
            PROD_DECL_MALFORMED, patterns,
            f"{len(declared) - len(patterns)} of the {len(declared)} entries "
            f"in `production.{key}` are not glob strings")
    if not patterns:
        return ProductionDeclaration(PROD_DECL_EMPTY, [], "")
    return ProductionDeclaration(PROD_DECL_DECLARED, patterns, "")


def production_patterns(root, name):
    """The `production.*` globs for one production guard, REPO LAYER ONLY.

    The globs alone, for a caller that only needs to match against them.
    Anything DECIDING whether to refuse must use `production_declaration`
    instead: `[]` here is the answer for four different states, and three of
    them are not "nothing was declared".
    """
    return production_declaration(root, name).patterns


def _prod_undeclarable(name, policy, command, declared):
    """The production decision when crew CANNOT READ what production is.

    Returns the same `(decision, reason, target, access)` tuple
    `crew_guards.prod_decision` does, and exists because that function cannot
    be asked this question: it takes a pattern LIST, and the honest input here
    is "the list is unknown", which no list can spell. `[]` least of all --
    `[]` spells "the empty set was declared", which is a statement the repo
    made, and the collapse of the two is the defect.

    The LEVEL still decides, because at two of the three levels nothing turns
    on the unknown:

      full  every access to every declared target is permitted, so a target
            crew failed to read would have been allowed had it read it.
      read  a command crew can classify as read-only is permitted whether or
            not it matches a declared target, so again the answer is the same
            either way.

    Everything else blocks -- `none`, and `read` against anything not
    classified read-only -- and the refusal carries a NON-EMPTY `target`. That
    is load-bearing, not cosmetic. `guard.sh`'s `prod_guarded` and
    `guard.ps1`'s `Invoke-ProdGuard` both return silently when the target field
    is empty, correctly, because an empty target means no declared pattern
    matched; a `block` with an empty target is therefore a refusal both shells
    would swallow on their way to exit 0. "Could not tell" has to be its own
    value in the target field too, or the decision dies between this resolver
    and the hook that enforces it.

    The two ALLOW branches keep the target EMPTY on purpose, and that asymmetry
    is deliberate. An empty target is what keeps an ordinary `ssh` silent, and
    in `guard.sh` a non-empty one also sets `PROD_HIT=1`, which suppresses the
    crude "`prod` as an argument" fallback further down the same script.
    Filling it on an allow would remove that fallback in exactly the repo whose
    config crew could not read. Both allow branches still carry the unread
    declaration in `reason`, and every caller gets it in the row's
    `declaration` key, so the state survives into every value derived from it
    without weakening a check that still works.
    """
    level = crew_state.normalise_prod_level(policy)
    access = crew_state.classify_access(command)
    unread = f"crew could not read what production is: {declared.detail}"
    if level == "full":
        return ("allow",
                f"guards level is `full`, {access} access -- and {unread}",
                "", access)
    if level == "read" and access == "read":
        return ("allow",
                f"classified read-only, permitted by `read` -- and {unread}",
                "", access)
    return ("block",
            f"`{level}` cannot be applied because {unread}. Crew cannot tell "
            f"whether this command reaches production, and a check that could "
            f"not run is not a check that passed. Fix `.crew/config.json`.",
            f"<unread production.{PROD_DECL_KEYS[name]}>", access)


def _guard_row(name, policy, decision, reason, marker, target, resolved):
    """The dict every guard decision returns, built in ONE place.

    One constructor because two of them drifting is how a caller comes to read
    a key that one branch sets and the other does not, and the two branches
    here are exactly the shape that invites it.
    """
    return {
        "guard": name,
        "policy": policy,
        "decision": decision,
        "reason": reason,
        "marker": marker,
        "target": target,
        "heldDownBy": resolved["heldDownBy"],
        "repo": resolved["repo"],
        "global": resolved["global"],
    }


def _maybe_log(root, record, decision, name, policy, target, command,
               record_command=False):
    """Append the decision row. Every decision, allow and refusal alike.

    The sixth field is `-` unless `record_command` is set (`--record-command`
    on the CLI). The row says what the guard decided about which rule and
    target; the command line itself is persisted only when the operator asks
    for it, because a command can carry anything typed inline and
    `.crew/guard.log` is an ordinary file in the project tree. `-` is what
    `env_guard._log` writes in the same slot, so the row keeps six fields and
    every reader of the log sees one shape.

    The "unless it is a refusal in a repo with no `.crew/`" rule that used to
    live here was half a fail-safe, and the wrong half: it read as "do not
    colonize a plain repo" while applying only to the decision that almost
    never happens there. `_log_guard` now enforces that rule for every
    decision, at the line that actually created the directory. See its
    docstring -- the reasoning belongs beside the `makedirs` it removed, not
    beside the caller that used to guess when to skip it.
    """
    if not record:
        return
    # Tabs and newlines in a command would forge a row. Same normalisation
    # `crew_incident_log` (`_common.sh:104`) applies, and for the same reason.
    # It runs only on the opt-in; the default field is the literal `-`.
    flat = "-"
    if record_command and command:
        flat = command
        for char in ("\t", "\r", "\n"):
            flat = flat.replace(char, " ")
    _log_guard(root, (str(int(time.time())), name, policy, decision,
                      target or "-", flat))


def _preproduction_cover(root, command, patterns):
    """`(names, reasons, first covered target)` when `environments.preProduction`
    (repo layer, readable) covers EVERY declared production target `command`
    names, else None. An unreadable or malformed block covers nothing."""
    path = crew_common.repo_config_file(root, "config.json")
    try:
        with open(path, encoding="utf-8-sig", errors="replace") as handle:
            block = json.loads(handle.read()).get("environments", {})
        block = block.get("preProduction", {}) if isinstance(block, dict) else {}
    except (OSError, ValueError, AttributeError):
        return None
    table = crew_preprod.entries(block)
    matched = crew_preprod.matched_targets(
        crew_state.production_targets(command), patterns)
    covered = crew_preprod.covers(matched, table)
    return None if covered is None else (covered[0], covered[1], matched[0])


def guard_decision(root, name, command, path=None, record=False,
                   record_command=False):
    """What crew's command guard must do about `command` under `guards.<name>`.

    Returns `{"guard", "policy", "decision", "reason", "marker", "target",
    "heldDownBy", "repo", "global", "access", "declaration"}` where `decision`
    is one of:

        "block"   refuse, exactly as the guard did before these keys existed
        "ask"     refuse, print the exact command, and name the marker that
                  approves THAT command and only that command, for the next
                  `GUARD_APPROVAL_TTL` seconds
        "allow"   let it through

    `policy` is the configured value and `decision` is what to DO, and they are
    separate keys because they differ in the case the whole `ask` design turns
    on: policy `ask` with a live marker present is decision `allow`. A
    caller that read one field would either re-ask forever or never ask at all.

    The marker is read through `_approval_is_live`, never with a bare
    `os.path.exists`. `.crew/` is gitignored and nothing prunes it, so an
    approval with no time bound is a standing per-command `allow` that outlives
    the session, the task and the person who gave it -- `ask` in the config and
    `allow` on disk, which is the label-without-the-behaviour failure the whole
    block exists to avoid.

    **Under `allow` nothing is silent.** `record=True` appends a row to
    `.crew/guard.log` for every decision, not only the permissive ones -- the
    log is then the record of what the guard did, rather than a record of the
    half somebody thought worth keeping. The row holds the time, guard,
    policy, decision and target; the command line is added only with
    `record_command=True`, an opt-in (see `_maybe_log`). Consuming the
    marker is deliberately NOT done here: a `PreToolUse` hook can fire more
    than once for one command (both shell flavours are registered on
    Windows), and deleting the marker on the first read would refuse the
    second. The marker is one-shot in the sense
    that it names one command, and it is the user's to remove.
    """
    resolved = resolve_guard(root, name, path)
    policy = resolved["effective"]
    marker = guard_marker(root, name, command)
    target = push_target(command) if name == "forcePush" else ""

    if name in crew_state.PROD_GUARD_NAMES:
        # A different vocabulary and a different question, so a different
        # branch rather than three more cases bolted onto the policy chain.
        # The patterns come from the REPO layer alone -- `production_
        # declaration` is where that is enforced -- while `policy` above
        # already came through the ratchet, so the level narrows and the
        # patterns do not.
        #
        # THE STATE IS READ BEFORE THE PATTERNS ARE USED. A declaration crew
        # could not read is not handed to `prod_decision` at all: that function
        # answers "no declared production target matches" for an empty list,
        # which is the right answer for an empty list and the wrong one for an
        # unknown. Keeping the two apart here, rather than teaching
        # `prod_decision` a fourth argument, is what let this land without
        # changing `crew_guards.py`.
        declared = production_declaration(root, name)
        pre = None
        if declared.state in (PROD_DECL_MALFORMED, PROD_DECL_UNREADABLE):
            decision, reason, target, access = _prod_undeclarable(
                name, policy, command, declared)
        else:
            decision, reason, target, access = crew_state.prod_decision(
                policy, command, declared.patterns)
            pre = None
            if decision == "block":
                pre = _preproduction_cover(root, command, declared.patterns)
            if pre is not None:
                # `environments.preProduction` (crew_preprod): every declared
                # production target on this line belongs to a listed,
                # reasoned, not-yet-live environment. The only way a block
                # becomes an allow here, and it says so in the reason.
                names, reasons, covered = pre
                decision, target = "allow", covered
                reason = crew_preprod.audit_line(
                    f"guards.{name}", names, reasons)
                access = access or ""
        # `ask` is not in this vocabulary, so there is nothing to approve and
        # naming a marker file would invite a user to create one that nothing
        # reads.
        out = _guard_row(name, policy, decision, reason, "", target, resolved)
        out["access"] = access
        out["declaration"] = declared.state
        if pre is not None:
            out["preProduction"] = {"names": names, "reasons": reasons}
        _maybe_log(root, record, decision, name, policy, target, command,
                   record_command)
        return out

    if policy == "allow":
        decision, reason = "allow", f"guards.{name} is `allow`"
    elif policy == "ask":
        if _approval_is_live(marker):
            decision, reason = "allow", f"approved for this command: {marker}"
        elif _approval_age(marker) is not None:
            decision, reason = "ask", (
                f"guards.{name} is `ask`: the approval at {marker} is outside "
                f"the {crew_state.GUARD_APPROVAL_TTL // 60}-minute window")
        else:
            decision, reason = "ask", (
                f"guards.{name} is `ask`: an approval is good for "
                f"{crew_state.GUARD_APPROVAL_TTL // 60} minutes, so it cannot "
                f"become a standing grant nobody revisits")
    else:
        decision, reason = "block", f"guards.{name} is `block`"

    out = _guard_row(name, policy, decision, reason, marker,
                     target, resolved)
    out["access"] = ""
    # Set in BOTH branches, exactly as `access` is: a key one branch defines
    # and the other does not is how a caller comes to read a missing key, which
    # is what `_guard_row`'s docstring is about. The four guards here read no
    # `production` block at all, so the honest value is "not applicable" rather
    # than any of the five declaration states.
    out["declaration"] = ""
    _maybe_log(root, record, decision, name, policy, target, command,
               record_command)
    return out


def layered_state(root):
    """`crew_state.collect(root)`, with settings layered per `resolve_config`
    wherever the repo is already crew-managed.

    Composing "what is the repo's raw state" (`crew_state.collect`, which
    this module already depends on for `PM_DEFAULTS` and `SCHEMA_CURRENT`)
    with "what is the effective config" (`resolve_config`, above) has to
    happen up here, not inside `crew_state.collect` itself -- `crew_state`
    must not import this module, or the two modules import each other, a
    real cyclic import rather than a stylistic one. `collect` takes the
    resolved config as a plain `cfg_override` argument instead; it ignores
    the override for anything it does not recognise as crew-managed, so
    computing `resolve_config` here unconditionally costs nothing on a plain
    repo and needs no `isCrew` check of its own.

    Every caller that wants config-layered state -- anything that would
    otherwise call `crew_state.collect` directly -- should call this instead.
    """
    return crew_state.collect(root, cfg_override=resolve_config(root))


# --- Where did this value come from? ---------------------------------------


def _dig(node, parts):
    """`node` walked down `parts`, or `_MISSING` if the walk runs out."""
    for part in parts:
        if not isinstance(node, dict) or part not in node:
            return _MISSING
        node = node[part]
    return node


_MISSING = object()


def _layer_supplies(layer, parts, defaults):
    """True when `layer` is the one that decides the value at `parts`.

    Mirrors `crew_state.merge_defaults` rather than re-asking the merged
    result, because the merged result cannot tell you WHERE a value came
    from -- and "where is this coming from" is the question the `pm`
    incident could not answer.

    Two rules are easy to get wrong, and both were:

    * A scalar supplied where the default holds a dict is DISCARDED by
      merge_defaults, so the layer did not supply it.
    * An EMPTY DICT supplies nothing either. merge_defaults iterates
      `supplied.items()`, so `{}` contributes no keys and whatever the layer
      below holds survives intact. This one shipped: `/crew:upgrade` writes
      `dev.roles: {}` into every repo it migrates, so every migrated repo
      MENTIONED the key while supplying none of it, and the column credited
      `repo` for pins that came from the machine-global file. Mentioning a
      key is not deciding its value.
    """
    node_layer, node_def = layer, defaults
    for index, part in enumerate(parts):
        if not isinstance(node_layer, dict) or part not in node_layer:
            return False
        next_layer = node_layer[part]
        next_def = node_def.get(part) if isinstance(node_def, dict) else None
        if index == len(parts) - 1:
            if isinstance(next_def, dict):
                # A scalar over a dict default is discarded; an empty dict
                # over one overlays nothing. Either way the layer below wins.
                return isinstance(next_layer, dict) and bool(next_layer)
            return True
        if not isinstance(next_def, dict):
            # No dict default here, so the layer replaced the whole subtree.
            return True
        if not isinstance(next_layer, dict):
            return False        # discarded before we could reach the leaf
        node_layer, node_def = next_layer, next_def
    return False


_AUTOCLEAR_MACHINE_ONLY_PATHS = tuple(
    "context.autoClear." + key for key in crew_state.AUTOCLEAR_MACHINE_ONLY_KEYS)


_PRODUCTION_MACHINE_PATHS = tuple(
    "production." + key for key in crew_state.PRODUCTION_MACHINE_ONLY_KEYS)
_VERIFY_TRUST_MACHINE_PATHS = tuple(
    "verifyTrust." + key for key in crew_state.VERIFY_TRUST_MACHINE_ONLY_KEYS)
_MACHINE_PATHS = (crew_state.MACHINE_ONLY_BLOCKS
                  + _PRODUCTION_MACHINE_PATHS + _VERIFY_TRUST_MACHINE_PATHS)


def _without_machine_only(repo_cfg):
    """Drop machine-only blocks and leaves without changing the raw report input."""
    if not isinstance(repo_cfg, dict) or not any(
            _dig(repo_cfg, path.split(".")) is not _MISSING for path in _MACHINE_PATHS):
        return repo_cfg
    return _without_paths(repo_cfg, _MACHINE_PATHS)


def _is_machine_only_block_path(dotted):
    return any(dotted == path or dotted.startswith(path + ".") for path in _MACHINE_PATHS)


def _without_repo_tiers(repo_cfg):
    """`repo_cfg` minus its `tiers` map (R-05, D1). Does not mutate. Not
    `_without_machine_only`: the repo copy is not ignored -- `crew_tiers` reads
    it, and it may narrow -- but a merge by precedence would let it WIDEN, so
    the merged config carries the machine map alone, a lower bound."""
    if not isinstance(repo_cfg, dict) or "tiers" not in repo_cfg:
        return repo_cfg
    return {key: value for key, value in repo_cfg.items() if key != "tiers"}


def explain_config(root, path=None, all_keys=False):
    """Every globally-settable key, with its effective value and its source.

    With `all_keys` (`--explain --all`, T-0050), every leaf of
    `default_config()` instead, in that order: a key the global file may not
    set carries `"repoOnly": True` and a source of `repo` or `default`.

    Returns a list of `{"path", "value", "source"}` in template order, where
    `source` is `"repo"`, `"global"`, `"repo+global"` or `"default"`.
    `repo+global` appears only for a dict-valued key both layers put keys
    into: their contents merge rather than one replacing the other, so
    naming a single layer would understate the other's contribution.

    A RATCHETED key (`install.policy`, every `guards.*`) carries three extra
    fields -- `"ratchet": True`, `"heldDownBy"` and the two raw layer values --
    and its `"value"` is the ratcheted effective one, NOT the merged one. It
    has to be: those keys do not resolve by precedence, so printing the merged
    result for them produced a table that contradicted the run. Scoped to the keys
    `default_global_config()` covers on purpose: those are exactly the keys a
    walkthrough can offer to write, and a full dump of forty leaves would bury
    the four that anyone is actually asking about.

    The global layer is pruned by `filter_global` first, exactly as
    `resolve_config` prunes it. Explaining an effective value from a layer the
    resolver would have discarded is how a source column comes to name a key
    that does nothing.

    `context.autoClear.onlyRepos` / `.onlySessions` are a second exception to
    plain precedence, for the opposite reason a ratchet is: the hooks that
    actually read them (`crew_autocycle.settings`, `auto-clear.ps1`) consult
    the machine file ONLY, never a repo's own copy. Their rows carry `source`
    of `"global"` or `"default"` and never `"repo"`/`"repo+global"`, and a
    row gets `"repoIgnored"` (the repo's raw value) when a repo config
    supplies one anyway -- so a repo that sets these sees them named as not
    in effect, rather than this table claiming a narrowing the run does not
    apply.
    """
    defaults = default_config()
    repo_cfg = crew_state.load_config(root)
    global_cfg, _ = filter_global(read_global_config(path))
    # Same prune as `resolve_config`, for the same reason and from the same
    # helper: if the report applied a different rule from the run, the source
    # column would credit `repo` for a value the run took from `global`.
    repo_cfg = without_null_shadows(repo_cfg, global_cfg, defaults)
    raw_repo = repo_cfg if isinstance(repo_cfg, dict) else {}
    repo_cfg = _without_repo_tiers(_without_machine_only(repo_cfg))
    resolved = crew_state.merge_defaults(
        crew_state.merge_defaults(defaults, global_cfg), repo_cfg)

    rows = []
    for dotted in leaf_paths(defaults if all_keys else default_global_config()):
        parts = tuple(dotted.split("."))
        from_repo = _layer_supplies(repo_cfg, parts, defaults)
        if all_keys and not is_global_path(dotted):
            # Repo-only: the global layer is pruned of it, so it is the
            # repo's value or the default. `schema` is the repo file's own
            # raw value, as `resolve_config` reports it.
            value = (repo_cfg.get("schema") if dotted == "schema"
                     else _dig(resolved, parts))
            rows.append({"path": dotted,
                         "value": None if value is _MISSING else value,
                         "source": "repo" if from_repo else "default",
                         "repoOnly": True})
            continue
        from_global = _layer_supplies(global_cfg, parts, defaults)
        value = _relay_transport(resolved) if dotted == "relay.transport" else _dig(resolved, parts)
        if dotted == "mode":
            import crew_mode  # pylint: disable=import-outside-toplevel
            mode = crew_mode.resolve(root, global_path=path)
            rows.append({"path": dotted, "value": mode["mode"],
                         "source": "global" if mode["source"] == "machine" else mode["source"],
                         "ignored": mode["ignored"]})
            continue
        if dotted == "tiers":
            # R-05: the effective tier per target, from `crew_tiers` (the one
            # reader), never the merged map. Imported HERE so the SessionStart
            # path through `resolve_config` never loads it (D6).
            import crew_tiers  # pylint: disable=import-outside-toplevel
            rows.append(crew_tiers.explain_row(
                root, GLOBAL_CONFIG_PATH if path is None else path))
            continue
        if _is_machine_only_block_path(dotted):
            # Judge each machine-only leaf against its machine defaults.
            # A shared parent such as production has different repo leaves.
            block = {parts[0]: copy.deepcopy(
                default_global_config()[parts[0]])}
            only_value = _dig(crew_state.merge_defaults(
                block, {parts[0]: global_cfg.get(parts[0], {})}), parts)
            row = {
                "path": dotted,
                "value": None if only_value is _MISSING else only_value,
                "source": "global" if _layer_supplies(
                    global_cfg, parts, block) else "default",
            }
            if _layer_supplies(raw_repo, parts, block):
                repo_value = _dig(raw_repo, parts)
                row["repoIgnored"] = None if repo_value is _MISSING else repo_value
            rows.append(row)
            continue
        if dotted in crew_state.PERSONAL_KEYS:
            # T-0050: a personal key does not resolve by precedence either,
            # so the merged value is the wrong one to print -- the same
            # contradiction the ratchet rows below were fixed for.
            personal = _personal_row(repo_cfg, global_cfg, dotted)
            rows.append({
                "path": dotted,
                "value": personal["effective"],
                "source": personal["heldDownBy"] or (
                    "repo" if personal["repo"] is not None
                    else "global" if personal["global"] is not None
                    else "default"),
                "personal": True,
                "heldDownBy": personal["heldDownBy"],
                "repo": personal["repo"],
                "global": personal["global"],
            })
            continue
        if dotted in _AUTOCLEAR_MACHINE_ONLY_PATHS:
            # `crew_autocycle.settings` and `auto-clear.ps1` read onlyRepos
            # / onlySessions from the machine file ONLY -- a repo's own copy
            # is never consulted (AUTOCLEAR_DEFAULTS's comment: a narrowing a
            # repo could write for itself would be a widening). The generic
            # repo-over-global precedence below is therefore the WRONG rule
            # for these two leaves: it would report a repo-level value as
            # `source: repo` (or merge it into `repo+global`), claiming
            # auto-clear is narrowed to a repo the hooks never actually
            # restrict it to. Report the global layer alone, and flag a
            # repo-level value as ignored rather than folding it in.
            global_only = crew_state.merge_defaults(defaults, global_cfg)
            only_value = _dig(global_only, parts)
            row = {
                "path": dotted,
                "value": None if only_value is _MISSING else only_value,
                "source": "global" if from_global else "default",
            }
            if from_repo:
                repo_value = _dig(repo_cfg, parts)
                row["repoIgnored"] = None if repo_value is _MISSING else repo_value
            rows.append(row)
            continue
        if crew_state.ratchet_spec(dotted) is not None:
            # A ratcheted key does not resolve by precedence, so the merged
            # result is the WRONG value to print for it. This table said
            # `install.policy  repo  "auto"` on a machine whose global file
            # said `manual` and whose crew therefore behaved as `manual` --
            # a report that contradicted the run, in the direction that reads
            # as "you have it", which is the worst direction for a key that
            # decides what crew may run. Measured before it was fixed, not
            # reasoned about.
            #
            # `heldDownBy` rides along rather than being folded into `source`,
            # because "which layer decided" and "which layer is holding it
            # down" are different questions and a single column can only
            # answer one. `_print_explain` renders both.
            ratchet = resolve_ratcheted(root, dotted, path)
            rows.append({
                "path": dotted,
                "value": ratchet["effective"],
                "source": ratchet["heldDownBy"] or (
                    "repo" if from_repo else "global" if from_global
                    else "default"),
                "ratchet": True,
                "heldDownBy": ratchet["heldDownBy"],
                "repo": ratchet["repo"],
                "global": ratchet["global"],
            })
            continue
        if from_repo and from_global and isinstance(value, dict):
            # Merging two dicts is not a contest one of them wins -- the keys
            # combine, so both layers really are deciding part of the value.
            # Naming only the higher-precedence one hides the machine-global
            # file's contribution, which is the failure this column exists to
            # prevent. For a SCALAR the repo genuinely does win outright, and
            # `repo` is the whole truth.
            source = "repo+global"
        elif from_repo:
            source = "repo"
        elif from_global:
            source = "global"
        else:
            source = "default"
        rows.append({
            "path": dotted,
            "value": None if value is _MISSING else value,
            "source": source,
        })
    return _with_guard_rows(rows, root, path)


def _with_guard_rows(rows, root, path):
    """L-0725: after the `guards.profile` and `guards.overrides` rows, one
    ratcheted row per guard -- the value IN FORCE, which neither the profile
    nor the overrides print on their own -- carrying `unmigrated` (the layers
    still holding a legacy `guards.<name>`) and `conflicts`."""
    at = max((i for i, r in enumerate(rows) if r["path"] == "guards.overrides"),
             default=None)
    if at is None:
        return rows
    extra = []
    for name in crew_state.ALL_GUARD_NAMES:
        dotted = f"guards.{name}"
        ratchet = resolve_ratcheted(root, dotted, path)
        extra.append({
            "path": dotted,
            "value": ratchet["effective"],
            "source": ratchet["heldDownBy"] or "resolved",
            "ratchet": True,
            "heldDownBy": ratchet["heldDownBy"],
            "repo": ratchet["repo"],
            "global": ratchet["global"],
            "unmigrated": ratchet["unmigrated"],
            "conflicts": ratchet["conflicts"],
        })
    return rows[:at + 1] + extra + rows[at + 1:]


def explain_findings(root, path=None):
    """Findings `--explain --all` prints under its table (T-0050). Reporting
    only; nothing here writes.

    `shadow`: a personal key whose repo value equals the built-in default and
    is holding a wider global value down -- the signature of a file written
    from a template that spelled the key. A deliberate repo value looks
    exactly the same, so it is named, never removed: `--unset <path> --repo
    --apply` is the owner's route. `profile drift`: a leaf whose value in a
    config file differs from the owner's saved profile for that layer.

    Each finding is `{"kind", "path", "detail"}`.
    """
    global_cfg, _ = filter_global(read_global_config(path))
    repo_raw = crew_state.load_config(root)
    repo_cfg = without_null_shadows(repo_raw, global_cfg)
    out = []
    for dotted in PERSONAL_PATHS:
        row = _personal_row(repo_cfg, global_cfg, dotted)
        default = _dig(_default_template(), tuple(dotted.split(".")))
        if row["heldDownBy"] == "repo" and _unchanged(default, row["repo"]):
            out.append({"kind": "shadow", "path": dotted, "detail": (
                f"shadow: {dotted} = {json.dumps(row['repo'])} in "
                ".crew/config.json equals the built-in default and hides your "
                f"global {json.dumps(row['global'])}; remove it with "
                f"/crew:config --unset {dotted} --repo --apply")})
    out.extend(profile_drift(root, path))
    return out


# --- What is wrong with the global file? -----------------------------------


def inspect_global(root, path=None):
    """Findings about the machine-global config, for `/crew:upgrade` to report.

    Reporting only. Nothing here writes, and nothing here decides -- `upgrade.
    md` §5 is "Report — do not resolve", and the global file is the user's own
    configuration outside the repo, which is the strongest version of that
    rule this plugin has.

    Returns `{"path", "exists", "readable", "findings": [...]}`, each finding
    a `{"kind", "detail"}`. Callers should print every finding; the list is
    ordered from "the file is not there" outwards.
    """
    real_path = GLOBAL_CONFIG_PATH if path is None else path
    raw = crew_state.read_text(real_path)
    global_cfg = read_global_config(real_path)
    findings = []

    if raw is None:
        findings.append({
            "kind": "absent",
            "detail": (
                f"no global config at {real_path} -- every crew repo on this "
                "machine falls back to built-in defaults, including "
                f"pm.authority: {crew_state.AUTHORITY_DEFAULT}"
            ),
        })
    elif not global_cfg:
        # Present but it did not parse as a JSON object, or it parsed as an
        # empty one. read_global_config already collapsed both to {}, which is
        # right for resolution and wrong to stay silent about here.
        findings.append({
            "kind": "unreadable",
            "detail": (
                f"{real_path} exists but did not read as a JSON object, so it "
                "contributes nothing -- exactly as if it were absent"
            ),
        })

    template = default_global_config()
    if raw is not None and global_cfg:
        missing = [p for p in leaf_paths(template)
                   if not _layer_supplies(global_cfg, tuple(p.split(".")),
                                          default_config())]
        if missing:
            findings.append({
                "kind": "missing-keys",
                "detail": "not set globally, so the built-in default applies: "
                          + ", ".join(missing),
            })
        # Every dropped path, not just the stray TOP-LEVEL keys an earlier
        # version listed: `graph.obsidian.dir` under an otherwise-plausible
        # `graph` block is the exact mistake this finding exists to name, and
        # a top-level diff cannot see it. `schema` has its own finding below
        # and is left out here so it is reported once rather than twice.
        _, ignored = filter_global(global_cfg)
        stray = sorted(p for p in ignored if p != "schema")
        if stray:
            findings.append({
                "kind": "repo-keys",
                "detail": (
                    "keys a global file may not set, mostly because they "
                    "describe a repository rather than this machine: "
                    + ", ".join(stray)
                    + " -- these are IGNORED. The global layer is filtered to "
                    "machine-and-person keys before it is merged, so nothing "
                    "here reaches any repo; set the repo ones in that repo's "
                    ".crew/config.json instead"
                ),
            })
        if "schema" in global_cfg:
            findings.append({
                "kind": "inert-schema",
                "detail": (
                    "carries `schema`, which never takes effect: it is read "
                    "from the repo file alone so a global value cannot make "
                    "an unmigrated repo look current"
                ),
            })

    authority = [r for r in explain_config(root, real_path)
                 if r["path"] == "pm.authority"]
    if authority:
        row = authority[0]
        findings.append({
            "kind": "authority",
            "detail": (
                f"effective pm.authority for this repo: {row['value']} "
                f"(from {row['source']})"
            ),
        })

    return {
        "path": real_path,
        "exists": raw is not None,
        "readable": bool(global_cfg),
        "findings": findings,
    }


# --- Inert settings (T-0070) -------------------------------------------------
#
# A setting the installed crew does not act on is NAMED, never silently
# ignored. `.crew/config.json` held `autopilot.approval: self` for days before
# the crew that read it existed, and nothing said so. The rule is one set
# difference: a resolved leaf that is not a leaf of `default_config()` (outside
# `platform.*`, machine facts `platform-sync` stamps, and `schema`) is inert.
# `INERT_PENDING` only adds what that difference cannot see -- a key that IS in
# the defaults but whose value does nothing yet -- and the effect and ticket
# text for a known key. Reporting only: nothing here refuses or rewrites.

# A dotted key, or `(key, value)` for a value-level entry, mapped to
# `(effect, ticket)`. A key-level entry goes dead, and stays harmless, once
# its key enters `default_config()`; a value-level entry must be deleted by the
# ticket that makes the value work. The landing ticket deletes its rows.
# T-0029 (crew 1.1.6) landed `autopilot.maxLanes` and `autopilot.reviewPolicy` in the
# defaults, so their rows went with it. L-0649 (G4) made `autopilot.deploy`
# `nonprod` and `all` work (the deploy phase), so their value rows went too.
# L-0541 (G6b) landed `autopilot.maxTicketsPerRun` and `mode: backlog`; their rows went too.
INERT_PENDING = {
}

_UNKNOWN_EFFECT = "not read by this crew - a typo, or a key from another crew version"
# What this crew DOES with a path `filter_global` drops, and no claim about
# which file may set it: that policy moves (T-0050), this sentence does not.
_GLOBAL_IGNORED_EFFECT = ("this crew does not read it from the global file, so it takes "
                          "effect nowhere; set it in the repo's .crew/config.json")
_INERT_SKIP = ("platform", "schema")


def installed_version():
    """The crew version in this plugin's own `plugin.json`, or None when it
    cannot be read. Never a guess: the caller says "this crew" instead."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir,
                        os.pardir, ".claude-plugin", "plugin.json")
    try:
        with open(path, encoding="utf-8") as fh:
            version = json.load(fh).get("version")
    except (OSError, ValueError, AttributeError):
        return None
    return version if isinstance(version, str) and version else None


def _known_leaf(parts, known):
    """True when the key tuple `parts` is a default leaf, or sits under one
    whose default is an open table (`dev.roles`, an empty `{}`). `known` maps
    each default leaf's key tuple to its default value. A scalar default the
    user replaced with a block (`autopilot.mode: {"foo": 1}`) is not a
    table, so `mode.foo` is named. Tuples, never dotted text: a key
    `mode.foo` is not a child of `mode`."""
    parts = tuple(parts)
    if parts in known:
        return True
    return any(parts[:i] in known and isinstance(known[parts[:i]], dict)
               for i in range(1, len(parts)))


def inert_settings(root, path=None):
    """Every setting the installed crew does not act on, sorted by key.

    Each entry is `{"key", "value", "effect", "ticket", "kind", "layer"}`:
    `kind` is `pending` (a ticket brings it), `unknown` (no ticket knows it)
    or `global-ignored` (the global filter drops it); `layer` is the raw
    layer that supplies the value, `repo` winning over `global`."""
    real_path = GLOBAL_CONFIG_PATH if path is None else path
    entries = {}
    # A file that is there and cannot be read is could-not-tell, never "no
    # inert settings": the readers below collapse it to absent.
    for label, file_path in (("repo", crew_common.repo_config_file(root, "config.json")),
                             ("global", real_path)):
        why = _unreadable_config(file_path)
        if why:
            entries[(label, "unreadable")] = {
                "key": label, "value": why, "effect": "could not tell which settings are "
                f"inert: {why}", "ticket": None, "kind": "unreadable", "layer": label}
    repo_raw = crew_state.load_config(root)
    repo_raw = repo_raw if isinstance(repo_raw, dict) else {}
    global_raw = read_global_config(real_path)
    global_kept, ignored = filter_global(global_raw)
    repo_cfg = without_null_shadows(repo_raw, global_kept)
    merged = crew_state.merge_defaults(default_config(), global_kept)
    merged = crew_state.merge_defaults(merged, repo_cfg)
    # T-0050's personal keys do not resolve by precedence: the value in force
    # is resolve_config's, and its layer is the one that supplied it.
    personal = {}
    for dotted in PERSONAL_PATHS:
        parts = dotted.split(".")
        block = merged.get(parts[0])
        if isinstance(block, dict) and len(parts) == 2:
            row = _personal_row(repo_cfg, global_kept, dotted)
            block[parts[1]] = copy.deepcopy(row["effective"])
            personal[dotted] = ("global" if row["heldDownBy"] == "global"
                                or row["repo"] is None else "repo")
    known = dict(_leaf_items(default_config()))
    # A machine-only block (T-0044's `unattendedCloud`) is known from the
    # machine file, which its own reader reads; a repo copy stays unknown.
    known_global = {**known, **dict(_leaf_items(default_global_config()))}

    def layer(parts):
        dotted = ".".join(parts)
        if dotted in personal:
            return personal[dotted]
        return "repo" if _dig(repo_cfg, parts) is not _MISSING else "global"

    # The path as key TUPLES, not dotted text: a key holding a `.` must not be
    # read back as two levels (its value would be the _MISSING sentinel).
    for parts, value in _leaf_items(merged):
        dotted = ".".join(parts)
        if parts[0] in _INERT_SKIP:
            continue
        pending = INERT_PENDING.get(dotted)
        # Any repo value, `[]` and `""` included (an empty scope matches
        # nothing, so it would narrow everything if it were read).
        repo_value = _dig(repo_cfg, parts)
        if ((dotted in _AUTOCLEAR_MACHINE_ONLY_PATHS and repo_value not in (None, _MISSING))
                or (dotted in _PRODUCTION_MACHINE_PATHS + _VERIFY_TRUST_MACHINE_PATHS
                    and repo_value is not _MISSING)):
            entries[(dotted, "inert")] = {
                "key": dotted, "value": repo_value, "effect": _REPO_IGNORED_EFFECT,
                "ticket": None,
                "kind": "repo-ignored", "layer": "repo"}
            continue
        if len(parts) == 2 and parts[0] == "guards" and parts[1] in crew_state.ALL_GUARD_NAMES:
            continue  # a legacy per-guard key is READ (as an override) until /crew:migrate
        if not _known_leaf(parts, known_global if layer(parts) == "global" else known):
            effect, ticket = pending or (_dropped_effect(dotted) or _UNKNOWN_EFFECT, None)
            kind = "pending" if pending else "dropped" if _dropped_effect(dotted) else "unknown"
            if kind == "dropped":
                ticket = "L-0725"
        elif isinstance(value, (str, int, float, bool)) \
                and (dotted, value) in INERT_PENDING:
            effect, ticket = INERT_PENDING[(dotted, value)]
            kind = "pending"
        else:
            continue
        entries[(dotted, "inert")] = {"key": dotted, "value": value, "effect": effect,
                                      "ticket": ticket, "kind": kind, "layer": layer(parts)}
    for dropped in ignored:
        if dropped in _INERT_SKIP:
            continue  # `schema` has its own --check-global finding
        for dotted, value in _dropped_leaves(global_raw, dropped):
            entries[(dotted, "global")] = {"key": dotted, "value": value,
                                           "effect": _dropped_effect(dotted) or _GLOBAL_IGNORED_EFFECT,
                                           "ticket": None,
                                           "kind": "global-ignored", "layer": "global"}
    # A could-not-tell first: a line cut at `+N more` must still say it.
    return [entries[k] for k in sorted(entries, key=lambda k: (k[1] != "unreadable", k))]


def _dropped_effect(dotted):
    """What an L-0725 dropped key now means, or None for any other key:
    `crew_dropped.DROPPED` pairs each with the constant that replaced it."""
    row = crew_dropped.DROPPED.get(dotted)
    if row is None:
        return None
    if row[1].startswith("retired"):
        return f"dropped in L-0725 ({row[1]}); the value has no effect"
    return (f"dropped in L-0725, now the constant {row[1]} "
            f"(={row[0]!r}); the value has no effect")


def _dropped_leaves(raw, dropped):
    """`(dotted, value)` for every leaf of `raw` at or under the dotted name
    `dropped`, matched on key TUPLES joined, so a key holding a `.` reads its
    own value, never the _MISSING sentinel. A dropped name with no leaf (an
    empty block) is itself, with its value when it can be read."""
    found = [(".".join(parts), value) for parts, value in _leaf_items(raw)
             if ".".join(parts) == dropped or ".".join(parts).startswith(dropped + ".")]
    if found:
        return found
    value = _dig(raw, tuple(dropped.split(".")))
    return [(dropped, None if value is _MISSING else value)]


def _leaf_items(node, prefix=()):
    """`(key tuple, value)` for every non-dict leaf of `node`, in order (a
    list is a leaf, as in `leaf_paths`)."""
    out = []
    for key, value in node.items():
        here = prefix + (str(key),)
        if isinstance(value, dict) and value and ".".join(here) not in _PRODUCTION_MACHINE_PATHS:
            out.extend(_leaf_items(value, here))
        else:
            out.append((here, value))
    return out


def _escaped(text):
    """`text` with every non-printable character escaped (`completion_audit.
    shown`). An inert key and value are whatever a config file holds, and they
    reach a terminal and SessionStart's model context: ESC, BEL or a newline is
    shown, never emitted."""
    from completion_audit import shown  # pylint: disable=import-outside-toplevel
    return shown(text)


_REPO_IGNORED_EFFECT = ("read from the machine file only (~/.claude/crew/config.json): "
                        "a repo value narrows nothing")


def _unreadable_config(path):
    """Why the config file at `path` is there and cannot be read as a JSON
    object, or None (absent, or readable)."""
    if not path or not os.path.lexists(path):
        return None
    try:
        with open(path, encoding="utf-8-sig") as handle:
            data = json.load(handle)
    except (OSError, ValueError) as exc:
        return f"{os.path.basename(path)} could not be read ({type(exc).__name__})"
    return None if isinstance(data, dict) else f"{os.path.basename(path)} is not a JSON object"


def _is_removed_key(key):
    """A key L-0725 removed, or anything under the retired `tier`/`roles`."""
    return key in crew_dropped.DROPPED or key.split(".")[0] in ("tier", "roles")


def _inert_item(entry):
    if _is_removed_key(entry["key"]) and entry["kind"] != "unreadable":
        # A removed key's value is never shown: it may be a path, a URL or a
        # name the person did not mean to put in a status line (L-0725).
        lost = (", the restriction it set is gone"
                if entry["key"] in crew_dropped.NARROWED else "")
        return f"{_escaped(entry['key'])} (removed in L-0725, value ignored{lost})"
    value = entry["value"]
    shown = _escaped(value if isinstance(value, str) else json.dumps(value))
    if entry["kind"] == "unreadable":
        return f"could not tell ({_escaped(entry['key'])} config: {shown})"
    if entry["kind"] == "repo-ignored":
        why = "repo, not read"
    elif entry["kind"] == "global-ignored":
        why = "global, not read"
    elif entry["ticket"]:
        why = entry["ticket"] + (", global" if entry["layer"] == "global" else "")
    else:
        why = "unknown key"
    return f"{_escaped(entry['key'])}={shown} ({why})"


def autopilot_inert_warnings(top, failure=lambda exc: f"{type(exc).__name__}: {exc}"):
    """`inert: key=value (ticket) - effect` for every `autopilot.*` setting this
    crew does not act on (T-0070), for `crew_autopilot.settings`. Warns only,
    never refuses: an inert key must not block the run it was meant to speed
    up. A repo `autopilot.deploy` value is left to autopilot's deploy warning,
    which names L-0649's deploy phase. `failure` renders an exception (autopilot's
    `_failure`); anything that raises is one could-not-tell warning."""
    return autopilot_inert_split(top, failure)[0]


def autopilot_inert_split(top, failure=lambda exc: f"{type(exc).__name__}: {exc}",
                          policy_keys=()):
    """`(warnings, policy)`: `autopilot_inert_warnings`' list, and the entries
    of it under one of `policy_keys` (`autopilot.<key>` or below it), which
    `crew_autopilot.status` leaves out (T-0027). A could-not-tell warning is
    never a policy entry."""
    under = tuple(f"autopilot.{key}" for key in policy_keys)
    try:
        rendered = [(e, f"inert: {inert_items([e], 10 ** 6)} - {e['effect']}")
                    for e in inert_settings(top) if e["key"].startswith("autopilot.")
                    and not (e["key"] == "autopilot.deploy" and e["kind"] == "pending")]
    except Exception as exc:  # pylint: disable=broad-except
        if isinstance(exc, RecursionError):
            crew_state.record_config_error("config during inert settings check", exc)
        return [f"inert: could not tell which settings are inert ({failure(exc)})"], []
    return [text for _e, text in rendered], [
        text for e, text in rendered
        if any(e["key"] == key or e["key"].startswith(key + ".") for key in under)]


def inert_items(entries, room):
    """`key=value (why)` items joined by `, `, cut at an item boundary so the
    result fits `room` characters, ending `+N more` when anything was cut."""
    items = [_inert_item(e) for e in entries]
    for keep in range(len(items), -1, -1):
        text = ", ".join(items[:keep])
        if keep < len(items):
            text += (", " if keep else "") + f"+{len(items) - keep} more"
        if len(text) <= room:
            return text
    return f"+{len(items)} more"


INERT_LIMIT = 300


def format_inert(entries, version, limit=INERT_LIMIT):
    """One line naming every inert setting, at most `limit` characters."""
    head = (f"Inert settings (crew {version} does not act on them): " if version
            else "Inert settings (this crew does not act on them): ")
    return head + inert_items(entries, limit - len(head))


# --- What actually backs each role -----------------------------------------


def review_launchable():
    """The providers `/crew:review` can actually run: `review_run.LAUNCHED` plus the
    in-session `claude` subagent, as a frozenset; None when that list could not be read.

    THE LAUNCH GATE (T-0028, owner 2026-09-30). This is the one coupling between the
    provider table and the review harness, kept to a single named list on purpose:
    `order_candidates` refuses a `qa.order` entry this set does not name, so a provider
    that validates and is first in the walk (Kimi, second in the default order since
    crew 1.0.78) is never offered to a review nothing can launch. The gate names no
    provider: adding one to `review_run.LAUNCHED` (L-0527 adds `kimi`) is the whole
    change that makes it eligible. `test_launch_gate_agrees_with_review_run` pins it.
    Could-not-tell (the import fails, or the list is not a tuple of names) is None,
    and the caller reads None as "not launchable", never as "everything launches"."""
    try:
        import review_run  # pylint: disable=import-outside-toplevel
    except Exception:  # pylint: disable=broad-except  # any import failure is could-not-tell
        return None
    launched = getattr(review_run, "LAUNCHED", None)
    if not isinstance(launched, tuple) or not all(isinstance(p, str) for p in launched):
        return None
    return frozenset(launched) | {"claude"}


def order_candidates(cfg, author, which=None, probe=None, launchable=None):
    """Which of `qa.order` could actually review a diff `author` wrote. Pure.

    The per-role table answers "what is each role pinned to". It does NOT
    answer the question a reader with four BARRED rows in front of them
    actually has, which is *what runs instead*. `/crew:review` does not stop
    when a pin is barred -- it walks `qa.order` for a provider whose family is
    not the author's -- so a report that states the bar and omits the
    fall-through has told the reader the alarming half and withheld the
    useful one. The pre-0.16.0 command printed a `NO INDEPENDENT REVIEWER`
    line for exactly this; losing it to a prettier table would be a
    regression.

    One entry per provider in `qa.order`, in order, each
    `{"provider", "model", "family", "onPath", "eligible", "why"}`. `why` is
    None when the candidate is eligible and otherwise names the single reason
    it is not, in the order the walk itself would find them: not a provider
    QA recognises, then not launchable by `/crew:review` (`review_launchable`,
    the launch gate), then absent from PATH, then family unknown, then same
    family as the author, then a failed probe. A `copilot` with no
    `qa.copilot.model` has NO knowable family -- that is why the walkthroughs
    insist on pinning it before Copilot may review at all.

    The first check is not cosmetic. `qa.order` is a hand-editable list, and
    a name outside `QA_PROVIDERS` -- `localgpu`, a typo, a provider crew has
    never heard of -- must never be reported eligible on the strength of
    being on PATH and a different family: it is not a reviewer at all, so
    PATH and family are never even consulted for it.

    **Being on PATH is not being able to review.** An installed CLI that is
    logged out, rate-limited or disabled by policy resolves on PATH and then
    fails at the first call, so presence alone must never be reported as an
    independent reviewer. With no `probe`, this answers the question it can
    actually answer -- "is a differently-familied candidate installed" -- and
    `probed` on each row is False so a caller can say which it got.
    `probe(provider, model)` returning False marks the candidate ineligible;
    supply one wherever the answer is about to be trusted, as `/crew:review`
    does with its real round trip.
    """
    which = shutil.which if which is None else which
    # The launch gate: `launchable` is the set `/crew:review` can run (default
    # `review_launchable()`); None there is could-not-tell, and nothing passes it.
    launchable = review_launchable() if launchable is None else launchable
    # `author` is a single family, an iterable of them, or None -- plural
    # because a stale dispatch record strikes two. See
    # `crew_state.author_families`.
    if author is None:
        authors = frozenset()
    elif isinstance(author, str):
        authors = frozenset([author])
    else:
        authors = frozenset(f for f in author if f)
    block = crew_state.dict_or_empty(crew_state.dict_or_empty(cfg).get("qa"))
    out = []
    for provider in block.get("order") or []:
        sub = crew_state.dict_or_empty(block.get(provider))
        model = sub.get("model")
        fam = crew_state.family(provider, model)
        if provider == "claude":
            on_path = True          # in-session subagent, not a binary
        elif provider == "localgpu":
            on_path = bool(localgpu_which(which))
        else:
            on_path = bool(which(provider))
        if provider not in QA_PROVIDERS:
            why = f"`{provider}` is not a provider QA recognises"
        elif launchable is None:
            why = "could not tell whether /crew:review can launch it (review_run.LAUNCHED unreadable)"
        elif provider not in launchable:
            why = f"/crew:review cannot launch `{provider}` yet (not in review_run.LAUNCHED)"
        elif not on_path:
            why = "not on PATH"
        elif fam is None:
            why = f"no `qa.{provider}.model` pinned, so its family is unknown"
        elif fam in authors:
            why = f"speaks as the `{fam}` family, which wrote this diff"
        elif probe is not None and not probe(provider, model):
            why = "on PATH but its probe failed -- installed, not usable"
        else:
            why = None
        out.append({"provider": provider, "model": model, "family": fam,
                    "onPath": on_path, "probed": probe is not None,
                    "eligible": why is None, "why": why})
    return out


def model_report(root, which=None, stale=False):
    """Per-ROLE effective provider, model and family, for `/crew:model`.

    One row per role, not one row per block. `qa` used to be reported as a
    single line reading `auto / (cli default)`, which named neither the model
    that would run nor the candidates that would be passed over -- the one
    thing the reader came for. A per-role table is the same argument one level
    down: `qa.roles.review` and `qa.roles.smoke` can now be different models
    from different families, and a block-level row hides that entirely.

    Returns:

        {"providerProblems", "authorFamily", "authorSource", "dispatch",
         "qaOrder", "onPath", "dev": [row, ...], "qa": [row, ...]}

    `providerProblems` is `provider_problems(cfg)` -- the read-side check
    that a config `/crew:model` never wrote (hand-edited, or written by an
    older release) may still name a provider nothing resolves. An empty list
    means clean; a non-empty one is printed ahead of the table, not folded
    into it, because it is a fact about the CONFIG rather than about any one
    role's resolution.

    Each row is `crew_state.resolve_role`'s dict plus a `display` field. The
    `qa` rows are resolved WITH the author family, so the family guard is
    already applied to them -- guard first, pin second, exactly as
    `resolve_role` documents. The `dev` rows are resolved without one: the
    guard governs who may REVIEW, and barring an implementer from writing its
    own code would be a different rule nobody asked for.

    `which` defaults to `shutil.which`; a test passes its own. Presence on
    PATH is reported, never treated as working auth -- `/crew:model` step 1
    says to make one real call before anyone decides anything on it.
    """
    which = shutil.which if which is None else which
    cfg = resolve_config(root)
    # `provider_problems` is the read-side counterpart to `validate_providers`
    # -- a config `/crew:model` never wrote (hand-edited, or written by an
    # older release) may name a provider `resolve_role` below will already
    # refuse per role, but a reader of THIS report deserves the same words
    # `validate_providers` would have raised on write, in one place, rather
    # than reconstructing them from which rows came back BARRED.
    provider_problems_found = provider_problems(cfg)
    authors, author_source = crew_state.author_families(root, cfg,
                                                       stale=stale)

    def rows(kind, names, author_for_guard):
        block = crew_state.dict_or_empty(cfg.get(kind))
        pinned = crew_state.dict_or_empty(block.get("roles"))
        # Every role this release names, plus any the user pinned that it does
        # not -- a pin for a role crew has never heard of still resolves, and
        # leaving it out of the report is how it goes unnoticed.
        every = list(names) + [r for r in pinned if r not in names]
        out = []
        for role in every:
            # A `dev` role that reviews (`security`, L-0777) is judged
            # against the author families like a `qa` one, so this report
            # shows the bar `crew_kimi_agent.py` will apply.
            guard = (authors if kind == "dev" and role in crew_state.REVIEWING_DEV_ROLES
                     else author_for_guard)
            row = crew_state.resolve_role(cfg, kind, role, author=guard)
            row["display"] = (crew_state.display_model(row["model"])
                              or ("n/a (subagent)" if row["provider"] == "claude"
                                  else "(cli default)"))
            # `claude` is an in-session subagent, not a CLI to look for, so it
            # is always reachable; `auto` is an instruction rather than a
            # provider and `order_candidates` answers the PATH question for
            # the candidates it walks. Everything else is a real executable
            # and gets asked about, so `role_status` never has to guess -- the
            # guess is what made it disagree with the gate.
            row["providerOnPath"] = (
                True if row["provider"] in ("claude", "auto")
                else bool(localgpu_which(which))
                if row["provider"] == "localgpu"
                else bool(which(row["provider"])))
            out.append(row)
        return out

    candidates = order_candidates(cfg, authors, which)
    return {
        # Never empty means clean, exactly as `provider_problems` documents.
        "providerProblems": provider_problems_found,
        "authorFamily": ", ".join(sorted(authors)) or None,
        "authorFamilies": sorted(authors),
        "authorSource": author_source,
        "dispatch": crew_state.read_dispatch(root).get("dev"),
        "branch": crew_state.current_branch(root),
        "qaOrder": crew_state.dict_or_empty(cfg.get("qa")).get("order") or [],
        # The RESOLVED per-provider blocks, so a caller never has to reopen
        # .crew/config.json to find one. `qaFallThrough` only covers providers
        # named in `qa.order`, and `qa.provider` may name one that is not in
        # it -- reading the raw repo file to recover that was the bug this
        # whole key exists to remove, because that file is one layer of three.
        "qaProviders": {
            name: {
                "model": crew_state.dict_or_empty(
                    crew_state.dict_or_empty(cfg.get("qa")).get(name)
                ).get("model"),
                "reasoningEffort": crew_state.dict_or_empty(
                    crew_state.dict_or_empty(cfg.get("qa")).get(name)
                ).get("reasoningEffort"),
            }
            for name in QA_PROVIDERS
        },
        # `localgpu` is asked for by its own resolver, not by `which`: the
        # console script lives in the venv and is deliberately off PATH, so a
        # plain probe reports it missing on the machines where it works.
        "onPath": dict(
            [(tool, bool(which(tool))) for tool in PATH_PROVIDERS]
            + [("localgpu", bool(localgpu_which(which)))]),
        "dev": rows("dev", crew_state.DEV_ROLE_KINDS, None),
        "qa": rows("qa", crew_state.QA_ROLE_KINDS, authors),
        "qaFallThrough": candidates,
        # The conclusion, not the evidence. False means every candidate in
        # `qa.order` is unreachable or same-family, which is the one state
        # `/crew:review` cannot fix by trying harder.
        #
        # True is the WEAKER claim of the two: with no probe supplied it means
        # "a differently-familied candidate is installed", not "a review can
        # run". `independentReviewerProbed` says which of those was measured,
        # so a caller never has to guess whether presence was mistaken for
        # capability.
        #
        # An `unknown` author source forces this False. Independence is a
        # claim ABOUT the author's family, so a candidate cannot be
        # independent of a family nobody named -- the unpinned provider that
        # wrote the diff may be serving the reviewer's own. `eligible` says
        # only "not struck", and with an empty author set nothing is struck,
        # so every candidate looked eligible and the report certified a review
        # it had no basis to certify.
        "independentReviewer": (author_source != "unknown"
                                and any(c["eligible"] for c in candidates)),
        "independentReviewerProbed": all(c["probed"] for c in candidates)
                                     and bool(candidates),
    }


_ORIGINS = {
    "dispatch": "recorded at dispatch",
    "config": ("READ FROM CONFIG - no dispatch recorded, so this describes "
               "the NEXT run, not the diff in front of you"),
    # Fail closed, and say which two were struck. See
    # `crew_state.author_families` and `commands/review.md`.
    "stale": ("STALE RECORD - the dispatch was made on a different branch, "
              "so BOTH the recorded family and the config family are struck"),
    # Whatever families COULD be named are still struck; the source is what
    # withholds the certification. See `crew_state.author_families`.
    "unknown": ("UNKNOWN - a dispatch on this branch has a family that "
                "cannot be determined (an unpinned provider that hosts "
                "several), or something in .work/ would not parse, so no "
                "reviewer can be proven independent of it - every family "
                "that COULD be named is still struck"),
}


def role_status(row):
    """The one-line verdict for a role row in `/crew:model`'s table. Pure.

    Four states, and the last one is why this is a function rather than three
    lines inside the printer:

      * `BARRED` -- the resolved family is one that wrote this diff, or the
        provider is not one QA recognises at all (`barredBy` is None in that
        second case -- there is no family to name, only a name nothing
        resolves).
      * `walks qa.order` -- `auto` is an instruction, not a provider; the
        guard is applied to the candidates rather than to this row.
      * `NOT ON PATH` -- the CLI that would run is not installed.
        `order_candidates` has always refused such a candidate; this said
        `eligible` at the same config, because it looked only at the family.
        A report that outranks the gate is the bug this function was written
        to fix, so getting it wrong in the other direction is not a fix.
        Being on PATH is still not working auth -- `/crew:model` says to make
        one real call before deciding anything on it -- so the positive
        answer stays the weaker claim.
      * `CANNOT PROVE INDEPENDENCE` -- the family is unknown, which is what an
        unpinned `copilot` is: Copilot hosts several families and an unset
        model does not say which, so it may be serving the author's own. This
        printed as the bare word `eligible` until a QA sweep read it beside
        `order_candidates`, which has always refused the same candidate with
        "no model pinned, so its family is unknown". Two readers of one config
        disagreeing is bad; the human-facing one being the optimistic half is
        the recurring bug this codebase keeps finding -- an unknown collapsing
        into the safe-looking value.
      * `eligible` -- a known family, and not the author's.

    `dev` rows never reach the guard at all: it governs who may REVIEW, and
    `model_report` resolves them with no author for exactly that reason. So
    they say `implements` rather than borrowing a word that would imply they
    passed a check nobody ran on them.
    """
    if row["kind"] == "dev":
        return "implements (the guard governs review, not authorship)"
    if row["barred"]:
        if row["barredBy"]:
            return f"BARRED - same `{row['barredBy']}` family as the author"
        return (f"BARRED - `{row['provider']}` is not a provider QA "
                "recognises")
    if row["provider"] == "auto":
        return "walks qa.order"
    if not row["providerOnPath"]:
        return f"NOT ON PATH - `{row['provider']}` is not installed here"
    if row["family"] is None:
        return (f"CANNOT PROVE INDEPENDENCE - no `{row['kind']}."
                f"{row['provider']}.model` pinned, so its family is unknown")
    return "eligible"


def _repo_layer_line(root):
    """`repo layer: <path> (<source>)` -- which `.crew/config.json` the repo
    layer was read from; in a linked worktree with none of its own, the main
    checkout's (T-0088)."""
    crew_dir, source, detail = crew_common.repo_config_dir(root)
    line = f"repo layer: {os.path.join(crew_dir, 'config.json')} ({source})"
    if source == crew_common.SOURCE_UNKNOWN:
        line += f" - {detail}"
    shadowed = crew_common.shadowed_main_config(root) if source == crew_common.SOURCE_OWN else ""
    if shadowed:
        line += " - " + crew_common.shadow_note(shadowed)
    return line


def _print_models(report, root="."):
    print(_repo_layer_line(root))
    # A fact about the CONFIG, printed ahead of anything role-shaped -- a
    # hand-edited file naming a provider nothing resolves is a problem with
    # what was read, not with any one row's resolution.
    if report.get("providerProblems"):
        print("PROVIDER PROBLEMS in the resolved config:")
        for problem in report["providerProblems"]:
            print(f"  ! {problem}")
        print()
    origin = _ORIGINS.get(report["authorSource"], report["authorSource"])
    print(f"author family: {report['authorFamily'] or 'unknown'}  ({origin})")
    if report["dispatch"]:
        job = report["dispatch"]
        print(f"last dev dispatch: role={job.get('role')} "
              f"provider={job.get('provider')} model={job.get('model')} "
              f"branch={job.get('branch') or '(not recorded)'} "
              f"| current branch={report['branch'] or '(none)'}")
    print()
    for kind in ("dev", "qa"):
        print(f"{kind + ' role':<28}{'provider':<10}{'model':<32}"
              f"{'family':<9}{'source':<14}status")
        print("-" * 118)
        for row in report[kind]:
            status = role_status(row)
            print(f"{row['role']:<28}{row['provider']:<10}"
                  f"{str(row['display']):<32}{str(row['family'] or '-'):<9}"
                  f"{row['source']:<14}{status}")
            print(f"{'':<28}fallback armed: {row['fallback']}")
        print()
    # What runs when a pin above is barred. Never print the bars without
    # this: `/crew:review` walks `qa.order` rather than stopping, and a
    # report that names the bar and not the fall-through is the half the
    # reader cannot act on.
    print("qa.order fall-through -- what reviews a "
          f"`{report['authorFamily'] or 'unknown'}`-authored diff:")
    if not report["qaFallThrough"]:
        print("  (qa.order is empty)")
    for cand in report["qaFallThrough"]:
        verdict = "ELIGIBLE" if cand["eligible"] else f"no - {cand['why']}"
        print(f"  {cand['provider']:<10}"
              f"{str(crew_state.display_model(cand['model']) or '-'):<32}"
              f"{str(cand['family'] or '-'):<9}{verdict}")
    if report["independentReviewer"]:
        first = next(c for c in report["qaFallThrough"] if c["eligible"])
        print(f"  -> `{first['provider']}` answers for any role barred above.")
    else:
        print("\nNO INDEPENDENT REVIEWER -- every candidate is unreachable or "
              "speaks as the family that wrote the diff. /crew:review falls "
              "back to the reviewer subagent and LABELS the result "
              "same-family. It runs; it does not count as an independent "
              "review.")
    print()
    for tool, found in report["onPath"].items():
        print(f"{tool:<10}{'on PATH' if found else 'NOT FOUND'}")
    print("\nPATH is not working auth. Make one real call per configured "
          "provider before deciding anything on this.")


# --- Writing the global file -----------------------------------------------


class GlobalWriteRefused(Exception):
    """A requested global write named a key the walkthrough may not set."""


class GlobalWriteConflict(GlobalWriteRefused):
    """The machine file changed since the caller read it; nothing written."""


def _set_path(target, parts, value):
    node = target
    for part in parts[:-1]:
        nxt = node.get(part)
        if not isinstance(nxt, dict):
            nxt = {}
            node[part] = nxt
        node = nxt
    node[parts[-1]] = value


# What each tier actually grants, for the `!` line on a widening. Keyed on
# every member of `AUTHORITIES` so a tier added without a note is a KeyError at
# the point of use rather than a warning that silently describes the wrong
# thing -- the failure mode that produced this table. `report-only` is present
# because the key set has to be total, not because it can ever be reached here:
# it is rank 0, so nothing widens INTO it.
_INSTALL_WIDENING_NOTES = {
    "manual": (
        "crew names the missing skill and the command and runs nothing. This "
        "is the narrowest policy and nothing widens into it."
    ),
    "ask": (
        "crew will offer to install a missing skill and run the command only "
        "after you say yes. The command is always one crew ships."
    ),
    "auto": (
        "crew will install a missing skill WITHOUT asking. It can only ever "
        "run a command from its own source (`crew_state.INSTALLABLE`), never a "
        "string from a skill file, a repo config, or anywhere a repo author "
        "controls - but it will run one without stopping to ask."
    ),
}

_WIDENING_NOTES = {
    "report-only": (
        "the PM reports and recommends only. This is the narrowest tier and "
        "nothing widens into it."
    ),
    "act": (
        "the PM will dispatch roles itself and report after. It still asks you "
        "to choose when a decision is open. Removal, deletion and offboarding "
        "still stop for an explicit yes."
    ),
    "autonomous": (
        "the PM will dispatch roles itself AND stop asking you to choose - "
        "where it would put a decision to you it takes the option it would "
        "have recommended and says which. Offboarding a role, deleting a "
        "codemap or diagram, rewriting .crew/metrics.md, and destroying git "
        "history or tracked work still stop for an explicit yes."
    ),
}


# Every key that ratchets, and the three things a ratchet needs: how to rank a
# value, how to normalise one for display, and what to SAY about the tier being
# granted. A registry rather than a second copy of the rule, because the comment
# on `widens` below is a record of what happens when a ratchet is written out by
# hand -- it was wrong in both directions at once. One mechanism can be wrong;
# two can disagree, and then only one of them gets fixed.
#
# Adding a key here is the whole cost of ratcheting it. Nothing else needs to
# know, and nothing else is permitted to compare these values.
def _widens(dotted, before, after):
    """Does setting `dotted` to `after` GRANT something it did not have?

    Rank, never equality, and that is the whole lesson here. This logic lived
    inline as `after == "act" and before != "act"`, which was correct only while
    `act` was the top tier. A third tier made it wrong in both directions at
    once: `act -> autonomous` computed False, so the widest grant crew offers
    would ship unannounced, and `autonomous -> act` computed True, so dialling
    DOWN warned about a widening. The second is the more corrosive -- a warning
    that fires on the safe direction is one users learn to click past, which
    costs the first case its only defence.

    Both ranks normalise first, so an unrecognised `before` ranks 0 and anything
    above it correctly reads as a widening. A key that does not ratchet never
    widens.
    """
    if dotted in crew_state.PERSONAL_KEYS:
        return _personal_widens(dotted, before, after)
    spec = _RATCHETED.get(dotted)
    if spec is None:
        return False
    rank = spec[0]
    return rank(after) > rank(None if before is _MISSING else before)


_ACTIONS = crew_guard_notes.GUARD_ACTIONS
_RATCHETED = {
    "pm.authority": (
        crew_state.authority_rank,
        crew_state.normalise_authority,
        _WIDENING_NOTES,
    ),
    "install.policy": (
        crew_state.install_policy_rank,
        crew_state.normalise_install_policy,
        _INSTALL_WIDENING_NOTES,
    ),
}
# The four guards, from `crew_state.GUARDS` rather than written out again, so a
# fifth guard added there cannot arrive here with no widening note -- which
# would be a `KeyError` on the one line that exists to warn about a grant.
_RATCHETED.update({
    f"guards.{_name}": (
        crew_state.guard_policy_rank,
        crew_state.normalise_guard_policy,
        crew_guard_notes.guard_widening_notes(_name, _ACTIONS[_name]),
    )
    for _name in crew_state.GUARD_NAMES
})
# `deployWorkflow`'s `allow` is narrower than every other policy guard's
# (T-0009 amendment): it covers nonProd only, so the generic "run WITHOUT
# asking" would describe a grant the guard never makes.
_RATCHETED["guards.deployWorkflow"][2]["allow"] = (
    f"crew will run {_ACTIONS['deployWorkflow']} WITHOUT asking when "
    "its environment is nonProd, and write a row to "
    f"`{crew_state.GUARD_LOG_PATH}`. It still asks -- and refuses when nobody "
    "is attending -- for production unless environments.prodUnattended is "
    "true in both config layers, and for an environment crew cannot "
    "identify, whatever this key says."
)
# The two production guards, whose vocabulary is `none`/`read`/`full` rather
# than `block`/`ask`/`allow`. They ratchet by the same table and warn on the
# same line; only the words differ, and they differ because reusing the other
# three tier names for a different meaning is how a reader comes to believe
# `read` stops at a prompt.
_RATCHETED.update({
    f"guards.{_name}": (
        crew_state.prod_level_rank,
        crew_state.normalise_prod_level,
        crew_guard_notes.prod_widening_notes(_name, _ACTIONS[_name]),
    )
    for _name in crew_state.PROD_GUARD_NAMES
})
# The one role-write guard, whose vocabulary is `block`/`report`/`off` and
# whose DEFAULT (`off`) is not its floor (`block`) -- see
# `crew_guard_notes.role_write_widening_notes` for why that is not a bug in this table.
_RATCHETED.update({
    f"guards.{_name}": (
        crew_state.role_writes_rank,
        crew_state.normalise_role_writes,
        crew_guard_notes.role_write_widening_notes(_name, _ACTIONS[_name]),
    )
    for _name in crew_state.ROLE_WRITE_GUARD_NAMES
})
# The cloud guard's switch: `roleWrites`' vocabulary and functions, its own
# words.
_RATCHETED.update({
    f"guards.{_name}": (
        crew_state.role_writes_rank,
        crew_state.normalise_role_writes,
        crew_guard_notes.cloud_guard_widening_notes(_name, _ACTIONS[_name]),
    )
    for _name in crew_state.CLOUD_GUARD_NAMES
})
# The environment-dump guard's switch (L-0772): the same vocabulary, its own
# words.
_RATCHETED.update({
    f"guards.{_name}": (
        crew_state.role_writes_rank,
        crew_state.normalise_role_writes,
        crew_guard_notes.env_guard_widening_notes(_name, _ACTIONS[_name]),
    )
    for _name in crew_state.ENV_GUARD_NAMES
})


# The `! widens to` notes for `change.requireForProduction`, total over
# `crew_state.CHANGE_REQUIREMENTS` for the same reason every other note table
# here is total: the CLI does `notes[granted]`, and a missing key is a
# `KeyError` at the point of use rather than a note describing the wrong value.
#
# Keyed on BOOLS, which is the first time that happens in this table and is why
# it is written out rather than generated. `False` is the widening direction --
# it removes a requirement -- so the `True` entry is the one that says nothing
# widens into it.
_CHANGE_WIDENING_NOTES = {
    True: (
        "`/crew:promote production` will require a change request in an "
        "APPROVED state for the sha being promoted, read from the tracker "
        "backend rather than from this session, and will refuse outside the "
        "change's scheduled window. This is the narrowest value and nothing "
        "widens into it: a repo may turn this ON, and may never turn it off."
    ),
    False: (
        "`/crew:promote production` will stop asking for a change request. "
        "This is a WIDENING even though it looks like a default, and it is "
        "the one direction the ratchet refuses from a repo file: setting it "
        "here, in the machine-global config, is the only place it can be set "
        "to false at all."
    ),
}

_RATCHETED["change.requireForProduction"] = (
    crew_state.require_change_rank,
    crew_state.normalise_require_for_production,
    _CHANGE_WIDENING_NOTES,
)

# T-0005. Keyed on bools like the table above; `True` is the widening.
_PROD_UNATTENDED_NOTES = {
    False: (
        "the cloud guard stops a terraform apply or workspace creation "
        "aimed at production for a per-run yes, and denies it when nobody "
        "is attending. This is the narrowest value and nothing widens into "
        "it."
    ),
    True: (
        "the cloud guard lets a non-destroying terraform apply of a saved "
        "plan, and workspace creation, aimed at PRODUCTION run with nobody "
        "attending -- but only in a repo whose own .crew/config.json also "
        "says true, and never a destroy. It does not stand down "
        "promote-gate.sh's requireHuman."
    ),
}

_RATCHETED["environments.prodUnattended"] = (
    crew_state.prod_unattended_rank,
    crew_state.normalise_prod_unattended,
    _PROD_UNATTENDED_NOTES,
)


# T-0050. The `! widens to` notes for the personal keys, total over each
# tier tuple for the reason every note table here is total. `maxPhases` is an
# int, so its note is written per value by `personal_widening_note`.
_PERSONAL_NOTES = {
    "autopilot.mode": {
        "off": ("autopilot is disarmed. This is the narrowest value and "
                "nothing widens into it."),
        "plan": ("/crew:autopilot may drive this repo's tickets through the "
                 "lifecycle in-session, running phase commands until a human "
                 "is needed"),
    },
    "autopilot.deploy": {
        "none": ("autopilot asks before every deploy. This is the narrowest "
                 "value and nothing widens into it."),
        "nonprod": ("autopilot may deploy to a non-production environment "
                    "without asking"),
        "all": ("autopilot may deploy to PRODUCTION without asking, where "
                "environments.prodUnattended is true in both layers and "
                "guards.cloudGuard is block"),
    },
}
for _key in ("approval", "questions"):
    _act = ("approve a plan" if _key == "approval"
            else "take its own recommended answer to an open question")
    _PERSONAL_NOTES[f"autopilot.{_key}"] = {
        "human": ("autopilot always stops for a person. This is the "
                  "narrowest value and nothing widens into it."),
        "risk": f"autopilot may {_act} itself on a ticket whose spec says "
                "risk: low",
        "self": f"autopilot may {_act} itself on EVERY ticket, whatever its "
                "risk",
    }
_APPROVAL_NEEDS = (" -- plan approval also needs autopilot.mode \"plan\" and, as a "
                   "hand edit of the repo's .crew/config.json by the owner, "
                   "scope.allowCliApproval true; until both hold autopilot "
                   "approves nothing (crew_autopilot.py approve names what is unmet)")
for _value in ("risk", "self"):
    _PERSONAL_NOTES["autopilot.approval"][_value] += _APPROVAL_NEEDS


def personal_widening_note(dotted, after):
    """The `!` line's text for a personal key widening to `after`."""
    if crew_state.PERSONAL_KEYS[dotted][0] == "int-min":
        return (f"autopilot may run up to {after} phases in one run before "
                "it stops for a person")
    return _PERSONAL_NOTES[dotted].get(after, "")


def _personal_widens(dotted, before, after):
    """True when `after` ranks above `before` at a personal key, an absent or
    null `before` being the built-in default."""
    if before is None or before is _MISSING:
        before = _dig(_default_template(), tuple(dotted.split(".")))
    return (crew_state.personal_rank(dotted, after)
            > crew_state.personal_rank(dotted, before))


_OVERRIDE_PREFIX = "guards.overrides."


def enum_values(dotted):
    """The values `dotted` may take, as a tuple, or None for an open key: the
    tuple its READER normalises against, never a second list, so both writers
    refuse a value outside it rather than let it collapse on read (T-0075)."""
    if dotted == "mode":
        import crew_mode  # pylint: disable=import-outside-toplevel
        return crew_mode.MODES
    spec = crew_state.ratchet_spec(dotted)
    if spec is not None:
        return tuple(spec[0])
    if dotted == "guards.profile":
        return tuple(crew_state.GUARD_PROFILES)
    if dotted.startswith(_OVERRIDE_PREFIX):
        name = dotted[len(_OVERRIDE_PREFIX):]
        if name in crew_state.ALL_GUARD_NAMES:
            return tuple(crew_state.guard_tiers(name)[0])
    personal = crew_state.PERSONAL_KEYS.get(dotted)
    if personal is not None and personal[0] == "tiers":
        return tuple(personal[1])
    if dotted == "pm.authority":
        return tuple(crew_state.AUTHORITIES)
    if crew_humanonly.is_path(dotted):
        return crew_humanonly.VALUES
    if dotted == "relay.transport":
        return RELAY_TRANSPORTS
    if dotted == "qa.provider":
        return ("auto",) + tuple(QA_PROVIDERS)
    if dotted == "dev.provider":
        return tuple(DEV_PROVIDERS)
    return None


# R-05 (D8): why a path UNDER an `_OPAQUE_TABLES` map is refused.
OPAQUE_REFUSAL = ("`tiers` is written whole: `--set tiers=<the whole map as JSON>`; "
                  "target names may contain `.`")


def _under_opaque(dotted):
    """The opaque table `dotted` sits UNDER (not the table itself), or None."""
    return next((t for t in _OPAQUE_TABLES if dotted.startswith(t + ".")), None)


def leaf_updates(updates):
    """`(dotted, value)` for every LEAF of `updates`, to any depth, so a refused
    key cannot ride past either writer inside a block; `{}` stays a leaf, and so
    does an `_OPAQUE_TABLES` map, whole."""
    out = []
    for dotted, value in updates.items():
        if (isinstance(value, dict) and value
                and dotted not in _OPAQUE_TABLES + _PRODUCTION_MACHINE_PATHS
                and dotted != "mode"):
            out.extend(leaf_updates(
                {f"{dotted}.{key}": inner for key, inner in value.items()}))
        else:
            out.append((dotted, value))
    return out


def _is_open_table(dotted):
    """True for `qa.roles` / `dev.roles` themselves: an empty dict default."""
    node = _dig(_default_template(), tuple(dotted.split(".")))
    return isinstance(node, dict) and not node


def assignments(updates):
    """`(dotted, value)` for every UNIT a planner writes: a block expands to the
    leaves `leaf_updates` judged (siblings survive, a widening is marked on its
    leaf), an open role table to its entries, each pin whole; else itself."""
    out = []
    for dotted, value in updates.items():
        if isinstance(value, dict) and value and dotted not in _OPAQUE_TABLES and (
                _shape(dotted) == "block" or _is_open_table(dotted)):
            out.extend(assignments(
                {f"{dotted}.{key}": inner for key, inner in value.items()}))
        else:
            out.append((dotted, value))
    return out


# Consent keys, refused at the machine layer by name and reason (the
# structural rule behind them is still `is_global_path`).
MACHINE_REFUSED = {
    "verifyTrust.autoOwners": (
        "the verify gate's trust root; the owner hand-edits ~/.claude/crew/config.json, "
        "no guided flow or session may grant it"),
    "graph.obsidian.confirmed": (
        "consent to write into your own notes outside the repo; no guided "
        "flow may grant it"),
    # CLDDEV-171, owner decision 2026-12-01: the switch for the owner-typed run
    # approval is written by the owner's own hand, never by /crew:config or a
    # one-command CLI a session could run. `crew_runapproval.settings` still
    # reads it from the machine file.
    "approvals.run": (
        "the owner-typed run approval's switch; no guided flow or CLI may "
        "write it, so it stays a hand edit: open ~/.claude/crew/config.json "
        "and edit approvals.run.classes in place (for example "
        '["verify-trust"]); if the file has an "approvals" key already, '
        'edit that one, never add a second "approvals" key'),
}
# Of the keys above, the ones that DO belong in the machine file, put there by
# hand: their write is refused, but a value already in the file is content the
# owner wrote, so it never blocks a write of some other key (`_content_problem`).
MACHINE_HAND_EDIT = ("approvals.run",)


def _hand_edit(dotted):
    """True when `dotted` is at or under a `MACHINE_HAND_EDIT` key."""
    return any(dotted == key or dotted.startswith(key + ".")
               for key in MACHINE_HAND_EDIT)


def _near_hand_edit(dotted):
    """True when `dotted` is at, under or ABOVE a `MACHINE_HAND_EDIT` key: a
    value there would write the key, so no whole-file writer takes one."""
    return _hand_edit(dotted) or any(key.startswith(dotted + ".")
                                     for key in MACHINE_HAND_EDIT)


def _carry_hand_edit(target, current):
    """`target` with each `MACHINE_HAND_EDIT` subtree replaced by `current`'s,
    unchanged, or removed when `current` holds none (CLDDEV-171 review 2).
    A rebuild or restore never writes, re-arms or widens the owner's hand
    edit; it carries the file's own block over, as a rebuild carries
    `platform`. Returns the names it carried."""
    carried = []
    for key in MACHINE_HAND_EDIT:
        parts = key.split(".")
        if _dig(target, tuple(parts)) is not _MISSING:
            _del_path(target, parts)
        held = _dig(current, tuple(parts))
        if held is not _MISSING:
            _set_path(target, parts, copy.deepcopy(held))
            carried.append(key)
    return carried


def _hand_edit_source(current, raw):
    """What `_carry_hand_edit` may carry from: `current` when the run-approval
    reader would read these bytes, else `{}` (CLDDEV-171 review 3).

    `crew_runapproval.settings` reads a file that repeats ANY key as "off",
    but `current` is a last-wins parse of it. Carrying its block into the
    clean file a rebuild or restore writes would turn the route from off to
    on, so a file with a repeated key carries nothing: the route stays off,
    and the owner writes the block again by hand if they want it."""
    if raw is not None and crew_config_files.repeated_key(raw):
        return {}
    return current


def _not_carried(current, source):
    """The note for each hand-edit block `_hand_edit_source` withheld."""
    return [f"{key}: NOT carried over: the current file repeats a key, which "
            "the run-approval reader reads as off; write it again by hand"
            for key in MACHINE_HAND_EDIT
            if source is not current
            and _dig(current, tuple(key.split("."))) is not _MISSING]


def _refused_at_or_under(dotted):
    """True when `dotted` is AT or UNDER a `MACHINE_REFUSED` key, never at a
    parent of one (CLDDEV-171 review 3): content at a parent, such as
    `"graph": {"obsidian": {}}`, holds no consent and locks nothing."""
    return any(dotted == key or dotted.startswith(key + ".")
               for key in MACHINE_REFUSED)


def _shape(dotted):
    """`block`, `open` (at or under an open table), `leaf`, `under` (past a
    template leaf, which takes a value, not keys) or `unknown`."""
    node = _default_template()
    for part in dotted.split("."):
        if isinstance(node, dict) and not node:
            return "open"
        if not isinstance(node, dict):
            return "under"
        if part not in node:
            return "unknown"
        node = node[part]
    if isinstance(node, dict):
        return "block" if node else "open"
    return "leaf"


def _in_values(value, allowed):
    # `True == 1`, so compare type as well as value.
    return any(value == ok and type(value) is type(ok) for ok in allowed)


def _values_text(allowed):
    return ", ".join(repr(ok) for ok in allowed)


def null_means(dotted, layer):
    """What a `null` at `dotted` in `layer` means, or None (refused). Repo:
    a veto-only key's null clears the veto; a machine-settable key inherits
    the machine value (`without_null_shadows`). An open key is unset. An enum
    key at the machine layer has no null meaning, except a `humanOnly` key,
    whose null is silent: human-only unless the other layer opts out."""
    if crew_humanonly.is_path(dotted):
        return "silent (human-only unless the other layer opts out)"
    if layer == "repo":
        if dotted in REPO_VETO_ONLY:
            return "clears the veto"
        if is_global_path(dotted):
            return "inherits the machine-global value"
    if enum_values(dotted) is None:
        return "unset"
    return None


def _consent_refusal(dotted):
    # A parent of a hand-edit key is refused too (CLDDEV-171 review 2): a
    # `null`, `{}`, scalar or list at `approvals` would replace the block.
    # Only a hand-edit key's parent (review 3): a parent of any other refused
    # key keeps its own reason (not settable, a block), and the refusal names
    # the key asked for, not a child of it.
    for key, reason in MACHINE_REFUSED.items():
        if dotted == "verifyTrust" and key.startswith(dotted + "."):
            return f"{key} - {reason}"
        if dotted == key or dotted.startswith(key + "."):
            return reason
    for key in MACHINE_HAND_EDIT:
        if key.startswith(dotted + "."):
            return f"it holds {key}, {MACHINE_REFUSED[key]}"
    return None


_VETO_ONLY = ("a repo may only veto this (false) or clear its veto (null); "
              "only the machine-global file can arm it")
_FIX_FIRST = "fix that key first (it can be fixed in the same write)"


def _guard_path_refusal(dotted):
    """L-0725: why a `guards.*` write is refused, or None. A legacy
    `guards.<name>` is no longer written (it is still READ, until
    `/crew:migrate`); an override names a real guard."""
    if dotted.startswith("guards."):
        rest = dotted[len("guards."):]
        if rest in crew_state.ALL_GUARD_NAMES:
            return (f"the per-guard key is read but no longer written; use "
                    f"guards.overrides.{rest} (or guards.profile)")
        if rest.startswith("overrides."):
            name = rest[len("overrides."):]
            if name not in crew_state.ALL_GUARD_NAMES:
                return (f"{name!r} is not a guard (guards: "
                        + ", ".join(crew_state.ALL_GUARD_NAMES) + ")")
    return None


def _layer_path_refusal(dotted, layer, value):
    if any(dotted.startswith(path + ".") for path in _PRODUCTION_MACHINE_PATHS):
        return "set the whole production timing value"
    if _under_opaque(dotted):
        return OPAQUE_REFUSAL
    reason =(_guard_path_refusal(dotted) or crew_humanonly.write_refusal(dotted, layer, value)
              or crew_gitallow.write_refusal(dotted, layer, value))
    if reason is not None:
        return reason
    if layer == "machine":
        if _consent_refusal(dotted):
            return _consent_refusal(dotted)
        if not is_global_path(dotted):
            return "not settable in the machine-global config (repo-only or unknown)"
        return None
    if dotted == "mode" and value not in (None, "guided"):
        return "only the machine file may set mode to directive; a repo may set guided only"
    reason = _repo_refusal(dotted)
    if reason is None and not is_repo_path(dotted):
        reason = ("not a settable leaf of .crew/config.json (a block is set "
                  "one key at a time; unknown keys are refused)")
    if reason is None and dotted in REPO_VETO_ONLY and not is_repo_veto(value):
        reason = _VETO_ONLY
    return reason


def value_allowed(dotted, layer, value):
    """None when `layer` accepts `value` at the LEAF `dotted`, else why not:
    the layer's path rule, a block emptied or replaced by a scalar, the null
    rule, then `enum_values` membership. Both planners and the menu use it."""
    reason = _layer_path_refusal(dotted, layer, value)
    if reason is not None:
        return f"{dotted} - {reason}"
    shape = _shape(dotted)
    if shape == "under":
        return f"{dotted} - under a key that takes a value, not keys; set that key to one of its values"
    if shape == "block":
        if value == {}:
            return (f"{dotted} - setting a block to {{}} drops every key "
                    "under it; set its keys one at a time")
        return (f"{dotted} - a block; a {type(value).__name__} here is "
                "discarded on read, so set its keys one at a time")
    # Below the shape rules, not above them: `tests/sabotage_config.py` anchors a
    # mutation on the lines from `_layer_path_refusal`'s tail to `if shape ==
    # "block":`, and a line between them orphans it (R-05 review round 6). An
    # opaque table's shape is `open`, so neither rule above answers for it.
    if dotted in _OPAQUE_TABLES and not isinstance(value, dict):
        # `null` too (D5): the reader treats a present non-map `tiers` as
        # unreadable, so the writer never stores one; `--unset` removes the key.
        return (f"{dotted} = {value!r} - takes the whole map as a JSON object; "
                f"--unset {dotted} removes it")
    if shape == "leaf" and isinstance(value, dict):
        return f"{dotted} = {value!r} is an object; this key takes a value, not keys"
    allowed = enum_values(dotted)
    if value is None:
        if null_means(dotted, layer) is not None:
            return None
        default = _dig(_default_template(), tuple(dotted.split(".")))
        return (f"{dotted} = null is not one of its values here "
                f"({_values_text(allowed)}); pick one of them, or its default "
                f"{None if default is _MISSING else default!r}")
    if allowed is not None and not _in_values(value, allowed):
        return (f"{dotted} = {value!r} is not one of its values "
                f"({_values_text(allowed)})")
    return bounds_problem(dotted, value)


# Keys that take a whole number inside a closed range, by dotted path. A write outside it is
# REFUSED rather than stored for the reader to turn into its default: the reader
# (`verify-gate.sh`) falls back to 60 on a value it cannot use, and a fallback nobody sees is
# how a typo'd budget would read as "tuned" while the gate kept running 60 s.
INT_BOUNDS = {"verify.stopBudgetSeconds": crew_state.STOP_BUDGET_BOUNDS}


def bounds_problem(dotted, value):
    """None when `value` is a whole number inside `INT_BOUNDS[dotted]` (or the key has no bound),
    else why not. `True == 1` and `60.0 == 60`, so the type is compared as well as the value."""
    bounds = INT_BOUNDS.get(dotted)
    if bounds is None:
        return None
    low, high = bounds
    if type(value) is int and low <= value <= high:  # pylint: disable=unidiomatic-typecheck
        return None
    return (f"{dotted} = {value!r} is not a whole number from {low} to {high}; "
            "null removes the setting and the gate uses its default")


class _Unset:
    """`--unset`'s value (T-0050): remove the leaf from the file. A sentinel,
    never JSON, so no `--set` value can spell it."""

    def __repr__(self):
        return "<unset>"


UNSET = _Unset()


def unset_allowed(dotted, layer):
    """`value_allowed` for `UNSET` (remove the leaf): the layer's path rule
    and the shape only -- removing a value is never a value outside the
    key's tuple, and a repo may always clear its own veto-only key."""
    reason = (_repo_refusal(dotted) if layer == "repo" and dotted in REPO_VETO_ONLY
              else _layer_path_refusal(dotted, layer, None))
    if layer == "machine" and dotted == "verifyTrust" and reason:
        return reason  # The parent refusal already names the protected leaf.
    if reason is None and _shape(dotted) not in ("leaf", "open"):
        reason = "not a leaf; --unset removes one key at a time"
    return None if reason is None else f"{dotted} - {reason}"


def _content_problem(dotted, layer, value):
    """Why a known leaf ALREADY in a file is not allowed there, or None
    (review round 3): a consent key in the machine file (not a
    `MACHINE_HAND_EDIT` one, which the owner writes there), an armed veto-only
    key in the repo file, or an enum value outside its tuple (a legacy null
    is tolerated). Unknown keys are preserved, never judged.
    JUDGEMENT: refusals of a WRITE are not refusals of CONTENT. `REPO_REFUSED`
    keys belong in the repo file (`/crew:init`, platform-sync), and a repo-only
    key in the machine file is pruned by `filter_global` on every read, so
    refusing it would lock a machine file (this owner's holds `autopilot.mode`
    ahead of T-0070) that nothing reads the key from."""
    if layer == "machine" and _consent_refusal(dotted):
        # At or under a refused key only, never at its parent (review 3), and
        # never the owner's own hand edit.
        if _refused_at_or_under(dotted) and not _hand_edit(dotted):
            return _consent_refusal(dotted)
    shape = _shape(dotted)
    if shape == "under":
        return f"= {value!r} sits under a key that takes a value, not keys; {_FIX_FIRST}"
    if shape == "leaf" and isinstance(value, dict):
        return f"= {value!r} is an object where a value belongs; {_FIX_FIRST}"
    if shape == "unknown":
        return None
    if layer == "repo" and dotted in REPO_VETO_ONLY and not is_repo_veto(value):
        return _VETO_ONLY
    allowed = enum_values(dotted)
    if value is None or allowed is None or _in_values(value, allowed):
        return None
    return f"= {value!r} is not one of its values ({_values_text(allowed)}); {_FIX_FIRST}"


def _same_trust(expected, candidate):
    """Compare the entire JSON block, distinguishing missing, null and nested true vs 1."""
    return (expected is not _MISSING and "verifyTrust" in candidate
            and json.dumps(expected, sort_keys=True)
            == json.dumps(candidate["verifyTrust"], sort_keys=True))


def merged_problems(merged, touched, label, layer, *, expected_trust=_MISSING):
    """Refusals for the FILE a write would produce at `layer`: every leaf not
    written now, by `_content_problem`, named pre-existing; then
    `validate_providers` on the merged file."""
    # An unrelated write may carry even a malformed hand edit unchanged.
    keep_trust = layer == "machine" and _same_trust(expected_trust, merged)
    problems = []
    for leaf in leaf_paths(merged):
        if keep_trust and leaf.partition(".")[0] == "verifyTrust":
            continue
        if any(leaf == key or leaf.startswith(key + ".") for key in touched):
            continue
        value = _dig(merged, tuple(leaf.split(".")))
        problem = _content_problem(leaf, layer, value)
        if problem is None:
            continue
        if problem.startswith("= "):
            problems.append(f"pre-existing in {label}: {leaf} {problem}")
        else:
            problems.append(
                f"pre-existing in {label}: {leaf} = {value!r} - {problem}; "
                "remove it by hand first (no crew writer sets or removes it)")
    try:
        validate_providers(merged)
    except ProviderError as exc:
        problems.append(str(exc))
    return problems


def _leaf_problems(updates, layer):
    return [problem for dotted, value in leaf_updates(updates)
            for problem in [unset_allowed(dotted, layer) if value is UNSET
                            else value_allowed(dotted, layer, value)] if problem]


def _unchanged(before, value):
    return before is not _MISSING and before == value and type(before) is type(value)


def _global_label(path):
    return GLOBAL_CONFIG_PATH if path is None else path


def global_snapshot(path=None):
    """`(parsed, raw, digest)` of the machine file, strictly: absent is
    `({}, None, ABSENT)`; unparsable or non-object refuses, since a write merged
    onto `read_global_config`'s `{}` collapse would replace the whole file."""
    real_path = _global_label(path)
    try:
        parsed, raw = crew_config_files.read_strict(real_path, allow_empty=True,
                                                    for_write=True)
    except crew_config_files.Unreadable as exc:
        if exc.kind == "absent":
            return {}, None, crew_config_files.ABSENT
        raise GlobalWriteRefused(
            f"{exc}; left untouched. Fix or remove it by hand before a write "
            "can merge into it") from exc
    _refuse_repeated_key(real_path, raw)
    return parsed, raw, crew_config_files.digest(raw)


def _refuse_repeated_key(path, raw):
    """`GlobalWriteRefused` when the machine file's bytes repeat ANY key
    (CLDDEV-171 review 3). A write keeps one value per key, and the
    run-approval reader reads a file with a repeated key as off, so a write of
    an unrelated key would hand it a clean file it reads as on."""
    why = None if raw is None else crew_config_files.repeated_key(raw)
    if why:
        raise GlobalWriteRefused(
            f"{path} holds a {why}; a write keeps only one of its values, and "
            "the run-approval reader reads a file with a repeated key as off, "
            "so a write could turn it on. Left untouched: fix the duplicate by "
            "hand first")


def _plan_on(base, updates, layer, label, global_cfg=None):
    """Either planner on an already-read file. Pure. Writes
    `assignments(updates)`, the units `leaf_updates` judged. Never silently:
    a machine widening (`pm.authority`, `install.policy`) is marked by RANK
    (`_widens`), a repo one by `repo_widens` against `global_cfg`."""
    merged, changes = copy.deepcopy(base), []
    units = assignments(updates)
    for dotted, value in units:
        parts = dotted.split(".")
        before = _dig(merged, parts)
        if value is UNSET:
            if before is not _MISSING:
                changes.append(_unset_change(dotted, before, layer, global_cfg))
                _del_path(merged, parts)
            continue
        if _unchanged(before, value):
            continue
        change = {"path": dotted,
                  "before": None if before is _MISSING else before,
                  "after": value}
        if layer == "machine":
            change["widens"] = _widens(dotted, before, value)
        else:
            held = _dig(global_cfg, parts)
            change["globalValue"] = None if held is _MISSING else held
            change.update(repo_widens(dotted, change["before"], value,
                                      change["globalValue"]))
        if value is None:
            change["null"] = null_means(dotted, layer)
        changes.append(change)
        _set_path(merged, parts, value)
    if any(d == "guards.profile" or d.startswith(_OVERRIDE_PREFIX)
           for d, _v in units):
        _fold_guard_widenings(
            changes, _guard_derived_changes(base, merged, layer, global_cfg))
    problems = merged_problems(merged, {d for d, _v in units}, label, layer,
                               expected_trust=base.get("verifyTrust", _MISSING))
    if problems:
        error = GlobalWriteRefused if layer == "machine" else RepoWriteRefused
        raise error(f"refused at the {layer} layer: " + "; ".join(problems))
    return merged, changes


def _guard_derived_changes(before_cfg, after_cfg, layer, global_cfg):
    """One derived change per guard whose in-force value WIDENS (or is held
    down) because a `guards.profile` / `guards.overrides.<name>` write
    expanded differently (L-0725). The profile and override are shorthand; the
    grant is per guard, so the `!` line is too. Marked `derived` so a caller
    that counts what it wrote can tell them from the unit written."""
    out = []
    for name in crew_state.ALL_GUARD_NAMES:
        dotted = f"guards.{name}"
        _tiers, normalise, rank = crew_state.guard_tiers(name)
        was_layer = crew_state.layer_guard_value(before_cfg, name)
        now_layer = crew_state.layer_guard_value(after_cfg, name)
        if layer == "machine":
            if rank(now_layer) > rank(was_layer):
                out.append({"path": dotted, "before": normalise(was_layer),
                            "after": normalise(now_layer), "widens": True,
                            "widensTo": normalise(now_layer), "derived": True})
            continue
        held = crew_state.layer_guard_value(global_cfg or {}, name)
        was = crew_state.effective_ratcheted(dotted, was_layer, held)
        now = crew_state.effective_ratcheted(dotted, now_layer, held)
        widens = rank(now) > rank(was)
        held_down = rank(now_layer) > rank(now)
        if widens or (held_down and now_layer != was_layer):
            change = {"path": dotted, "before": normalise(was_layer),
                      "after": normalise(now_layer), "widens": widens,
                      "widensTo": now, "derived": True,
                      "globalValue": None if held is None else normalise(held)}
            if held_down:
                change["heldDownBy"], change["heldAt"] = "global", now
            out.append(change)
    return out


def _fold_guard_widenings(changes, derived):
    """Put each guard's widening on the change that caused it: an override
    write carries its own guard's mark; a profile write gets one derived
    change per guard (`derived: True`), so the `!` line names the guard."""
    by_path = {d["path"]: d for d in derived}
    for change in changes:
        if not change["path"].startswith(_OVERRIDE_PREFIX):
            continue
        found = by_path.pop(
            "guards." + change["path"][len(_OVERRIDE_PREFIX):], None)
        if found is None:
            continue
        for field in ("widens", "widensTo", "heldDownBy", "heldAt"):
            if field in found:
                change[field] = found[field]
    changes.extend(by_path.values())


def _del_path(target, parts):
    """Remove the leaf at `parts`, then each block the removal left empty."""
    chain = [target]
    for part in parts[:-1]:
        chain.append(chain[-1][part])
    chain[-1].pop(parts[-1], None)
    for depth in range(len(parts) - 1, 0, -1):
        if chain[depth] == {}:
            chain[depth - 1].pop(parts[depth - 1], None)


def _unset_change(dotted, before, layer, global_cfg):
    """The change line for removing `dotted` from `layer`'s file. Removing a
    value can widen: a repo `off` removed under a global `plan` hands the key
    to the global layer, so the mark compares what is IN FORCE before and
    after, and `widensTo` carries the value the `!` line describes."""
    change = {"path": dotted, "before": before, "after": None, "unset": True}
    default = _dig(_default_template(), tuple(dotted.split(".")))
    default = None if default is _MISSING else default
    if layer == "machine":
        change["widens"] = _widens(dotted, before, default)
        change["widensTo"] = default
        return change
    held = _dig(global_cfg, tuple(dotted.split(".")))
    held = None if held is _MISSING else held
    change["globalValue"] = held
    if dotted in crew_state.PERSONAL_KEYS:
        now = crew_state.effective_personal(dotted, None, held, default)[0]
        was = crew_state.effective_personal(dotted, before, held, default)[0]
        change.update(widens=_personal_widens(dotted, was, now), widensTo=now,
                      heldDownBy=None, heldAt=None)
        return change
    change.update(repo_widens(dotted, before, None, held))
    change["widensTo"] = held if held is not None else default
    return change


def plan_global_write(updates, path=None, snapshot=None):
    """What writing `updates` (a flat mapping; a block leaf by leaf) to the
    global file would change. Pure. Returns `(merged, changes)`, a null `after`
    carrying `null`, its meaning. Merge, never replace: unnamed keys survive.
    `value_allowed` judges each leaf (consent keys refused, in a block too) and
    `merged_problems` the merged file; `snapshot` is a `global_snapshot`."""
    problems = _leaf_problems(updates, "machine")
    if problems:
        refused_paths = [p for p in problems if " - " in p]
        suffix = ""
        if refused_paths:
            allowed = sorted(key for key in leaf_paths(default_global_config())
                             if not _consent_refusal(key))
            suffix = f" (allowed: {', '.join(allowed)})"
        raise GlobalWriteRefused(
            "refused at the machine layer: " + "; ".join(problems) + suffix)
    base = (global_snapshot(path) if snapshot is None else snapshot)[0]
    return _plan_on(base, updates, "machine", _global_label(path))


def write_global_config(updates, path=None, expect=None):
    """Apply `plan_global_write` to disk; returns `(merged, changes)`. The ONLY
    crew writer outside the repo, reached after the user saw the plan and said
    go. Compare-and-swap (T-0075): re-planned on the bytes `update_json` reads
    under its lock; `expect` (a digest or `ABSENT`) refuses a changed file; an
    OS error is a `GlobalWriteRefused`. Creates `~/.claude/crew/`; replaced by
    sibling-fsync-replace, never "w" on the live file."""
    real_path = _global_label(path)
    merged, changes = plan_global_write(updates, real_path)
    if not changes:
        return merged, changes
    out = {}

    def _mutate(parsed):
        out["plan"] = _plan_on(parsed, updates, "machine", real_path)
        if not out["plan"][1]:
            return None
        # crew 1.3.125: the receipt backing guards.git.allow as the file is now,
        # read under the lock, so `_after` can re-bind it to the new bytes.
        out["gitallow"] = crew_gitallow.backing(real_path, global_path=real_path)
        crew_backup.backup(real_path)   # T-0050: under the lock, before the replace
        return out["plan"][0]

    def _after(_written):
        _carry_git_allow(real_path, out)

    def _no_repeat(raw):
        # The bytes `update_json` parsed under the lock, not only the planned
        # snapshot's (review 3), and not a second read of the file (review 4).
        _refuse_repeated_key(real_path, raw)
    try:
        crew_config_files.update_json(real_path, _mutate, expect=expect,
                                      create=True, after=_after, check_raw=_no_repeat)
    except crew_backup.BackupError as exc:
        raise WriteBackupRefused(str(exc)) from exc
    except crew_config_files.Conflict as exc:
        raise GlobalWriteConflict(str(exc)) from exc
    except (crew_config_files.Busy, crew_config_files.Unreadable) as exc:
        raise GlobalWriteRefused(f"{exc}; nothing written") from exc
    except OSError as exc:
        raise GlobalWriteRefused(f"{real_path}: {crew_config_files.os_error_text(exc)}; nothing written (its "
                                 "directory, its lock or the write itself failed at the OS; check the "
                                 "directory)") from exc
    _revoke_human_only("machine", real_path, out["plan"][1], path)
    return out["plan"]


# --- Writing the repo file (T-0075) -----------------------------------------


class RepoWriteRefused(Exception):
    """A requested repo write named a key or value the repo layer may not set."""


class RepoWriteConflict(RepoWriteRefused):
    """`.crew/config.json` changed since the caller read it; nothing written."""


class WriteBackupRefused(GlobalWriteRefused, RepoWriteRefused):
    """T-0050: the pre-write backup (`crew_backup.backup`) failed, so nothing
    was written. Either layer's refusal, so every caller that already refuses
    on those refuses on this; the CLI maps it to exit 4."""


# Paths the repo writer refuses, by prefix, each with the reason it prints.
# `platform` is platform-sync's: it rewrites the block every SessionStart.
# `schema` is the file's layout version, not a setting. `scope.*` is the
# approval and scope guard's trust root, and `.crew/config.json` is untracked,
# so a write through a one-command CLI is a write the Stop-time completion
# audit (which diffs tracked files) never sees -- a session could disarm its
# own guard. It stays a hand edit by the owner, or `/crew:init`.
REPO_REFUSED = {
    "verifyTrust.autoOwners": (
        "machine-only trust root of the verify gate; a repo value would do nothing "
        "and no repo may widen it"),
    "platform": "written only by platform-sync, which repairs it every "
                "SessionStart",
    "schema": "the file's layout version, set by /crew:init and "
              "/crew:migrate; not a setting",
    "scope.mode": "the scope guard's trust root; a session must not be able "
                  "to disarm its own guard, so it stays a hand edit by the "
                  "owner or /crew:init",
    "scope.allowCliApproval": "decides which approvals the scope guard "
                              "accepts; a hand edit by the owner only",
    "approvals.run": "read from the machine file only, and written there by "
                     "hand (open ~/.claude/crew/config.json); a repo value "
                     "would do nothing",
}
# The hand-edit hint (#624) is appended, never written into the entry above: that
# entry's text is a sabotage anchor (sabotage_config.py). The append is guarded: that
# mutation deletes the entry, and an unguarded `+=` would raise a KeyError at import,
# so the suite would fail at collection instead of on its own assertion.
if "scope.allowCliApproval" in REPO_REFUSED:
    REPO_REFUSED["scope.allowCliApproval"] += (
        ": in this repo's .crew/config.json set "
        '"scope": {"allowCliApproval": true}')
# From the tuple, never written out: their readers consult the machine file
# only, so a repo value would be a narrowing the run never applies.
REPO_REFUSED.update({
    path: "read from the machine-global file only; a repo value would do "
          "nothing"
    for path in _AUTOCLEAR_MACHINE_ONLY_PATHS + _PRODUCTION_MACHINE_PATHS
})

# Keys whose readers ARM only from the machine file. A repo may veto them
# (`false`) or clear its own veto (`null`), never arm them.
REPO_VETO_ONLY = {"context.autoClear.enabled", "resume.auto"}
REPO_VETO_ONLY.add("context.autoClear.wrapUp")  # T-0017: the same rule as `enabled`


def is_repo_veto(value):
    """True for exactly `false` and `null`, by identity.

    Not `value in (False, None)`: `0 == False` in Python, so that test lets
    `0` and `0.0` through, and the readers (`crew_autocycle`, `crew_resume`)
    compare with `is False`, so a written `0` vetoes nothing."""
    return value is False or value is None

# Repo-layer values that grant something, beside the ratchet and the personal
# keys (`_PERSONAL_NOTES`, by rank). Keyed on (path, value); the note is the
# `!` line's text.
_REPO_WIDENING = {
    ("verifyGate", False): (
        "the verify gate stops holding the session at Stop for unverified "
        "changed paths"),
    ("scope.mode", "off"): (
        "the plan-approval scope guard and the completion audit stand down: "
        "edits outside an approved plan's Touch list are no longer blocked"),
}


def _repo_refusal(dotted):
    for prefix, reason in REPO_REFUSED.items():
        if dotted == prefix or dotted.startswith(prefix + "."):
            return reason
    # A parent of a hand-edit key only (CLDDEV-171 review 3), naming the key
    # asked for: `--unset scope` or `--unset context` keeps "not a settable
    # leaf", not the reason of some child of it.
    for key in MACHINE_HAND_EDIT:
        if key in REPO_REFUSED and key.startswith(dotted + "."):
            return f"it holds {key}, {REPO_REFUSED[key]}"
    return None


def is_repo_path(dotted):
    """True when `dotted` is a LEAF a repo file may set: a known leaf, an
    open table such as `qa.roles`, or anything under one -- never a block,
    which would slip past every per-key rule (`scope: {}` drops `scope.mode`).
    """
    return _shape(dotted) in ("leaf", "open")


def repo_widens(dotted, before, after, global_value):
    """`{"widens", "heldDownBy", "heldAt"}` for a repo-layer change, plus
    `widensTo` (the value in force after) for a personal key, and `inForce`
    (the inherited machine value) for a repo `null` on a `_RATCHETED` key.

    A ratcheted key compares what is IN FORCE before and after, by rank: a
    repo `block` -> `allow` under a machine `allow` widens, and the same edit
    under a machine `block` does not -- the machine holds it down, and that is
    named instead. `pm.authority` resolves by precedence, so its effective
    value before is the repo's own, else the machine's. Anything else widens
    only when `(dotted, after)` is in `_REPO_WIDENING`.
    """
    out = {"widens": False, "heldDownBy": None, "heldAt": None}
    if dotted in crew_state.PERSONAL_KEYS:
        default = _dig(_default_template(), tuple(dotted.split(".")))
        default = None if default is _MISSING else default
        was = crew_state.effective_personal(dotted, before, global_value, default)[0]
        now, held = crew_state.effective_personal(dotted, after, global_value, default)
        out["widens"] = _personal_widens(dotted, was, now)
        # What takes effect, which a `null` (silent) repo value is not: the
        # `!` line names this, as `_unset_change` does for a removal.
        out["widensTo"] = now
        if held == "global":
            out["heldDownBy"], out["heldAt"] = "global", now
        return out
    spec = crew_state.ratchet_spec(dotted)
    if spec is not None:
        _tiers, _normalise, rank = spec
        was = crew_state.effective_ratcheted(dotted, before, global_value)
        now = crew_state.effective_ratcheted(dotted, after, global_value)
        out["widens"] = rank(now) > rank(was)
        if rank(after) > rank(now):
            out["heldDownBy"], out["heldAt"] = "global", now
        return out
    if dotted in _RATCHETED:
        rank = _RATCHETED[dotted][0]
        was = before if before is not None else global_value
        # T-0103: a repo `null` inherits the machine value (`null_means`), so
        # what takes effect is that value. `inForce` carries it for the `!`
        # line's note; the printed token stays the written `null`.
        in_force = after if after is not None else global_value
        out["widens"] = rank(in_force) > rank(was)
        if after is None:
            out["inForce"] = in_force
        return out
    out["widens"] = _consent_widening(dotted, after) and before != after
    return out


def _consent_widening(dotted, value):
    """True when `(dotted, value)` is a `_REPO_WIDENING` grant. A list or dict
    value cannot be one, and cannot be looked up either (unhashable)."""
    if isinstance(value, (list, dict)):
        return False
    return (dotted, value) in _REPO_WIDENING


def repo_config_path(root):
    return os.path.join(root, ".crew", "config.json")


def _repo_unreadable(path, exc):
    if exc.kind == "absent":
        return RepoWriteRefused(
            f"no {path} - nothing to write into. Run /crew:init to set this "
            "repo up, or, if .crew/ exists, start a session so platform-sync "
            "heals it with the built-in defaults")
    if exc.kind == "duplicate":
        # R-05 review round 3: a rewrite would erase a tier conflict.
        return RepoWriteRefused(f"{exc}; left untouched")
    if exc.kind == "unparsable":
        return RepoWriteRefused(
            f"{exc}; left untouched. Start a session so platform-sync backs it "
            "up to config.json.broken and heals it, or fix it by hand")
    return RepoWriteRefused(
        f"{path} is not a config (an empty or non-object JSON value); left "
        "untouched. Start a session so platform-sync heals it")


def repo_snapshot(root):
    """`(parsed, raw, digest)` of `.crew/config.json`, strictly, or
    `RepoWriteRefused` -- never `load_config`'s `{}` collapse, which would
    create a config from one key or destroy the only copy of a broken one."""
    path = repo_config_path(root)
    try:
        parsed, raw = crew_config_files.read_strict(path, for_write=True)
    except crew_config_files.Unreadable as exc:
        raise _repo_unreadable(path, exc) from exc
    return parsed, raw, crew_config_files.digest(raw)


def plan_repo_write(root, updates, global_path=None, snapshot=None,
                    machine=None):
    """What writing `updates` to the repo's `.crew/config.json` would change.

    Pure. Returns `(merged, changes)`, each change carrying `widens`,
    `heldDownBy`, `heldAt`, and `null` (its meaning) for a null `after`;
    `snapshot` is a `repo_snapshot` and `machine` a `machine_view` (the
    widening marks read both). Every LEAF `value_allowed` refuses is refused
    before the file is read, then the merged file is judged whole.
    """
    problems = _leaf_problems(updates, "repo")
    if problems:
        raise RepoWriteRefused("refused at the repo layer: "
                               + "; ".join(problems))
    parsed = (repo_snapshot(root) if snapshot is None else snapshot)[0]
    global_cfg = (machine_view(global_path) if machine is None else machine)[0]
    return _plan_on(parsed, updates, "repo", repo_config_path(root), global_cfg)


def machine_view(global_path=None):
    """`(filtered_cfg, state_digest)` of the machine file from ONE read: what
    a repo plan judges widening against, and the digest that binds it."""
    parsed, state = crew_config_files.read_tolerant(_global_label(global_path))
    return filter_global(parsed)[0], state


def write_repo_config(root, updates, global_path=None, expect=None,
                      expect_global=None):
    """Apply `plan_repo_write` to disk; returns `(merged, changes)`. The same
    compare-and-swap (`RepoWriteConflict`), keeping CRLF and BOM; never creates
    the file. The machine file is bound too: read under its lock, always taken
    before the repo lock, and `expect_global` refuses one that changed since.
    An OS error (either lock, the machine directory, the write) is refused."""
    merged, changes = plan_repo_write(root, updates, global_path)
    if not changes:
        return merged, changes
    real_path = repo_config_path(root)
    out = {}

    def _mutate(parsed):
        global_cfg, machine = machine_view(global_path)
        if expect_global is not None and expect_global != machine:
            raise crew_config_files.Conflict(
                f"the machine-global file {_global_label(global_path)} changed "
                f"since it was read (digest {machine}, expected {expect_global})"
                "; the widening marks read it, so nothing written. Re-run")
        out["plan"] = _plan_on(parsed, updates, "repo", real_path, global_cfg)
        if not out["plan"][1]:
            return None
        crew_backup.backup(real_path)   # T-0050: under the lock, before the replace
        return out["plan"][0]
    try:
        with crew_config_files.machine_lock(_global_label(global_path)):
            crew_config_files.update_json(real_path, _mutate, expect=expect)
    except crew_backup.BackupError as exc:
        raise WriteBackupRefused(str(exc)) from exc
    except crew_config_files.Conflict as exc:
        raise RepoWriteConflict(str(exc)) from exc
    except crew_config_files.Unreadable as exc:
        raise _repo_unreadable(real_path, exc) from exc
    except crew_config_files.Busy as exc:
        raise RepoWriteRefused(f"{exc}; nothing written") from exc
    except OSError as exc:
        raise RepoWriteRefused(f"{crew_config_files.os_error_text(exc)}; nothing written (the machine-global "
                               "directory, a lock or the write failed at the OS)") from exc
    _revoke_human_only("repo", real_path, out["plan"][1], global_path)
    return out["plan"]


# --- crew 1.3.9: the human-only opt-out -------------------------------------


def _revoke_human_only(layer, path, changes, global_path):
    """After a crew write sets a `humanOnly` key back (the only values a
    writer may set there: `true`, or a machine `null` / removal), record a
    revocation so an earlier double-confirmed `false` at this file no longer
    counts if a `false` reappears there by any other route."""
    for change in changes or ():
        if crew_humanonly.is_path(change.get("path")) or change.get("path") == crew_gitallow.KEY:
            crew_humanonly.revoke(layer, path, change["path"], global_path=global_path)


def _carry_git_allow(machine_path, out):
    """After a crew write to the machine file (under its lock): re-bind the
    `guards.git.allow` receipt that backed the file before it (`out
    ["gitallow"]`) to the bytes just written, unless the write changed that
    key itself (a write to "off" or null revokes it instead). A hand edit
    never passes here, so it still reads as off (`crew_gitallow.settings`)."""
    before = out.get("gitallow")
    changes = (out.get("plan") or ({}, []))[1]
    if before is None or any(c.get("path") == crew_gitallow.KEY for c in changes or ()):
        return
    crew_gitallow.rebind(machine_path, before, global_path=machine_path)


def apply_confirmed_optout(layer, dotted, path, expect, global_path=None, value=False,
                           binding_out=None):
    """Write `dotted: value` into the config file at `path` (`layer` is
    `machine` or `repo`): a `humanOnly` key's `false`, or (crew 1.3.125) a
    machine `guards.git.allow` value. The one writer that bypasses
    `crew_humanonly.write_refusal` and `crew_gitallow.write_refusal`, and only
    `crew_confirm_config` calls it, once a proposal has its two user-prompt
    confirmations. `expect` is the file's state digest when the change was
    proposed: a file that changed since is refused
    (`crew_config_files.Conflict`), never merged over. Returns `(merged, changes)`.

    crew 1.3.125: for `guards.git.allow`, `binding_out` (a dict) receives
    `"binding"`, the machine file's `crew_gitallow.file_binding` as this
    write left it, read under the same lock; the receipt carries it. Any other
    machine-layer change re-binds an existing `guards.git.allow` receipt, as
    `write_global_config` does."""
    if crew_humanonly.is_path(dotted):
        if value is not False:
            raise ValueError(f"{dotted} is only ever confirmed to false")
    elif dotted == crew_gitallow.KEY:
        if layer != "machine" or crew_gitallow.normalise(value) in (None, crew_gitallow.OFF):
            raise ValueError(f"{dotted} is confirmed only in the machine file, to \"all\" or "
                             "a list of git subcommand names")
    else:
        raise ValueError(f"{dotted} is not a key that needs a double confirmation")
    if layer not in ("machine", "repo"):
        raise ValueError(f"unknown layer {layer!r}")
    out = {}

    def _mutate(parsed):
        global_cfg = None if layer == "machine" else machine_view(global_path)[0]
        out["plan"] = _plan_on(parsed, {dotted: value}, layer, path, global_cfg)
        if not out["plan"][1]:
            return None
        if layer == "machine" and dotted != crew_gitallow.KEY:
            out["gitallow"] = crew_gitallow.backing(path, global_path=path)
        crew_backup.backup(path)
        return out["plan"][0]

    def _after(written):
        if dotted == crew_gitallow.KEY:
            if isinstance(binding_out, dict):
                binding_out["binding"] = crew_gitallow.file_binding(written)
        else:
            _carry_git_allow(path, out)
    def _no_repeat(raw):
        # Review 3/4: the bytes update_json parsed under the lock. The proposal
        # refuses such a file too (`crew_confirm_config.propose`), but this is
        # the check every caller of this writer passes through.
        _refuse_repeated_key(path, raw)
    if layer == "machine":
        crew_config_files.update_json(path, _mutate, expect=expect, create=True, after=_after,
                                      check_raw=_no_repeat)
    else:
        lock = crew_config_files.machine_lock(_global_label(global_path))
        with lock:
            crew_config_files.update_json(path, _mutate, expect=expect)
    return out.get("plan", ({}, []))


def widening_note(dotted, after):
    """The `!` line's text for a widening change at `dotted`."""
    if dotted in crew_state.PERSONAL_KEYS:
        return personal_widening_note(dotted, after)
    if dotted.startswith(_OVERRIDE_PREFIX):
        dotted = "guards." + dotted[len(_OVERRIDE_PREFIX):]
    if dotted in _RATCHETED:
        _, normalise, notes = _RATCHETED[dotted]
        return notes[normalise(after)]
    return _REPO_WIDENING[(dotted, after)] if _consent_widening(dotted, after) else ""


def print_changes(changes):
    """The change lines both writers' CLIs print, `!` and held-down included."""
    for change in changes:
        after = "(removed)" if change.get("unset") else json.dumps(change["after"])
        print(f"  {change['path']}: {json.dumps(change['before'])} -> {after}"
              + (f"  (null {change['null']})" if change.get("null") else ""))
        if change["widens"] and (change.get("unset") or "widensTo" in change):
            # A repo removal on a `_RATCHETED` key carries `inForce` (T-0103).
            granted = change.get("widensTo", change.get("inForce"))
            print(f"  ! {change['path']} widens to "
                  f"`{json.dumps(granted).strip(chr(34))}`: "
                  + widening_note(change["path"], granted))
        elif change["widens"] and "inForce" in change:
            # T-0103: a repo `null` is described by the value it inherits;
            # the token stays the written `null`.
            print(f"  ! {change['path']} widens to `null`: "
                  + widening_note(change["path"], change["inForce"]))
        elif change["widens"]:
            print(f"  ! {change['path']} widens to "
                  f"`{json.dumps(change['after']).strip(chr(34))}`: "
                  + widening_note(change["path"], change["after"]))
        if change.get("heldDownBy"):
            unset = (" (unset there, and unset is the floor)"
                     if change.get("globalValue") is None else "")
            print(f"    {change['path']}: held down by the machine-global "
                  f"layer at {change['heldAt']}{unset} - the repo may ask "
                  "for less than the machine allows, never more")
    if not changes:
        print("  nothing to change")


CREW_JSON_NOTICE = (
    "note: .crew/crew.json exists. crew_context, crew_resume and "
    "crew_refresh_check read it before .crew/config.json, so a key set here "
    "may not be the one they use")


# --- The profile, rebuild and restore (T-0050) ------------------------------
#
# The profile is the owner's non-default values, per layer, kept OUTSIDE the
# files it describes: `profile.json` beside the machine-global config, and a
# copy at `<memory.vaultPath>/crew/profile.json` when the global layer names an
# existing vault directory, so it syncs to the owner's other machines. A lost
# or corrupt config is rebuilt from the template plus that profile.
#
# Who writes it: `/crew:config --set` / `--unset` with `--apply` refresh the
# layer they wrote, and `--save-profile --apply` captures on demand. Nothing
# else -- not `heal_config`, platform-sync, `crew_upgrade`, the autoclear setup,
# a rebuild or a restore -- because each of those writes defaults or old bytes,
# and refreshing from them would overwrite the owner's values with crew's.

PROFILE_SCHEMA = 1


class ProfileUnreadable(Exception):
    """A profile copy is present and cannot be read, and no readable copy can
    stand in for it: could not tell, never "no profile" (exit 3)."""


class ProfileAbsent(Exception):
    """No profile copy exists at all."""


class RebuildRefused(Exception):
    """A rebuild, restore or profile write that cannot be planned (exit 2)."""


def profile_path(global_path=None):
    """`profile.json` beside the machine-global config in use."""
    return os.path.join(os.path.dirname(os.path.abspath(_global_label(global_path))),
                        "profile.json")


def vault_profile_path(global_path=None):
    """`<memory.vaultPath>/crew/profile.json`, or None when the resolved
    global `memory.vaultPath` is unset or not an existing directory."""
    kept, _ = filter_global(read_global_config(global_path))
    vault = _dig(kept, ("memory", "vaultPath"))
    if not isinstance(vault, str) or not vault or not os.path.isdir(vault):
        return None
    return os.path.join(vault, "crew", "profile.json")


_SCP_RE = re.compile(r"^(?:[^@/\s]+@)?([^:/\s]+):(?!//)(.+)$")


def normalise_origin(url):
    """`host/path` for a remote URL: credentials and port stripped, scheme and
    host lower-cased, a trailing `.git` and `/` removed, and the scp form
    `host:path` read as `host/path`. None for an empty URL."""
    import urllib.parse  # pylint: disable=import-outside-toplevel
    url = (url or "").strip()
    if not url:
        return None
    match = None if "://" in url else _SCP_RE.match(url)
    if match:
        host, path = match.group(1), match.group(2)
    else:
        parts = urllib.parse.urlsplit(url)
        host, path = parts.hostname or "", parts.path
    path = path.strip("/")
    while path.endswith(".git"):
        path = path[:-4].rstrip("/")
    return f"{host.lower()}/{path}" if host else f"path:{path}"


def profile_key(top):
    """The profile's key for the repo at `top`: its normalised `origin`, or
    `path:<main worktree realpath>` when it has none."""
    origin = crew_common.git_out(top, "config", "--get", "remote.origin.url")
    key = normalise_origin(origin)
    if key:
        return key
    main_root, _problem = crew_common._main_checkout(top)  # pylint: disable=protected-access
    return "path:" + os.path.realpath(main_root or top)


def profile_section(cfg, template):
    """`{dotted: value}`: every leaf of `cfg` that is absent from `template`
    or differs from it. `schema` and `platform.*` are never kept (one is the
    file's layout, the other is re-detected); unknown keys are. Nor is a
    `MACHINE_HAND_EDIT` key or its parent: the owner's hand edit never goes
    into a profile a rebuild could write back (CLDDEV-171 review 2)."""
    out = {}
    for dotted in leaf_paths(cfg):
        if dotted == "schema" or dotted == "platform" or dotted.startswith("platform."):
            continue
        if _near_hand_edit(dotted):
            continue
        value = _dig(cfg, tuple(dotted.split(".")))
        if not _unchanged(_dig(template, tuple(dotted.split("."))), value):
            out[dotted] = copy.deepcopy(value)
    return out


def _read_profile_copy(path):
    """`("ok", profile)`, `("absent", None)` or `("unreadable", why)`."""
    try:
        parsed, _raw = crew_config_files.read_strict(path, allow_empty=True)
    except crew_config_files.Unreadable as exc:
        return ("absent", None) if exc.kind == "absent" else ("unreadable", str(exc))
    if parsed.get("schema") != PROFILE_SCHEMA:
        return "unreadable", f"{path} is not a crew profile (schema {parsed.get('schema')!r})"
    return "ok", parsed


def read_profile(global_path=None):
    """`(profile, note)` from the home copy and the vault copy.

    Both read and agree: the home copy. They differ: the newer `saved_at`,
    and the note names both. One unreadable: the other, and the note says
    so. Present but unreadable with the other absent (or unreadable too):
    `ProfileUnreadable` -- could not tell is never "no profile". Neither
    present: `ProfileAbsent`."""
    home = profile_path(global_path)
    vault = vault_profile_path(global_path)
    copies = [(home, *_read_profile_copy(home))]
    if vault:
        copies.append((vault, *_read_profile_copy(vault)))
    good = [(path, data) for path, state, data in copies if state == "ok"]
    bad = [(path, data) for path, state, data in copies if state == "unreadable"]
    if not good:
        if bad:
            raise ProfileUnreadable("; ".join(why for _p, why in bad))
        raise ProfileAbsent(f"no profile at {home}" + (f" or {vault}" if vault else ""))
    notes = [f"{path} is unreadable ({why}); used {good[0][0]}" for path, why in bad]
    if len(good) == 2 and good[0][1] != good[1][1]:
        newest = max(good, key=lambda item: str(item[1].get("saved_at") or ""))
        notes.append("the profile copies differ: " + ", ".join(
            f"{path} saved_at {data.get('saved_at')}" for path, data in good)
            + f"; used the newer, {newest[0]}")
        return newest[1], "; ".join(notes)
    return good[0][1], "; ".join(notes) or f"profile: {good[0][0]}"


def _now_stamp():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def write_profile(profile, global_path=None):
    """Write `profile` to the home copy and, when configured, the vault copy.
    The text is computed first; every existing copy is backed up before any
    is replaced (`crew_backup.BackupError` refuses all of them). Returns the
    paths written."""
    text = (json.dumps(profile, indent=2, sort_keys=True) + "\n").encode("utf-8")
    targets = [profile_path(global_path)]
    vault = vault_profile_path(global_path)
    if vault:
        targets.append(vault)
    for target in targets:
        crew_backup.backup(target)
    for target in targets:
        os.makedirs(os.path.dirname(target), exist_ok=True)
        crew_config_files.replace_bytes(target, text)
    return targets


def _layer_file(root, layer, global_path=None):
    return repo_config_path(root) if layer == "repo" else _global_label(global_path)


def _layer_template(layer):
    return template_config() if layer == "repo" else global_template_config()


def plan_profile(root, layers, global_path=None):
    """`(profile, sections)`: the profile with each layer in `layers` captured
    from its file now. Refuses a repo file that is absent or unreadable --
    there is nothing to capture -- and a present profile it cannot read, so a
    capture never replaces a profile it could not see."""
    try:
        profile, _note = read_profile(global_path)
        profile = copy.deepcopy(profile)
    except ProfileAbsent:
        profile = {"schema": PROFILE_SCHEMA, "global": None, "repos": {}}
    sections = {}
    for layer in layers:
        if layer == "repo":
            parsed = repo_snapshot(root)[0]
        else:
            parsed = global_snapshot(global_path)[0]
        values = profile_section(parsed, _layer_template(layer))
        entry = {"saved_at": _now_stamp(), "values": values}
        if layer == "repo":
            key = profile_key(root)
            entry["path"] = os.path.realpath(root)
            profile.setdefault("repos", {})[key] = entry
            sections[f"repo {key}"] = values
        else:
            profile["global"] = entry
            sections["global"] = values
    profile["schema"] = PROFILE_SCHEMA
    profile["saved_at"] = _now_stamp()
    return profile, sections


def refresh_profile(layer, root, global_path=None):
    """After a `/crew:config` write at `layer`: re-capture that layer's
    section. Returns the paths written."""
    profile, _sections = plan_profile(root, [layer], global_path)
    return write_profile(profile, global_path)


def profile_drift(root, path=None):
    """`profile drift` findings: a leaf whose value in a config file differs
    from the owner's saved profile for that layer. An absent profile has no
    drift; an unreadable one is named."""
    try:
        profile, _note = read_profile(path)
    except ProfileAbsent:
        return []
    except ProfileUnreadable as exc:
        return [{"kind": "profile drift", "path": None,
                 "detail": f"profile drift: could not tell, the profile is unreadable ({exc})"}]
    out = []
    repo_entry = (profile.get("repos") or {}).get(profile_key(root))
    for layer, entry in (("global", profile.get("global")), ("repo", repo_entry)):
        if not isinstance(entry, dict) or not isinstance(entry.get("values"), dict):
            continue
        if layer == "repo":
            cfg = crew_state.load_config(root)
        else:
            cfg = read_global_config(path)
        now = profile_section(cfg, _layer_template(layer))
        saved = entry["values"]
        for dotted in sorted(set(now) | set(saved)):
            file_value = now.get(dotted, _dig(_layer_template(layer), tuple(dotted.split("."))))
            saved_value = saved.get(dotted, _dig(_layer_template(layer), tuple(dotted.split("."))))
            if _unchanged(file_value, saved_value):
                continue
            show = ["(absent)" if v is _MISSING else json.dumps(v)
                    for v in (file_value, saved_value)]
            out.append({"kind": "profile drift", "path": dotted, "detail": (
                f"profile drift ({layer}): {dotted} file={show[0]} profile={show[1]}")})
    return out


# The bytes a plan saw when the file could not be read at all: equal to no
# later read, so the write under the lock refuses (`_replace_layer_file`).
_UNREADABLE = object()


def _seen_bytes(path):
    """The file's bytes; None when absent; `_UNREADABLE` on any other OS error."""
    try:
        with open(path, "rb") as handle:
            return handle.read()
    except FileNotFoundError:
        return None
    except OSError:
        return _UNREADABLE


def _file_state(path):
    """`(state, parsed, raw, seen)` from ONE read: `ok`, `absent` or
    `corrupt (N bytes)`; `raw` is the bytes when they parse (else None), and
    `seen` the bytes read whatever they hold, which the write under the lock
    compares against (CLDDEV-171 review 4)."""
    seen = _seen_bytes(path)
    if seen is None:
        return "absent", {}, None, None
    if seen is _UNREADABLE:
        return "corrupt (? bytes)", {}, None, seen
    parsed, problem, _kind = crew_config_files._parse(seen, allow_empty=True)  # pylint: disable=protected-access
    if problem:
        return f"corrupt ({len(seen)} bytes)", {}, None, seen
    return "ok", parsed, seen, seen


def _diff_changes(before_cfg, after_cfg, layer, global_cfg):
    """Every leaf that differs between two whole files, as planner changes."""
    changes = []
    paths = list(dict.fromkeys(leaf_paths(before_cfg) + leaf_paths(after_cfg)))
    for dotted in paths:
        parts = tuple(dotted.split("."))
        before, after = _dig(before_cfg, parts), _dig(after_cfg, parts)
        if before is not _MISSING and _unchanged(before, after):
            continue
        change = {"path": dotted, "before": None if before is _MISSING else before,
                  "after": None if after is _MISSING else after}
        if after is _MISSING:
            change["unset"] = True
        if layer == "machine":
            change["widens"] = _widens(dotted, before, change["after"])
        else:
            held = _dig(global_cfg, parts)
            change.update(repo_widens(dotted, change["before"], change["after"],
                                      None if held is _MISSING else held))
        changes.append(change)
    return changes


def plan_rebuild(root, layer, use_profile=True, global_path=None):
    """`(target_text, changes, notes)` for `--rebuild --repo|--global`.
    `_plan_rebuild` without the bytes it read."""
    return _plan_rebuild(root, layer, use_profile, global_path)[:3]


def _plan_rebuild(root, layer, use_profile=True, global_path=None):
    """`(target_text, changes, notes, seen)` for `--rebuild --repo|--global`,
    `seen` being the current file's bytes the plan read (`_file_state`). Pure:
    reads, never writes.

    The target is the layer's template plus the profile's values for it (a
    repo by `profile_key`). A readable current repo file's `platform` block
    or a machine file's `verifyTrust` is carried over, and so is each `MACHINE_HAND_EDIT` block (`approvals.run`)
    at either layer: a profile or template value there is ignored, so a
    rebuild never writes, re-arms or widens the owner's hand edit (CLDDEV-171
    review 2). `notes` names the current file's state (ok, absent, or
    corrupt with its size) and where the profile came from. Raises
    `ProfileUnreadable` (exit 3), `ProfileAbsent` without `--no-profile`, and
    `RebuildRefused` for a repo with no `.crew/` or a target crew would
    refuse to write."""
    if layer not in ("repo", "machine"):
        raise RebuildRefused("--rebuild needs --repo or --global")
    if layer == "repo" and not os.path.isdir(os.path.join(root, ".crew")):
        raise RebuildRefused(f"{root} has no .crew/ directory; run /crew:init to set it up")
    path = _layer_file(root, layer, global_path)
    state, current, raw, seen = _file_state(path)
    target = _layer_template(layer)
    expected_trust = _MISSING
    if layer == "machine":
        # Only the current file or, if absent, the disabled template default.
        expected_trust = current.get("verifyTrust", target["verifyTrust"])
        target["verifyTrust"] = copy.deepcopy(expected_trust)
    notes = [f"current {path}: {state}"]
    if use_profile:
        profile, source = read_profile(global_path)
        notes.append(source)
        if layer == "repo":
            key = profile_key(root)
            entry = (profile.get("repos") or {}).get(key)
            if entry is None:
                notes.append(f"the profile holds no values for {key}; the template alone")
        else:
            entry = profile.get("global")
        values = (entry or {}).get("values") or {}
        ignored = sorted(dotted for dotted in values if _near_hand_edit(dotted))
        if ignored:
            notes.append("ignored from the profile (a hand edit; no crew writer "
                         "sets it): " + ", ".join(ignored))
        for dotted, value in values.items():
            if _near_hand_edit(dotted) or (layer == "machine" and dotted.partition(".")[0] == "verifyTrust"):
                continue
            if _under_opaque(dotted):
                # R-05 (D8), review round 4: a profile key UNDER `tiers` cannot
                # be split on `.` (`workflow:deploy.yml`), so it is refused
                # here as every other write path refuses it.
                raise RebuildRefused(
                    f"the profile holds {dotted!r} - {OPAQUE_REFUSAL}; fix or "
                    "re-capture the profile (--save-profile)")
            if dotted in _OPAQUE_TABLES and not isinstance(value, dict):
                # Review round 5: the whole-map type check `--set` makes
                # (`value_allowed`). A profile `tiers: null` would otherwise
                # replace a valid map with one the reader calls unreadable.
                raise RebuildRefused(
                    f"the profile holds {dotted} = {value!r}, not a JSON object; "
                    "fix or re-capture the profile (--save-profile)")
            _set_path(target, dotted.split("."), copy.deepcopy(value))
    else:
        notes.append("--no-profile: the template alone")
    if layer == "repo" and isinstance(current.get("platform"), dict):
        target["platform"] = copy.deepcopy(current["platform"])
    source = _hand_edit_source(current, raw)
    for key in _carry_hand_edit(target, source):
        notes.append(f"{key}: carried over unchanged from the current file (a hand edit)")
    notes.extend(_not_carried(current, source))
    global_cfg = machine_view(global_path)[0]
    problems = merged_problems(target, set(), "the rebuilt file", layer,
                               expected_trust=expected_trust)
    if problems:
        raise RebuildRefused("the rebuilt file would be refused: " + "; ".join(problems))
    text = json.dumps(target, indent=2) + "\n"
    return text, _diff_changes(current, target, layer, global_cfg), notes, seen


def _replace_layer_file(root, layer, data, seen, global_path=None):
    """Back up, then replace, the layer's file with `data`, under its lock.
    `crew_backup.BackupError` refuses with nothing written.

    `seen` is the bytes the plan read (`_file_state`; None for no file). The
    plan runs outside the lock, so under it the file is read again and a
    file that changed since is `RebuildRefused` with nothing written
    (CLDDEV-171 review 4): an owner's hand edit that turned `approvals.run`
    off between the plan and the lock is never written back on. A write by a
    tool that takes no crew lock, landing between that compare and the
    replace, is not seen: the direct-edit caveat the docs state."""
    path = _layer_file(root, layer, global_path)
    if layer == "machine":
        lock = crew_config_files.machine_lock(path)
    else:
        lock = crew_config_files.Lock(path)
    with lock:
        now = _seen_bytes(path)
        if seen is _UNREADABLE or now is _UNREADABLE or now != seen:
            raise RebuildRefused(
                f"{path} changed after the plan read it (or cannot be read); "
                "nothing written. Re-run to plan against the current file")
        stamp = crew_backup.backup(path)
        crew_config_files.replace_bytes(path, data)
    return path, stamp


def apply_rebuild(root, layer, use_profile=True, global_path=None):
    """Write `plan_rebuild`'s target: the old bytes (corrupt ones included)
    are backed up first. Returns `(path, stamp, changes, notes)`."""
    text, changes, notes, seen = _plan_rebuild(root, layer, use_profile, global_path)
    path, stamp = _replace_layer_file(root, layer, text.encode("utf-8"), seen, global_path)
    return path, stamp, changes, notes


def plan_restore(root, layer, stamp, global_path=None, force_invalid=False):
    """`(data, changes)` for `--restore <stamp>`. `_plan_restore` without the
    bytes it read."""
    return _plan_restore(root, layer, stamp, global_path, force_invalid)[:2]


def _plan_restore(root, layer, stamp, global_path=None, force_invalid=False):
    """`(data, changes, seen)` for `--restore <stamp>`: the stamped bytes, what
    they change, and the current file's bytes the plan read (`_file_state`),
    which the write compares under its lock. The stamped bytes and what
    they change. `crew_backup.BackupError` for an unknown or malformed stamp.

    Stamped bytes that are not a JSON object have no diff to show, and an
    empty one would read "nothing to change" over a write that breaks the
    file: `RebuildRefused` unless `force_invalid`, and then `changes` is
    `None` -- "could not tell", never `[]`.

    The current file's `MACHINE_HAND_EDIT` blocks (`approvals.run`) are kept,
    not the stamp's (CLDDEV-171 review 2): a restore never writes, re-arms or
    widens the owner's hand edit. When the stamp's block already equals the
    current one, the stamped bytes are written as they are; otherwise the
    restored object is written with the current block in its place."""
    if layer == "repo" and not os.path.isdir(os.path.join(root, ".crew")):
        raise RebuildRefused(f"{root} has no .crew/ directory")
    path = _layer_file(root, layer, global_path)
    data = crew_backup.read_backup(path, stamp)
    try:
        restored = json.loads(data.decode("utf-8-sig"))
    except ValueError:
        restored = None
    _state, current, raw, seen = _file_state(path)
    if not isinstance(restored, dict):
        if not force_invalid:
            raise RebuildRefused(
                f"backup {stamp}: {INVALID_STAMP}; restoring it would replace "
                f"{path} with a file nothing can read. Pass --force-invalid to "
                "restore it anyway")
        return data, None, seen
    disabled = crew_state.VERIFY_TRUST_MACHINE_DEFAULTS
    if (layer == "machine" and "verifyTrust" in restored
            and not _same_trust(disabled, restored)
            and not _same_trust(current.get("verifyTrust", disabled), restored)):
        raise RebuildRefused(
            f"backup {stamp} would widen {_consent_refusal('verifyTrust')}. "
            "A missing or corrupt machine file counts as having no trusted owners.")
    kept = copy.deepcopy(restored)
    _carry_hand_edit(kept, _hand_edit_source(current, raw))
    if any(_canonical(_dig(kept, tuple(key.split(".")))) !=
           _canonical(_dig(restored, tuple(key.split("."))))
           for key in MACHINE_HAND_EDIT):
        why = crew_config_files.repeated_key(data)
        if why:
            # Review 3: re-serialising keeps one value of each repeated key, so
            # a tier conflict (or any other repeat) would silently change.
            raise RebuildRefused(
                f"backup {stamp} holds a {why}; restoring it would rewrite it "
                "with the current file's approvals.run block, and a rewrite "
                "keeps only one value of a repeated key. Nothing written: "
                "restore another backup, or copy this one back by hand")
        restored = kept
        data = (json.dumps(restored, indent=2) + "\n").encode("utf-8")
    return data, _diff_changes(current, restored, layer, machine_view(global_path)[0]), seen


def _canonical(value):
    """A comparable form of a JSON value (`_MISSING` included), type-strict:
    `json.dumps` tells `1` from `true` and keeps list order."""
    return "<missing>" if value is _MISSING else json.dumps(value, sort_keys=True)


INVALID_STAMP = "the stamped file is not valid JSON (or not a JSON object)"


def apply_restore(root, layer, stamp, global_path=None, force_invalid=False):
    """Back up the current file, then write the stamped bytes. Returns
    `(path, stamp_of_the_current_file)`."""
    data, _changes, seen = _plan_restore(root, layer, stamp, global_path, force_invalid)
    return _replace_layer_file(root, layer, data, seen, global_path)


# --- CLI -------------------------------------------------------------------


def _print_tiers_row(row, width):
    """R-05: the `tiers` row, one line per target with its EFFECTIVE tier and
    the reason (`crew_tiers`); a repo entry that asked for less is named."""
    count = len(row["tiers"])
    print(f"{'tiers'.ljust(width)}  {row['source'].ljust(8)}  "
          + (f"{count} target(s), report-only" if count else
             "no targets: every target is unknown (report-only)"))
    # Every line here is one physical line: `crew_tiers.show` escapes a newline
    # or other control character a repo-written name may hold.
    for problem in row.get("problems") or ():
        print(f"  ! {problem}")
    for line in row["lines"]:  # `target  tier  (reason)`, rendered by crew_tiers
        print(f"  {line}")
    for line in row.get("ignoredLines") or ():
        print(f"  ! {line}")


def _print_explain(rows, root=".", all_keys=False, findings=None):
    print(_repo_layer_line(root))
    width = max((len(r["path"]) for r in rows), default=4)
    print(f"{'key'.ljust(width)}  source    value")
    narrowed, ignored = [], []
    for row in rows:
        if row["path"] == "tiers" and "tiers" in row:
            _print_tiers_row(row, width)
            continue
        marks = (["repo-only"] if row.get("repoOnly") else []) + (
            [f"held down by {row['heldDownBy']}"] if row.get("heldDownBy") else [])
        print(f"{row['path'].ljust(width)}  {row['source'].ljust(8)}  "
              f"{json.dumps(row['value'])}"
              + (f"  ({', '.join(marks)})" if marks else ""))
        if row.get("heldDownBy"):
            narrowed.append(row)
        if "repoIgnored" in row:
            ignored.append(row)
    # THE NARROWING SOURCE, named, on its own lines. A ratcheted key is the one
    # place in this table where the value shown is not the value either layer
    # asked for, and a `source` column alone cannot say so -- it has one slot
    # and there are two facts. Without this a user who set `allow` in a repo
    # and sees `block` has been told nothing about why, which is the state the
    # `heldDownBy` field was added to `resolve_install_policy` to prevent and
    # which this report then reproduced anyway by not printing it.
    for row in narrowed:
        print()
        print(f"! {row['path']}: repo asks `{row['repo']}`, machine-global "
              f"asks `{row['global']}` -> `{row['value']}`")
        print(f"  The {row['heldDownBy']} layer is holding this down. These "
              "keys take the NARROWER of the two")
        print("  layers, never the repo's: a cloned repo may ask for less "
              "than your machine allows")
        print("  and be obeyed, and may ask for more and be refused.")
    unmigrated = sorted({layer for row in rows
                         for layer in row.get("unmigrated", ())})
    if unmigrated:
        print()
        print("! guards: unmigrated: run /crew:migrate. The "
              + " and ".join(unmigrated) + " layer still holds per-guard keys "
              "(guards.<name>); they are read as guards.overrides.<name> and "
              "not written.")
    conflicts = sorted({layer for row in rows
                        for layer in row.get("conflicts", ())})
    if conflicts:
        print("! guards: the " + " and ".join(conflicts) + " layer holds both "
              "a per-guard key and a profile or override for the same guard; "
              "the NARROWER wins.")
    # A repo-level onlyRepos/onlySessions is not merely lower precedence --
    # the hooks that narrow auto-clear never read it at all, so printing it
    # unlabelled would claim a restriction that is not in force.
    for row in ignored:
        print()
        print(f"! {row['path']}: repo asks `{row['repoIgnored']}`, but only "
              "the machine-global file's value is ever read for this key")
        print(f"  -> `{row['value']}` is in force. A repo cannot narrow or "
              "widen auto-clear's onlyRepos/onlySessions for itself.")
    if all_keys:
        print()
        print("Every key. `repo-only` keys are never read from the global "
              "file; personal and")
        print("ratcheted keys take the stricter of the layers that set them.")
        for finding in findings or ():
            print(f"- {finding['detail']}")
        return
    # Say what this table is NOT, or it reads as the whole resolved config and
    # a reader concludes their `tracker` or `jira.project` is unset.
    print()
    print("These are the keys the global file may set, not the whole config: "
          "a repo")
    print("also sets tracker, jira, platform, graph, tier and roles in "
          ".crew/config.json.")


def _set_layer(root, updates, args):
    """`--set`: plan (and with `--apply`, write) one layer, printing the
    digest of the bytes the plan read so `--apply --expect` can refuse a file
    that changed since. The one CLI path into either file."""
    repo = args.repo
    try:
        if repo:
            snap, machine = repo_snapshot(root), machine_view(args.global_path)
            _, changes = plan_repo_write(root, updates, args.global_path,
                                         snapshot=snap, machine=machine)
        else:
            snap = global_snapshot(args.global_path)
            _, changes = plan_global_write(updates, args.global_path,
                                           snapshot=snap)
        if args.apply:
            _, changes = (write_repo_config(
                root, updates, args.global_path, expect=args.expect,
                expect_global=args.expect_global) if repo else
                          write_global_config(updates, args.global_path,
                                              expect=args.expect))
    except WriteBackupRefused as exc:
        print(f"refused, nothing written: the backup failed ({exc})", file=sys.stderr)
        return 4
    except (RepoWriteRefused, GlobalWriteRefused) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    verb = "wrote" if args.apply else "would write (dry run)"
    print(f"{verb}: {repo_config_path(root) if repo else _global_label(args.global_path)}")
    print(f"digest: {snap[2]}")
    if repo:
        print(f"machine digest: {machine[1]}")
    print_changes(changes)
    if repo and os.path.exists(os.path.join(root, ".crew", "crew.json")):
        print(CREW_JSON_NOTICE)
    if args.apply and changes:
        # T-0050: the owner's saved values follow the write they just made.
        try:
            written = refresh_profile("repo" if repo else "machine", root,
                                      args.global_path)
            print("profile refreshed: " + ", ".join(written))
        except (ProfileUnreadable, crew_backup.BackupError, RepoWriteRefused,
                GlobalWriteRefused, OSError) as exc:
            print(f"warning: the config was written, but the profile was NOT "
                  f"refreshed ({exc}); fix it, then /crew:config --save-profile",
                  file=sys.stderr)
    return 0


def _layer_arg(args):
    """`repo`, `machine`, or None (neither flag given)."""
    return "repo" if args.repo else "machine" if args.global_layer else None


def _print_rebuild(verb, path, changes, notes):
    print(f"{verb}: {path}")
    for note in notes:
        print(f"  {note}")
    print_changes(changes)


def _rebuild(args):
    layer = _layer_arg(args)
    if layer is None:
        print("--rebuild needs --repo or --global", file=sys.stderr)
        return 2
    try:
        if args.apply:
            path, stamp, changes, notes = apply_rebuild(
                args.root, layer, not args.no_profile, args.global_path)
            _print_rebuild("rebuilt", path, changes, notes)
            print(f"backup of the previous file: {stamp or 'none (there was no file)'}")
            return 0
        _text, changes, notes = plan_rebuild(args.root, layer, not args.no_profile,
                                             args.global_path)
        _print_rebuild("would rebuild (dry run; add --apply)",
                       _layer_file(args.root, layer, args.global_path), changes, notes)
        return 0
    except ProfileUnreadable as exc:
        print(f"refused, nothing written: could not tell what your saved values "
              f"are, the profile is unreadable ({exc})", file=sys.stderr)
        return 3
    except ProfileAbsent as exc:
        print(f"refused, nothing written: {exc}. Save one with --save-profile, or "
              "rebuild from the template alone with --no-profile", file=sys.stderr)
        return 2
    except crew_backup.BackupError as exc:
        print(f"refused, nothing written: the backup failed ({exc})", file=sys.stderr)
        return 4
    except (RebuildRefused, crew_config_files.Busy) as exc:
        print(f"refused, nothing written: {exc}", file=sys.stderr)
        return 2


def _restore(args):
    layer = _layer_arg(args)
    if layer is None:
        print("--restore needs --repo or --global", file=sys.stderr)
        return 2
    path = _layer_file(args.root, layer, args.global_path)
    try:
        data, changes, seen = _plan_restore(args.root, layer, args.restore,
                                            args.global_path, args.force_invalid)
    except (crew_backup.BackupError, RebuildRefused) as exc:
        print(f"refused, nothing written: {exc}", file=sys.stderr)
        return 2
    if not args.apply:
        print(f"would restore {args.restore} to {path} (dry run; add --apply)")
        _print_restore_changes(changes)
        return 0
    try:
        _path, stamp = _replace_layer_file(args.root, layer, data, seen, args.global_path)
    except crew_backup.BackupError as exc:
        print(f"refused, nothing written: the backup of the current file failed "
              f"({exc})", file=sys.stderr)
        return 4
    except (crew_config_files.Busy, RebuildRefused) as exc:
        print(f"refused, nothing written: {exc}", file=sys.stderr)
        return 2
    print(f"restored {args.restore} to {path}")
    _print_restore_changes(changes)
    print(f"backup of the file it replaced: {stamp or 'none (there was no file)'}")
    return 0


def _print_restore_changes(changes):
    if changes is None:
        print(f"  ! {INVALID_STAMP}: --force-invalid puts it back byte for "
              "byte; no change list can be shown")
        return
    print_changes(changes)


def _backups(args):
    layer = _layer_arg(args)
    if layer is None:
        print("--backups needs --repo or --global", file=sys.stderr)
        return 2
    path = _layer_file(args.root, layer, args.global_path)
    stamps = crew_backup.list_backups(path)
    print(f"backups of {path} (newest first) in {crew_backup.target_dir(path)}:")
    for stamp in stamps:
        print(f"  {stamp}")
    if not stamps:
        print("  none")
    return 0


def _save_profile(args):
    layer = _layer_arg(args)
    layers = [layer] if layer else ["machine", "repo"]
    if not layer and not os.path.isfile(repo_config_path(args.root)):
        layers = ["machine"]
    try:
        profile, sections = plan_profile(args.root, layers, args.global_path)
        if args.apply:
            written = write_profile(profile, args.global_path)
    except ProfileUnreadable as exc:
        print(f"refused, nothing written: the profile is unreadable ({exc}); "
              "fix or remove it by hand first", file=sys.stderr)
        return 3
    except crew_backup.BackupError as exc:
        print(f"refused, nothing written: the backup failed ({exc})", file=sys.stderr)
        return 4
    except (RepoWriteRefused, GlobalWriteRefused) as exc:
        print(f"refused, nothing written: {exc}", file=sys.stderr)
        return 2
    print(("saved profile: " + ", ".join(written)) if args.apply
          else f"would save profile (dry run; add --apply): {profile_path(args.global_path)}")
    for name, values in sections.items():
        print(f"  {name}: {len(values)} value(s)")
        for dotted, value in values.items():
            print(f"    {dotted} = {json.dumps(value)}")
    return 0


def guide_path(base=None):
    """Return the absolute guide path relative to the scripts directory."""
    if base is None:
        base = os.path.dirname(os.path.abspath(__file__))
    return os.path.normpath(os.path.join(
        os.path.abspath(base), os.pardir, os.pardir, "docs", "configuration", "guide.md"))


def main(argv=None):
    """Report the config layering, or write the global file.

    Reporting exits 0 even when it has findings: a machine with no global
    config is a normal machine, and `/crew:upgrade` reads this output rather
    than its status. Exit 2 is reserved for a usage error or a refused write.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--guide", action="store_true",
                        help="print the absolute path of the configuration guide "
                             "(docs/configuration/guide.md) and exit")
    parser.add_argument("--root", default=os.getcwd())
    parser.add_argument("--global-path", default=None,
                        help="override ~/.claude/crew/config.json (testing)")
    parser.add_argument("--explain", action="store_true",
                        help="every globally-settable key, value and source")
    parser.add_argument("--all", action="store_true",
                        help="with --explain, every key of .crew/config.json, "
                             "repo-only ones marked, and the shadow and "
                             "profile-drift findings")
    parser.add_argument("--check-global", action="store_true",
                        help="findings about the machine-global config")
    parser.add_argument("--check", action="store_true",
                        help="warnings about the repo config (exit 0)")
    parser.add_argument("--inert", action="store_true",
                        help="settings this crew does not act on (exit 0)")
    parser.add_argument("--author-stale", action="store_true",
                        help="the caller compared the recorded dispatch "
                             "against the diff's merge-base and found it "
                             "older; strike the recorded AND the configured "
                             "family")
    parser.add_argument("--models", action="store_true",
                        help="per-role provider, model, family and fallback")
    parser.add_argument("--set", action="append", default=[], metavar="PATH=JSON",
                        help="a global key to set, e.g. pm.authority='\"act\"'")
    parser.add_argument("--apply", action="store_true",
                        help="actually write; without it --set is a dry run")
    parser.add_argument("--repo", action="store_true",
                        help="with --set, --unset, --rebuild, --restore, "
                             "--backups or --save-profile: the repo's "
                             ".crew/config.json instead of the machine-global "
                             "file")
    parser.add_argument("--global", dest="global_layer", action="store_true",
                        help="the machine-global file (the default for --set)")
    parser.add_argument("--unset", action="append", default=[], metavar="PATH",
                        help="remove PATH from the file (a dry run without --apply)")
    parser.add_argument("--rebuild", action="store_true",
                        help="regenerate a lost or corrupt config from the "
                             "template plus your saved profile")
    parser.add_argument("--no-profile", action="store_true",
                        help="with --rebuild, the template alone")
    parser.add_argument("--restore", metavar="STAMP", default=None,
                        help="put a backup back (see --backups)")
    parser.add_argument("--force-invalid", action="store_true",
                        help="with --restore, put back a backup that is not "
                             "valid JSON (refused without it)")
    parser.add_argument("--backups", action="store_true",
                        help="list the layer's backups, newest first")
    parser.add_argument("--save-profile", action="store_true",
                        help="capture your non-default values into "
                             "~/.claude/crew/profile.json")
    parser.add_argument("--expect", metavar="DIGEST", default=None,
                        help="with --set --apply, refuse unless the file's "
                             "sha256 is still DIGEST, or it is still absent "
                             "(`absent`); the dry run prints it")
    parser.add_argument("--expect-global", metavar="DIGEST", default=None,
                        help="with --set --repo --apply, the same for the "
                             "machine file the plan's widening marks read")
    parser.add_argument("--install-plan", metavar="NAME", default=None,
                        help="what crew may do about NAME not being "
                             "installed, under install.policy")
    parser.add_argument("--guard", metavar="NAME", default=None,
                        help="what the command guard must do about NAME "
                             "(" + ", ".join(crew_state.ALL_GUARD_NAMES)
                             + ")")
    parser.add_argument("--command", default="",
                        help="the command being judged, for --guard")
    parser.add_argument("--record", action="store_true",
                        help="with --guard, append the decision to "
                             + crew_state.GUARD_LOG_PATH
                             + " (time, guard, policy, decision, target; "
                             "the command field is `-`)")
    parser.add_argument("--record-command", action="store_true",
                        help="with --guard --record, also write the command "
                             "line itself into the row. Off by default: a "
                             "command can carry anything typed inline")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    if args.guide:
        path = guide_path()
        if not os.path.isfile(path):
            print(f"crew_config.py --guide: could not find the configuration guide at {path}",
                  file=sys.stderr)
            return 1
        print(path)
        return 0

    if args.guard is not None:
        # ONE resolver for both shell flavours. `guard.sh` and `guard.ps1`
        # drift independently -- three bypasses fixed in #132 were open in
        # both -- and config layering is the last thing that should exist
        # twice: a PowerShell reimplementation of the ratchet would be a
        # second mechanism for the rule whose entire point is that a repo
        # cannot widen it. Both flavours shell out to this.
        if args.guard not in crew_state.ALL_GUARD_NAMES:
            # Exit 2, and the callers treat any non-zero as `block`. A typo'd
            # guard name must not resolve to a policy at all: `block` returned
            # quietly here would look like a deliberate setting forever.
            print(f"unknown guard: {args.guard} (known: "
                  + ", ".join(crew_state.ALL_GUARD_NAMES) + ")",
                  file=sys.stderr)
            return 2
        if args.record_command and not args.record:
            # Exit 2 like the unknown name above: a flag that would silently
            # do nothing reads as a row that was written.
            print("--record-command needs --record", file=sys.stderr)
            return 2
        out = guard_decision(args.root, args.guard, args.command,
                             args.global_path, record=args.record,
                             record_command=args.record_command)
        if args.json:
            print(json.dumps(out, indent=2, sort_keys=True))
            return 0
        # One tab-separated line, because the two consumers are a bash script
        # and a PowerShell script and both split it in one expression. Field
        # order is fixed and appended to, never reordered.
        #
        # `-` for an empty field, never the empty string, and this is not
        # cosmetic. TAB is IFS WHITESPACE in bash, so `IFS=$'\t' read -r a b c`
        # collapses a run of tabs into one delimiter and every field after an
        # empty one shifts left by a slot. Measured: `guards.terraformApply`
        # has no target branch, and guard.sh printed
        # `Target branch: guards.terraformApply is `ask`` -- the REASON, in the
        # target's slot. PowerShell's `-split` does not collapse, so the two
        # flavours disagreed about a line they read from the same producer,
        # which is the drift this shared CLI exists to prevent.
        #
        # `access` is the sixth field, APPENDED. Both flavours read
        # six names now: bash's `read` hands every leftover word to
        # the LAST variable, so a field appended without teaching the
        # reader about it would arrive silently glued onto `reason`.
        #
        # `declaration` -- which of the five `PROD_DECL_*` states the repo's
        # `production` block was in -- is deliberately NOT a seventh field, for
        # that exact reason: appending one here would glue it onto `access` in
        # bash while PowerShell ignored it, and the two flavours would disagree
        # about a line they read from the same producer. It reaches a shell
        # inside `reason`, which every flavour already prints, and reaches a
        # programmatic caller through `--json`.
        print("\t".join(field or "-" for field in
                        (out["decision"], out["policy"], out["marker"],
                         out["target"], out["reason"],
                         out.get("access", ""))))
        return 0

    if args.install_plan is not None:
        plan = install_plan_for(args.root, args.install_plan, args.global_path)
        if args.json:
            print(json.dumps(plan, indent=2, sort_keys=True))
            return 0
        print(f"{plan['name']}: {plan['action']}  ({plan['reason']})")
        if plan["command"] is None:
            # Say what WOULD make it installable. A bare "report" here reads as
            # a policy decision, and it is not one -- no policy can install a
            # name crew ships no command for.
            print("  no command: crew ships an install command only for "
                  + ", ".join(sorted(crew_state.INSTALLABLE)))
        else:
            print("  command: " + " ".join(plan["command"]))
        print(f"  policy: repo={plan['repoPolicy']} "
              f"global={plan['globalPolicy']} -> {plan['policy']}")
        if plan["heldDownBy"]:
            # Never let the narrowing be invisible. See resolve_install_policy.
            print(f"  ! the {plan['heldDownBy']} layer is holding this down to "
                  f"`{plan['policy']}`; the other layer asks for more and "
                  "cannot have it")
        return 0

    if args.repo and args.global_layer:
        print("--repo and --global are mutually exclusive", file=sys.stderr)
        return 2
    if args.rebuild:
        return _rebuild(args)
    if args.restore is not None:
        return _restore(args)
    if args.backups:
        return _backups(args)
    if args.save_profile:
        return _save_profile(args)

    if args.set or args.unset:
        problem = (crew_config_files.expectation_problem("--expect", args.expect)
                   or crew_config_files.expectation_problem(
                       "--expect-global", args.expect_global))
        if problem is None and args.expect_global is not None and not args.repo:
            problem = "--expect-global goes with --repo"
        # R-05 (D8): a path under `tiers` is refused before it is parsed or
        # planned -- a target name may hold `.`, so it cannot be split.
        opaque = [p for p in [item.split("=", 1)[0].strip() for item in args.set]
                  + list(args.unset) if _under_opaque(p)]
        if problem is None and opaque:
            problem = f"refused, nothing written: {opaque[0]} - {OPAQUE_REFUSAL}"
        updates, parse_problem = crew_config_files.parse_assignments(args.set)
        for dotted in args.unset:
            if not crew_config_files.is_dotted(dotted):
                parse_problem = parse_problem or f"--unset: {dotted!r} is not a dotted path (a.b.c)"
            elif updates is not None:
                updates[dotted] = UNSET
        if problem or parse_problem:
            print(problem or parse_problem, file=sys.stderr)
            return 2
        return _set_layer(args.root, updates, args)

    if args.models:
        report = model_report(args.root, stale=args.author_stale)
        if args.json:
            print(json.dumps(report, indent=2))
        else:
            _print_models(report, args.root)
        return 0

    if args.inert:
        entries = inert_settings(args.root, args.global_path)
        if args.json:
            print(json.dumps([dict(e, value="<hidden: removed key>")
                              if _is_removed_key(e["key"]) else e for e in entries], indent=2))
        elif not entries:
            print("inert settings: none")
        else:
            print(format_inert(entries, installed_version()))
            for entry in entries:
                print(f"- {_escaped(entry['key'])}: {entry['effect']}")
        return 0

    if args.check:
        findings = environments_findings(args.root)
        for layer, cfg in (("repo", crew_state.load_config(args.root)),
                           ("machine", read_global_config(args.global_path))):
            value = _dig(cfg, ("relay", "transport"))
            if value is not _MISSING and value not in RELAY_TRANSPORTS:
                findings.append(f"{layer} relay.transport is invalid, reads as auto when selected")
        for finding in findings:
            print(f"- [warn] {finding}")
        if not findings:
            print("no warnings")
        return 0

    if args.check_global:
        report = inspect_global(args.root, args.global_path)
        if args.json:
            print(json.dumps(report, indent=2))
        else:
            print(f"global config: {report['path']}")
            for finding in report["findings"]:
                print(f"- [{finding['kind']}] {finding['detail']}")
        return 0

    rows = explain_config(args.root, args.global_path, all_keys=args.all)
    findings = explain_findings(args.root, args.global_path) if args.all else None
    if args.json or not args.explain:
        print(json.dumps({"rows": rows, "findings": findings} if args.all
                         else rows, indent=2))
    else:
        _print_explain(rows, args.root, all_keys=args.all, findings=findings)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
