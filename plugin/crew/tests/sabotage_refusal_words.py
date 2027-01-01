"""Sabotage cases for what a refusal for the machine config says (CLDDEV-402). None of them changes a verdict. Each
makes the guard say what it did not determine, or name another tool where the command may really change the config."""
import os

_S = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks", "scripts")
GUARD = os.path.join(_S, "scope_guard.py")
BUILT = os.path.join(_S, "scope_built.py")
_W_ = "tests/test_scope_guard_refusal_words.py::"
_STOP_ = _W_ + "test_what_may_change_the_config_or_run_is_told_to_stop"
_TEXT_ = _W_ + "test_text_that_is_written_or_sent_is_shown_the_write_tool"
_UNKNOWN_ = _W_ + "test_words_the_guard_cannot_name_are_not_shown"

REFUSAL_WORD_MUTATIONS = (
    ("refusal words: the first check says nothing of them (CLDDEV-402)", GUARD,
     "how = how if more else _explained(trust, data, how)", "how = how",
     _TEXT_ + "[sent]"),
    ("refusal words: the second check says nothing of them (CLDDEV-402)", GUARD,
     "-- {reason}.\", *_explained(reason, data, [", "-- {reason}.\", *list([",
     _TEXT_ + "[program]"),
    ("refusal words: an Edit of the config is told to use Edit (CLDDEV-402)", GUARD,
     'if data.get("tool_name") in SHELLS and reason == _AUTO_REFUSAL:', "if reason == _AUTO_REFUSAL:\n"
     '        data = {**data, "tool_input": {"command": "", **data["tool_input"]}}',
     _W_ + "test_an_edit_of_the_config_gets_no_hint"),
    ("refusal words: another reason gets these lines (CLDDEV-402)", GUARD,
     'if data.get("tool_name") in SHELLS and reason == _AUTO_REFUSAL:', 'if data.get("tool_name") in SHELLS:',
     _W_ + "test_another_reason_keeps_its_lines[approve]"),
    ("refusal words: the lines stand beside the owner's receipt lines (CLDDEV-402)", GUARD,
     "how = how if more else _explained(trust, data, how)", "how = _explained(trust, data, how)",
     _W_ + "test_a_request_for_the_owners_receipt_leaves_no_room_for_the_hint"),
    ("refusal words: an error in the lines is not caught (CLDDEV-402)", GUARD,
     "        except Exception:  # pylint: disable=broad-except\n            pass  # the refusal stands",
     "        except KeyError:\n            pass  # the refusal stands",
     _W_ + "test_a_hint_that_fails_leaves_the_refusal_and_its_old_lines[trust-lines0]"),
    ("refusal words: words are shown for a text the guard built (CLDDEV-402)", GUARD,
     "sent = written is not None and text in given", "sent = text in given",
     _W_ + "test_a_reading_the_guard_built_has_no_words"),
    ("refusal words: the words need not stand in the command (CLDDEV-402)", BUILT,
     "known = bool(patterns) and all(one.search(sent) for one in patterns)", "known = bool(patterns)",
     _UNKNOWN_ + "[only-part-of-a-word]"),
    ("refusal words: a part of a word will do (CLDDEV-402)", BUILT,
     r're.compile(rf"(?<![\w-]){re.escape(word)}(?!\w)", re.IGNORECASE)', "re.compile(re.escape(word), re.IGNORECASE)",
     _UNKNOWN_ + "[only-part-of-a-word]"),
    ("refusal words: any path is shown (CLDDEV-402)", BUILT,
     "if path and not _SHOWN_PATH_RE.fullmatch(path):", "if False:",
     _UNKNOWN_ + "[long-path]"),
    ("refusal words: a path is shown though the command changes folder (CLDDEV-402)", BUILT,
     "not _ROOTED_RE.match(path) and _FOLDER_RE.search(command):", "False:",
     _UNKNOWN_ + "[relative-after-a-change-of-folder]"),
    ("refusal words: the route is shown for a copy onto the config (CLDDEV-402)", BUILT,
     'route = kind in ("above", "key") and _only_text(command, tool, patterns, config)',
     'route = kind == "config" or _only_text(command, tool, patterns, config)',
     _W_ + "test_a_copy_onto_the_config_names_it_and_no_other_tool[folder-trust]"),
    ("refusal words: the route is shown for the key though the config is named (CLDDEV-402)", BUILT,
     'if _CONFIG_RE.search(reading) or folder and folder in reading.lower():', "if False:",
     _STOP_ + "[sets-the-key-document-shell]"),
    ("refusal words: the route is shown outside a written text (CLDDEV-402)", BUILT,
     "return all(any(map(one.search, texts)) and not one.search(outside) for one in patterns)", "return True",
     _STOP_ + "[also-outside-the-text-trust]"),
    ("refusal words: the route is shown for a text that a program runs (CLDDEV-402)", BUILT,
     "_TEXT_COMMAND_RE.match(stage) for stage in", "True for stage in",
     _STOP_ + "[shell-text-trust]"),
    ("refusal words: a substitution in a document is text (CLDDEV-402)", BUILT,
     'if live and _RUNS_RE.search("\\n".join(body)):', "if False:",
     _STOP_ + "[substitution-in-a-document-trust]"),
    ("refusal words: a substitution in quotes is text (CLDDEV-402)", BUILT,
     'return "`" if hit.lastindex == 2 and _RUNS_RE.search(hit[2]) else "_"', 'return "_"',
     _STOP_ + "[substitution-in-quotes-trust]"),
    ("refusal words: a document opens inside quotes (CLDDEV-402)", BUILT,
     """if before != ('"' if message else "") or (""", "if (",
     _STOP_ + "[opener-in-a-text-of-lines-trust]"),
    ("refusal words: a quote in a comment is a quote (CLDDEV-402)", BUILT,
     r"|(?<![^\s;&|<>])#", "",
     _STOP_ + "[comment-with-a-quote-trust]"),
    ("refusal words: a git hook is only a text (CLDDEV-402)", BUILT,
     r'r"|\.git/|hooks/|/hooks"', 'r""',
     _STOP_ + "[git-hook-trust]"),
)
