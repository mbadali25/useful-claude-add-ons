"""Whether scope_guard.py asks its further reading, scope_fold.py, about a command, and in what time
(CLDDEV-314).

scope_guard.py calls `after` last, once every rule of its own has allowed the command, in the process the
hook started. So what those rules refuse never waits for, or depends on, another process. scope_fold.py can
be slow in ways nobody has listed, and crew_hook.py kills a guard that is late, which allows in an unarmed
repo. So it runs in a child that is killed while there is still time to answer, and a kill refuses.

A child costs a Python start, so `may_build` names few commands: a program handed to an interpreter that
calls a writer and holds a piece of a protected name, or character codes. Those few are refused when a busy
machine leaves no time to judge them; no other command is.

`Scripts` also lives here (scope_guard.py is at its length limit): it reads the scripts a command hands a
trust verb to, in limited time. So do `Reason` and `hint` (CLDDEV-402): what a refusal for the machine config
says it read. They run once the refusal is decided, and decide nothing.
"""
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time

_STARTED = time.time()
# crew_hook.py's limit for the guard, and what is kept of it to kill the child, say so and exit.
_HOOK_SECONDS, _KEPT_SECONDS, _CHILD_SECONDS = 15.0, 4.0, 9.0
END_VARIABLE = "CREW_GUARD_END"     # set by crew_hook.py: when it kills this guard, in ms since the epoch
SCRIPT_SECONDS, _SCRIPT_BYTES = 4.0, 2_000_000      # for all the scripts one command names; for one script

POWERSHELL_RE = re.compile(r"\b(?:pwsh|powershell)\b", re.IGNORECASE)
# Every pattern here is linear: no repeat can start inside another's match and run on.
_PROGRAM_RE = re.compile(
    r"\b(?:py(?:thon[\d.]*w?)?|node(?:js)?|deno|bun|tsx|pwsh|powershell)\b", re.IGNORECASE)
_HANDED_RE = re.compile(r"<<|\||(?<!\S)--?(?:[a-z]{0,6}[cep]|eval|print|command)(?![\w-])", re.IGNORECASE)
_PIECE_RE = re.compile(
    r"verif|trust|crew|\.cla|config\.|fig\.json|\b(?:chr|bytes|bytearray)\b|\bchar\b|charcode|codepoint"
    r"|\\(?:x[0-9a-f]{2}|u\{?00)", re.IGNORECASE)
_WRITER_RE = re.compile(
    r"(?<!stdout)(?<!stderr)(?<!buffer)\.write(?:lines|_text|_bytes)?\s{0,9}\("
    r"|\.(?:renames?|link|symlink|remove|unlink|truncate|rmdir|removedirs|copy\w{0,9}|move|rmtree|touch|symlink_to"
    r"|hardlink_to)\b"
    r"|\b(?:os|shutil)\.replace\b|\.replace\s{0,9}\([^,()]{0,200}\)|Path\([^()]{0,200}\)\.replace\b"
    r"|\bfrom\s{1,9}(?:os|shutil)\s{1,9}import\b|\bimport\s{1,9}(?:os|shutil)\s{1,9}as\b"
    r"|\b(?:writeFile|appendFile|copyFile|createWriteStream)|\b(?:rename|unlink|truncate|rm|symlink|link|cp)Sync\b"
    r"|\bfs\.(?:promises\.)?(?:rm|cp)\b")
_OPEN_MODE_RE = re.compile(r"""["'](?:[rbt]?[wax][bt+]{0,2}|[rbt]{1,2}\+[bt]?)\\?["']""")
_SPAWN_RE = re.compile(
    r"(?:system|popen|run|call|check_output|getoutput|getstatusoutput|exec\w{0,8}|spawn\w{0,4})\s{0,9}\(",
    re.IGNORECASE)
_COMMAND_RE = re.compile(
    r"(?<![\w.-])(?:cp|mv|rm|ln|dd|tee|install|rsync|truncate|touch|unlink|sed|copy|move|del|erase|ren|xcopy|robocopy)"
    r"(?![\w.(=-])|>|-(?:content|item)\b|out-file", re.IGNORECASE)
