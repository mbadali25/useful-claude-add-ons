#!/usr/bin/env python3
"""What install-prerequisites.{sh,ps1} find already installed, read once for both.

CLDDEV-336: the installed marketplaces, plugins and MCP servers, worked out from the
text of `claude plugin marketplace list --json`, `claude plugin list --json` and
`claude mcp list`. In a clone with Python, both installers fill their caches from

    installer_state.py sh|ps1 marketplaces|plugins|mcp < listing

which prints one tab-separated record per entry and then "end":

    marketplace  name  repo
    plugin       name  version  0|1  marketplace              (sh: one per copy)
    plugin       id    version  0|1  [marketplace ...]        (ps1: one per name)
    server       name

Only the last field can be empty: the .sh drops an empty one before it. So a missing
version is "-" for the .ps1. An installer that gets anything else, or any other exit
status than 0, uses its own reading. scripts/_test/installer-state.py holds the two
readings together.

Then what to do with each wanted plugin, decided before anything runs. The installer
says on stdin what it holds, and ends with "end":

    installer_state.py sh|ps1 plan <config> <updates 0|1> <pwsh 0|1> <windows 0|1>
        held  name  [marketplace ...]     an installed plugin
        head  marketplace  commit         what the marketplace's clone is at, if known
        want  name@marketplace

    verdict  name@marketplace  install|alongside  version
                               off | current | update
                               compare  old commit  source path
                               blocked  reason

"compare" leaves one question to git: have the files under that path changed since the
old commit? No means current; yes, or no answer, means update. And after an update:

    installer_state.py sh|ps1 after <config> <force 0|1>
        spec ... | before version | after version | changed 0|1 | head commit

    after  updated|refreshed|reinstall|stale|current

It starts no process and writes nothing. plan and after read what Claude Code keeps under
<config>/plugins and each marketplace's catalogue. A file that is not there gives no
commit, so the plugin is updated; one that cannot be read in full is refused, so neither
ever reads as "current". An error names no part of a listing, as the MCP one can hold keys.

The installers differ, and both readings are kept as they are:
  * the .sh compares names exactly, the .ps1 ignores case;
  * a copy with no version is 'unknown' to the .sh and empty to the .ps1;
  * with two copies of one bare name the .sh reports the first one's version, the
    .ps1 the last enabled one's (or the last one's, where none is enabled);
  * the list of marketplaces a name came from repeats entries and says 'unknown' in
    the .sh, and does neither in the .ps1.

A listing this cannot read raises ListingError: it is never "nothing installed".
"""
import json
import os
import re
import sys


class ListingError(Exception):
    """A listing, a request or a file could not be read in full."""


def _same(sh, left, right):
    return left == right if sh else left.lower() == right.lower()


def _rows(text, what):
    try:
        rows = json.loads(text)
    except (ValueError, RecursionError) as error:
        raise ListingError(f"the {what} listing is not JSON") from error
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ListingError(f"the {what} listing is not a list of objects")
    return rows


def _field(row, key, what):
    """A string or nothing. A tab or a line end would split a record."""
    value = row.get(key)
    if value is None:
        return ""
    if not isinstance(value, str) or any(mark < " " for mark in value):
        raise ListingError(f"the {what} listing has an unusable '{key}'")
    return value


def _flag(enabled):
    return "1" if enabled else "0"


