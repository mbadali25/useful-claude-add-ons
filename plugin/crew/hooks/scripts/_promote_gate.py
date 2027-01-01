#!/usr/bin/env python3
"""The promote gate's whole decision, in ONE python process (crew 1.3.41).

    python3 _promote_gate.py [--language bash|powershell] < <hook payload>
                                                   (cwd: the project dir)
    python3 _promote_gate.py --as-wrapper < <hook payload>
                                                   (cwd: any)

--as-wrapper (CLDDEV-338) is promote-gate.sh's whole answer for a Bash call, its
shell checks included: it enters CLAUDE_PROJECT_DIR (else `.`), and a folder it
cannot enter is exit 0; a map that is not a regular file or a directory is
refused. A missing map is sought at HEAD, then in the index. A recovered map
is judged and reported dirty. Every status below is answered with
0 or 2 and the wrapper's lines. The one exception is crew_selflimit's 124, which
ends the process with no BLOCKED line: it is no decision, and a caller must
refuse on it. It is stricter in three places: a repository git cannot read, a
PowerShell call with a map, and on Windows a POSIX path python cannot enter are
refused. The hook dispatcher starts it for a Bash call where the project folder
cannot be entered or the map is not a regular file (crew_hook._promote_plan).

THE LANGUAGE is how the command is read, stated by the caller and never guessed
from the payload or the OS; `bash` when it is not given, and a value that is
neither blocks. `powershell` (CLDDEV-333) is PowerShellGate below: it answers as
the old PowerShell gate did (deleted by CLDDEV-334), writes every message whole and
decides with 0 or 2. The one other status is 124, crew_selflimit's: no decision,
which the dispatcher reads as fail-closed. The dispatcher and promote-gate.sh pass it for every PowerShell call,
on every system (CLDDEV-334).

Why. On Git Bash every process start is an MSYS fork (0.3-0.5 s here when the
host is quiet, 1-3 s under load), and the gate used to run about forty-five of
them for one deploy: eight python starts, a dozen `git` probes, and the `$(...)`
subshells around them. That is 19-20 s best case against a 20 s hook timeout,
and 35-50 s when several lanes run at once, so a deploy-shaped command timed
out, which is not a block. promote-gate.sh, now the fallback, does only what needs a shell (the
PowerShell hand-off, the opt-out, the python lookup, the no-python jq fallback)
and runs this file once. Every rule below is the one the shell script held, in
the same order and with the same messages; the matcher, the verdict, the
dispatch, tree, github and review readers are the modules that were already
there, called in-process instead of through `$(...)`.

Exit status without --as-wrapper, the protocol with the dispatcher and promote-gate.sh:
    0         allow
    2         block; the whole message was written to stderr
    10 + N    the containment match could not read the map (the old ENV_STATUS N,
              1 3 or 4); the reason is on stderr, promote-gate.sh writes the
              framing around it
    20 + N    the pre-deploy check could not be evaluated (the old VERDICT_STATUS
              N, 1 or 5); the header and the reason are on stderr, promote-gate.sh
              writes the closing lines
Anything else (a crash, a kill, an interpreter that would not start) is a block
too: an error is not permission. Two statuses carry their own number so that the
shell, which wrote those two messages before this file existed, still writes
them, and sabotage.py's two mutations of its `if` lines (the harness is not
touched here) still break the behaviour they were written to break.

THE DEADLINE. The gate keeps one deadline for everything after the shell began,
`promote.deadlineSeconds` (config) or, when that is null, the hook timeout of
this guard's row in crew_hook.TABLE less DEFAULT_MARGIN. A hook that runs out of
time is not a block, so every bounded step (the policy-map listing, the review
search) is given what is left of THIS deadline, never a slice of its own. A
configured value is clamped to the row's timeout less REAP (the helper's own
reap), so the setting can lengthen the gate up to what the hook allows and no
further.

What changed in what it decides: nothing that was measured (41 recorded cases
agree). One input differs by construction: the shell passed the command to
python as an ARGUMENT, and Git Bash rewrites an argument that starts like a POSIX
path (`/opt/deploy.sh prod` became `C:/Program Files/Git/opt/deploy.sh prod`).
The command is read from the payload here, so it is matched as written.
"""
import contextlib
import io
import importlib
import json
import math
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import crew_selflimit  # noqa: E402  pylint: disable=wrong-import-position

GATE_ROW = "promote-gate.sh"
FALLBACK_TIMEOUT = 20          # crew_hook.TABLE could not be read: the row's value when written
DEFAULT_MARGIN = 4             # seconds kept back from the hook timeout (20 -> the old 16)
REAP = 2                       # seconds a helper needs to reap its child, kept back from a configured value
CONFIG_KEY = ("promote", "deadlineSeconds")
MAP = ".crew/verify.json"
ENV_BASE = 10                  # exit 10 + N: the containment match could not read the map
VERDICT_BASE = 20              # exit 20 + N: the pre-deploy check could not be evaluated
RS = "\x1e"


class Stop(Exception):
    """End the gate with `code` (0 allow, 2 block); the message was already written."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def say(text=""):
    sys.stderr.write(text + "\n")
    sys.stderr.flush()


# --------------------------------------------------------------------------
# the deadline

def hook_timeout():
    """This guard's row timeout (seconds) from the dispatcher's own table."""
    try:
        import crew_hook  # pylint: disable=import-outside-toplevel
        for row in crew_hook.TABLE:
            if row.script == GATE_ROW and row.event == "PreToolUse":
                return float(row.timeout)
    except Exception:  # pylint: disable=broad-except
        pass
    return float(FALLBACK_TIMEOUT)


def configured_seconds():
    """`promote.deadlineSeconds` of the effective config, or None (null, absent,
    unreadable, or not a positive number: the derived default applies)."""
    try:
        import crew_config  # pylint: disable=import-outside-toplevel
        value = crew_config.resolve_config(os.getcwd())
    except Exception:  # pylint: disable=broad-except
        return None
    for key in CONFIG_KEY:
        value = value.get(key) if isinstance(value, dict) else None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) and value > 0 else None


def deadline_seconds(timeout=None, configured=None):
    """Seconds after the shell began that the gate may run. Pure, so a test can
    call it with the row's timeout and the configured value."""
    timeout = hook_timeout() if timeout is None else float(timeout)
    ceiling = max(timeout - REAP, 1.0)
    if configured is None:
        return max(timeout - DEFAULT_MARGIN, 1.0)
    return min(float(configured), ceiling)


class Clock:
    """The gate's one deadline, a Unix time, taken from the shell's start."""

    def __init__(self):
        raw = os.environ.get("CREW_GATE_START", "")
        try:
            self.start = float(raw) if raw else time.time()
        except ValueError:
            self.start = time.time()
        self._deadline = None

    @property
    def deadline(self):
        if self._deadline is None:
            self._deadline = self.start + deadline_seconds(None, configured_seconds())
        return self._deadline

    def left(self):
        return self.deadline - time.time()


# --------------------------------------------------------------------------
# git

_GIT = shutil.which("git")


def git(args, cwd=None, timeout=None, data=None):
    """(status, stdout text) of one git run; (127, '') when git cannot run, 124
    on a timeout. stdout loses its trailing newlines, as `$(...)` did."""
    code, out, _ = git_answer(args, timeout, None, cwd, data)
    return code, out.rstrip("\n")