_POWERSHELL_WRITER_RE = re.compile(
    r"\b(?:(?:Set|Add|Clear)-Content|Out-File|Tee-Object|StreamWriter"
    r"|(?:Copy|Move|Remove|Rename|New|Set)-Item(?:Property)?)\b|\bFile\]"
    r"|(?:^|[;|{(&]|\s-c|-command)[ \t]{0,9}(?:sc|ac|cpi|cp|copy|mi|mv|move|ri|rm|del|erase|ren|rni|ni|tee)[ \t]"
    r"|(?<![-=<>*&\d])>{1,2}[ \t]{0,9}[$(]", re.IGNORECASE | re.MULTILINE)
# Writers that only scope_fold.py's `_Further` knows (CLDDEV-321).
_FURTHER_WRITER_RE = re.compile(r"\bExport-(?:Csv|Clixml)\b|\s-OutF[a-z]{0,3}\b", re.IGNORECASE)
_NO_MARKS = str.maketrans("", "", "'\"`\\")


def may_build(command, tool):
    """Whether `command` hands a program to an interpreter that may build a protected name and write a
    file. Asked in the hook's own process, so in time linear in the command's length."""
    if not _PIECE_RE.search(command) and command.count(",") < 9:    # `[118, 101, ...]` has no piece
        return False
    joined = command.replace("\r\n", "\n").replace("\\\n", "").replace("`\n", "")
    bare = joined.translate(_NO_MARKS)
    shell = tool == "PowerShell" or bool(POWERSHELL_RE.search(bare))
    if shell and (_POWERSHELL_WRITER_RE.search(bare) or _FURTHER_WRITER_RE.search(bare)):
        return True
    if not (_PROGRAM_RE.search(bare) and _HANDED_RE.search(bare)):
        return False
    return bool(_WRITER_RE.search(bare) or "open" in bare and _OPEN_MODE_RE.search(command)
                or _SPAWN_RE.search(bare) and _COMMAND_RE.search(bare))


def deny(tool, reason):
    """Say why on stderr, as scope_guard.py does; the exit code of a refusal."""
    sys.stderr.write(f"SCOPE GUARD: refused this {tool} command -- {reason}.\n")
    return 2


def seconds_left():
    """What the child may take, counted from when crew_hook.py started the guard, or from when this
    process did if nothing says. A time further off than the hook's limit is not believed."""
    end = _STARTED + _HOOK_SECONDS
    try:
        end = min(end, int(os.environ[END_VARIABLE]) / 1000)
    except (KeyError, ValueError):
        pass
    return min(_CHILD_SECONDS, end - _KEPT_SECONDS - time.time())


class _Late(Exception):
    """The scripts a command names could not all be read in time."""


def script_bytes(path):
    """The bytes of the regular file `path`; None when it cannot be read or is over the size limit.
    On Windows a path with no drive letter is not read: Git Bash's `/tmp/x` is a file in its own `/tmp`, and
    PowerShell's is on the drive it stands on, while Python opens `C:\\tmp\\x`, so another file would be judged."""
    if os.name == "nt" and not re.match(r"[A-Za-z]:[\\/]", path):
        return None
    try:
        if not os.path.isfile(path) or os.path.getsize(path) > _SCRIPT_BYTES:
            return None
        with open(path, "rb") as handle:
            return handle.read()
    except OSError:
        return None


