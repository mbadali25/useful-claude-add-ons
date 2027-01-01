"""Sabotage cases for what a refusal for the machine config says (CLDDEV-402). None of them changes a verdict. Each
makes the guard say what it did not determine, or offer another way to do what it refused."""
import os

_S = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks", "scripts")
GUARD = os.path.join(_S, "scope_guard.py")
BUILT = os.path.join(_S, "scope_built.py")
_W_ = "tests/test_scope_guard_refusal_words.py::"
_TEXT_ = _W_ + "test_a_text_that_only_mentions_it_is_told_to_stop"
_UNKNOWN_ = _W_ + "test_words_the_guard_cannot_name_are_not_shown"

REFUSAL_WORD_MUTATIONS = (
    ("refusal words: the first check says nothing of them (CLDDEV-402)", GUARD,
     "how = how if more else _explained(trust, data, how)", "how = how",
     _TEXT_ + "[echo]"),
    ("refusal words: the second check says nothing of them (CLDDEV-402)", GUARD,
     "-- {reason}.\", *_explained(reason, data, [", "-- {reason}.\", *list([",
     _TEXT_ + "[echo-second]"),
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
    ("refusal words: another tool is offered where the words are known (CLDDEV-402)", BUILT,
     'whether anything is changed there; {_READ_LINE}", _STOP_LINE]',
     'whether anything is changed there; {_READ_LINE}", "  Write that text with the Write or Edit tool."]',
     _TEXT_ + "[echo]"),
    ("refusal words: another tool is offered where the words are not known (CLDDEV-402)", BUILT,
     'or whether anything is changed; {_READ_LINE}", _STOP_LINE]',
     'or whether anything is changed; {_READ_LINE}", "  Write that text with the Write or Edit tool."]',
     _UNKNOWN_ + "[variable]"),
)
