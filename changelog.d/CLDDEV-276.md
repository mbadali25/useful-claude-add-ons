#### Changed - crew: the code graph file no longer has to be committed

- **Summary.** The `crew-graph` skill now says a repository may track `graph.json` or ignore it and build it locally, and this repository ignores its own.
- `graphify-out/graph.json` (54.5 MB) is no longer tracked in this repository; `GRAPH_REPORT.md` still is. A fresh clone or worktree builds the graph with `graphify update .`. No crew code changed: a missing graph already read `absent` in `/crew:graph --status` and `not applicable` in the refresh check. History is not rewritten (CLDDEV-276).