class Scripts:
    """What one decision has read of the scripts its command names: each path once, and all of them in
    `SCRIPT_SECONDS`, or in what the hook has left if that is less (CLDDEV-287). Past that it raises,
    and scope_guard.py refuses. The clock is read between steps: the file is read in a thread, so a
    drive that hangs is late too, and one search of one file (2 MB at most, a linear pattern) cannot be
    stopped but ends well inside what `_KEPT_SECONDS` keeps."""

    def __init__(self):
        self.verdicts, self.seconds = {}, SCRIPT_SECONDS

    def begin(self):
        """Start a decision: nothing read, all of the time left."""
        self.__init__()  # pylint: disable=unnecessary-dunder-call

    def are_clean(self, path, patterns):
        """Whether the file `path` can be read and none of `patterns` is found in it."""
        if path not in self.verdicts:
            started = time.monotonic()
            try:
                self.verdicts[path] = self._judge(path, patterns, started + min(self.seconds, _hook_seconds()))
            finally:
                self.seconds -= time.monotonic() - started
        return self.verdicts[path]

    @staticmethod
    def _judge(path, patterns, end):
        answer = queue.SimpleQueue()

        def read():
            try:
                answer.put(script_bytes(path))
            except BaseException as exc:  # pylint: disable=broad-except
                answer.put(exc)     # raised below, where it refuses

        def in_time():
            left = end - time.monotonic()
            if left <= 0:
                raise _Late
            return left

        in_time()
        threading.Thread(target=read, daemon=True).start()
        try:
            body = answer.get(timeout=in_time())
        except queue.Empty:
            raise _Late from None
        if isinstance(body, BaseException):
            raise body
        text, clean = (body or b"").decode("utf-8", "ignore"), body is not None
        for pattern in patterns:
            in_time()
            clean = clean and not pattern.search(text)
        in_time()
        return clean


def _hook_seconds():
    """What crew_hook.py leaves this process, less what is kept to answer; no limit if it said nothing."""
    try:
        return int(os.environ[END_VARIABLE]) / 1000 - _KEPT_SECONDS - time.time()
    except (KeyError, ValueError):
        return float("inf")


SCRIPTS = Scripts()


def unjudged_scripts(exc):
    """Why a command is refused when reading its scripts raised `exc`."""
    why = ("ran out of time reading the scripts this command names" if isinstance(exc, _Late)
           else f"could not judge the scripts this command names ({type(exc).__name__})")
    return f"the guard {why}, and a command it cannot judge is refused; name fewer scripts in one command"


class Reason(str):
    """A refusal and what decided it: (kind, path, word), or nothing. It equals its plain text, so a rule that
    compares the reason sees no difference."""
    evidence = ()


_EDGE = r"""\s'"`;&|<>()=,"""     # what ends a path word in scope_guard.py's `_PATH_WORD`
_SHOWN_PATH_RE = re.compile(r"[A-Za-z0-9._/~:${}%-]{1,60}")
_FOLDER_RE = re.compile(r"\b(?:cd|sl|chdir|pushd|popd|(?:Set|Push|Pop)-Location)\b", re.IGNORECASE)
_ROOTED_RE = re.compile(r"[/~$%]|[A-Za-z]:")
_CONFIG_RE = re.compile(r"config\.json|\.claude|claude~[0-9]|CLAUDE_CONFIG|(?:\$[\w:{}]+|%\w+%)/+crew(?![\w.-])"
                        r"|\.git/|hooks/|/hooks", re.IGNORECASE)      # and a git hook, which the next commit runs
_OPENER_RE = re.compile(
    r"""(?<![<\\])<<(?!<)(?P<tabs>-?)[ \t]*(?:(?P<mark>['"])(?P<plain>[\w.-]+)(?P=mark)|(?P<live>[\w.-]+))"""
    r"(?=[\s;&|>]|$)")
_PS_OPENER_RE = re.compile(r"""(?<!\S)@(?P<quote>['"])[ \t]*$""")
_MESSAGE_RE = re.compile(r'"\$\(cat[ \t]+$')         # git commit -m "$(cat <<'EOF'
_PS_ODD_RE = re.compile(r"""[`\\]['"]|[\u2018-\u201e]""")      # what PowerShell reads as a quote, or not as one
_MARK_RE = re.compile(r"""\\.|['"]""", re.DOTALL)
_QUOTED_RE = re.compile(r"""'([^']*)'|"((?:[^"\\]|\\.)*)"|\\.""", re.DOTALL)
_RUNS_RE = re.compile(r"`|\$\(|\$\{[\s|]")
# What leaves the target of a write unread: a wildcard, a variable, the folder before (`~-`, `cd -`), a short name.
_UNREAD_RE = re.compile(r"[*?\[$]|~[-+0-9]|(?m:^|[;&|])[ \t]*cd\b[^;&|\n]*[ \t/][-+]", re.IGNORECASE)
# What only writes, sends or reads text. This list grants nothing: it decides which last line a refusal shows.
_TEXT_COMMAND_RE = re.compile(
    r"\s*(?:(?:cat|tee|echo|printf|cd|mkdir|ls|pwd|wc|head|tail|grep|true|Write-Output|Write-Host|Set-Content"
    r"|Add-Content|Out-File|git[ \t]+(?:add|commit|tag|status)|gh[ \t]+(?:pr|issue|release|api))(?![\w.-])|$)",
    re.IGNORECASE)
