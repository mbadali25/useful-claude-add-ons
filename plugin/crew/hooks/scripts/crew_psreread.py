"""CLDDEV-367: the further readings of a PowerShell text for `cloud_guard.scan`.

`cloud_guard._lex_ps` cannot always be sure that a string or a comment ends
where PowerShell ends it. `readings` gives the texts to judge beside the text
as written, two kinds for each such place:

  * what follows the place, read on its own;
  * the whole text with that place, and every one before it, made plain. It
    keeps what stands in front: the first words of a command that goes on
    after the place, and the variables set earlier.

A place where the two readers agree after all costs a reading and changes
nothing. The caller adds what these readings find to what the ordinary reading
found, so they can only add a refusal.

A place is `(start, stop, plain, tails)`: `text[start:stop]` is what is in
doubt, `plain(start, stop)` the same length of text that opens nothing, and
each tail is `(prefix, offset)` for `prefix + text[offset:]`.
"""
import bisect
import re

_MARKS = re.compile(r"['`#<$@(){};&]")
# The only blanks every reader here takes as ending a word. PowerShell takes
# more characters as blanks, so a `#` after one of those is in doubt.
_BLANK = " \t\n"
_AT_IN_WORD = re.compile(r"(?:(?<=[^\s(,;{|&])|(?<=`.))@(?=['\"][ \t]*\n)")
_ASSIGNED = re.compile(
    r"(?:^|[\n;{(|])[ \t]*(?:\[[\w.]+\][ \t]*)?\$[\w:.]+[ \t]*\+?=\Z")
# Enough for `_ASSIGNED` to see one assignment, and a bound on what it reads.
_ASSIGNED_CHARS = 200
_LABEL = re.compile(r"(?:^|[\s;{}|&]|&\d)(:[^\s'\"]{0,200}['\"][^\s;|&]*)")
_ESCAPE_IN_PARAMETER = re.compile(r"(?<![^\s(,;{|&])-[^\s`(),;{|&]*(`)")
_BRACED = re.compile(r"\$\{((?:`.|[^`}])*)\}", re.DOTALL)
# The ordinary constructs both readers read alike. Each is matched with one way
# through it only, so a failed match costs no more than the text it looked at.
# `${name}`, parentheses in the name included: `${env:ProgramFiles(x86)}`.
_PLAIN_NAME = r"\$\{(?:[\w:. \-]|\([\w:. \-]*\))+\}"
# A "..." string inside `$( )` that expands plain variables only.
_INNER_STRING = r'"(?:[^"`$]|`.|\$(?=[\w?: ]))*"'
# One character, string or here-string of a `$( )` with nothing in doubt: no
# comment, no further `$(`, no backtick outside a string.
_INNER = (r"(?:[^()'\"`#$@<\-]|-(?!-%)|<(?!#)|\$(?=[\w?])|@(?![\"'])|'[^'\n]*'|"
          + _INNER_STRING + r"|@'[ \t]*\n(?:(?!\n'@).)*\n'@)")
_PLAIN_GROUP = r"\$\((?:" + _INNER + r"|\(" + _INNER + r"*\))*\)"
# A "..." here-string whose every `$(` is a plain group.
_PLAIN_HERE = (r'@"[ \t]*(?=\n)(?:(?!\n"@)(?:[^`$]|`.|\$(?!\()|'
               + _PLAIN_GROUP + r'))*\n"@')
# What both readers read alike, wherever a word may start or go on: blanks and
# ordinary characters, a '...' string, a "..." string, here-string, `$( )` or
# `${name}` as above, a line continued by a backtick, and a comment that starts
# a word. A quote in a word that starts with a colon is a label's.
_AGREED = re.compile(
    r"[^'\"`#<@$\-:]+"
    r"|:(?![^\s'\"]{0,200}['\"])|(?<=[^\s;{}|&\d]):"
    r"|'(?:[^']|'')*'(?!')"
    r'|"(?:[^"`$]|""|`.|\$(?=[\w?: ])|' + _PLAIN_NAME + "|" + _PLAIN_GROUP + r')*"(?!")'
    r"|\$(?=\w)|<(?!#)|-(?!-%)|@(?![\"'])"
    r"|" + _PLAIN_NAME + "|" + _PLAIN_GROUP +
    r"|(?<=[ \t])`\n"
    r"|(?<=[ \t\n(,;])@'[ \t]*(?=\n).*?\n'@"
    r"|(?<=[ \t\n(,;])" + _PLAIN_HERE +
    r"|(?:(?<=[ \t\n;])|(?<!.))#[^\n]*",
    re.DOTALL)
_PLAIN_NAME_RE = re.compile(_PLAIN_NAME)
_PLAIN_GROUP_RE = re.compile(_PLAIN_GROUP, re.DOTALL)
_PLAIN_HERE_RE = re.compile(_PLAIN_HERE, re.DOTALL)
_HERE_OPENER = re.compile(r'@"[ \t]*\n')


def _agreed_until(text):
    """How far `text` holds nothing in doubt at all. The first character this
    does not know ends it, and from there every place counts."""
    at = 0
    while at < len(text):
        found = _AGREED.match(text, at)
        if found is None:
            break
        at = found.end()
    return at


def _blanks(start, stop):
    return " " * (stop - start)


def _filler(start, stop):
    return "x" * (stop - start)


def _name(start, stop):
    return "$" + "x" * (stop - start - 1)


def _line_end(text, at):
    end = text.find("\n", at)
    return len(text) if end == -1 else end


def _word_end(text, at):
    found = re.compile(r"\s").search(text, at)
    return found.start() if found else len(text)


