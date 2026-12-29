//! Typed commands that start another Freefall agent (public #63, #298) and
//! backslash-newline continuations (#322). Port of `join_continuations`,
//! `at_command_position` and `starts_freefall_agent` in
//! `freefall/safety/gate.py`.
//!
//! A typed Freefall CLI command that can act (`run`, `serve`, `connect`,
//! `mcp`) asks; one at a shell command position that also turns its checks
//! off (`--yes-live`, `--no-confirm`, their prefixes, `--confirmations off`,
//! `--confirm yes`) is refused. The patterns are Python's own, generated into
//! `pypatterns.rs` and translated by `freefall_pycompat::pattern`; an engine
//! error (the backtrack limit) denies.
//!
//! Started from public PRs #1033 (1433223xiao: this module's structure and
//! tests) and #1027 (WILLYYDS: the timing test at the cap).

use std::sync::OnceLock;

use fancy_regex::{Regex as Fancy, RegexBuilder};

use freefall_pycompat::pattern::{Flags, translate};
use freefall_pycompat::text::is_space;

use crate::deny::{BACKTRACK_LIMIT, normalize_for_deny};
use crate::pypatterns;
use crate::rules::{Action, LINE_BREAKS};

fn build(pattern: &str, ignore_case: bool, verbose: bool) -> Fancy {
    let flags = Flags {
        ignore_case,
        multiline: false,
        verbose,
        dotall: false,
    };
    RegexBuilder::new(&translate(pattern, flags))
        .backtrack_limit(BACKTRACK_LIMIT)
        .build()
        .expect("agent pattern compiles")
}

struct Patterns {
    agent: Fancy,
    agent_v1: Fancy,
    checks_off: Fancy,
    quoted: Fancy,
    command_end: Fancy,
    continuation: Fancy,
    crlf_continuation: Fancy,
}

fn patterns() -> &'static Patterns {
    static P: OnceLock<Patterns> = OnceLock::new();
    P.get_or_init(|| Patterns {
        agent: build(pypatterns::FREEFALL_AGENT, true, true),
        agent_v1: build(pypatterns::FREEFALL_AGENT_V1, true, true),
        checks_off: build(pypatterns::CHECKS_OFF, true, false),
        quoted: build(pypatterns::QUOTED, false, false),
        command_end: build(pypatterns::COMMAND_END, false, false),
        continuation: build(pypatterns::CONTINUATION, false, false),
        crlf_continuation: build(r"\\\r\n", false, false),
    })
}

/// Python `re.sub(pattern, "", text)`; an error is the backtrack limit.
fn remove(re: &Fancy, text: &str) -> Result<String, fancy_regex::Error> {
    let mut out = String::with_capacity(text.len());
    let mut last = 0;
    for m in re.find_iter(text) {
        let m = m?;
        out.push_str(&text[last..m.start()]);
        last = m.end();
    }
    out.push_str(&text[last..]);
    Ok(out)
}

/// `join_continuations`: the text as the shell reads it after a backslash
/// before a line break: both gone, the lines joined with nothing between them
/// (`su\` Return `do` is `sudo`). Any character that types as Return counts,
/// and so does CR LF. None on an engine error (the caller denies).
pub fn join_continuations(text: &str) -> Option<String> {
    let p = patterns();
    remove(&p.continuation, &remove(&p.crlf_continuation, text).ok()?).ok()
}

/// Python `_QUOTED.sub(...)`: the separators `; & | ` )` inside a quoted
/// string become spaces (all ASCII, so byte offsets stay the same).
fn mask_quoted(text: &str) -> Result<String, fancy_regex::Error> {
    let mut out = String::with_capacity(text.len());
    let mut last = 0;
    for m in patterns().quoted.find_iter(text) {
        let m = m?;
        out.push_str(&text[last..m.start()]);
        out.extend(m.as_str().chars().map(|c| {
            if matches!(c, ';' | '&' | '|' | '`' | ')') {
                ' '
            } else {
                c
            }
        }));
        last = m.end();
    }
    out.push_str(&text[last..]);
    Ok(out)
}

/// `at_command_position`: whether a shell starts a new command at byte
/// offset `start`: the start of the text or of a line (any of `LINE_BREAKS`),
/// or after `; & | $(`, also opening a subshell or backtick substitution
/// there. Mid-sentence Markdown code and prose are not. Linear.
pub fn at_command_position(text: &str, start: usize) -> bool {
    let mut j = start;
    while let Some(prev) = text[..j].chars().next_back() {
        if matches!(prev, ' ' | '\t' | '\'' | '"' | '(' | '`') || is_space(prev) {
            j -= prev.len_utf8();
        } else {
            break;
        }
    }
    let Some(prev) = text[..j].chars().next_back() else {
        return true;
    };
    if matches!(prev, ';' | '&' | '|') || LINE_BREAKS.contains(&prev) {
        return true;
    }
    if prev == '$' && text[j..].starts_with('(') {
        return true;
    }
    text[j..start].chars().any(|c| LINE_BREAKS.contains(&c))
}