_READ_LINE = "the guard reads the text and does not run it."
_STOP_LINE = ("  Stop: if this is meant to change crew's config, only the owner does that. "
              "Approving trust does not change this.")
_ROUTE_LINE = ("  If this only writes or sends text, write that text with the Write or Edit tool. Do not move the "
               "refused command into a script. Approving trust does not change this.")
_DETERMINED = {
    "above": "the text holds the copy, move or unpack word `{word}` and the path `{path}`, a folder "
             "above crew's config",
    "key": "the text holds `{word}`, the name of that setting",
    "config": "the text names crew's config file or folder, `{path}`",
    "parts": "the text names `{path}`, which may be crew's config folder",
}


def _quote_after(text, quote):
    """The quote still open after `text`, when `quote` was open before it; "" for none."""
    for hit in _MARK_RE.finditer(text):
        mark = hit[0]
        if quote == "'" and mark == "\\'" or mark == quote:
            quote = ""
        elif mark in "'\"" and not quote:
            quote = mark
    return quote


def _texts(command, tool):
    """(the texts that `command` writes or sends, what stands outside them), or None when something else may run."""
    command = command.replace("\r\n", "\n")
    if re.search(r"[\0\r]", command) or tool == "PowerShell" and _PS_ODD_RE.search(command):
        return None
    texts, rest, body, end, tabs, live, quote = [], [], [], None, False, False, ""
    for line in command.split("\n"):
        if end is not None:
            closes = line.startswith(end) if tool == "PowerShell" else (line.lstrip("\t") if tabs else line) == end
            if not closes:
                body.append(line)
                continue
            if live and _RUNS_RE.search("\n".join(body)):
                return None
            texts.append("\n".join(body))
            if tool == "PowerShell":
                if len(body) == 1 and _UNREAD_RE.search(body[0]):
                    return None     # one line may be a path
                rest[-1] += line[len(end):]
                quote = _quote_after(line[len(end):], quote)
            end, body = None, []
            continue
        opened = (_PS_OPENER_RE if tool == "PowerShell" else _OPENER_RE).search(line)
        before = _quote_after(line[:opened.start()] if opened else line, quote)
        if opened:       # one that stands in a quoted text opens nothing, and its line has to end with it
            then = line[opened.end():]
            message = bool(_MESSAGE_RE.search(line[:opened.start()]))
            if before != ('"' if message else "") or (then.strip() if message else
                                                      _quote_after(then, "") or then.endswith("\\")):
                return None
        quote = before
        if opened and tool == "PowerShell":
            end, live = opened["quote"] + "@", opened["quote"] == '"'
        elif opened:
            end, live, tabs = opened["plain"] or opened["live"], bool(opened["live"]), bool(opened["tabs"])
        rest.append(line[:opened.start()] + " _ " + line[opened.end():] if opened else line)
    if end is not None:
        return None
    # `-m "$(cat <<'EOF'` ... `)"` is a message; its text is already taken out.
    outside = re.sub(r'"\$\(cat[ \t]+_[ \t]*\n[ \t]*\n?[ \t]*\)"', "_", "\n".join(rest))

    def taken(hit):
        if hit.lastindex is None:
            return hit[0]
        text = hit[hit.lastindex]
        texts.append(text)
        live = hit.lastindex == 2 and re.search(r"[`$]", text)
        # PowerShell reads a wildcard in a quoted path too.
        return "`" if live or text in ("-", "+") or tool == "PowerShell" and _UNREAD_RE.search(text) else "_"

    outside = re.sub(r"[0-9]?>&[0-9]", " ", _QUOTED_RE.sub(taken, outside))
    if tool == "PowerShell" and "&" not in outside:
        outside = re.sub(r"(?m)^[ \t]*_(?=[ \t]*\|)", "echo _", outside)      # a text that is piped on
    if re.search(r"""['"`(){}]|\$_|(?<![^\s;&|<>])#""", outside) or not all(
            _TEXT_COMMAND_RE.match(stage) for stage in re.split(r"[;&|\n]", outside)):
        return None
    return texts, outside


