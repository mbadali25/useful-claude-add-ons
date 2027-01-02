"""Closed PHP vocabulary and the Bash lines where it applies."""
import re

from crew_guards import _RANGE_TOOL_RE, _verb_on_line

_FILES = set("""file_get_contents file file_exists is_file is_dir is_readable filesize
             filemtime parse_ini_file""".split())
_CALLS = _FILES.union("""strlen implode explode trim ltrim rtrim strtoupper strtolower ucfirst lcfirst
    ucwords str_repeat str_pad substr strpos stripos strrpos str_replace str_contains str_starts_with
    str_ends_with substr_count nl2br sprintf printf number_format basename dirname count in_array
    array_keys array_values array_merge array_slice array_sum array_unique array_reverse array_key_exists
    array_column array_search array_diff array_intersect array_flip array_combine array_key_first
    array_key_last range sort rsort ksort max min abs round floor ceil intdiv intval floatval strval
    boolval is_array is_string is_int is_null is_numeric is_bool gettype var_dump print_r var_export
    json_encode json_decode json_last_error json_last_error_msg date gmdate time microtime hrtime
    strtotime mktime checkdate hash md5 sha1 crc32 base64_encode base64_decode bin2hex preg_match
    preg_match_all preg_quote phpversion php_sapi_name php_uname extension_loaded function_exists
    defined version_compare get_loaded_extensions memory_get_usage memory_get_peak_usage ini_get""".split())
_OPEN = set("echo print if elseif foreach for while exit die isset empty array list and or xor".split())
_WORDS = _OPEN.union("else as true false null break continue int string float bool".split())
_CONST = re.compile(r"(?:PHP|JSON|M|DATE|LC|ENT|SORT|COUNT|PREG|STR|FILE)_[A-Z0-9_]+")
_MARKS = ('`', '#', '//', '/*', '<<<', '<?', '?>', '<%', '%>', '$$', '${', '{$', '->$', '_ENV', '_SERVER', 'GLOBALS', )
_STDIN = '"php://stdin"'
_TOKEN = re.compile(
    r'(?P<space>[ \t\r\n]+)|(?P<string>"(?:[^"\\]|\\.)*")|(?P<variable>\$[a-zA-Z_]\w*)'
    r'|(?P<name>[a-zA-Z_]\w*)|(?P<number>\d+(?:\.\d+)?)(?![\w.])'
    r'|(?P<op><=>|===|!==|\?\?=|==|!=|<=|>=|=>|&&|\|\||\?\?|\+\+|--|[+*.-]=|\?->|->'
    r'|\.(?!\d)|[;,=+*/%<>!?:@()\[\]{}|-])', re.DOTALL)


def _tokens(code):
    tokens = []
    checked = []
    pos = 0
    while pos < len(code):
        pair = code[pos:pos + 2]
        if pair == '|>' or pair in ('<<', '>>', '**', '::') or code.startswith('...', pos):
            return []
        match = _TOKEN.match(code, pos)
        if not match:
            return []
        kind, word = match.lastgroup, match[0]
        checked.append('""' if word == _STDIN else word)
        if kind == 'name' and _CONST.fullmatch(word):
            kind = 'constant'
        if kind != 'space':
            tokens.append((kind, word))
        pos = match.end()
    raw = ''.join(checked)
    return [] if any(mark in raw for mark in _MARKS) else tokens


def _file_arg(token, after):
    kind, path = token
    if kind != 'string' or after not in (',', ')'):
        return False
    return path == _STDIN or not ('$' in path or chr(92) in path or '://' in path)


def inert(code):
    """Recognise only the listed tokens and adjacencies."""
    if not code or len(code) > 8192 or not code.isascii() or "'" in code:
        return False
    tokens = _tokens(code)
    if not tokens or tokens[-1][1] in ('->', '?->'):
        return False
    tokens.extend([('', '')] * 4)
    for i, (kind, word) in enumerate(tokens[:-4]):
        prev_kind, prev = tokens[i-1]
        next_kind, following = tokens[i+1]
        prop = prev in ('->', '?->')
        if kind == 'string' and following.startswith('"'):
            return False
        if prop:
            if kind != 'name' or following == '(':
                return False
        elif kind == 'name':
            if word in _CALLS:
                if following != '(':
                    return False
                if word in _FILES and not _file_arg(tokens[i+2], tokens[i+3][1]):
                    return False
            elif word not in _WORDS or (following == '(' and word not in _OPEN):
                return False
        # One test per thing a call may not follow, so each has its own mutation.
        elif word == '(' and (  # pylint: disable=too-many-boolean-expressions
                              prev_kind == 'number' or prev_kind == 'string' or prev_kind == 'variable'
                              or prev_kind == 'constant' or prev == ')' or prev == ']' or prev == '}'):
            return False
        elif word == '|' and (prev_kind != 'constant' or next_kind != 'constant'):
            return False
    return True


