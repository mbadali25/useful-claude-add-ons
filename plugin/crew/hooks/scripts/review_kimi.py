"""What a Kimi review round is handed, and the copy it works in (CLDDEV-403).

`review_run.py` never starts Kimi in the repository. `kimi_box.py` builds the
temporary copy; this module checks and carries the review's own files into it:

  sent    reads the prompt and the bundle (diff, parts, manifest, the webtest
          overflow file) and refuses the round when any of them, or a file the
          change touches, is one crew does not send
  build   makes the copy and writes those files beside it, with the paths the
          prompt and the manifest list naming the copies
  moved   that rewriting, used again on the answer so a finding and a READ line
          name the files the round is recorded against
  remove  takes the copy away afterwards

Every "cannot tell" is `kimi_box.Refused`: `review_run.py` then launches nothing
and spends no round. Imports nothing from `review_run`, which imports this.
"""
import hashlib
import json
import os
import re
import shutil
import time

import kimi_box
import review_checks
import review_prompt
import review_providers

# The one line of crew's own standards checklist that has the shape of a password
# setting, as `crew_standards.checklist_block` prints it. Nothing else on a line.
_OWN_ANSWER = re.compile(r"(?m)^ {4,}Pass: yes\.$")
REMOVE_TRIES = 5
REMOVE_WAIT_S = 0.2


def moved(text, old, new):
    """`text` with the directory `old` written as `new`, in each spelling a path
    has in a prompt or a manifest: JSON-escaped, native, with `/`."""
    for spell in (lambda p: json.dumps(p)[1:-1], str, lambda p: p.replace("\\", "/")):
        text = re.sub(re.escape(spell(old)) + r"(?![\w-]|\.\w)",
                      lambda _m, put=spell(new): put, text)
    return text


def sent(root, scratch, manifest_path, manifest):
    """{path under `scratch`: bytes} of all the round is handed. Raises Refused
    when any of it, or a file the change touches, is not to be sent, or when
    that cannot be told."""
    top, found = os.path.abspath(scratch), {}
    overflow = os.path.join(top, review_prompt.WEBTEST_FINDINGS_FILE)
    try:
        shas = {row["path"]: row["sha256"] for row in manifest["parts"]}
        paths = kimi_box.change_paths(manifest)
        for path in (os.path.join(top, "prompt.txt"), os.path.join(top, "diff.txt"),
                     manifest_path, *shas, *([overflow] if os.path.lexists(overflow) else ())):
            data = review_checks.read_regular(path, top)
            if path in shas and hashlib.sha256(data).hexdigest() != shas[path]:
                raise kimi_box.Refused("a bundle part does not match its manifest entry")
            text = data.decode("utf-8", errors="replace")
            if os.path.basename(path) == "prompt.txt":
                text = _OWN_ANSWER.sub("", text)
            why = kimi_box.withheld(text, paths)
            if why:
                raise kimi_box.Refused(why)
            found[os.path.relpath(path, top)] = data
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise kimi_box.Refused(f"the bundle could not be checked ({type(exc).__name__})") from exc
    why = kimi_box.change_withheld(root, manifest)
    if why:
        raise kimi_box.Refused(why)
    return found


def build(root, box, files, scratch, manifest_path):  # pylint: disable=too-many-arguments,too-many-positional-arguments
    """Make the copy in `box` and write `files` (`sent`'s) beside it; the
    directory they are in. Raises Refused, or OSError for a file not written."""
    _tree, beside = kimi_box.build(root, box, review_providers.KIMI_TOOLS)
    listing = ("prompt.txt", os.path.relpath(manifest_path, scratch))
    for name, data in files.items():
        if name in listing:
            data = moved(data.decode("utf-8", errors="replace"), scratch, beside).encode("utf-8")
        path = os.path.join(beside, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "xb") as fh:
            fh.write(data)
    return beside


def remove(box):
    """Remove the copy; why it could not be, or None. Windows may hold a
    directory a moment longer, so it is tried REMOVE_TRIES times."""
    for left in range(REMOVE_TRIES, 0, -1):
        try:
            shutil.rmtree(box)
            return None
        except OSError as exc:
            if left == 1:
                return f"the copy {box} could not be removed: {exc}"
            time.sleep(REMOVE_WAIT_S)
    return None
