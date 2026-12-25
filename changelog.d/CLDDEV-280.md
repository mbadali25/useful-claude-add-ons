#### Fixed - crew: merged tickets close in a SHA-256 repository (CLDDEV-280)

- **Summary.** In a repository with 64-character commit ids, a merged ticket now closes and code maps, diagrams, graphs and handoff notes anchored at a full id are read.
- Ship, the refresh check and the anchor readers accept a full id of exactly 40 or 64 hex characters; short ids stay 7-40, and 41-63 is still refused.
- Not yet covered: the review status and delta scripts, the promotion gate and a few related readers. CLDDEV-280 stays open for them.
