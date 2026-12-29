#!/usr/bin/env python3
"""Works out what install-prerequisites.{sh,ps1} would install, for both of them.

Both installers call it, in a clone of this repository only (CLDDEV-336): with
--all, --select, a non-interactive run or an answer typed at the numbered menu, and a
Python that starts, the selection is read back from `--plan` (the typed answer goes in
as `--answer`, and its plan has no `pick` records: the group ticks stay as the
installer has them). From one downloaded file, without Python, or on any doubt
they run their own selection code, so that code stays; the two are held together by
scripts/_test/installer-selection.py, which compares every line.
INSTALL_SHELL_SELECTION=1 makes an installer use its own code.

    python3 scripts/installer_selection.py scripts/install-prerequisites.sh \\
        --select 1,3,7-9 --group own-skills=drata,1-2

prints what that installer's dry run prints for the same choice, less the colours
and the closing dry-run line. It installs nothing and starts no process.

`--plan` prints what an installer applies instead, one tab-separated record a line:
`out`/`err` and a message, `row` and a menu key, `pick`, a menu key and one 0 or 1
per item of that row, and a last line `end`, without which the plan is not used.

The catalogue is read out of the installer named on the command line. A copy kept
here would be a third one to keep in step, and it would not be what users get.
Text the reader does not recognise is an error, never a shorter catalogue.

The installers differ in small ways. `ShStyle` and `Ps1Style` hold those
differences and nothing else here depends on which one was named. Left out on
purpose, because each is a slip in one shell and not a choice worth carrying over:
  * a number with a leading zero ('08') is decimal here and in the .ps1; the .sh
    reads it as octal and stops with an arithmetic error;
  * a number too large for the shell is out of range here; both shells raise an
    error of their own;
  * '*' is an unknown name here and in the .ps1; the .sh expands it to file names.
Neither menu is drawn here: with no choice and no answer given this exits 2.
"""
import argparse
import re
import sys


class CatalogueError(Exception):
    """The installer's catalogue could not be read in full."""


class Entry:
    def __init__(self, key, name, on):
        self.key, self.name, self.on = key, name, on


class Group:
    def __init__(self, menu_key, flag, noun, single, label, entries):
        self.menu_key, self.flag, self.noun = menu_key, flag, noun
        self.single, self.label, self.entries = single, label, entries

    def count(self):
        return sum(entry.on for entry in self.entries)

    def set_all(self, value):
        for entry in self.entries:
            entry.on = value


class Catalogue:
    def __init__(self, menu, groups):
        self.menu, self.groups = menu, groups
        keys = [entry.key for entry in menu]
        for what, names in [("the menu", keys)] + [
                (group.menu_key, [entry.key for entry in group.entries]) for group in groups]:
            if not names or len(set(names)) != len(names):
                raise CatalogueError(f"{what} is empty or repeats a key")
        for group in groups:
            if group.menu_key not in keys:
                raise CatalogueError(f"group {group.menu_key} has no menu row")

    def label(self, entry):
        """The menu row's text: a row that holds several items carries a live count."""
        for group in self.groups:
            if group.menu_key == entry.key:
                return group.label % (group.count(), len(group.entries))
        return entry.name


# --- Reading the .sh ----------------------------------------------------------
def _sh_words(text, name):
    """The words of the one `name=( ... )` array in a bash script."""
    starts = list(re.finditer(rf"^{re.escape(name)}=\(", text, re.M))
    if len(starts) != 1:
        raise CatalogueError(f"expected one {name}=( array, found {len(starts)}")
    token = re.compile(r'\s+|\#[^\n]*|"((?:[^"\\$`])*)"|(\d+)|(\))')
    words, at = [], starts[0].end()
    while True:
        match = token.match(text, at)
        if not match:
            raise CatalogueError(f"{name}: cannot read {text[at:at + 40]!r}")
        at = match.end()
        if match.group(3):
            return words
        if match.group(1) is not None or match.group(2):
            words.append(match.group(1) if match.group(1) is not None else match.group(2))


