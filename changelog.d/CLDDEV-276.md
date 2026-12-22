#### Changed - crew: a repository can track the graph report and build graph.json locally

- **Summary.** The `crew-graph` skill now says a repository may track `graph.json` or ignore it and build it locally, and this repository ignores its own.
- `graphify-out/graph.json` (54.5 MB) is no longer tracked in this repository; `GRAPH_REPORT.md` still is. A fresh clone or worktree builds the graph with `graphify update .`. History is not rewritten (CLDDEV-276).
- `crew_refresh_check.py`: with `GRAPH_REPORT.md` tracked and no `graph.json`, a ticket that changed code now reads `stale` and names `/crew:graph --refresh`; it read `not applicable`, so implement and done passed while the tracked report went stale. A git that cannot say whether the report is tracked reads `unknown`. With no tracked report the answer is still `not applicable`.
