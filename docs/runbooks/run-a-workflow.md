# Runbook: run a Claude Code workflow without losing its agents

symptoms: a workflow halts with `COULD-NOT-TELL (agent died, not a failure)`, or an agent ends with "This session
          belongs to another account, so nothing was sent."
last verified: never rehearsed step by step; see "What this is based on"

## While a workflow is running

**Do not switch claude.ai account while a workflow is running.** The switch kills every agent the workflow has in
flight. Wait for the run to finish or stop it first, then switch.

## If the account was switched anyway

1. Switch back to the account that started the run.
2. Read the end of the run's report. A halted run names the item it stopped on and prints how to resume: relaunch the
   same wrapper with `resumeFromRunId` set to that run's id.
3. Treat the item as not checked. `COULD-NOT-TELL`, also when it is listed as `parked`, is not a gate failure: do not
   start a fix for it and do not drop it.
4. Before you resume, look for what a dead agent may have left behind: a pushed branch, an open pull request, a Codex
   process that is still running. The workflow does not restart the agents that build, merge or land, because they may
   already have done part of their work.
5. Resume with the command from step 2.

A workflow script without that handling reads a dead gate agent as a failed gate and may start dropping good items. If
the report shows a bisect or a dropped item after the switch, do not trust it: run that item's gate again.

## What this is based on

CLDDEV-236. On 2026-12-20 a run (`wf_1488dd0c-869`) lost its gate agent to an account switch twice, halted as described
and printed the resume step. The resume itself and step 4 were not rehearsed for this page. The workflow scripts are
kept outside this repository.