def _sh_columns(text, *names):
    """Parallel arrays as rows. Arrays that do not line up are an error."""
    columns = [_sh_words(text, name) for name in names]
    if len({len(column) for column in columns}) != 1:
        raise CatalogueError(f"{', '.join(names)} differ in length")
    return list(zip(*columns))


def read_sh(text):
    menu = [Entry(key, name, on == "1") for key, name, on in
            _sh_columns(text, "MENU_KEYS", "MENU_NAME", "MENU_DEFAULT")]
    opt_in = _sh_words(text, "COMMUNITY_OPT_IN")
    groups = []
    for key, prefix, flag, noun, single, label in _sh_columns(
            text, "GROUP_MENU_KEYS", "GROUP_PREFIXES", "GROUP_FLAGS", "GROUP_NOUN",
            "GROUP_NOUN1", "GROUP_LABEL"):
        entries = [Entry(entry, name, not (prefix == "COMMUNITY" and entry in opt_in))
                   for entry, name in _sh_columns(text, prefix + "_KEYS", prefix + "_NAME")]
        groups.append(Group(key, flag, noun, single, label, entries))
    return Catalogue(menu, groups)


# --- Reading the .ps1 ---------------------------------------------------------
PS1_FIELD = re.compile(r"""\s*(\w+)\s*=\s*(?:'((?:[^']|'')*)'|"([^"`$]*)"|\$(true|false)"""
                       r"""|\{\s*\$script:(\w+)\s*\})\s*(?:;|$)""")


def _ps1_objects(text, name):
    """The objects of the one `$script:name = @( ... )` list, as dicts."""
    blocks = re.findall(rf"^\$script:{re.escape(name)} = @\(\n(.*?)^\)", text, re.M | re.S)
    if len(blocks) != 1:
        raise CatalogueError(f"expected one $script:{name} list, found {len(blocks)}")
    objects = []
    for line in blocks[0].splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        body = re.match(r"\[pscustomobject\]@\{(.*)\}$", line)
        fields, at = {}, 0
        while body and at < len(body.group(1)):
            match = PS1_FIELD.match(body.group(1), at)
            if not match:
                break
            field, single, double, flag, catalogue = match.groups()
            fields[field] = (single.replace("''", "'") if single is not None else
                             double if double is not None else
                             flag == "true" if flag else catalogue)
            at = match.end()
        if not body or body.group(1)[at:].strip():
            raise CatalogueError(f"{name}: cannot read {line[:80]!r}")
        objects.append(fields)
    return objects


def read_ps1(text):
    try:
        menu = [Entry(row["Key"], row["Name"], row["Default"])
                for row in _ps1_objects(text, "Catalog")]
        groups = [Group(row["MenuKey"], row["Flag"], row["Noun"], row["Single"],
                        row["Label"].replace("{0}", "%s").replace("{1}", "%s"),
                        [Entry(item["Key"], item["Name"], item["Selected"])
                         for item in _ps1_objects(text, row["Catalog"])])
                  for row in _ps1_objects(text, "Groups")]
    except KeyError as missing:
        raise CatalogueError(f"a catalogue row has no {missing}") from missing
    return Catalogue(menu, groups)


# --- What differs between the two ---------------------------------------------
class ShStyle:
    read = staticmethod(read_sh)
    separators = r"[, \t\n]+"
    quote = '"'
    all_flag, select_flag = "--all", "--select"
    default_flag, narrow_flag = "--non-interactive", "--skip-bootstrap"
    menu_warnings = "stderr"      # that function's stdout is the selection itself
    backwards_menu_range = False  # '3-1' on the menu selects nothing

    @staticmethod
    def fold(name):
        return name

    @staticmethod
    def trim(answer):
        return answer.strip(" \t")    # what `read` takes off


class Ps1Style:
    read = staticmethod(read_ps1)
    separators = r"[,\s]+"
    quote = "'"
    all_flag, select_flag = "-All", "-Select"
    default_flag, narrow_flag = "-NonInteractive", "-SkipBootstrap"
    menu_warnings = "stdout"
    backwards_menu_range = True   # '..' counts down, so '3-1' selects three rows

    @staticmethod
    def fold(name):
        return name.lower()

    @staticmethod
    def trim(answer):
        return answer.strip()


