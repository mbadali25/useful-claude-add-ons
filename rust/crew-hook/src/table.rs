//! A copy of `crew_hook.TABLE` and `crew_hook.select`. scripts/_test/rust-hook-parity.py holds them equal, so a
//! table change moves this file in the same PR: it is harness in scripts/check-tooling-pr.py.

use std::path::Path;

#[derive(Clone, Copy, PartialEq, Debug)]
pub enum Matcher {
    /// The empty matcher.
    All,
    /// Names separated by `|`, matched exactly.
    List(&'static str),
    /// The one regular expression in the table.
    Vault,
}

pub const VAULT_MATCHER: &str = "mcp__.*(obsidian|vault|basic[-_]memory).*";

impl Matcher {
    pub fn text(self) -> &'static str {
        match self {
            Matcher::All => "",
            Matcher::List(names) => names,
            Matcher::Vault => VAULT_MATCHER,
        }
    }

    /// `tool` is None when the tool name cannot be told: every matcher then matches.
    pub fn matches(self, tool: Option<&str>) -> bool {
        let Some(tool) = tool else { return true };
        match self {
            Matcher::All => true,
            Matcher::List(names) => names.split('|').any(|name| name == tool),
            Matcher::Vault => tool.strip_prefix("mcp__").is_some_and(|rest| {
                !rest.contains('\n')
                    && ["obsidian", "vault", "basic-memory", "basic_memory"].iter().any(|word| rest.contains(word))
            }),
        }
    }
}

pub struct Row {
    pub event: &'static str,
    pub matcher: Matcher,
    pub script: &'static str,
    pub extra: &'static [&'static str],
    pub timeout: u32,
    pub guard: bool,
    /// The PowerShell script that judges a `PowerShell` call on Windows, or "".
    pub twin: &'static str,
    /// The Codex matcher; None when the row is not registered for Codex.
    pub codex: Option<Matcher>,
}

const fn row(event: &'static str, matcher: Matcher, script: &'static str, timeout: u32) -> Row {
    Row { event, matcher, script, extra: &[], timeout, guard: false, twin: "", codex: None }
}

use Matcher::{All, List, Vault};

pub const TABLE: &[Row] = &[
    row("SessionStart", All, "handoff-read.sh", 15),
    row("SessionStart", All, "platform-sync.sh", 20),
    Row { codex: Some(All), ..row("SessionStart", All, "crew-context.sh", 20) },
    Row { codex: Some(All), ..row("UserPromptSubmit", All, "crew-context.sh", 15) },
    Row { guard: true, ..row("UserPromptSubmit", All, "approval-hook.sh", 30) },
    Row { guard: true, ..row("PreToolUse", List("Bash|PowerShell"), "promote-gate.sh", 20) },
    Row { guard: true, ..row("PreToolUse", List("Write|Edit"), "role-write-guard.sh", 10) },
    Row { guard: true, twin: "cloud-guard.ps1", ..row("PreToolUse", List("Bash|PowerShell"), "cloud-guard.sh", 15) },
    Row { guard: true, twin: "env-guard.ps1", ..row("PreToolUse", List("Bash|PowerShell"), "env-guard.sh", 15) },
    Row {
        guard: true,
        ..row("PreToolUse", List("Write|Edit|MultiEdit|NotebookEdit|Bash|PowerShell"), "scope-guard.sh", 15)
    },
    Row {
        codex: Some(List("apply_patch|Edit|Write")),
        ..row("PostToolUse", List("Read|Edit|Write|MultiEdit"), "crew-context.sh", 10)
    },
    Row { codex: Some(Vault), ..row("PostToolUse", Vault, "crew-context.sh", 10) },
    Row { codex: Some(All), ..row("SubagentStart", All, "crew-context.sh", 15) },
    row("PreCompact", All, "handoff-write.sh", 30),
    Row { extra: &["hook"], ..row("Notification", All, "notify.sh", 15) },
    Row { guard: true, ..row("Stop", All, "verify-gate.sh", 600) },
    row("Stop", All, "context-watch.sh", 20),
    Row { guard: true, ..row("Stop", All, "completion-audit.sh", 60) },
];

/// The hooks one payload gets, as (row, argv). Identical argv run once.
pub fn select(
    event: &str,
    codex: bool,
    tool: Option<&str>,
    windows: bool,
    scripts: &Path,
) -> Vec<(&'static Row, Vec<&'static str>)> {
    let mut chosen: Vec<(&Row, Vec<&str>)> = Vec::new();
    for row in TABLE.iter().filter(|row| row.event == event) {
        let argv = if codex {
            if !row.codex.is_some_and(|matcher| matcher.matches(tool)) {
                continue;
            }
            vec![row.script, "--harness", "codex"]
        } else if windows && !row.twin.is_empty() && tool == Some("PowerShell") && scripts.join(row.twin).is_file() {
            vec![row.twin]
        } else if row.matcher.matches(tool) {
            let mut argv = vec![row.script];
            argv.extend_from_slice(row.extra);
            argv
        } else {
            continue;
        };
        if !chosen.iter().any(|(_, seen)| *seen == argv) {
            chosen.push((row, argv));
        }
    }
    chosen
}