_PHP = re.compile(r'(?:/usr/(?:local/)?bin/)?php(?:[0-9]+(?:\.[0-9]+)?)?')
_FILTERS = set("head tail wc cat grep cut tr".split())
_SAFE = _FILTERS.union(("echo", "cd", "pwd"))
_COMMANDS = _SAFE.union(("ls", "date", "true", "sed", "git"))
_CONTINUE = ('|', '&&', '||')
_SEP = re.compile(r'&&|\|\||[;|\n]')
_REDIRECT = re.compile(r'2>&1|[12]?>[ \t]*/dev/null')
_END = re.compile(r'[ \t;\n|]|&&|\Z')


def _word(text, start):
    pos, double, value = start, False, []
    while pos < len(text):
        c = text[pos]
        if not double and (c in ' \t' or _SEP.match(text, pos)):
            break
        if not double and c == "'":
            end = text.find("'", pos + 1)
            if end < 0:
                return None
            value.append(text[pos+1:end])
            pos = end + 1
            continue
        if not (' ' <= c <= '~' or c in '\t\n') or c in '$`\\':
            return None
        if c == '"':
            double = not double
        elif not double and c in '#(){}[]*?~!<&>':
            return None
        else:
            value.append(c)
        pos += 1
    if double:
        return None
    return text[start:pos], ''.join(value), start, pos


def _span(words):
    if len(words) < 3 or words[1][0] != '-r':
        return None
    raw, _, start, end = words[2]
    if not raw.startswith("'") or raw.count("'") != 2 or not raw.endswith("'") or not inert(raw[1:-1]):
        return None
    if len(words) > 3:
        arg = words[3][1]
        if not arg or (arg.startswith('-') and words[3][0] != '--'):
            return None
    return start, end


def _gated(text):
    return _RANGE_TOOL_RE.search(text) or _verb_on_line(text) is not None


def php_line(text, commands):
    """Check the surroundings shared by all the PHP commands on this line."""
    if _gated(text):
        return False
    if re.search(r"\$\{[a-zA-Z_]\w*:?=", text):
        return False
    piped = False
    heads = set()
    for cmd in commands:
        if cmd.writes or not cmd.words:
            return False
        piped |= cmd.pipe_from is not None
        head = cmd.words[0].raw
        if not _PHP.fullmatch(head):
            heads.add(head)
    return heads <= (_SAFE if piped else _COMMANDS)


def proven(text):
    """Return Bash code word offsets only after checking the whole line."""
    if len(text) > 8192 or 'php' not in text:
        return ()
    spans, words = [], []
    pos, last = 0, ''
    piped = need_filter = False
    safe = True
    while pos <= len(text):
        if text[pos:pos+1] in (' ', '\t'):
            pos += 1
            continue
        separator = _SEP.match(text, pos)
        if not separator and pos < len(text):
            redirect = _REDIRECT.match(text, pos)
            if redirect:
                end = redirect.end()
                if not words or not _END.match(text, end):
                    return ()
                pos = end
                continue
            word = _word(text, pos)
            if not word:
                return ()
            words.append(word)
            pos = word[3]
            continue
        sep = separator[0] if separator else ''
        if not words and ((sep == '\n' and last in _CONTINUE) or sep not in ('', '\n')):
            return ()
        word_present = bool(words)
        if words:
            head = words[0][0]
            if need_filter and head not in _FILTERS:
                return ()
            if _PHP.fullmatch(head):
                span = _span(words)
                if span:
                    spans.append(span)
                elif any(w[1].startswith('-r') for w in words[1:]):
                    return ()
                safe &= bool(span)
                piped |= sep == '|'
                need_filter = sep == '|'
            else:
                if head not in _COMMANDS:
                    return ()
                safe &= head in _SAFE
                need_filter &= sep == '|'
            words = []
        if not sep:
            break
        last, pos = sep, separator.end()
    if (last in _CONTINUE and not word_present) or (piped and not safe):
        return ()
    if _gated(text):
        return ()
    return tuple(spans)