class State:
    """`style` is 'sh' or 'ps1'; the two listings are the CLI's own output."""

    def __init__(self, style, marketplaces, plugins):
        if style not in ("sh", "ps1"):
            raise ValueError(f"no such installer style: {style}")
        self.sh = style == "sh"
        self.marketplaces = []
        for row in _rows(marketplaces, "marketplace"):
            name = _field(row, "name", "marketplace")
            if not name:
                raise ListingError("the marketplace listing has an entry with no name")
            self.marketplaces.append((name, _field(row, "repo", "marketplace")))
        self.plugins = []   # (name, version, enabled, marketplace, id), in the CLI's order
        for row in _rows(plugins, "plugin"):
            ident = _field(row, "id", "plugin")
            if not ident:
                continue
            bits = ident.split("@")
            if not bits[0] or not isinstance(row.get("enabled"), (bool, type(None))):
                raise ListingError("the plugin listing has an unusable entry")
            version = _field(row, "version", "plugin") or ("unknown" if self.sh else "")
            self.plugins.append((bits[0], version, bool(row.get("enabled")),
                                 bits[1] if len(bits) > 1 else "", ident))

    def _same(self, left, right):
        return _same(self.sh, left, right)

    def _copies(self, name):
        return [plugin for plugin in self.plugins if self._same(plugin[0], name)]

    @staticmethod
    def _chosen(copies):
        """The copy the .ps1 keeps of one name."""
        return ([copy for copy in copies if copy[2]] or copies)[-1]

    @staticmethod
    def _unique(copies):
        """The .ps1's marketplaces of one name, each once."""
        unique = {}
        for market in filter(None, (copy[3] for copy in copies)):
            unique.setdefault(market.lower(), market)
        return list(unique.values())

    def marketplace_installed(self, ident):
        """By marketplace name, by 'owner/repo', or by a name equal to the repo half."""
        tail = ident.rsplit("/", 1)[-1]
        return any(self._same(name, ident) or (repo and self._same(repo, ident))
                   or ("/" in ident and self._same(name, tail))
                   for name, repo in self.marketplaces)

    def plugin_version(self, name):
        """The version the installer reports, or None where the name is not installed."""
        copies = self._copies(name)
        if not copies:
            return None
        if self.sh:
            return copies[0][1]
        return self._chosen(copies)[1]

    def installed_from(self, name, marketplace):
        """With no marketplace to compare against, any copy of the name counts."""
        return any(not marketplace or self._same(copy[3], marketplace)
                   for copy in self._copies(name))

    def plugin_marketplaces(self, name):
        """Where the copies of a name came from, as the warning spells it."""
        copies = self._copies(name)
        if self.sh:
            return ", ".join(market or "unknown" for market in (copy[3] for copy in copies))
        return ", ".join(self._unique(copies))

    def plugin_enabled(self, name):
        """One live copy of the name is enough."""
        return any(copy[2] for copy in self._copies(name))

    def marketplace_records(self):
        return [("marketplace", name, repo) for name, repo in self.marketplaces]

    def plugin_records(self):
        """Every copy for the .sh; for the .ps1 what it keeps of each name."""
        if self.sh:
            return [("plugin", copy[0], copy[1], _flag(copy[2]), copy[3])
                    for copy in self.plugins]
        rows = []
        for name in dict.fromkeys(plugin[0].lower() for plugin in self.plugins):
            copies = self._copies(name)
            chosen = self._chosen(copies)
            if chosen[1] == "-":
                raise ListingError("the plugin listing has a version that reads as none")
            rows.append(("plugin", chosen[4], chosen[1] or "-", _flag(chosen[2]),
                         *self._unique(copies)))
        return rows


def mcp_servers(style, text):
    """The name in front of each line's first colon. Nothing else leaves this function."""
    if not text.strip():
        raise ListingError("the MCP listing is empty")
    space = r"[ \t\r\f\v]" if style == "sh" else r"\s"
    name = re.compile(rf"{space}*([A-Za-z0-9_.-]+){space}*:")
    return [found.group(1) for found in map(name.match, text.split("\n")) if found]


def _read_file(path):
    """The text, or None where there is no such file."""
    try:
        with open(path, "rb") as handle:
            return handle.read().decode("utf-8")
    except (FileNotFoundError, NotADirectoryError):
        return None
    except (OSError, ValueError) as error:
        raise ListingError("a file of the Claude configuration cannot be read") from error


def _distinct(pairs):
    """PowerShell refuses names that differ only in case, and the .sh's two readers differ."""
    if len({name.lower() for name, _ in pairs}) != len(pairs):
        raise ListingError("a file repeats a name")
    return dict(pairs)


def _typed(value, kind, what):
    """An object or a list; none is an empty one."""
    if value is None:
        return kind()
    if not isinstance(value, kind):
        raise ListingError(f"the {what} file has another shape")
    return value