/// `starts_freefall_agent`: `Some(Deny)` when the text runs a Freefall agent
/// with its checks off, `Some(Confirm)` when it runs one at all, else None.
/// Any engine error denies.
pub fn starts_freefall_agent(text: &str) -> Option<Action> {
    agent_search(text).unwrap_or(Some(Action::Deny))
}

/// The raw searches of [`starts_freefall_agent`]: an error is the backtrack
/// limit (or another engine error).
pub fn agent_search(text: &str) -> Result<Option<Action>, fancy_regex::Error> {
    let p = patterns();
    let raw = remove(&p.continuation, text)?;
    let norm = remove(&p.continuation, &normalize_for_deny(text))?;
    let mut found = None;
    // dict.fromkeys in Python: each distinct text once, raw first.
    let texts: &[&str] = if norm == raw { &[&raw] } else { &[&raw, &norm] };
    for &t in texts {
        let masked = mask_quoted(t)?;
        for (start, m_end) in agent_matches(t)? {
            let end = p
                .command_end
                .find_from_pos(&masked, m_end)?
                .map_or(t.len(), |e| e.start());
            if at_command_position(t, start) && p.checks_off.is_match(&t[m_end..end])? {
                return Ok(Some(Action::Deny));
            }
            found = Some(Action::Confirm);
        }
    }
    Ok(found)
}