def _verbatim_places(text, first):
    """`--%`: up to a pipe, `&&` or the line's end, a quote is a character. The
    words stay: a double quote only groups them, the rest are part of a word."""
    def words(start, stop):
        return _MARKS.sub("x", text[start:stop]).replace('"', " ")

    at = text.find("--%", first)
    while at != -1:
        start, end = at + 3, _line_end(text, at)
        for stop in re.finditer(r"\||&&", text[start:end]):
            yield start, at + 3 + stop.start(), words, (("", at + 3 + stop.end()),)
            start = at + 3 + stop.end()
        yield start, end, words, (("", end),)
        at = text.find("--%", end)


def _comment_places(text, first):
    """A `#` after something that is not a blank, and a `<#` inside a word."""
    escape, end, quote = text.find("`"), -1, -1
    at = text.find("#", first)
    while at != -1:
        if at > end:
            end = _line_end(text, at)
            quote = max(text.rfind(mark, at, end) for mark in ("'", '"', "`", "<#"))
        if at > 1 and text[at - 1] == "<" and (
                text[at - 2] not in _BLANK or text[max(0, at - 3)] == "`"):
            yield at - 1, at + 1, _filler, (("", at + 1),)
        if text[at - 1:at] == "}":
            # After `${x}` it goes on the word; after a block it is a comment.
            yield at, at + 1, _filler, (("", at + 1),)
        if quote >= at and (at and text[at - 1] not in _BLANK or -1 < escape < at):
            yield at, end, _blanks, (("", end),)
        at = text.find("#", at + 1)


def _name_places(text, first):
    """`${...}` with more than a plain name in it, and `$$` before a `(`."""
    at = text.find("${", first)
    while at != -1:
        found = _BRACED.match(text, at)
        if found is None:
            break  # nothing closes this one, so nothing closes a later one
        if not _PLAIN_NAME_RE.fullmatch(found.group(0)):
            yield at, found.end(), _name, (("", found.end()), ('"', found.end()))
        at = text.find("${", found.end())
    for token in re.finditer(r"\$\$\(", text):
        if token.start() >= first:
            yield token.start(), token.start() + 2, _filler, (('"', token.end()),)


def _closers(text):
    """`{index of each "(": index after the ")" that pairs with it}`, quotes
    not looked at; one that never closes ends with the text."""
    ends, opened = {}, []
    for token in re.finditer(r"[()]", text):
        if token.group() == "(":
            opened.append(token.start())
        elif opened:
            ends[opened.pop()] = token.end()
    ends.update(dict.fromkeys(opened, len(text)))
    return ends


def cost(text):
    """What judging `text` costs, in characters: its length, and what stands in
    parentheses once more for each pair around it, because the guard reads a
    group's inside again at each level."""
    return len(text) + sum(end - start for start, end in _closers(text).items())


def _group_places(text, first):
    """`$( )` with an odd number of quotes in it."""
    if text.find("$(", first) == -1:
        return
    ends = _closers(text)
    marks = [[m.start() for m in re.finditer(mark, text)] for mark in "'\""]
    for token in re.finditer(r"\$\(", text):
        start, end = token.end(), ends[token.end() - 1]
        if token.start() >= first and not _PLAIN_GROUP_RE.match(text, token.start()) and any(
                (bisect.bisect_left(at, end) - bisect.bisect_left(at, start)) % 2
                for at in marks):
            inner = end - 1 if text[end - 1] == ")" else end
            yield start, inner, _filler, (("", end), ('"', end))


def _word_places(text, first):
    """A quote in a `:label`, and a backtick in a `-Parameter`: neither word
    takes them as an ordinary word does."""
    for token in _LABEL.finditer(text):
        if token.end() > first:
            yield token.start(1), token.end(1), _filler, (
                ("", token.end()), ("", _word_end(text, token.end())))
    for token in _ESCAPE_IN_PARAMETER.finditer(text):
        if token.start(1) >= first:
            yield token.start(1), token.end(1), _blanks, (("", token.end(1)),)


def _here_places(text, first):
    """An `@` inside a word, and a here-string that may stand in another."""
    for token in _AT_IN_WORD.finditer(text):
        at = token.start()
        if at >= first and not _ASSIGNED.search(
                text[max(0, at - _ASSIGNED_CHARS):at]):
            yield at, at + 1, _filler, (("", at + 1),)
    opener = _HERE_OPENER.search(text)
    while opener:
        plain = _PLAIN_HERE_RE.match(text, opener.start())
        if plain is None:
            break
        opener = _HERE_OPENER.search(text, plain.end())
    if opener and "$(" in text:
        for token in re.finditer(r'\n"@', text[opener.start():]):
            end = opener.start() + token.end()
            yield opener.start(), end, _filler, (("", end),)


def readings(text, spend):
    """The texts to judge beside `text`, each once. The caller counts what it
    reads of them; `spend(n)` counts the ones it is not handed."""
    first = _agreed_until(text)
    places = [place for find in (_verbatim_places, _comment_places, _name_places,
                                 _group_places, _word_places, _here_places)
              for place in find(text, first)]
    places.sort(key=lambda place: place[:2])
    seen, mended = {text}, text
    for start, stop, plain, tails in places:
        mended = mended[:start] + plain(start, stop) + mended[stop:]
        for prefix, offset in ((None, 0), *tails):
            one = mended if prefix is None else prefix + text[offset:]
            if one.startswith("#"):
                one = "x" + one  # it stood inside a word: no comment there
            if one in seen or not one.strip():
                spend(len(one))
                continue
            seen.add(one)
            yield one