def style_for(path):
    if path.endswith(".sh"):
        return ShStyle
    if path.endswith(".ps1"):
        return Ps1Style
    raise CatalogueError(f"{path} is neither a .sh nor a .ps1")


# --- Selecting ----------------------------------------------------------------
class Planner:
    """One selection. `lines` is what the installer would print: (stream, text)."""

    def __init__(self, style, catalogue):
        self.style, self.catalogue = style, catalogue
        self.selected = set()
        self.lines = []

    def say(self, text, stream="stdout"):
        self.lines.append((stream, text))

    def warn(self, text, stream="stdout"):
        self.say("    WARN: " + text, stream)

    def _tokens(self, spec):
        """Each part of '1,3,7-9' or 'drata,notify' as (text, low, high) or (text, None, None)."""
        for token in filter(None, re.split(self.style.separators, spec)):
            match = re.match(r"([0-9]+)(?:-([0-9]+))?\Z", token)
            if match:
                yield token, int(match.group(1)), match.group(2) and int(match.group(2))
            else:
                yield token, None, None

    def expand_menu(self, spec):
        menu, stream = self.catalogue.menu, self.style.menu_warnings
        for token, low, high in self._tokens(spec):
            if low is None:
                hit = [entry.key for entry in menu if entry.key == self.style.fold(token)]
                if not hit:
                    self.warn(f"ignoring unknown menu item '{token}'", stream)
                self.selected.update(hit)
            elif high is None:
                if 1 <= low <= len(menu):
                    self.selected.add(menu[low - 1].key)
                else:
                    self.warn(f"ignoring out-of-range menu number '{token}'", stream)
            else:
                if low > high and self.style.backwards_menu_range:
                    low, high = high, low
                self.selected.update(entry.key for entry in menu[max(low, 1) - 1:high])

    def expand_group(self, group, spec):
        if spec.lower() in ("all", "none"):
            group.set_all(spec.lower() == "all")
            return
        group.set_all(False)
        entries, fold = group.entries, self.style.fold
        for token, low, high in self._tokens(spec):
            hit = []
            if low is None:
                # The key, or the first word of the label, which is what the picker shows.
                hit = [entry for entry in entries
                       if fold(token) in (fold(entry.key), fold(entry.name.split()[0]))][:1]
                if not hit:
                    self.warn(f"ignoring unknown {group.single} '{token}'")
            elif high is None:
                if 1 <= low <= len(entries):
                    hit = [entries[low - 1]]
                else:
                    self.warn(f"ignoring out-of-range {group.single} number '{token}'")
            elif low > high:
                self.warn(f"ignoring reversed {group.single} range '{token}' "
                          "- write it low-to-high")
            else:
                hit = entries[max(low, 1) - 1:high]
            for entry in hit:
                entry.on = True

    def select(self, specs, everything=False, select="", narrow=False):
        """`specs` maps a group's menu key to its list; an empty list means not given."""
        style, quote = self.style, self.style.quote
        given = [group for group in self.catalogue.groups if specs.get(group.menu_key)]
        for group in given:
            spec = specs[group.menu_key]
            self.expand_group(group, spec)
            self.say(f"{group.noun} from {group.flag} {quote}{spec}{quote} "
                     f"({group.count()} of {len(group.entries)}).")
        if everything:
            self.selected.update(entry.key for entry in self.catalogue.menu)
            self.say(f"Selecting every item ({style.all_flag}).")
        elif select:
            self.expand_menu(select)
            self.say(f"Selecting from {style.select_flag} {quote}{select}{quote}.")
        else:
            self.select_defaults()
            self.say(f"Selecting the default set ({style.default_flag}).")
        # Naming items inside a row asks for that row too, unless none of them is ticked.
        for group in given:
            if group.count() and group.menu_key not in self.selected:
                self.selected.add(group.menu_key)
                self.say(f"Also selecting {quote}{group.menu_key}{quote} "
                         f"- {group.flag} names items inside it.")
        if narrow:
            self.narrow()

    def select_defaults(self):
        self.selected.update(entry.key for entry in self.catalogue.menu if entry.on)

    def narrow(self):
        self.selected &= {"prereqs", "cli"}
        self.say(f"Narrowed to prerequisites + CLI ({self.style.narrow_flag}).")

    def answer(self, text, narrow=False):
        """What was typed at the numbered menu. It names rows and nothing else: no line
        says where the selection came from, and no group adds its row."""
        text = self.style.trim(text) or "D"
        word = text.lower()
        if word in ("a", "all"):
            self.selected.update(entry.key for entry in self.catalogue.menu)
        elif word in ("d", "default", "defaults"):
            self.select_defaults()
        elif word not in ("n", "none"):
            self.expand_menu(text)
        if narrow:
            self.narrow()

    def plan(self, picks=True):
        records = [("out" if stream == "stdout" else "err", text) for stream, text in self.lines]
        records += [("row", entry.key) for entry in self.catalogue.menu
                    if entry.key in self.selected]
        records += [("pick", group.menu_key, "".join("1" if e.on else "0" for e in group.entries))
                    for group in self.catalogue.groups if picks]
        return ["\t".join(record) for record in records]

    def show(self):
        chosen = [entry for entry in self.catalogue.menu if entry.key in self.selected]
        self.say("")
        if not chosen:
            self.say("  Nothing selected.")
            return
        self.say(f"  Will install ({len(chosen)} item(s)):")
        for entry in chosen:
            self.say("    - " + self.catalogue.label(entry))
        for group in self.catalogue.groups:
            if group.menu_key not in self.selected:
                continue
            if not group.count():
                # Only this repo's own row registers its marketplace with nothing ticked.
                effect = ("the marketplace will be registered but nothing installed from it"
                          if group.menu_key == "own-skills" else
                          "this item will install nothing and register no marketplace")
                self.warn(f"no {group.noun} selected - {effect}. "
                          f"Re-run with {group.flag} all to get them.")
            elif group.count() < len(group.entries):
                self.say(f"      {group.noun}:")
                for entry in group.entries:
                    if entry.on:
                        self.say("        - " + entry.key)