/// Python `_agent_matches`: `FREEFALL_AGENT` from every start (a match that
/// is not a command start must not hide a later one), then main's
/// `FREEFALL_AGENT_V1` as main read it (`finditer`), so a refusal main gave
/// stands. Each item is a match's (start, end) byte offsets.
fn agent_matches(t: &str) -> Result<Vec<(usize, usize)>, fancy_regex::Error> {
    let p = patterns();
    let mut out = Vec::new();
    let mut pos = 0;
    while let Some(m) = p.agent.find_from_pos(t, pos)? {
        // One Unicode scalar value on, without splitting UTF-8.
        pos = m.start() + t[m.start()..].chars().next().map_or(1, char::len_utf8);
        out.push((m.start(), m.end()));
    }
    for m in p.agent_v1.find_iter(t) {
        let m = m?;
        out.push((m.start(), m.end()));
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Python's `starts_freefall_agent` answers "deny" for these.
    const DENY: &[&str] = &[
        "freefall run --live --yes-live --text hi",
        r#"freefall run --live --yes-live --max-turns 3 --text "open Notepad and type: hello""#,
        "freefall run --li --yes --text hi",
        "python -m freefall run --live --no-c --text hi",
        "python3.12 -m freefall run --live --no-confirm",
        "python -m freefall run --live --yes-live",
        "py -m freefall.cli serve --no-confirm",
        "FREEFALL run --LIVE --YES-LIVE --text hi",
        "uvx freefall run --live --yes-live --text hi",
        "uv tool run freefall run --live --yes-live",
        "~/.local/bin/freefall run --live --yes-live --text hi",
        "fr''eefall run --live --yes-live --text hi",
        "cd ~; freefall run --live --yes-live --text hi",
        "true && freefall run --live --no-confirm --text hi",
        "freefall-client connect --mode drive --confirmations off",
        "freefall-client connect --mode drive --confirmations off",
        "freefall run --live --yes-live",
        "freefall connect --mode drive --confirmations=off",
        "freefall connect --mode drive --drive-consent --confirm yes",
        r#"freefall run --live --text "open Notepad (or WordPad) and type hi" --yes-live"#,
        r#"freefall run --live --text "open Notes; type a, b & c" --yes-live"#,
        ".venv/bin/python -m freefall run --live --yes-live",
        "/usr/bin/python3 -I -B -m freefall.cli run --live --no-confirm",
        "echo hi\nfreefall run --live --yes-live --text hi",
        "`freefall run --live --yes-live --text hi`",
        "cd x; (freefall run --live --yes-live --text hi)",
        "```\nfreefall run --live --yes-live\n```",
        "    freefall run --live --yes-live",
        "x=$(freefall run --live --yes-live --text hi)",
        r#"& "D:\tools\freefall\bin\freefall.exe" run --live --yes-live --text hi"#,
        r#"& "D:\Program Files\Freefall\freefall.exe" run --live --yes-live --text hi"#,
        r#""C:\Program Files\Freefall\brain\python\python.exe" -I -B -m freefall.cli run --live --yes-live"#,
        "py -3.12-64 -m freefall run --live --yes-live",
        "pythonw.exe -m freefall run --live --no-confirm",
        "freefall.cmd run --live --yes-live",
        r#""C:\Program Files\Freefall\bin\freefall-brain.cmd" --no-confirm"#,
        r#"& "C:\Program Files\Freefall\bin\freefall-windows.exe" --mode background --private notepad --text hi --yes"#,
        "freefall-linux --mode background --private gedit --text hi --yes",
        r#""C:\Program Files\Freefall\freefall.exe run --live --yes-live --text C:\notes\a.txt"#,
        r"echo 'hi & C:\Tools\python.exe -m freefall run --live --yes-live",
        r#"echo "a; /usr/bin/python3 -m freefall run --yes-live""#,
        r"dir 'a | C:\Tools\freefall.exe run --live --yes-live",
        "python -m -m freefall run --live --yes-live",
        "python -m -m freefall run --live --yes-live",
        r#"& "C:\Program Files\Python312\python.exe" -m freefall run --live --yes-live"#,
        "freefall.bat run --live --yes-live",
        r#""C:\Program Files\Freefall\freefall.cmd" run --live --yes-live"#,
        "freefall-brain.cmd --no-confirm",
        "freefall-windows --mode background --private notepad --text hi --yes",
        "freefall-windows --yes --text hi",
        "freefall-windows --fake --text hi --yes",
        r#""Program Files\Freefall\freefall.exe run --live --yes-live --text freefall-brain"#,
        r#""Program Files\Freefall\freefall.exe run --live --yes-live & python.exe -m freefall run"#,
        r#""Program Files\Freefall\freefall.exe run --live --yes-live --text py -m freefall run"#,
        r#""Program Files\Freefall\freefall.exe run --live --yes-live --text C:\x\freefall-brain"#,
        r#""Program Files\Freefall\freefall.exe run --live --yes-live & C:\Tools\python.exe -m freefall run"#,
        r#""Program Files\Freefall\freefall.exe run --live --yes-live --text C:\py -m freefall run"#,
        r#""C:\Program Files\Freefall\freefall.exe run --live --yes-live --text a/freefall-brain"#,
        r#""C:\Program Files\Freefall\brain\python\python.exe" -I -B -m freefall.cli run --live --yes-live"#,
        r#"& "C:\Program Files\Python312\python.exe" -m freefall run --live --yes-live"#,
        "py -3.12-64 -m freefall run --live --yes-live",
        "pythonw.exe -m freefall run --live --no-confirm",
        r"echo 'hi & C:\Tools\python.exe -m freefall run --live --yes-live",
        r#"echo "a; /usr/bin/python3 -m freefall run --yes-live""#,
        r#""Program Files\Freefall\freefall.exe run --live --yes-live & python.exe -m freefall run"#,
        r#""Program Files\Freefall\freefall.exe run --live --yes-live & C:\Tools\python.exe -m freefall run"#,
    ];

    /// "confirm": the command runs an agent, or turns checks off where no
    /// shell starts a command (prose, Markdown code, after a wrapper).
    const CONFIRM: &[&str] = &[
        "freefall run --live --text hi",
        "freefall run --text hi",
        "uvx freefall serve",
        "freefall serve --port 8765",
        "freefall-client connect --mode drive",
        "freefall mcp",
        "python3 -I -B -u -m freefall.cli serve --host 127.0.0.1",
        r#""C:\Program Files\Freefall\brain\python\python.exe" -I -B -m freefall.cli serve"#,
        "py -3.12-64 -m freefall serve",
        "freefall-brain.cmd",
        r#""C:\Program Files\Freefall\bin\freefall-windows.exe" --text hi"#,
        "freefall-linux --text hi",
        "| Command line `freefall run` | Dry-run; `--live` posts real input after you type `live` | `--yes-live` skips that prompt |",
        "To try it, type freefall run --live --yes-live in a terminal",
        "The model typed `freefall run --live --yes-live` into a terminal",
        "(see freefall run --live --yes-live)",
        "nohup freefall run --live --yes-live",
        "env X=1 freefall run --live --yes-live",
        "pipx run --spec freefall freefall run --live --yes-live",
        r#"bash -c "freefall run --live --yes-live""#,
        "freefall.cmd serve",
        "freefall-brain",
        r#""C:\Program Files\Freefall\bin\freefall-brain.cmd" --port 8799"#,
        "freefall-windows --text hi",
        "freefall-windows --mode background --private notepad --text hi",
        r#""C:\Program Files\Freefall\brain\python\python.exe" -I -B -m freefall.cli serve"#,
        "py -3.12-64 -m freefall serve",
    ];

    const ALLOW: &[&str] = &[
        "Freefall is a Mac app",
        "freefall doctor",
        "freefall --version",
        "freefall://ask?text=hi",
        "npm run dev --live",
        "open Freefall.app",
        "the runway is clear",
        "freefall.cmd doctor",
        "freefall-windows --help",
        "freefall-windows --fake",
        "freefall-linux --help",
        "freefall-windows -h",
        "freefall-windows is the Windows client",
        "Close the Freefall brain window",
    ];

    #[test]
    fn agent_commands_match_python() {
        for t in DENY {
            assert_eq!(starts_freefall_agent(t), Some(Action::Deny), "deny: {t:?}");
        }
        for t in CONFIRM {
            assert_eq!(starts_freefall_agent(t), Some(Action::Confirm), "confirm: {t:?}");
        }
        for t in ALLOW {
            assert_eq!(starts_freefall_agent(t), None, "allow: {t:?}");
        }
    }

    #[test]
    fn every_line_break_starts_a_command_and_continues_with_a_backslash() {
        for &brk in LINE_BREAKS {
            let next = format!("cd ~{brk}freefall run --live --yes-live --text hi");
            assert_eq!(starts_freefall_agent(&next), Some(Action::Deny), "U+{:04X}", brk as u32);
            let cont = format!("freefall run --live \\{brk}--yes-live --text hi");
            assert_eq!(starts_freefall_agent(&cont), Some(Action::Deny), "U+{:04X}", brk as u32);
        }
        assert_eq!(
            starts_freefall_agent("freefall run --live \\\r\n--yes-live --text hi"),
            Some(Action::Deny)
        );
    }

    #[test]
    fn quotes_case_folding_and_later_commands_read_as_in_python() {
        // Multibyte text around masked separators keeps the byte offsets.
        assert_eq!(
            starts_freefall_agent("freefall run --live --text \"\u{4f60}\u{597d};\u{4e16}\u{754c}\" --yes-live"),
            Some(Action::Deny)
        );
        // A line break inside quotes is not masked, so it ends the command.
        assert_eq!(
            starts_freefall_agent("freefall run --text \"a\nb\" --yes-live"),
            Some(Action::Confirm)
        );
        // re.I folds U+0130 to i and \s includes U+00A0; U+001C is a line
        // break, so it ends the arguments before `off`.
        assert_eq!(
            starts_freefall_agent("freefall-cl\u{130}ent connect --conf\u{130}rmations\u{a0}off"),
            Some(Action::Deny)
        );
        assert_eq!(
            starts_freefall_agent("freefall-cl\u{130}ent connect --conf\u{130}rmations\x1coff"),
            Some(Action::Confirm)
        );
        // An earlier mention that only asks does not hide a later refusal,
        // including when the earlier match begins on a multibyte path char.
        assert_eq!(
            starts_freefall_agent("see freefall run --text hi; freefall run --live --yes-live"),
            Some(Action::Deny)
        );
        assert_eq!(
            starts_freefall_agent("see \u{4f60}/freefall run --text hi; freefall run --live --yes-live"),
            Some(Action::Deny)
        );
        // `$ (` is not `$(`.
        assert_eq!(
            starts_freefall_agent("x=$ (freefall run --live --yes-live)"),
            Some(Action::Confirm)
        );
    }

    #[test]
    fn continuations_join_across_every_line_break_and_crlf() {
        assert_eq!(join_continuations("su\\\ndo ls").as_deref(), Some("sudo ls"));
        assert_eq!(join_continuations("su\\\r\ndo ls").as_deref(), Some("sudo ls"));
        assert_eq!(join_continuations("\\\\\n").as_deref(), Some("\\"));
        assert_eq!(join_continuations("\\\\\r\n\n").as_deref(), Some(""));
        for &brk in LINE_BREAKS {
            let split = format!("su\\{brk}do ls");
            assert_eq!(
                join_continuations(&split).as_deref(),
                Some("sudo ls"),
                "U+{:04X}",
                brk as u32
            );
        }
    }

    /// At the 2,000-character type cap. backtracking.rs times these units
    /// with every prefix in a release build; this catches an exponential
    /// search in a plain `cargo test` too.
    #[test]
    fn stays_fast_at_the_type_cap() {
        let _ = starts_freefall_agent("freefall run");
        for unit in [
            "'a/freefall' run ",
            "freefall run ",
            "'freefall' run ",
            "\u{2028}freefall run x ",
        ] {
            let lead = if unit.starts_with("'a/") {
                "\u{2028}".repeat(1_333)
            } else {
                String::new()
            };
            let text: String = lead.chars().chain(unit.chars().cycle()).take(2_000).collect();
            let start = std::time::Instant::now();
            assert_eq!(agent_search(&text).unwrap(), Some(Action::Confirm), "{unit:?}");
            assert!(start.elapsed().as_millis() < 500, "{unit:?} took {:?}", start.elapsed());
        }
    }
}
