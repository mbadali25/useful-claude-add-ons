//! crew-hook: step 1 of crew's hook dispatcher in Rust (CLDDEV-357). It runs no hook and no hook uses it.
//!
//! crew-hook select <Event> --scripts <dir> [--harness codex] [--windows 0|1]   (payload on stdin)
//! crew-hook table

mod payload;
mod table;

use std::io::{Read, Write};
use std::path::PathBuf;
use std::process::ExitCode;

/// crew_hook.MAX_STDIN.
const MAX_STDIN: u64 = 8 * 1024 * 1024;

fn quote(text: &str) -> String {
    let mut out = String::from("\"");
    for ch in text.chars() {
        match ch {
            '"' | '\\' => out.extend(['\\', ch]),
            '\0'..='\u{1f}' => out.push_str(&format!("\\u{:04x}", u32::from(ch))),
            _ => out.push(ch),
        }
    }
    out + "\""
}

fn list<I: IntoIterator<Item = String>>(items: I) -> String {
    format!("[{}]", items.into_iter().collect::<Vec<_>>().join(","))
}

fn table_json() -> String {
    list(table::TABLE.iter().map(|row| {
        format!(
            r#"{{"event":{},"matcher":{},"script":{},"extra":{},"timeout":{},"guard":{},"twin":{},"codex":{}}}"#,
            quote(row.event),
            quote(row.matcher.text()),
            quote(row.script),
            list(row.extra.iter().map(|item| quote(item))),
            row.timeout,
            row.guard,
            quote(row.twin),
            row.codex.map_or_else(|| "null".to_string(), |matcher| quote(matcher.text())),
        )
    }))
}

fn select_json(args: &[String]) -> Result<String, String> {
    let (mut event, mut codex, mut windows, mut scripts) = (None, false, cfg!(windows), None);
    let mut rest = args.iter();
    while let Some(arg) = rest.next() {
        let mut value = || rest.next().ok_or_else(|| format!("{arg} needs a value"));
        match arg.as_str() {
            "--harness" => codex = value()? == "codex",
            "--windows" => windows = value()? == "1",
            "--scripts" => scripts = Some(PathBuf::from(value()?)),
            _ if event.is_none() => event = Some(arg),
            _ => return Err(format!("unexpected argument {arg}")),
        }
    }
    let event = event.ok_or("no event")?;
    let scripts = scripts.ok_or("no --scripts")?;
    let mut raw = Vec::new();
    std::io::stdin()
        .take(MAX_STDIN + 1)
        .read_to_end(&mut raw)
        .map_err(|error| format!("stdin could not be read: {error}"))?;
    if raw.len() as u64 > MAX_STDIN {
        return Err(format!("stdin is larger than {MAX_STDIN} bytes"));
    }
    let tool = payload::tool_name(&raw);
    Ok(list(table::select(event, codex, tool.as_deref(), windows, &scripts).into_iter().map(|(row, argv)| {
        format!(r#"{{"argv":{},"timeout":{},"guard":{}}}"#, list(argv.into_iter().map(quote)), row.timeout, row.guard)
    })))
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let result = match args.split_first() {
        Some((command, [])) if command == "table" => Ok(table_json()),
        Some((command, rest)) if command == "select" => select_json(rest),
        _ => Err("usage: crew-hook table | select <Event> --scripts <dir>".to_string()),
    };
    match result.and_then(|text| writeln!(std::io::stdout(), "{text}").map_err(|error| error.to_string())) {
        Ok(()) => ExitCode::SUCCESS,
        // 2 blocks a tool call, so a usage or read failure here must not be 2 either way it is wired later.
        Err(message) => {
            eprintln!("crew-hook: {message}");
            ExitCode::from(64)
        }
    }
}