def load(path):
    """A fresh Planner for the installer at `path`."""
    style = style_for(path)
    with open(path, encoding="utf-8-sig") as handle:
        return Planner(style, style.read(handle.read()))


def main(argv=None):
    parser = argparse.ArgumentParser(description="Print what an installer would select.")
    parser.add_argument("installer")
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--select", default="")
    parser.add_argument("--non-interactive", action="store_true")
    parser.add_argument("--answer", metavar="TEXT", help="typed at the numbered menu")
    parser.add_argument("--skip-bootstrap", action="store_true")
    parser.add_argument("--plan", action="store_true", help="print records for an installer")
    parser.add_argument("--group", action="append", default=[], metavar="MENU-KEY=LIST")
    args = parser.parse_args(argv)
    flags = args.all or args.select or args.non_interactive
    if args.answer is None and not flags:
        parser.error("no menu is drawn here: give --all, --select, --non-interactive or --answer")
    if args.answer is not None and (flags or args.group):
        parser.error("--answer goes with no other choice")
    try:
        planner = load(args.installer)
    except (CatalogueError, OSError, UnicodeDecodeError) as error:
        print(f"installer_selection: {error}", file=sys.stderr)
        return 1
    specs = dict(item.partition("=")[::2] for item in args.group)
    unknown = set(specs) - {group.menu_key for group in planner.catalogue.groups}
    if unknown:
        parser.error(f"no such group: {', '.join(sorted(unknown))}")
    if args.answer is None:
        planner.select(specs, args.all, args.select, args.skip_bootstrap)
    else:
        planner.answer(args.answer, args.skip_bootstrap)
    if args.plan:
        for record in planner.plan(picks=args.answer is None):
            print(record)
        print("end")
        return 0
    planner.show()
    for stream, text in planner.lines:
        print(text, file=getattr(sys, stream))
    return 0


if __name__ == "__main__":
    sys.exit(main())
