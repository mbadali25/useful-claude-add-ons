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

It reads text it is given. It starts no process and opens no file. An error names no
part of the listing, as the MCP one can hold keys.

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
import re
import sys


class ListingError(Exception):
    """A listing could not be read in full."""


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
        return left == right if self.sh else left.lower() == right.lower()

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


def records(style, listing, text):
    if listing == "mcp":
        return [("server", name) for name in mcp_servers(style, text)]
    if listing == "marketplaces":
        return State(style, text, "[]").marketplace_records()
    return State(style, "[]", text).plugin_records()


def main(args):
    if len(args) != 2 or args[0] not in ("sh", "ps1") or args[1] not in (
            "marketplaces", "plugins", "mcp"):
        sys.stderr.write("usage: installer_state.py sh|ps1 marketplaces|plugins|mcp < listing\n")
        return 2
    style, listing = args
    try:
        # Bytes both ways: the console's own encoding and line ends must not matter.
        text = sys.stdin.buffer.read().decode("utf-8-sig")
        rows = records(style, listing, text)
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
