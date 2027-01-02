#### Fixed - crew: Codex patches bring their code map slice, and the scope-block count survives other guards' rows

- **Summary.** Under Codex, editing a file with a patch now brings that subsystem's code map notes, and crew's metrics
  count a ticket's scope blocks again when other guards have written to the same log.
- CLDDEV-338: Codex hands a hook the patch as `tool_input.command` (read in its source at `rust-v0.180.0`, not captured
  from a live session). `crew_context.py` read only `input` and `patch`, so it found no file and added nothing.
- CLDDEV-404: `crew_metrics.py` wanted seven columns in every `.crew/guard.log` row. The Stop limit, cloud, env and
  production guards write six, so one such row made `scopeBlocks` UNKNOWN. It now knows both shapes. A truncated or
  glued row still makes the count UNKNOWN. The log's format is unchanged.
- CLDDEV-338: a test holds the promote gate to judging a git command that only some conflict copies of
  `.crew/verify.json` exempt. The gate itself is unchanged.
