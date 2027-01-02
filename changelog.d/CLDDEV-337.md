#### Changed - crew: the verify gate's rule matcher is its own file (CLDDEV-337)

- **Summary.** The verify gate now keeps its rule matcher in `verify_match.py`; which rules run, and what they report, does not change.
- The matcher's code moved byte for byte out of `verify-gate.sh`.
- If `verify_match.py` is missing, empty or unreadable, the gate blocks, names the file and says to update or reinstall the crew plugin.
- The matcher is part of the review harness list, and a change to it runs the same verify rules as a change to the gate.