class Decision:
    """What to do with a plugin, from what is held and the files `read` gives."""

    def __init__(self, style, config, flags=(True, False, False), read=_read_file):
        self.sh = style == "sh"
        self.updates, self.pwsh, self.windows = flags
        self.held = []      # (name, its marketplaces)
        self.heads = []     # (marketplace, commit)
        self._folder = os.path.join(config, "plugins")
        self._read = read
        self._loaded = {}

    def _same(self, left, right):
        return _same(self.sh, left, right)

    def _held(self, name):
        return [markets for held, markets in self.held if self._same(held, name)]

    def _load(self, path, what):
        if path not in self._loaded:
            text = self._read(path)
            try:
                data = {} if text is None else json.loads(text, object_pairs_hook=_distinct)
            except (ValueError, RecursionError) as error:
                raise ListingError(f"the {what} file is not JSON") from error
            if data is None:
                raise ListingError(f"the {what} file has another shape")
            self._loaded[path] = _typed(data, dict, what)
        return self._loaded[path]

    def commit(self, spec):
        """The marketplace commit the installed copy came from, or nothing."""
        # Windows PowerShell 5.1, and the .sh's own Python on Windows, read these files in
        # the machine's code page.
        if (not self.sh or os.name == "nt") and any(mark > "~" for mark in spec):
            raise ListingError("a plugin name is not plain ASCII")
        what, found = "installed plugins", ""
        data = self._load(os.path.join(self._folder, "installed_plugins.json"), what)
        for ident, copies in _typed(data.get("plugins"), dict, what).items():
            for copy in _typed(copies, list, what):
                commit = _field(_typed(copy, dict, what), "gitCommitSha", what)
                if self._same(ident, spec):
                    found = found or commit
        return found

    def _clone(self, market):
        """Where a marketplace is: its recorded place, or else the usual one."""
        what, found = "known marketplaces", ""
        data = self._load(os.path.join(self._folder, "known_marketplaces.json"), what)
        for name, entry in data.items():
            place = _field(_typed(entry, dict, what), "installLocation", what)
            if self._same(name, market):
                found = place
        if self.sh and os.name == "nt" and found.startswith("/"):
            raise ListingError("a marketplace is at a path only Git Bash can read")
        return found or os.path.join(self._folder, "marketplaces", market)

    def _listed(self, name, market):
        """The version and source path the marketplace's catalogue gives a plugin."""
        if not market:
            return "unknown", ""
        what, found = "marketplace", []
        path = os.path.join(self._clone(market), ".claude-plugin", "marketplace.json")
        for entry in _typed(self._load(path, what).get("plugins"), list, what):
            entry = _typed(entry, dict, what)
            version = _field(entry, "version", what)
            if entry.get("version") == "":
                raise ListingError("the marketplace file has an empty version")
            # Only a path inside the clone can be compared; a source may be an object.
            source = _field(entry, "source", what) if isinstance(entry.get("source"), str) else ""
            if self._same(_field(entry, "name", what), name):
                found.append((version or "unknown", source[2:] if source[:2] == "./" else source))
        if not found:
            return "unknown", ""
        if self.sh:
            return found[0][0], next((source for _, source in found if source), "")
        return found[-1]

    def _blocked(self, name):
        """Why a PowerShell language server must not be installed here. There are two, for
        the same files, and Claude Code runs one server per extension."""
        if self._same(name, "pwsh-lsp"):
            if self._held("powershell-lsp"):
                return "powershell-installed"
            return "" if self.pwsh else "no-pwsh"
        if self._same(name, "powershell-lsp"):
            if not self.windows:
                return "not-windows"
            if self.pwsh:
                return "has-pwsh"
            return "pwsh-installed" if self._held("pwsh-lsp") else ""
        return ""

    def verdict(self, spec):
        name, _, market = spec.partition("@")
        version, source = self._listed(name, market)
        held = self._held(name)
        if not held:
            reason = self._blocked(name)
            return ("blocked", reason) if reason else ("install", version)
        # The bare name is no proof: two marketplaces can publish different plugins under it.
        if market and not any(self._same(have, market) for markets in held for have in markets):
            return ("alongside", version)
        if not self.updates:
            return ("off",)
        commit = self.commit(spec) if market else ""
        head = next((head for at, head in self.heads if self._same(at, market)), "")
        if not (head and commit):
            return ("update",)
        if self._same(head, commit):
            return ("current",)
        return ("compare", commit, source) if source else ("update",)

    def outcome(self, spec, before, after, changed, head, force):
        """What an update did. The CLI goes by the declared version, so changed files
        under an unchanged version leave the installed copy stale."""
        if not self._same(before, after):
            return "updated"
        if not changed:
            return "current"
        if self._same(self.commit(spec), head):
            return "refreshed"
        return "reinstall" if force else "stale"


