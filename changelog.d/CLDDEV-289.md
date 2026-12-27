#### Fixed - crew: a Codex dev run claims the Stop gate lock the way the gate does

- **Summary.** A Codex dev run now creates the same exclusive `claim` file in the Stop gate's lock as the gate, so the two cannot both hold it on a host whose `mkdir` is not atomic.
