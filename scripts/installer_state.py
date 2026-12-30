#!/usr/bin/env python3
"""What install-prerequisites.{sh,ps1} find already installed, read once for both.

CLDDEV-336: the installed-state checks for marketplaces and plugins, worked out from
the text of `claude plugin marketplace list --json` and `claude plugin list --json`.
Neither installer calls this yet, so each still runs its own checks.
scripts/_test/installer-state.py holds the two readings together.

It reads text it is given. It starts no process and opens no file.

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


class ListingError(Exception):
    """A listing could not be read in full."""


def _rows(text, what):
    if not text.strip():
        return []
    try:
        rows = json.loads(text)
    except ValueError as error:
        raise ListingError(f"the {what} listing is not JSON: {error}") from error
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ListingError(f"the {what} listing is not a list of objects")
    return rows


def _field(row, key, what):
    """A string or nothing. A tab or a line end would split the .sh's own records."""
    value = row.get(key)
    if value is None:
        return ""
    if not isinstance(value, str) or any(mark in value for mark in "\t\r\n"):
        raise ListingError(f"the {what} listing has an unusable '{key}'")
    return value


class State:
    """`style` is 'sh' or 'ps1'; the two listings are the CLI's own output."""

    def __init__(self, style, marketplaces="", plugins=""):
        if style not in ("sh", "ps1"):
            raise ValueError(f"no such installer style: {style}")
        self.sh = style == "sh"
        self.marketplaces = []
        for row in _rows(marketplaces, "marketplace"):
            name = _field(row, "name", "marketplace")
            if not name:
                raise ListingError("the marketplace listing has an entry with no name")
            self.marketplaces.append((name, _field(row, "repo", "marketplace")))
        self.plugins = []   # (name, version, enabled, marketplace), in the CLI's order
        for row in _rows(plugins, "plugin"):
            ident = _field(row, "id", "plugin")
            if not ident:
                continue
            bits = ident.split("@")
            version = _field(row, "version", "plugin") or ("unknown" if self.sh else "")
            self.plugins.append((bits[0], version, bool(row.get("enabled")),
                                 bits[1] if len(bits) > 1 else ""))

    def _same(self, left, right):
        return left == right if self.sh else left.lower() == right.lower()

    def _copies(self, name):
        return [plugin for plugin in self.plugins if self._same(plugin[0], name)]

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
        return ([copy for copy in copies if copy[2]] or copies)[-1][1]

    def installed_from(self, name, marketplace):
        """With no marketplace to compare against, any copy of the name counts."""
        return any(not marketplace or self._same(copy[3], marketplace)
                   for copy in self._copies(name))

    def plugin_marketplaces(self, name):
        """Where the copies of a name came from, as the warning spells it."""
        found = [copy[3] for copy in self._copies(name)]
        if self.sh:
            return ", ".join(market or "unknown" for market in found)
        unique = {}
        for market in filter(None, found):
            unique.setdefault(market.lower(), market)
        return ", ".join(unique.values())

    def plugin_enabled(self, name):
        """One live copy of the name is enough."""
        return any(copy[2] for copy in self._copies(name))