def _request(text):
    """The installer's lines as fields. A cut-off request is refused."""
    lines = text.replace("\r\n", "\n").split("\n")
    if lines[-2:] != ["end", ""]:
        raise ListingError("the request has no last line")
    rows = [line.split("\t") for line in lines[:-2]]
    if any(len(row) < 2 or not row[1] for row in rows):
        raise ListingError("the request has an empty line")
    return rows


def plan(style, text, config, flags, read=_read_file):
    rules, wanted = Decision(style, config, flags, read), []
    for kind, *fields in _request(text):
        if kind == "held":
            rules.held.append((fields[0], [market for market in fields[1:] if market]))
        elif kind == "head" and len(fields) == 2 and fields[1]:
            rules.heads.append(tuple(fields))
        elif kind == "want" and len(fields) == 1:
            wanted.append(fields[0])
        else:
            raise ListingError("the request has an unknown line")
    return [("verdict", spec, *rules.verdict(spec)) for spec in wanted]


def after_update(style, text, config, force, read=_read_file):
    told = {"spec": "", "before": "", "after": "", "changed": "", "head": ""}
    for kind, *fields in _request(text):
        if told.get(kind) != "" or len(fields) != 1:
            raise ListingError("the request has an unknown line")
        told[kind] = fields[0]
    spec, before, after, changed, head = told.values()
    if not spec or changed not in ("0", "1") or (changed == "1" and not head):
        raise ListingError("the request is not complete")
    rules = Decision(style, config, read=read)
    return [("after", rules.outcome(spec, before, after, changed == "1", head, force))]


def records(style, listing, text, more=()):
    if listing in ("plan", "after"):
        config, flags = more[0], [flag == "1" for flag in more[1:]]
        # A path this Python cannot follow would read as nothing being there.
        if not os.path.isdir(config):
            raise ListingError("the Claude configuration folder is not there")
        if listing == "plan":
            return plan(style, text, config, flags)
        return after_update(style, text, config, flags[0])
    if listing == "mcp":
        return [("server", name) for name in mcp_servers(style, text)]
    if listing == "marketplaces":
        return State(style, text, "[]").marketplace_records()
    return State(style, "[]", text).plugin_records()


USAGE = """usage: installer_state.py sh|ps1 marketplaces|plugins|mcp < listing
       installer_state.py sh|ps1 plan <config> <updates> <pwsh> <windows> < request
       installer_state.py sh|ps1 after <config> <force> < request
"""
LISTINGS = ("marketplaces", "plugins", "mcp")
FLAGS = {"plan": 3, "after": 1}


def _usable(args):
    if len(args) < 2 or args[0] not in ("sh", "ps1"):
        return False
    listing, more = args[1], args[2:]
    if listing in LISTINGS:
        return not more
    return (listing in FLAGS and len(more) == FLAGS[listing] + 1
            and all(flag in ("0", "1") for flag in more[1:]))


def main(args):
    if not _usable(args):
        sys.stderr.write(USAGE)
        return 2
    style, listing = args[:2]
    try:
        # Bytes both ways: the console's own encoding and line ends must not matter.
        text = sys.stdin.buffer.read().decode("utf-8-sig")
        rows = records(style, listing, text, args[2:])
        out = ("".join("\t".join(row) + "\n" for row in rows) + "end\n").encode("utf-8")
    except ListingError as error:
        sys.stderr.write(f"installer_state.py: {error}\n")
        return 1
    except UnicodeError:
        sys.stderr.write(f"installer_state.py: the {listing} listing is not UTF-8\n")
        return 1
    sys.stdout.buffer.write(out)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