def git_answer(args, timeout, env, cwd=None, data=None):
    """Keep stderr: git can exit successfully after failing to expand a sparse index."""
    if _GIT is None:
        return 127, "", ""
    try:
        done = subprocess.run([_GIT] + list(args), cwd=cwd, capture_output=True, check=False,
                              timeout=timeout, input=data, env=env,
                              stdin=None if data is not None else subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return 124, "", ""
    except OSError:
        return 127, "", ""
    return done.returncode, done.stdout.decode("utf-8", errors="replace"), done.stderr.decode("utf-8", errors="replace")


def git_parallel(jobs, timeout=None):
    """Run several independent git commands at once. [(status, stdout), ...]."""
    if _GIT is None:
        return [(127, "")] * len(jobs)
    procs = []
    for args in jobs:
        try:
            procs.append(subprocess.Popen(  # pylint: disable=consider-using-with
                [_GIT] + list(args), stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL))
        except OSError:
            procs.append(None)
    results = []
    for proc in procs:
        if proc is None:
            results.append((127, ""))
            continue
        try:
            out, _ = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            results.append((124, ""))
            continue
        results.append((proc.returncode, out.decode("utf-8", errors="replace").rstrip("\n")))
    return results


class Tree:
    """What `git -C <dir>` says about one directory, asked once. The combined
    question answers all four fields in one process; when it fails (no commit
    yet, not a repository) each field is asked alone, so a failure names the
    field that failed, as the separate probes always did."""

    def __init__(self, path):
        self.path = path
        self._info = None

    def _load(self):
        if self._info is not None:
            return self._info
        status, out = git(["-C", self.path, "rev-parse", "--show-toplevel", "--git-common-dir",
                           "HEAD", "--short", "HEAD"])
        lines = out.split("\n")
        if status == 0 and len(lines) == 4 and all(lines):
            self._info = {"top": lines[0], "common": lines[1], "full": lines[2], "short": lines[3]}
            return self._info
        info = {}
        for field, args in (("top", ["--show-toplevel"]), ("common", ["--git-common-dir"]),
                            ("full", ["HEAD"]), ("short", ["--short", "HEAD"])):
            code, text = git(["-C", self.path, "rev-parse"] + args)
            info[field] = text if code == 0 else ""
        self._info = info
        return info

    top = property(lambda self: self._load()["top"])
    full = property(lambda self: self._load()["full"])
    short = property(lambda self: self._load()["short"])

    @property
    def common(self):
        """The repository's common git dir as a real path, '' when unknown."""
        raw = self._load()["common"]
        where = os.path.join(self.path, raw) if raw else ""
        return os.path.normcase(real(where)) if where and os.path.isdir(where) else ""

    @property
    def common_as_told(self):
        """The same directory with no link resolved, '' when unknown."""
        raw = self._load()["common"]
        where = os.path.abspath(os.path.join(self.path, raw)) if raw else ""
        return os.path.normcase(where) if os.path.isdir(where) else ""


def real(path):
    return os.path.realpath(path)


def same_path(first, second):
    return os.path.normcase(real(first)) == os.path.normcase(real(second))


# --------------------------------------------------------------------------
# directories, the way `( cd "$1" && cd "$2" && pwd -P )` resolved them

_DRIVE = re.compile(r"^/([A-Za-z])(?:/(.*))?$")


def native(target):
    """`target` as this OS can open it. On Windows an MSYS drive path
    (`/c/work`) becomes `C:/work` and any other POSIX-rooted path goes through
    `cygpath -w`; None when it cannot be told."""
    if os.name != "nt" or not target.startswith("/"):
        return target
    match = _DRIVE.match(target)
    if match:
        return f"{match.group(1).upper()}:/{match.group(2) or ''}"
    cygpath = shutil.which("cygpath")
    if cygpath is None:
        return None
    try:
        done = subprocess.run([cygpath, "-w", "--", target], capture_output=True, check=False,
                              timeout=10, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    text = done.stdout.decode("utf-8", errors="replace").strip()
    return text if done.returncode == 0 and text else None


def resolve_dir(base, target):
    """The physical path of `target` as `cd`ed to from `base`, or '' when it
    does not resolve to a directory."""
    home = os.environ.get("HOME") or os.path.expanduser("~")
    if target == "~":
        target = home
    elif target.startswith("~/"):
        target = home + "/" + target[2:]
    if target == "":
        path = base
    else:
        converted = native(target)
        if converted is None:
            return ""
        path = converted if os.path.isabs(converted) or re.match(r"^[A-Za-z]:", converted) \
            else os.path.join(base, converted)
    return real(path) if os.path.isdir(path) else ""


# --------------------------------------------------------------------------
# incidents (_common.sh's crew_incident_active / crew_incident_log)

def incident_active():
    """An open incident turns every block into a recorded skip. Any failure to
    read it is "not active": a gate that cannot read its own state keeps gating."""
    if not os.path.isfile(".crew/incident.json"):
        return False
    try:
        import crew_common  # pylint: disable=import-outside-toplevel
        cfg_dir = crew_common.repo_config_dir(".")[0]
        with open(os.path.join(cfg_dir, "config.json"), encoding="utf-8", errors="replace") as fh:
            if re.search(r'"standDown"\s*:\s*false', fh.read()):
                return False
    except Exception:  # pylint: disable=broad-except
        pass
    try:
        with open(".crew/incident.json", encoding="utf-8") as fh:
            data = json.load(fh)
        expires = int(data["expiresAtEpoch"]) if isinstance(data, dict) else 0
    except Exception:  # pylint: disable=broad-except
        expires = 0
    return expires > 0 and int(time.time()) < expires


def incident_log(detail):
    import crew_incident  # pylint: disable=import-outside-toplevel
    table = str.maketrans({"\t": " ", "\r": " ", "\n": " "})
    crew_incident.log_skip(".", "promote", detail.translate(table))


# --------------------------------------------------------------------------
# the payload

def payload_field(doc, *path):
    """jq's `.a.b // empty`, raw: a string as is, nothing for null/false/absent."""
    value = doc
    for key in path:
        value = value.get(key) if isinstance(value, dict) else None
    if value is None or value is False:
        return ""
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def clean(text):
    """`$(...)` drops trailing newlines, then crew_strip_cr drops every CR."""
    return text.rstrip("\n").replace("\r", "")


# --------------------------------------------------------------------------
# the gate

class Gate:  # pylint: disable=too-many-instance-attributes
    language = "bash"

    def __init__(self):
        self.clock = Clock()
        self.project = os.getcwd()
        self.cmd = ""
        self.run_cwd = ""
        self.head_map = os.environ.get("CREW_HEAD_MAP", "")
        self.index_copies = []
        self.map_dirty = os.environ.get("CREW_MAP_DIRTY", "")
        self.envname = ""
        self.sha = ""
        self.envlist = []

    # -- blocking ---------------------------------------------------------

    def require(self, module, why):
        """Import a helper; one that is not in the scripts directory blocks by
        name (the shell checked each with crew_py_script before it ran it)."""
        if not os.path.isfile(os.path.join(HERE, module + ".py")):
            self.block(f"{module}.py is missing or its path could not be resolved, so {why}. "
                       "This is not a pass.")
        return importlib.import_module(module)

    def block(self, why):
        """The old `block()`: an open incident records a skip, otherwise exit 2."""
        if incident_active():
            incident_log(f"{self.envname} at {self.sha or 'unknown-sha'}: {why}")
            raise Stop(0)
        say(f"PROMOTION BLOCKED ({self.envname}): {why}")
        raise Stop(2)

    def deny(self, *lines):
        for line in lines:
            say(line)
        raise Stop(2)

    # -- reading the payload and the map -----------------------------------

    def read_payload(self, raw):
        try:
            doc = json.loads(raw)
        except ValueError:
            doc = {}
        self.cmd = clean(payload_field(doc, "tool_input", "command"))
        self.run_cwd = clean(payload_field(doc, "cwd"))

    def opted_out(self):
        """Respect the shell's HEAD answer, otherwise ask HEAD and the index."""
        if os.path.exists(MAP):
            return False
        if not self.head_map:
            answer = self.index_copies or committed_map()
            if isinstance(answer, list):
                self.index_copies = answer
                self.map_dirty = "is not in the checkout. This copy is from git's index, not the committed state"
                return False
            self.head_map = answer
        if not self.head_map:
            return True
        self.map_dirty = "deleted, and committed at HEAD"
        return False

    def hash_dirt(self):
        """MAP_DIRTY: the working map's bytes, hashed as git would store them
        (`git hash-object` applies the autocrlf and eol filters), against HEAD's
        blob. The exact git answer is the arbiter, never a re-implementation."""
        if not os.path.exists(MAP):
            return
        status = 0
        if not self.head_map:
            status, blob = git(["rev-parse", "-q", "--verify", "HEAD:./" + MAP], timeout=WRAPPER_GIT_SECONDS)
            self.head_map = blob if status == 0 else ""
        if self.head_map:
            code, work = git(["hash-object", "--", MAP])
            if code != 0 or not work:
                self.map_dirty = "could not be hashed to compare with HEAD"
            elif work != self.head_map:
                self.map_dirty = "differs from HEAD"
        else:
            code, out = git(["ls-files", "--others", "--exclude-standard", "--", MAP], timeout=WRAPPER_GIT_SECONDS)
            if in_checkout() and (code != 0 or status != 1 or not map_absent_from_head()):
                self.map_dirty = "could not be compared with HEAD"
            elif out:
                self.map_dirty = "untracked - in no commit"

    # -- step 0: is it a deploy at all? -------------------------------------

    def provably_no_deploy(self):
        """The allow fast path (crew 1.2.115): the command matches no environment
        and dispatches nothing, and the map is committed as it is."""
        if not os.path.isfile(MAP) or not self.cmd.strip():
            return False
        os.environ["CREW_HEAD_MAP"] = ""
        os.environ["CREW_MAP_DIRTY"] = ""
        try:
            import _promote_dispatch  # pylint: disable=import-outside-toplevel
            import _promote_match  # pylint: disable=import-outside-toplevel
            if _promote_match.names(self.cmd, "", ""):
                return False
            if _promote_dispatch.decide(self.cmd.replace("\r", "").rstrip("\n"), "bash") != []:
                return False
        except Exception:  # pylint: disable=broad-except
            return False
        left = min(5.0, self.clock.left() - 2)
        if left <= 0:
            return False
        code, blob = git(["rev-parse", "-q", "--verify", "HEAD:./" + MAP], timeout=left)
        if code != 0 or len(blob) not in (40, 64) or blob.strip("0123456789abcdef"):
            return False
        self.head_map = blob
        return committed_as_is(blob)

    def git_allowed(self):
        """`guards.git.allow` (crew 1.3.125): a line of only git commands the
        owner's double-confirmed switch covers, containing no declared deploy
        that is itself a git command, is not judged (`crew_gitallow.
        promote_exempt`, which never raises and reads anything unclear as
        "judge it"). The PowerShell flavour asks the same function through
        _promote_dispatch.py."""
        if not os.path.isfile(os.path.join(HERE, "crew_gitallow.py")):
            return False
        os.environ["CREW_HEAD_MAP"] = self.head_map
        os.environ["CREW_MAP_DIRTY"] = self.map_dirty
        try:
            import crew_gitallow  # pylint: disable=import-outside-toplevel
            return crew_gitallow.promote_exempt(self.cmd, "bash", self.project)
        except Exception:  # pylint: disable=broad-except  # noqa: BLE001
            return False

    # -- the run ------------------------------------------------------------

    def run(self, raw):  # pylint: disable=too-many-branches,too-many-statements
        self.read_payload(raw)
        if self.opted_out() or not self.cmd:
            return 0
        if self.provably_no_deploy():
            return 0
        self.hash_dirt()
        if self.index_copies:
            return self.judge_index()
        if self.git_allowed():
            return 0

        names = self.match_environments()
        names = self.add_dispatched(names)
        if not names:
            return 0
        return self.judge(names)

    def judge_index(self):
        """Only unanimous git exemptions can skip dispatch across conflict stages."""
        import _promote_match  # pylint: disable=import-outside-toplevel
        readings = []
        for stage, blob in self.index_copies:
            self.head_map = blob
            if blob:
                try:
                    names = self.match_environments()
                except (_promote_match.Unreadable, RecursionError):
                    pass
                else:
                    readings.append((blob, names, self.git_allowed()))
                    continue
            say(f"Could not read {MAP} from git's index at stage {stage}.")
        if not readings:
            repair_map()
        if all(exempt for _, _, exempt in readings):
            return 0
        environments = []
        for self.head_map, names, _ in readings:
            os.environ["CREW_HEAD_MAP"] = self.head_map
            os.environ["CREW_MAP_DIRTY"] = self.map_dirty
            environments.extend(self.add_dispatched(names or []))
        return self.judge(list(dict.fromkeys(environments))) if environments else 0

    def check_missing_blob(self):
        """Offer repair advice only when the index lists the missing map.

        Otherwise leave the original diagnostic to the map reader.
        """
        if self.head_map and not os.path.exists(MAP) and index_maps():
            if git(["cat-file", "-t", self.head_map], timeout=WRAPPER_GIT_SECONDS) != (0, "blob"):
                repair_map()

    def judge(self, names):
        """Every check of a command that deploys to `names`."""
        self.envlist = names
        self.envname = ",".join(names)

        project_top = Tree(self.project).top
        if not project_top:
            self.block("not a git repository - cannot establish what is being deployed.")
        tree, run_top, hexes = self.find_tree()

        info = Tree(tree)
        project_common = Tree(project_top).common
        tree_common = info.common
        if not tree_common or not project_common:
            self.block(f"could not read the git common dir of '{tree}' or of '{project_top}', so "
                       "the gate cannot tell whether the deploy runs from this repository.")
        if tree_common != project_common:
            self.block(f"the deploy runs from '{tree}', which is a worktree of a different "
                       f"repository than this project ('{project_top}'). Its sha has no PASS row, "
                       "marker or map here.")
        if run_top != tree and Tree(run_top).common != project_common:
            self.block(f"the deploy process runs in '{run_top}', which is not a worktree of this "
                       f"project ('{project_top}').")
        self.sha, full = info.short, info.full
        if not self.sha:
            self.block(f"'{tree}' has no commit at HEAD - cannot establish what is being deployed.")

        policy_blob = self.policy_blob(tree, full, project_top)
        self.github_rule(full, tree, policy_blob)
        self.clean_or_block(tree)
        if run_top != tree:
            self.clean_or_block(run_top)
        self.literal_shas(tree, full, hexes)

        verdict = self.verdict(tree, policy_blob, full)
        review = self.review(tree, full)
        if review:
            verdict = verdict + [review] if verdict else [review]
        return self.finish(verdict, tree)

    # -- containment and dispatch -----------------------------------------

    def match_environments(self):
        import _promote_match  # pylint: disable=import-outside-toplevel
        os.environ["CREW_HEAD_MAP"] = self.head_map
        os.environ["CREW_MAP_DIRTY"] = self.map_dirty
        status, why = 0, ""
        try:
            names = _promote_match.names(self.cmd, self.head_map, self.map_dirty)
        except _promote_match.Unreadable as exc:
            if self.index_copies:
                raise
            self.check_missing_blob()
            names, status, why = [], exc.status, exc.why
        except Exception as exc:  # pylint: disable=broad-except
            if self.index_copies and isinstance(exc, RecursionError):
                raise
            names, status, why = [], 1, traceback.format_exc().rstrip("\n")
        if status != 0:
            if why:
                say(why)
            raise Stop(ENV_BASE + status)
        return [name.replace("\r", "") for name in names]

    def add_dispatched(self, names):
        """T-0062: the command read as a workflow dispatch too; its environments
        are added to containment's. A reader that FAILS is never "nothing"."""
        self.envname = ",".join(names) if names else "workflow dispatch"
        _promote_dispatch = self.require(
            "_promote_dispatch", "the command cannot be read as a workflow dispatch")
        text = self.cmd.replace("\r", "").rstrip("\n")
        try:
            records = _promote_dispatch.decide(text, "bash") if text.strip() else []
        except _promote_dispatch.Block as why:
            reason = str(why)
            if "could not tell" not in reason:
                reason = f"the gate could not tell which environment this deploys: {reason}"
            records = ["block\t" + " ".join(reason.split())]
        except Exception:  # pylint: disable=broad-except
            traceback.print_exc()
            self.block("the command could not be read as a workflow dispatch "
                       "(_promote_dispatch.py failed). This is not a pass.")
        return self.add_records(names, records)

    def add_records(self, names, records):
        """`names` and what the dispatch reader's records add; a `block` record blocks."""
        names = list(names)
        for record in records:
            kind, _, tok = record.replace("\r", "").partition("\t")
            tok = tok.strip("\t")
            if kind == "block":
                self.block(tok)
            elif kind == "env" and tok not in names:
                names.append(tok)
        return names

    # -- which tree the deploy runs from ----------------------------------

    def find_tree(self):  # pylint: disable=too-many-branches
        base = real(os.getcwd())
        if self.run_cwd:
            base = resolve_dir(base, self.run_cwd)
            if not base:
                self.block(f"the command runs from '{self.run_cwd}', which does not exist, so it "
                           "is not inside a git worktree - cannot establish what is being "
                           "deployed.")
        _promote_tree = self.require(
            "_promote_tree", "the directory the deploy runs from cannot be read")
        try:
            records = []
            for kind, tok in _promote_tree.records(self.cmd):
                if "\n" in tok or "\r" in tok or "\t" in tok:
                    kind, tok = "bad", tok.replace("\n", " ").replace("\r", " ").replace("\t", " ")
                records.append((kind, tok))
        except Exception:  # pylint: disable=broad-except
            traceback.print_exc()
            self.block("the deploy command could not be parsed for the directory it runs from "
                       "(_promote_tree.py failed). This is not a pass.")
        trees, rundirs, bare, hexes = [], [], False, []
        for kind, tok in records:
            tok = tok.replace("\r", "").strip("\t")
            if kind == "cd":
                nxt = resolve_dir(base, tok)
                if not nxt:
                    self.block(f"cannot tell which directory the deploy runs from: 'cd {tok}' "
                               f"does not resolve from '{base}'.")
                base = nxt
            elif kind == "bad":
                self.block(f"cannot tell which directory the deploy runs from: '{tok}' is not a "
                           "form the gate reads with certainty (a shell-expanded path, an "
                           "unlisted git option, git inside quoted text), and it will not guess. "
                           "Use a literal 'cd <dir> &&' or 'git -C <dir>'.")
            elif kind in ("C", "Crun"):
                found = resolve_dir(base, tok)
                if not found:
                    self.block(f"cannot tell which directory the deploy runs from: 'git -C {tok}' "
                               f"does not resolve from '{base}'.")
                (trees if kind == "C" else rundirs).append(found)
            elif kind == "midcd":
                self.block("cannot tell which directory the deploy runs from: the command changes "
                           f"directory after it starts ('{tok}'). Put the cd first - 'cd <dir> "
                           "&& <deploy>' - so the gate judges the tree the deploy runs in.")
            elif kind == "gitdir":
                self.block(f"cannot tell which tree the deploy reads: '{tok}' points git at a "
                           "repository by a route the gate does not follow. Use 'cd <dir> &&' or "
                           "'git -C <dir>'.")
            elif kind == "bare":
                bare = True
            elif kind == "hex":
                hexes.append(tok)
        if not trees or bare:
            trees.append(base)
        run_top = Tree(base).top
        if not run_top:
            self.block(f"the deploy runs from '{base}', which is not inside a git worktree - "
                       "cannot establish what is being deployed.")
        for found in rundirs:
            if Tree(found).top != run_top:
                self.block(f"the command names 'git -C {found}' outside a command substitution, "
                           f"which is not the tree the deploy runs in ('{run_top}'). Use 'cd "
                           "<dir> &&' so the deploy runs there, or '$(git -C <dir> ...)' to feed "
                           "it a sha.")
        tree = ""
        for found in trees:
            top = Tree(found).top
            if not top:
                self.block(f"the deploy runs from '{found}', which is not inside a git worktree - "
                           "cannot establish what is being deployed.")
            if not tree:
                tree = top
            elif top != tree:
                self.block(f"the deploy command names more than one tree ('{tree}' and '{top}'), "
                           "so which sha is being deployed is ambiguous. Run it from one tree.")
        return tree, run_top, hexes

    def here(self):
        """The project dir, as a message names it."""
        return real(os.getcwd())

    # -- which map is policy ------------------------------------------------

    def policy_blob(self, tree, full, project_top):
        """L-0768: the blob of the map committed in the deployed sha, bounded by
        what is left of the deadline; '' when the sha carries no map."""
        left = self.clock.left()
        if left < 1 or _GIT is None:
            code, listed = 124, ""
        else:
            code, listed = git(["--no-replace-objects", "-C", tree, "ls-tree", "--full-tree", full,
                                "--", MAP], timeout=left)
        if code != 0:
            self.block(f"could not list .crew/verify.json in the deployed sha {full} of '{tree}' "
                       "inside the gate's deadline, so the gate cannot tell which deployment map "
                       "is policy. This is not a pass.")
        here = self.here()
        if self.map_dirty and tree == project_top:
            self.block(f".crew/verify.json in the project dir ({here}) has uncommitted changes: "
                       f"it {self.map_dirty}. The deploy map is policy; commit the change (it is "
                       "then reviewed like any other) or revert it.")
        blob = ""
        if listed:
            fields = listed.split(None, 3)
            kind, oid, rest = (fields + ["", "", ""])[1:4]
            if not re.fullmatch(r"[0-9a-f]+", oid or ""):
                kind = "bad"
            if not (kind == "blob" and len(oid) in (40, 64) and rest):
                self.block(f".crew/verify.json in the deployed sha {full} is not a file, so it "
                           "cannot be read as the deployment map. This is not a pass.")
            blob = oid
        if self.map_dirty and not listed:
            self.block(f"the deployed sha {full} carries no committed .crew/verify.json, so the "
                       "project dir's map is policy, and .crew/verify.json in the project dir "
                       f"({here}) has uncommitted changes: it {self.map_dirty}. Commit the change "
                       "(it is then reviewed like any other) or revert it.")
        return blob

    def github_rule(self, full, tree, blob):
        """L-0648: the matched environment's `github` sha rule."""
        _promote_github = self.require(
            "_promote_github", "the github entry's sha rule cannot be checked")
        command = self.cmd.replace("\r", "").rstrip("\n")
        names = [n for n in self.envname.split(",") if n]
        try:
            records = self.github_records(_promote_github, command, full, names, tree, blob)
        except _promote_github.Malformed as why:
            say(str(why))
            records = None
        except ValueError as why:
            say(f"_promote_github.py: the deployment map that is policy for this sha does not "
                f"parse: {why}")
            records = None
        except Exception:  # pylint: disable=broad-except
            traceback.print_exc()
            records = None
        if records is None:
            self.block("the github entry's sha rule could not be checked (_promote_github.py "
                       "failed). This is not a pass.")
        for record in records:
            kind, _, tok = record.replace("\r", "").partition("\t")
            if kind == "block":
                self.block(tok.strip("\t"))

    def github_records(self, _promote_github, command, full, names, tree, blob):
        # pylint: disable=too-many-arguments,too-many-positional-arguments
        return _promote_github.decide(command, "bash", full, names, tree, blob or None,
                                      repr(self.clock.deadline))

    # -- the tree must be what is committed -------------------------------

    @property
    def shown_sha(self):
        """The short sha as a refusal prints it."""
        return f'"{self.sha}"'

    def clean_or_block(self, where):
        """A clean tree: a status that FAILS is could-not-tell, never clean; an
        index entry flagged skip-worktree or assume-unchanged hides edits."""
        (code_st, status), (code_ls, flags) = git_parallel([
            ["-C", where, "status", "--porcelain", "--untracked-files=all",
             "--ignore-submodules=none"],
            ["-C", where, "ls-files", "-v"]])
        if code_st != 0:
            self.block(f"could not read git status in '{where}', so the gate cannot tell whether "
                       "it is clean. This is not a pass.")
        if status:
            self.block(f"the tree this deploy runs from ('{where}') is dirty. You would be "
                       f"deploying {self.shown_sha} plus changes that are in no commit and no "
                       "review. Commit or stash there first.")
        if code_ls != 0:
            self.block(f"could not read the index of '{where}', so the gate cannot tell whether "
                       "it is clean. This is not a pass.")
        if re.search(r"^[a-zS]", flags, re.M):
            self.block(f"'{where}' has index entries flagged skip-worktree or assume-unchanged, "
                       "which hide changes from git status. Clear them (git update-index "
                       "--no-skip-worktree / --no-assume-unchanged) before deploying.")

    def literal_shas(self, tree, full, hexes):
        """A literal sha in the command must be the tree's HEAD. A hex token that
        names no commit here (a build id, a digest) is not a sha and is left alone."""
        for hexed in hexes:
            code, resolved = git(["-C", tree, "rev-parse", "-q", "--verify", hexed + "^{commit}"])
            if code != 0:
                continue
            if resolved and resolved != full:
                self.block(f"the command names commit '{hexed}', but the tree it runs from "
                           f"('{tree}') is at {self.shown_sha}. The gate checks the sha being "
                           f"deployed; run it from a tree at '{hexed}', or drop the literal.")

    # -- checks 1-3 and 5 ---------------------------------------------------

    def verdict(self, tree, blob, full):
        import _promote_verdict  # pylint: disable=import-outside-toplevel
        try:
            return list(_promote_verdict.verdict(
                tree, blob, self.clock.deadline, self.sha, full, self.envlist, self.language))
        except _promote_verdict.CouldNotTell as why:
            detail = str(why)
            status = 5
        except Exception:  # pylint: disable=broad-except
            detail = ""
            status = 1
        say(f"PROMOTION BLOCKED ({self.envname}, sha {self.sha}, tree {tree}):")
        say(f"  - the pre-deploy check could not be evaluated (exit {status}).")
        if detail:
            say(f"    {detail}")
        raise Stop(VERDICT_BASE + status)

    def review(self, tree, full):
        """L-0703: review evidence, decided by _promote_review for both flavours.
        Returns the reasons joined, '' when none; a check that could not run is
        a reason during an incident and a block otherwise."""
        status, text = 0, ""
        try:
            import _promote_review  # pylint: disable=import-outside-toplevel
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                status = _promote_review.main([tree, full, repr(self.clock.deadline)]
                                              + self.envlist)
            text = out.getvalue()
            if err.getvalue():
                sys.stderr.write(err.getvalue())
        except SystemExit as stop:
            # A helper that ends the interpreter (a broken or replaced one) ran out of
            # the gate's hands: its status is the check's, and 0 with no answer is not one.
            status = stop.code if isinstance(stop.code, int) and stop.code else 1
        except Exception:  # pylint: disable=broad-except
            traceback.print_exc()
            status = 1
        if status != 0 and incident_active():
            return ("the review-evidence check could not be evaluated "
                    f"(exit {status}): _promote_review.py failed or is missing. This is not a pass.")
        if status != 0:
            self.deny(f"PROMOTION BLOCKED ({self.envname}, sha {self.sha}, tree {tree}):",
                      f"  - the review-evidence check could not be evaluated (exit {status}).",
                      "    This is not a pass. _promote_review.py failed or is missing; its",
                      "    reason is above.")
        return text

    def finish(self, verdict, tree):
        if verdict and incident_active():
            # Every unmet precondition, one row each, so the closing report names them.
            for joined in verdict:
                for reason in joined.split(RS):
                    if reason:
                        incident_log(f"{self.envname} at {self.sha}: {reason}")
            verdict = []
        if verdict:
            say(f"PROMOTION BLOCKED ({self.envname}, sha {self.sha}, tree {tree}):")
            for joined in verdict:
                for reason in joined.split(RS):
                    say(f"  - {reason}")
            say("")
            say("These are the pre-deploy gates from .crew/verify.json. Fix them, or set")
            say("verifyGate:false in .crew/config.json if this repo should not be gated.")
            raise Stop(2)
        # Allowed. Record that a deploy happened so the Stop gate can insist on a
        # PROMOTIONS row - a deploy nobody wrote down is a deploy nobody can audit.
        os.makedirs(".crew", exist_ok=True)
        with open(".crew/.deploy-in-flight", "w", encoding="utf-8", newline="\n") as handle:
            handle.write(f"{self.envname} {self.sha}\n")
        return 0


class PowerShellGate(Gate):
    """The gate for a PowerShell command (CLDDEV-333): the old PowerShell gate's order,
    reading and wording over the same checks. Where the two differed the
    stricter answer is the one given; test_promote_gate_powershell_parity.py
    holds each such case.

    It is started directly, with no shell in front, so it enters the project dir
    itself, takes nothing a parent left in CREW_HEAD_MAP / CREW_MAP_DIRTY, and
    writes the whole of every message (a decision is 0 or 2, never 10+N or 20+N;
    crew_selflimit's 124 is no decision).

    Every directory is kept as PowerShell names it: a link keeps its own name, so
    `..` leaves the link and not its target. git alone says which tree that is."""

    language = "powershell"

    def __init__(self):
        # getcwd() is physical on POSIX, so the name the project dir was given is kept
        self.location = os.getcwd()
        with contextlib.suppress(OSError):
            wanted = os.path.abspath(project_path())
            os.chdir(wanted)
            self.location = wanted
        super().__init__()
        self.head_map = self.map_dirty = ""
        self.raw = ""              # the command as sent, every CR kept; not always a string
        self.unread = False        # a payload that names a tool input and is not JSON

    # -- reading ------------------------------------------------------------

    def read_payload(self, raw):
        import _promote_match  # pylint: disable=import-outside-toplevel
        try:
            doc = json.loads(raw.removeprefix("\ufeff"))
        except (ValueError, RecursionError):
            doc, self.unread = {}, "tool_input" in raw

        def field(value, *path):
            for key in path:
                value = _promote_match.get_ci(value, key, None) if isinstance(value, dict) else None
            return value
        self.raw = field(doc, "tool_input", "command")
        self.cmd = self.raw if isinstance(self.raw, str) else ""
        cwd = field(doc, "cwd")
        cwd = "" if cwd is None else str(cwd)
        self.run_cwd = "" if _promote_match.blank(cwd) else cwd

    def nothing_to_run(self):
        import _promote_match  # pylint: disable=import-outside-toplevel
        if self.unread:
            return False
        return self.raw is None or (isinstance(self.raw, str) and _promote_match.blank(self.raw))

    def refuse_irregular_map(self):
        """A FIFO, socket or device would hold the first read of the map past the
        hook timeout, which is not a block. A link is judged by its target."""
        try:
            mode = os.stat(MAP).st_mode
        except (OSError, ValueError):
            return
        if not stat.S_ISREG(mode) and not stat.S_ISDIR(mode):
            kind = next((name for test, name in (
                (stat.S_ISFIFO, "NamedPipe"), (stat.S_ISSOCK, "Socket"),
                (stat.S_ISCHR, "CharacterDevice"), (stat.S_ISBLK, "BlockDevice")) if test(mode)),
                        "special file")
            self.deny("PROMOTION BLOCKED: .crew/verify.json is not a regular file (it is a "
                      f"{kind}), so crew cannot read the deployment map without hanging. This is "
                      "not a pass. Replace it with the map file.")

    def readings(self):
        """[(text, plain)]: the command as the dispatch reader takes it. A CR that
        ends no CRLF is a line end to PowerShell and is dropped by containment, so
        such a command is read both ways and whatever either finds counts."""
        import _promote_dispatch  # pylint: disable=import-outside-toplevel
        found = [_promote_dispatch.as_read(self.cmd)]
        lines = self.cmd.replace("\r\n", "\n").replace("\r", "\n").rstrip("\n")
        return found if lines == found[0][0] else found + [(lines, False)]

    def git_allowed(self):
        """The switch reads the command as sent, less only its last line end: a CR
        inside it is refused there, never dropped into one word."""
        os.environ["CREW_HEAD_MAP"] = self.head_map
        os.environ["CREW_MAP_DIRTY"] = self.map_dirty
        try:
            import crew_gitallow  # pylint: disable=import-outside-toplevel
            text = self.cmd[:-2] if self.cmd.endswith("\r\n") else self.cmd.rstrip("\n")
            return crew_gitallow.promote_exempt(text, self.language, self.project)
        except Exception:  # pylint: disable=broad-except  # noqa: BLE001
            return False

    # -- the run --------------------------------------------------------------

    def run(self, raw):
        self.read_payload(raw)
        if self.nothing_to_run():
            return 0
        self.refuse_irregular_map()
        if self.opted_out():
            return 0
        if self.unread:
            self.deny("PROMOTION BLOCKED: the hook payload names a tool input and does not parse as "
                      "JSON, so crew cannot tell whether this command deploys. This is not a pass.")
        self.hash_dirt()
        if self.index_copies:
            return self.judge_index()
        # The map is read and validated before the git-only switch is asked: a
        # malformed map blocks every command.
        names = self.match_environments()
        if names is None or self.git_allowed():
            return 0
        names = self.add_dispatched(names)
        return self.judge(names) if names else 0

    def match_environments(self):
        import _promote_match  # pylint: disable=import-outside-toplevel
        import _promote_ps  # pylint: disable=import-outside-toplevel
        os.environ["CREW_HEAD_MAP"] = self.head_map
        os.environ["CREW_MAP_DIRTY"] = self.map_dirty
        try:
            return _promote_ps.environments(self.raw, self.head_map, self.map_dirty)
        except _promote_match.Unreadable as exc:
            if self.index_copies:
                raise
            self.check_missing_blob()
            self.deny(f"PROMOTION BLOCKED: {exc.why}",
                      "  This is NOT a pass. Crew cannot tell whether this command deploys, so it",
                      "  cannot tell whether a pre-deploy gate applies to it. Fix .crew/verify.json,",
                      "  or delete it if this repo should not be gated.")
        except _promote_ps.Uncomparable as exc:
            self.deny(f"PROMOTION BLOCKED: could not compare the command with environment `{exc}`'s "
                      "deploy in .crew/verify.json: the command is not a string",
                      "  This is NOT a pass. Crew cannot tell whether this command deploys to",
                      f"  `{exc}`, so it will not skip that environment's pre-deploy gate.")
        return None

    def add_dispatched(self, names):
        self.envname = ",".join(names) if names else "workflow dispatch"
        if self.cmd.startswith("\ufeff"):  # CLDDEV-343
            self.block("the command starts with a byte order mark, so the gate cannot tell which "
                       "program it runs. This is not a pass. Send it without the mark.")
        _promote_dispatch = self.require(
            "_promote_dispatch", "the command cannot be read as a workflow dispatch")
        records = []
        try:
            for text, plain in self.readings():
                records += _promote_dispatch.decide(text, self.language, plain) if text.strip() else []
        except _promote_dispatch.Block as why:
            reason = str(why)
            if "could not tell" not in reason:
                reason = f"the gate could not tell which environment this deploys: {reason}"
            records = ["block\t" + " ".join(reason.split())]
        except Exception:  # pylint: disable=broad-except
            traceback.print_exc()
            self.block("the command could not be read as a workflow dispatch (_promote_dispatch.py "
                       "failed). This is not a pass.")
        return self.add_records(names, records)

    # -- which tree the deploy runs from --------------------------------------

    def find_tree(self):
        self.require("_promote_ps", "the directory the deploy runs from cannot be read")
        import _promote_ps  # pylint: disable=import-outside-toplevel
        base = self.location
        if self.run_cwd:
            base = _promote_ps.resolve_dir(base, self.run_cwd)
            if not base:
                self.block(f"the command runs from '{self.run_cwd}', which does not exist, so it is "
                           "not inside a git worktree - cannot establish what is being deployed.")
        trees, rundirs, bare, hexes = [], [], False, []
        where = "cannot tell which directory the deploy runs from: "
        for kind, tok in _promote_ps.records(self.cmd):
            if kind == "midcd":
                self.block(f"{where}the command changes directory after it starts ('{tok}'). Put the "
                           "cd first - 'cd <dir>; <deploy>' - so the gate judges the tree the "
                           "deploy runs in.")
            elif kind == "expanded":
                self.block(f"{where}'{tok}' is expanded by the shell, and the gate will not guess "
                           "what it names. Use a literal path.")
            elif kind == "cd":
                found = _promote_ps.resolve_dir(base, tok)
                if not found:
                    self.block(f"{where}'cd {tok}' does not resolve from '{base}'.")
                base = found
            elif kind == "gitdir":
                self.block(f"cannot tell which tree the deploy reads: '{tok}' points git at a "
                           "repository by a route the gate does not follow. Use 'cd <dir>;' or "
                           "'git -C <dir>'.")
            elif kind == "bad":
                self.block(f"{where}{tok} is not a form the gate reads with certainty (a "
                           "shell-expanded path, an unlisted git option, git inside quoted text), "
                           "and it will not guess. Use a literal 'cd <dir>;' or 'git -C <dir>'.")
            elif kind in ("C", "Crun"):
                found = _promote_ps.resolve_dir(base, tok)
                if not found:
                    self.block(f"{where}'git -C {tok}' does not resolve from '{base}'.")
                (trees if kind == "C" else rundirs).append(found)
            elif kind == "bare":
                bare = True
            elif kind == "hex":
                hexes.append(tok)
        return self.settle_tree(base, trees if trees and not bare else trees + [base], rundirs) + (hexes,)

    def settle_tree(self, base, trees, rundirs):
        """(tree, run_top) of the directories the command named. Two of git's names
        that differ by case alone are one tree on Windows,
        and the checks after this one compare the names returned here."""
        known = [Tree(self.project).top]

        def top_of(path):
            top = Tree(path).top
            for seen in known:
                if top and seen and os.path.normcase(top) == os.path.normcase(seen):
                    return seen
            known.append(top)
            return top
        outside = "which is not inside a git worktree - cannot establish what is being deployed."
        run_top = top_of(base)
        if not run_top:
            self.block(f"the deploy runs from '{base}', {outside}")
        for found in rundirs:
            if top_of(found) != run_top:
                self.block(f"the command names 'git -C {found}' outside a command substitution, which "
                           f"is not the tree the deploy runs in ('{run_top}'). Use 'cd <dir>;' so the "
                           "deploy runs there, or '$(git -C <dir> ...)' to feed it a sha.")
        tree = ""
        for found in trees:
            top = top_of(found)
            if not top:
                self.block(f"the deploy runs from '{found}', {outside}")
            if tree and top != tree:
                self.block(f"the deploy command names more than one tree ('{tree}' and '{top}'), so "
                           "which sha is being deployed is ambiguous. Run it from one tree.")
            tree = top
        self.same_repository(tree, run_top, known[0])
        return tree, run_top

    def same_repository(self, tree, run_top, project_top):
        """judge() compares the common dirs with their links resolved;
        the old PowerShell gate compared them as git names them, so a pair that is equal
        only once resolved is refused here. One git could not name is judge()'s."""
        told, project = Tree(tree).common_as_told, Tree(project_top).common_as_told
        if not told or not project:
            return
        if told != project:
            self.block(f"the deploy runs from '{tree}', which is a worktree of a different "
                       f"repository than this project ('{project_top}'). Its sha has no PASS row, "
                       "marker or map here.")
        if run_top != tree and Tree(run_top).common_as_told != project:
            self.block(f"the deploy process runs in '{run_top}', which is not a worktree of this "
                       f"project ('{project_top}').")

    def here(self):
        return self.location

    # -- the policy and the checks ----------------------------------------------

    def policy_blob(self, tree, full, project_top):
        """The deployed sha's map, read here as well: one that is no map blocks
        before anything is asked of it."""
        blob = super().policy_blob(tree, full, project_top)
        if not blob:
            return blob
        import _promote_match  # pylint: disable=import-outside-toplevel
        code, text = git(["--no-replace-objects", "-C", tree, "cat-file", "blob", blob],
                         timeout=max(self.clock.left(), 0.5))
        if code != 0:
            self.block("the deployed sha's committed .crew/verify.json could not be read inside the "
                       f"gate's deadline (git cat-file exit {code}). This is not a pass.")
        why = ""
        try:
            doc = json.loads(text.removeprefix("\ufeff"), object_pairs_hook=_promote_match.no_case_twins)
            if not isinstance(doc, dict):
                why = "does not parse as a JSON object"
        except _promote_match.CaseTwins as exc:
            why = str(exc).removeprefix("it ").replace("which one is policy", "which value is policy")
        except (ValueError, RecursionError):
            why = "does not parse as a JSON object"
        if why:
            self.block(f"the deployed sha's committed .crew/verify.json {why}, so its pre-deploy "
                       "policy cannot be read. This is not a pass.")
        return blob

    def github_rule(self, full, tree, blob):
        sent = self.cmd
        try:
            for self.cmd, _plain in self.readings():
                super().github_rule(full, tree, blob)
        finally:
            self.cmd = sent

    def github_records(self, _promote_github, command, full, names, tree, blob):
        # pylint: disable=too-many-arguments,too-many-positional-arguments
        policy = blob or None
        return _promote_github.decide(command, self.language, full, names, tree, policy,
                                      repr(self.clock.deadline))

    @property
    def shown_sha(self):
        return self.sha

    def verdict(self, tree, blob, full):
        try:
            return super().verdict(tree, blob, full)
        except Stop as stop:
            if stop.code >= VERDICT_BASE:
                self.deny("    This is not a pass. Something in .crew/verify.json or a rollback",
                          "    runbook could not be read. Fix the input and re-run.")
            raise

    def review(self, tree, full):
        helper = os.path.join(HERE, "_promote_review.py")
        out, err, why = io.StringIO(), io.StringIO(), ""
        if not os.path.isfile(helper):
            why = f"{helper} is missing."
        else:
            try:
                import _promote_review  # pylint: disable=import-outside-toplevel
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    status = _promote_review.main([tree, full, repr(self.clock.deadline), *self.envlist])
            except SystemExit as stop:
                status = stop.code if isinstance(stop.code, int) and stop.code else 1
            except Exception:  # pylint: disable=broad-except
                err.write(traceback.format_exc())
                status = 1
            if status == 0:
                return out.getvalue()
            if err.getvalue().strip():
                say(err.getvalue().strip())
            why = f"_promote_review.py exited {status}; its reason is above."
        if incident_active():
            return f"the review-evidence check could not be evaluated: {why} This is not a pass."
        self.deny(f"PROMOTION BLOCKED ({self.envname}, sha {self.sha}, tree {tree}):",
                  f"  - the review-evidence check could not be evaluated: {why}",
                  "    This is not a pass.")
        return ""


GATES = {"bash": Gate, "powershell": PowerShellGate}


def language_of(argv):
    """The language `argv` states: `bash` when it states none, None when it is
    anything the gate does not know."""
    if not argv:
        return "bash"
    return argv[1] if len(argv) == 2 and argv[0] == "--language" and argv[1] in GATES else None


def powershell_main():
    """0 or 2 for whatever this process decides or fails at: nothing stands behind
    this gate to turn 10+N into a message. (crew_selflimit ends a gate that hangs
    with 124, past this function.)"""
    try:
        gate = PowerShellGate()
        return gate.run(sys.stdin.buffer.read().decode("utf-8", errors="replace"))
    except Stop as stop:
        return 0 if stop.code == 0 else 2
    except (Exception, SystemExit):  # pylint: disable=broad-except
        traceback.print_exc()
        say("PROMOTION BLOCKED: the promote gate (_promote_gate.py) failed to run, so crew cannot tell "
            "whether this command deploys. This is not a pass. Its reason is above.")
        return 2


def committed_as_is(blob):
    """Check 3 of the fast path: the map's bytes, or its bytes with every CRLF
    made LF (a `core.autocrlf` checkout), hash to HEAD's blob."""
    import hashlib  # pylint: disable=import-outside-toplevel
    with open(MAP, "rb") as handle:
        data = handle.read()
    algo = "sha1" if len(blob) == 40 else "sha256"

    def blob_id(body):
        digest = hashlib.new(algo)
        digest.update(b"blob %d\0" % len(body))
        digest.update(body)
        return digest.hexdigest()
    return blob in (blob_id(data), blob_id(data.replace(b"\r\n", b"\n")))


# --------------------------------------------------------------------------
# --as-wrapper (CLDDEV-338): what promote-gate.sh answers in shell

WRAPPER_FLAG = "--as-wrapper"
WRAPPER_GIT_SECONDS = 5
WINDOWS = os.name == "nt"   # a name, so the Windows refusal is tested everywhere


def project_path():
    wanted = os.environ.get("CLAUDE_PROJECT_DIR") or "."
    return re.sub(r"^/([A-Za-z])(?:/|$)", r"\1:/", wanted) if WINDOWS else wanted


def enter_project():
    """The wrapper's `cd "${CLAUDE_PROJECT_DIR:-.}" || exit 0`: False where it
    exits 0. On Windows the wrapper's bash also takes `/c/...` and its own mount
    paths: the drive form is translated, and another POSIX path python cannot
    enter is refused, never read as a folder that is not there."""
    wanted = project_path()
    try:
        os.chdir(wanted)
    except (OSError, ValueError):
        if WINDOWS and wanted.startswith("/"):
            say(f"PROMOTION BLOCKED: crew cannot enter the project folder {wanted}, so it cannot read "
                "the deployment map. This is not a pass.")
            raise Stop(2) from None
        return False
    return True


def in_checkout():
    """Is there a `.git` here or above (or a GIT_DIR named)?"""
    if os.environ.get("GIT_DIR"):
        return True
    here = os.getcwd()
    while not os.path.lexists(os.path.join(here, ".git")):
        parent = os.path.dirname(here)
        if parent == here:
            return False
        here = parent
    return True


def map_absent_from_head():
    """git's 1 is also its answer when an object is missing, so "no map" has to
    be shown: HEAD's trees list and hold none, or the branch has no commit yet."""
    code, listed = git(["ls-tree", "HEAD", "--", MAP], timeout=WRAPPER_GIT_SECONDS)
    if code == 0:
        return not listed
    code, ref = git(["symbolic-ref", "-q", "HEAD"], timeout=WRAPPER_GIT_SECONDS)
    return code == 0 and git(["show-ref", "--verify", "-q", ref], timeout=WRAPPER_GIT_SECONDS)[0] == 1


EMPTY_BLOBS = {"e69de29bb2d1d6434b8b29ae775ad8c2e48c5391",
               "473a0f4c3be8a93681a267e3b1e9a7dcda1185436fe141f7749120a303721813"}


def index_maps():
    """(stage, blob) pairs, [] for absent, None for unknown. A blank blob is unreadable."""
    env = {k: v for k, v in os.environ.items() if k != "GIT_INDEX_FILE" and not k.startswith("GIT_TRACE")}
    env["LC_ALL"] = "C"
    code, out, err = git_answer(["ls-files", "--cached", "-s", "--", MAP], WRAPPER_GIT_SECONDS, env)
    if code:
        return None
    if not out:
        if err and any(not line.startswith("hint:") for line in err.removesuffix("\n").split("\n")):
            return None
        return []
    copies = []
    for line in out.removesuffix("\n").split("\n"):
        row = re.fullmatch(r"(100644|100755|120000|160000) ([a-f0-9]{40}(?:[a-f0-9]{24})?) ([0-3])\t(.+)", line)
        if not row:
            return None
        mode, blob, stage, path = row.groups()
        if path != MAP and not path.startswith(MAP + "/"):
            return None
        copies.append((stage, blob if path == MAP and mode.startswith("100") else ""))
    return copies


def repair_map(empty=False):
    say(f"PROMOTION BLOCKED: no readable copy of {MAP}. Put it back with the file editing tool, "
        "which this gate does not stop.")
    if empty:
        say(f"In your own terminal run git rm --cached {MAP} if this repository has no deployment map, "
            "otherwise repair HEAD.")
    else:
        say(f"In your own terminal run git fetch, or restore a good copy and run git add {MAP}.")
    raise Stop(2)


def committed_map():
    """HEAD blob, index copies, or an empty string when there is no map to judge."""
    code, blob = git(["rev-parse", "-q", "--verify", "HEAD:./" + MAP], timeout=WRAPPER_GIT_SECONDS)
    if code == 0 and blob:
        return blob
    absent = False
    if (code == 1 and map_absent_from_head()) or not in_checkout():
        if not in_checkout():
            return ""
        absent = True
    copies = index_maps() if code not in (0, 124, 127) else None
    if copies and all(blob in EMPTY_BLOBS for _, blob in copies):
        if absent:
            return ""
        repair_map(empty=True)
    if copies:
        if not absent:
            say(f"No {MAP} here. git could not tell whether one is committed. Checking the index.")
        return [(stage, "" if blob in EMPTY_BLOBS else blob) for stage, blob in copies]
    if absent:
        return ""
    say(f"PROMOTION BLOCKED: there is no .crew/verify.json here and git could not tell whether one is "
        f"committed (git rev-parse exit {code}), so crew cannot tell whether this command deploys. "
        "This is not a pass.")
    raise Stop(2)


def wrapper_answer(status):
    """promote-gate.sh's reading of the gate's own status: 0 or 2, with its lines."""
    if status in (0, 2):
        return status
    if ENV_BASE < status < VERDICT_BASE:
        say(f"PROMOTION BLOCKED: .crew/verify.json could not be read as a deployment map (exit "
            f"{status - ENV_BASE}).")
        say("  The reason is printed above this line, on stderr, by the check itself")
        say("  - or, if nothing is there, the check crashed and the traceback is.")
        say("  This is NOT a pass. Crew cannot tell whether this command deploys,")
        say("  so it cannot tell whether a pre-deploy gate applies to it. Fix the")
        say("  JSON, or delete .crew/verify.json if this repo should not be gated.")
    elif VERDICT_BASE < status < VERDICT_BASE + 10:
        say("    This is not a pass. Something in .crew/verify.json or a rollback")
        say("    runbook could not be read - a malformed 'last verified' date does")
        say("    exactly this. Fix the input and re-run; the traceback is above.")
    else:
        say(f"PROMOTION BLOCKED: the promote gate (_promote_gate.py) failed to run (exit {status}), so "
            "crew cannot tell whether this command deploys. This is not a pass. Its reason is above.")
    return 2


def wrapper_checks(raw):
    """The status for one Bash payload: the wrapper's checks, then the gate."""
    if not enter_project():
        return 0
    if os.path.exists(MAP) and not os.path.isfile(MAP) and not os.path.isdir(MAP):
        say("PROMOTION BLOCKED: .crew/verify.json is not a regular file (a FIFO, socket or device), so "
            "crew cannot read the deployment map without hanging. This is not a pass. Replace it with "
            "the map file.")
        return 2
    head = dirty = ""
    if not os.path.exists(MAP):
        head = committed_map()
        if not head:
            return 0
        dirty = "deleted, and committed at HEAD"
    try:
        doc = json.loads(raw)
    except (ValueError, RecursionError):
        doc = {}
    if payload_field(doc, "tool_name") == "PowerShell":
        say("PROMOTION BLOCKED: _promote_gate.py --as-wrapper reads a Bash command only, and this is a "
            "PowerShell call. This is not a pass.")
        return 2
    os.environ["CREW_HEAD_MAP"] = head if isinstance(head, str) else ""
    os.environ["CREW_MAP_DIRTY"] = dirty
    gate = Gate()
    if isinstance(head, list):
        gate.index_copies = head
    return gate.run(raw)


def wrapper_entry(payload):
    """--as-wrapper's exit code for `payload`: 0 or 2. The wrapper reads up to
    the first NUL (`read -d ''`) and ends it with a newline."""
    try:
        status = wrapper_checks(payload.split("\0", 1)[0] + "\n")
    except Stop as stop:
        status = stop.code
    except (Exception, SystemExit):  # pylint: disable=broad-except
        traceback.print_exc()
        status = 1
    return wrapper_answer(status)


def main(argv=()):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace", newline="\n")
        except (AttributeError, ValueError):
            pass
    if list(argv) == [WRAPPER_FLAG]:
        return wrapper_entry(sys.stdin.buffer.read().decode("utf-8", errors="replace"))
    language = language_of(list(argv))
    if language is None:
        say("PROMOTION BLOCKED: _promote_gate.py was not told a command language it knows (--language "
            "bash or powershell), so crew cannot read this command. This is not a pass.")
        return 2
    if language == "powershell":
        return powershell_main()
    gate = Gate()
    try:
        raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")
        return gate.run(raw)
    except Stop as stop:
        return stop.code
    except SystemExit:
        # An imported helper ended the interpreter on its own (a broken or replaced
        # one). Letting its status through could be a 0, an allow nobody decided.
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    # only as a script: an in-process caller (a test) must not get an exit timer
    crew_selflimit.arm(18, "_promote_gate")
    sys.exit(main(sys.argv[1:]))