def _only_text(command, tool, patterns, config):
    """Whether what decided stands only in text that is written or sent, and crew's config is not named, nor may be:
    a target that the guard cannot read is one that may be the config."""
    bare = command.translate(str.maketrans("", "", "'\"`"))
    folder = os.path.dirname(config).replace("\\", "/").lower() if config else None
    for reading in (bare.replace("\\", "/"), bare.replace("\\", "")):
        if _CONFIG_RE.search(reading) or folder and folder in reading.lower():
            return False
    found = _texts(command, tool)
    if found is None:
        return False
    texts, outside = ([text.replace("\\", "/") for text in found[0]], found[1].replace("\\", "/"))
    if _UNREAD_RE.search(outside):
        return False
    return all(any(map(one.search, texts)) and not one.search(outside) for one in patterns)


def hint(reason, command, tool, config):
    """The lines under a refusal that read `command` as a change of the machine config, which is at `config`: what
    the guard determined, what it could not tell, and what to do. A word is shown only where the command as sent
    holds it whole, and no line says how to get the refused action to run."""
    kind, path, word = getattr(reason, "evidence", ()) or ("none", "", "")
    sent = command.replace("\\", "/")
    patterns = [re.compile(rf"(?<![\w-]){re.escape(word)}(?!\w)", re.IGNORECASE)] if word else []
    if path:
        patterns.append(re.compile(re.escape(path) + r"(?![\w-])" if kind == "parts"
                                   else rf"(?<![^{_EDGE}]){re.escape(path)}(?![^{_EDGE}])"))
    known = bool(patterns) and all(one.search(sent) for one in patterns)
    if path and not _SHOWN_PATH_RE.fullmatch(path):
        known = False
    if path and kind != "parts" and not _ROOTED_RE.match(path) and _FOLDER_RE.search(command):
        known = False      # the guard read it from the folder of the call
    if not known:
        return [f"  Could not tell: which words decided it, or whether anything is changed; {_READ_LINE}", _STOP_LINE]
    route = kind in ("above", "key") and _only_text(command, tool, patterns, config)
    return [f"  Determined: {_DETERMINED[kind].format(path=path, word=word)}.",
            f"  Could not tell: whether anything is changed there; {_READ_LINE}",
            _ROUTE_LINE if route else _STOP_LINE]


def after(data):
    """The exit code for a payload that every other rule allows: 0, or 2 with the reason on stderr."""
    tool_input = data.get("tool_input") if isinstance(data, dict) else None
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if data.get("tool_name") not in ("Bash", "PowerShell") or not isinstance(command, str):
        return 0
    if not may_build(command, data["tool_name"]):
        return 0
    seconds = seconds_left()
    if seconds <= 0:
        why = "the hook had no time left to read the names it builds"
    else:
        try:
            child = subprocess.run(
                [sys.executable, "-E", "-s", "-X", "utf8", *(["-B"] if sys.dont_write_bytecode else []),
                 os.path.join(os.path.dirname(os.path.abspath(__file__)), "scope_fold.py")],
                input=json.dumps(data).encode("utf-8"), capture_output=True, timeout=seconds, check=False)
        except subprocess.TimeoutExpired:
            why = f"the names it builds were still being read after {seconds:.1f} s"
        except Exception as exc:  # pylint: disable=broad-except
            why = f"the process that reads the names it builds did not start ({type(exc).__name__})"
        else:
            if child.returncode == 0:
                return 0
            said = child.stderr.decode("utf-8", "replace")
            if child.returncode == 2 and said.startswith("SCOPE GUARD: "):
                sys.stderr.write(said)
                return 2
            why = f"the process that reads the names it builds exited {child.returncode} without a decision"
    return deny(data["tool_name"], why + ", and a command the guard cannot judge is refused in every scope.mode; "
                "try again, or split it into smaller commands")
