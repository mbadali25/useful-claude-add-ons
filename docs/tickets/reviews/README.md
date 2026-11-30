<!-- crew-owner-rules:generated v1 - written by /crew:upgrade (crew_owner_rules.py); delete this line to keep your own version -->
# Review evidence

Owner rule 5 (the crew-managed block in `CLAUDE.md`): every Codex, Kimi or
Claude review verdict is recorded both as a Jira comment on the ticket and as
a committed file here. A verdict that lives only in a scratch file, a
transcript or a `.crew/` ledger does not count.

One file per change: `docs/tickets/reviews/<ticket-or-branch>.md`. Append one
section per review round; never rewrite an earlier round.

```markdown
## Round <n> - <reviewer> (<model id>)

- Reviewed sha: <full sha the reviewer read>
- Verdict: <CLEAN | FIX | BLOCK, as the reviewer gave it>
- Jira comment: <link or id>

| # | Finding (model) | Severity | Disposition |
|---|---|---|---|
| 1 | <finding, labelled with the model that raised it> | <...> | <fixed in sha / declined: why / parked: ticket> |
```

Label each finding with the model that raised it, and say which reviewers
were tried and did not answer.
