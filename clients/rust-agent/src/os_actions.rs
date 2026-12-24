//! Resolution-independent monitor discovery, instant OS-native fast-path commands (< 5ms,
//! zero LLM roundtrip), and lightweight compositor window context (Linux counterpart to macOS AX.swift).

use crate::uinput::VirtualMouse;
use std::io::{Read, Write};
use std::os::unix::net::UnixStream;
use std::process::{Child, Command as Proc, Stdio};
use std::sync::{Mutex, OnceLock};
use std::time::{Duration, Instant};

#[derive(Clone, Debug)]
#[allow(dead_code)]
pub struct MonitorGeometry {
    pub name: String,
    pub x: i32,
    pub y: i32,
    pub logical_w: i32,
    pub logical_h: i32,
}

impl Default for MonitorGeometry {
    fn default() -> Self {
        Self {
            name: String::new(),
            x: 0,
            y: 0,
            logical_w: 1920,
            logical_h: 1080,
        }
    }
}

pub fn hypr_socket_path() -> Option<String> {
    let sig = std::env::var("HYPRLAND_INSTANCE_SIGNATURE").ok()?;
    let xdg = std::env::var("XDG_RUNTIME_DIR").ok()?;
    Some(format!("{xdg}/hypr/{sig}/.socket.sock"))
}

pub fn hypr_ipc(cmd: &str) -> Option<String> {
    let path = hypr_socket_path()?;
    let mut s = UnixStream::connect(path).ok()?;
    s.set_read_timeout(Some(Duration::from_millis(50))).ok();
    s.write_all(cmd.as_bytes()).ok()?;
    let mut out = String::new();
    s.read_to_string(&mut out).ok()?;
    Some(out)
}

/// Resolution-independent focused monitor geometry (works on 1080p, 1440p, 4K, 5K, 5K2K, multi-monitor).
pub fn query_focused_monitor() -> MonitorGeometry {
    monitor_from_json(hypr_ipc("j/monitors"))
}

fn monitor_from_json(raw: Option<String>) -> MonitorGeometry {
    if let Some(raw) = raw {
        if let Ok(v) = serde_json::from_str::<serde_json::Value>(&raw) {
            if let Some(m) = v.as_array().and_then(|arr| {
                arr.iter()
                    .find(|m| m["focused"].as_bool() == Some(true))
                    .or_else(|| arr.first())
            }) {
                let mut w = m["width"].as_f64().unwrap_or(1920.0);
                let mut h = m["height"].as_f64().unwrap_or(1080.0);
                let sc = m["scale"].as_f64().unwrap_or(1.0);
                let x = m["x"].as_i64().unwrap_or(0) as i32;
                let y = m["y"].as_i64().unwrap_or(0) as i32;
                if m["transform"].as_i64().unwrap_or(0) % 2 != 0 {
                    std::mem::swap(&mut w, &mut h);
                }
                if sc > 0.0 {
                    return MonitorGeometry {
                        name: m["name"].as_str().unwrap_or_default().into(),
                        x,
                        y,
                        logical_w: (w / sc).round() as i32,
                        logical_h: (h / sc).round() as i32,
                    };
                }
            }
        }
    }
    MonitorGeometry::default()
}

/// Instant OS-native commands that bypass the Vision LLM completely (< 5 ms),
/// matching macOS Freefall's instant commands + Hyprland native window control.
/// Hyprland >= 0.57 Lua dispatch form per instant command. The classic
/// `dispatch <cmd>` syntax is rejected by Hyprland's Lua parser since 0.57.
/// Scroll stays on the vmouse path: Hyprland exposes no hl.dsp.cursor scroll
/// dispatcher (only move / move_to_corner).
pub fn instant_dispatch_cmd(cmd: &str) -> Option<String> {
    match cmd.trim() {
        "fullscreen 1" => Some("hl.dsp.window.fullscreen({mode=\"maximized\",action=\"toggle\"})".into()),
        "togglefloating" => Some("hl.dsp.window.float({action=\"toggle\"})".into()),
        _ => {
            let n = cmd.trim().strip_prefix("workspace ")?.trim().parse::<u8>().ok()?;
            if !(1..=10).contains(&n) {
                return None;
            }
            Some(format!("hl.dsp.focus({{workspace=\"{n}\"}})"))
        }
    }
}

pub fn try_instant_command(text: &str, allow_live: bool, vmouse: &mut Option<VirtualMouse>) -> Option<(String, bool)> {
    let t = text.trim().to_ascii_lowercase();
    let (cmd, delta) = match t.as_str() {
        "scroll down" | "下にスクロール" | "下スクロール" => ("scroll down 4".to_string(), Some(-4)),
        "scroll up" | "上にスクロール" | "上スクロール" => ("scroll up 4".to_string(), Some(4)),
        "fullscreen" | "フルスクリーン" | "全画面" => ("fullscreen 1".into(), None),
        "toggle float" | "フローティング" => ("togglefloating".into(), None),
        _ => {
            let n = t
                .strip_prefix("workspace ")
                .or_else(|| t.strip_prefix("ワークスペース"))?
                .trim()
                .parse::<u8>()
                .ok()?;
            if !(1..=10).contains(&n) {
                return None;
            }
            (format!("workspace {n}"), None)
        }
    };
    let ok = if !allow_live {
        false
    } else if let Some(delta) = delta {
        vmouse.as_mut().is_some_and(|m| m.scroll(delta).is_ok())
    } else {
        instant_dispatch_cmd(&cmd)
            .is_some_and(|lua| hypr_ipc(&format!("dispatch {lua}")).as_deref().map(str::trim) == Some("ok"))
    };
    Some((cmd, ok))
}

/// Execute a key chord via `wtype` (e.g., `ctrl+c`, `alt+tab`, `enter`).
pub fn spawn_key_chord(chord: &str) -> Option<std::process::Child> {
    let lower = chord.trim().to_ascii_lowercase();
    let parts: Vec<&str> = lower.split('+').map(|s| s.trim()).filter(|s| !s.is_empty()).collect();
    if parts.is_empty() {
        return None;
    }
    let mut args: Vec<String> = Vec::new();
    let (mods, key) = parts.split_at(parts.len() - 1);
    for m in mods {
        let mapped = match *m {
            "ctrl" | "control" => "ctrl",
            "alt" | "option" => "alt",
            "shift" => "shift",
            "super" | "cmd" | "meta" | "win" => "logo",
            other => other,
        };
        args.push("-M".into());
        args.push(mapped.into());
    }
    let k = match key[0] {
        "enter" | "return" => "Return",
        "esc" | "escape" => "Escape",
        "tab" => "Tab",
        "space" => "space",
        "backspace" => "BackSpace",
        other => other,
    };
    args.push("-k".into());
    args.push(k.into());
    for m in mods.iter().rev() {
        let mapped = match *m {
            "ctrl" | "control" => "ctrl",
            "alt" | "option" => "alt",
            "shift" => "shift",
            "super" | "cmd" | "meta" | "win" => "logo",
            other => other,
        };
        args.push("-m".into());
        args.push(mapped.into());
    }
    Proc::new("wtype")
        .args(&args)
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .ok()
}

/// Structured multi-window context for the active workspace (works on any monitor resolution).
pub fn query_rich_window_context() -> String {
    let mut out = Vec::new();
    let mut active_ws: Option<i64> = None;
    if let Some(raw) = hypr_ipc("j/activewindow") {
        if let Ok(w) = serde_json::from_str::<serde_json::Value>(&raw) {
            let cls = w["class"].as_str().unwrap_or("");
            let title: String = w["title"].as_str().unwrap_or("").chars().take(50).collect();
            active_ws = w["workspace"]["id"].as_i64();
            if !cls.is_empty() || !title.is_empty() {
                let x = w["at"][0].as_i64().unwrap_or(0);
                let y = w["at"][1].as_i64().unwrap_or(0);
                let ww = w["size"][0].as_i64().unwrap_or(0);
                let hh = w["size"][1].as_i64().unwrap_or(0);
                out.push(format!("Active: {cls} \"{title}\" [{x},{y} {ww}x{hh}]"));
            }
        }
    }
    if let (Some(ws), Some(raw)) = (active_ws, hypr_ipc("j/clients")) {
        if let Ok(v) = serde_json::from_str::<serde_json::Value>(&raw) {
            if let Some(arr) = v.as_array() {
                let mut others = Vec::new();
                for c in arr {
                    if c["workspace"]["id"].as_i64() == Some(ws) && c["mapped"].as_bool() == Some(true) {
                        let cls = c["class"].as_str().unwrap_or("");
                        let x = c["at"][0].as_i64().unwrap_or(0);
                        let y = c["at"][1].as_i64().unwrap_or(0);
                        let ww = c["size"][0].as_i64().unwrap_or(0);
                        let hh = c["size"][1].as_i64().unwrap_or(0);
                        if !cls.is_empty() {
                            others.push(format!("{cls}[{x},{y} {ww}x{hh}]"));
                        }
                    }
                    if others.len() >= 6 {
                        break;
                    }
                }
                if !others.is_empty() {
                    out.push(format!("Visible: {}", others.join(", ")));
                }
            }
        }
    }
    out.join(" | ")
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct WindowSnapshot {
    pub id: String,
    pub address: String,
    pub pid: i64,
    pub class: String,
    pub title: String,
    pub workspace_id: i64,
}

const MAX_WINDOW_INVENTORY: usize = 16;

pub fn is_valid_hypr_address(addr: &str) -> bool {
    addr.strip_prefix("0x")
        .is_some_and(|hex| (1..=32).contains(&hex.len()) && hex.bytes().all(|b| b.is_ascii_hexdigit()))
}

pub fn sanitize_prompt_field(s: &str, max_chars: usize) -> String {
    let mut out = String::new();
    let mut prev_space = true;
    for ch in s.chars() {
        let is_bidi_or_fmt = matches!(
            ch,
            '\u{200B}'..='\u{200F}' | '\u{202A}'..='\u{202E}' | '\u{2066}'..='\u{2069}' | '\u{FEFF}'
        );
        if ch.is_control()
            || is_bidi_or_fmt
            || matches!(ch, '`' | '"' | '\'' | '|' | '[' | ']' | ',')
        {
            if !prev_space {
                out.push(' ');
                prev_space = true;
            }
            continue;
        }
        if ch.is_whitespace() {
            if !prev_space {
                out.push(' ');
                prev_space = true;
            }
        } else {
            out.push(ch);
            prev_space = false;
        }
        if out.chars().count() >= max_chars {
            break;
        }
    }
    out.trim().to_string()
}

pub fn is_omarchy_webapp(class: &str) -> bool {
    let lower = class.to_ascii_lowercase();
    lower.starts_with("chrome-") && lower.ends_with("-default")
}

pub fn is_browser_window(class: &str) -> bool {
    if is_omarchy_webapp(class) {
        return false;
    }
    let lower = class.to_ascii_lowercase();
    matches!(
        lower.as_str(),
        "chromium"
            | "google-chrome"
            | "google-chrome-stable"
            | "firefox"
            | "brave-browser"
            | "vivaldi-stable"
            | "zen"
            | "zen-browser"
            | "librewolf"
            | "microsoft-edge"
    )
}

fn is_terminal_class(class: &str) -> bool {
    let lower = class.to_ascii_lowercase();
    lower.contains("ghostty")
        || matches!(
            lower.as_str(),
            "alacritty" | "kitty" | "foot" | "wezterm" | "org.wezfurlong.wezterm" | "konsole" | "xterm"
        )
}

pub fn parse_window_inventory_json_uncapped(clients_json: &str) -> Vec<WindowSnapshot> {
    let Ok(v) = serde_json::from_str::<serde_json::Value>(clients_json) else {
        return Vec::new();
    };
    let Some(arr) = v.as_array() else {
        return Vec::new();
    };
    let mut rows: Vec<(i64, String, String, i64, String)> = Vec::new();
    for c in arr {
        if c["mapped"].as_bool() != Some(true) {
            continue;
        }
        let ws = c["workspace"]["id"].as_i64().unwrap_or(0);
        if ws == 0 {
            continue;
        }
        let Some(addr) = c["address"].as_str() else {
            continue;
        };
        if !is_valid_hypr_address(addr) {
            continue;
        }
        let pid = c["pid"].as_i64().unwrap_or(0);
        if pid <= 0 {
            continue;
        }
        let raw_class = c["class"].as_str().unwrap_or("");
        let class = sanitize_prompt_field(raw_class, 64);
        if class.is_empty() {
            continue;
        }
        let title = sanitize_prompt_field(c["title"].as_str().unwrap_or(""), 40);
        rows.push((ws, class, addr.to_string(), pid, title));
    }
    // Stable deterministic order (never active-first) so wN IDs stay constant across steps.
    rows.sort_by(|a, b| {
        a.0.cmp(&b.0)
            .then_with(|| a.1.to_ascii_lowercase().cmp(&b.1.to_ascii_lowercase()))
            .then_with(|| a.2.cmp(&b.2))
    });
    rows.into_iter()
        .enumerate()
        .map(|(idx, (ws, class, address, pid, title))| WindowSnapshot {
            id: format!("w{}", idx + 1),
            address,
            pid,
            class,
            title,
            workspace_id: ws,
        })
        .collect()
}

pub fn parse_window_inventory_json(clients_json: &str) -> Vec<WindowSnapshot> {
    let mut rows = parse_window_inventory_json_uncapped(clients_json);
    rows.truncate(MAX_WINDOW_INVENTORY);
    rows
}

pub fn query_window_inventory() -> Vec<WindowSnapshot> {
    let Some(raw) = hypr_ipc("j/clients") else {
        return Vec::new();
    };
    parse_window_inventory_json(&raw)
}

pub fn query_active_window_address() -> Option<String> {
    let raw = hypr_ipc("j/activewindow")?;
    let w: serde_json::Value = serde_json::from_str(&raw).ok()?;
    let addr = w["address"].as_str()?;
    is_valid_hypr_address(addr).then(|| addr.to_string())
}

/// Format window inventory for VLM prompts.
/// Privacy: omits titles of all non-active regular windows (even with duplicate classes) to avoid
/// leaking sensitive tab titles (e.g. bank pages). For Omarchy web apps whose class is an opaque
/// hash (`chrome-*-Default`), displays their sanitized app name so the model can address them.
pub fn format_window_inventory(windows: &[WindowSnapshot], active_addr: Option<&str>) -> String {
    if windows.is_empty() {
        return query_rich_window_context();
    }
    let active = active_addr.and_then(|a| windows.iter().find(|w| w.address == a));
    let mut parts = Vec::new();
    if let Some(a) = active {
        let label = if is_omarchy_webapp(&a.class) && !a.title.is_empty() {
            format!("webapp({})", a.title)
        } else {
            a.class.clone()
        };
        parts.push(format!("Active: {} {} \"{}\" [ws{}]", a.id, label, a.title, a.workspace_id));
    } else {
        parts.push("Active: none".into());
    }
    let mut others = Vec::new();
    for w in windows {
        if active_addr == Some(w.address.as_str()) {
            continue;
        }
        if is_omarchy_webapp(&w.class) && !w.title.is_empty() {
            others.push(format!("{} webapp({}) [ws{}]", w.id, w.title, w.workspace_id));
        } else {
            others.push(format!("{} {} [ws{}]", w.id, w.class, w.workspace_id));
        }
    }
    if !others.is_empty() {
        parts.push(format!("Other windows: {}", others.join("; ")));
    }
    parts.join(" | ")
}

fn contains_ascii_token(haystack_lower: &str, needle_lower: &str) -> bool {
    if needle_lower.len() < 3 {
        return false;
    }
    let bytes = haystack_lower.as_bytes();
    for (pos, _) in haystack_lower.match_indices(needle_lower) {
        let left_ok = pos == 0 || !bytes[pos - 1].is_ascii_alphanumeric();
        let right_idx = pos + needle_lower.len();
        let right_ok = right_idx >= bytes.len() || !bytes[right_idx].is_ascii_alphanumeric();
        if left_ok && right_ok {
            return true;
        }
    }
    false
}

fn goal_matches_specific_window(goal_lower: &str, w: &WindowSnapshot) -> bool {
    let cls_lower = w.class.to_ascii_lowercase();
    if is_omarchy_webapp(&w.class) {
        // Match Omarchy web apps only by their sanitized title (e.g., "muse"), never "chrome".
        let title_lower = w.title.to_ascii_lowercase();
        return !title_lower.is_empty() && contains_ascii_token(goal_lower, &title_lower);
    }
    if matches!(cls_lower.as_str(), "chromium" | "google-chrome" | "google-chrome-stable")
        && (contains_ascii_token(goal_lower, "chrome")
            || contains_ascii_token(goal_lower, "chromium")
            || goal_lower.contains("クローム"))
    {
        return true;
    }
    if cls_lower == "firefox" && (contains_ascii_token(goal_lower, "firefox") || goal_lower.contains("ファイアフォックス")) {
        return true;
    }
    // Check last dot-separated segment (e.g. "com.anthropic.claude" -> "claude", "com.mitchellh.ghostty" -> "ghostty")
    let leaf = cls_lower.rsplit('.').next().unwrap_or(&cls_lower);
    contains_ascii_token(goal_lower, &cls_lower) || contains_ascii_token(goal_lower, leaf)
}

fn goal_matches_generic_window(goal_lower: &str, w: &WindowSnapshot) -> bool {
    if is_browser_window(&w.class)
        && (contains_ascii_token(goal_lower, "browser") || goal_lower.contains("ブラウザ"))
    {
        return true;
    }
    if is_terminal_class(&w.class)
        && (contains_ascii_token(goal_lower, "terminal")
            || goal_lower.contains("ターミナル")
            || goal_lower.contains("端末"))
    {
        return true;
    }
    false
}

/// Returns true if the goal names a non-active open window (and does NOT match the active window).
/// Specific app names (e.g. "Firefox" when Chromium is active) are checked before generic aliases.
pub fn goal_mentions_other_window(
    goal: &str,
    windows: &[WindowSnapshot],
    active_addr: Option<&str>,
) -> bool {
    let lower = goal.to_ascii_lowercase();
    let active = active_addr.and_then(|a| windows.iter().find(|w| w.address == a));
    let other_specific = windows
        .iter()
        .filter(|w| active_addr != Some(w.address.as_str()))
        .any(|w| goal_matches_specific_window(&lower, w));
    if other_specific {
        if active.is_some_and(|a| goal_matches_specific_window(&lower, a)) {
            return false;
        }
        return true;
    }
    if active.is_some_and(|a| goal_matches_generic_window(&lower, a)) {
        return false;
    }
    windows
        .iter()
        .filter(|w| active_addr != Some(w.address.as_str()))
        .any(|w| goal_matches_generic_window(&lower, w))
}

/// Re-verify live window existence against the UNCAPPED Hyprland client list (no 16-window truncation).
pub fn verify_window_exists_live(expected: &WindowSnapshot) -> Result<(), String> {
    if !is_valid_hypr_address(&expected.address) {
        return Err("invalid window address".into());
    }
    let raw = hypr_ipc("j/clients").ok_or_else(|| "hyprland IPC j/clients failed".to_string())?;
    let live = parse_window_inventory_json_uncapped(&raw);
    let still_exists = live.iter().any(|w| {
        w.address == expected.address
            && w.pid == expected.pid
            && w.class.eq_ignore_ascii_case(&expected.class)
    });
    if !still_exists {
        return Err(format!("window {} no longer matches live state", expected.id));
    }
    Ok(())
}

/// Hyprland >= 0.57 Lua dispatch form for focusing a window by verified address.
/// Classic `dispatch focuswindow address:<addr>` is rejected by Hyprland's Lua parser since 0.57.
pub fn hypr_focus_window_cmd(addr: &str) -> String {
    format!("dispatch hl.dsp.focus({{window=\"address:{addr}\"}})")
}

/// Issue the Hyprland `focuswindow` IPC command for a pre-verified snapshot.
pub fn send_focus_window_ipc(expected: &WindowSnapshot) -> Result<(), String> {
    if !is_valid_hypr_address(&expected.address) {
        return Err("invalid window address".into());
    }
    let reply = hypr_ipc(&hypr_focus_window_cmd(&expected.address))
        .ok_or_else(|| "hyprland IPC failed".to_string())?;
    if reply.trim() != "ok" {
        return Err(format!("focuswindow rejected: {}", reply.trim()));
    }
    Ok(())
}

/// Wait for focus to settle on `expected` (2 consecutive matching `j/activewindow` reads +
/// brief animation settle delay), aborting immediately if `can_continue()` returns false.
pub fn wait_focus_settled(expected: &WindowSnapshot, can_continue: impl Fn() -> bool) -> Result<(), String> {
    let mut consecutive = 0usize;
    let deadline = Instant::now() + Duration::from_millis(500);
    while Instant::now() < deadline {
        if !can_continue() {
            return Err("aborted while waiting for focus".into());
        }
        let matched = hypr_ipc("j/activewindow")
            .and_then(|raw| serde_json::from_str::<serde_json::Value>(&raw).ok())
            .is_some_and(|w| {
                let addr_ok = w["address"].as_str() == Some(expected.address.as_str());
                let pid_ok = w["pid"].as_i64() == Some(expected.pid);
                let cls_ok = w["class"]
                    .as_str()
                    .map(|s| sanitize_prompt_field(s, 64))
                    .is_some_and(|c| c.eq_ignore_ascii_case(&expected.class));
                addr_ok && pid_ok && cls_ok
            });
        if matched {
            consecutive += 1;
            if consecutive >= 2 {
                // Allow workspace slide animation to finish before next step captures a screenshot.
                for _ in 0..4 {
                    if !can_continue() {
                        return Err("aborted during focus settle".into());
                    }
                    std::thread::sleep(Duration::from_millis(45));
                }
                return Ok(());
            }
        } else {
            consecutive = 0;
        }
        std::thread::sleep(Duration::from_millis(35));
    }
    Err(format!("focus did not settle on {}", expected.id))
}

const MAX_TEXT_INPUT_BYTES: usize = 8192;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum WindowKind {
    Terminal,
    IdeWithTerminal,
    SafeGui,
    Unknown,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum TextRoute {
    WtypeAscii(String),
    ClipboardPaste { text: String, chord: &'static str },
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ImeState {
    Unavailable,
    Inactive,
    Active,
    Invalid,
}

/// Reject empty, oversized, or control-character-bearing text (including ESC/Tab/NUL/CR/U+2028/U+2029).
/// Only `\n` (after normalizing `\r\n` -> `\n`) is permitted among control chars.
pub fn sanitize_text_input(raw: &str) -> Result<String, String> {
    if raw.is_empty() {
        return Err("empty text input".into());
    }
    if raw.len() > MAX_TEXT_INPUT_BYTES {
        return Err(format!("text input exceeds {MAX_TEXT_INPUT_BYTES} bytes"));
    }
    let normalized = raw.replace("\r\n", "\n");
    for ch in normalized.chars() {
        if ch == '\r' || ch == '\u{2028}' || ch == '\u{2029}' {
            return Err("unsupported line separator rejected".into());
        }
        if ch != '\n' && ch.is_control() {
            return Err(format!("control character U+{:04X} rejected", ch as u32));
        }
    }
    Ok(normalized)
}

/// Fail-closed window classification using both `class` and `initialClass`.
pub fn classify_window(class: &str, initial_class: &str) -> WindowKind {
    const TERMINALS: &[&str] = &[
        "ghostty",
        "com.mitchellh.ghostty",
        "kitty",
        "alacritty",
        "foot",
        "footclient",
        "wezterm",
        "org.wezfurlong.wezterm",
        "konsole",
        "gnome-terminal",
        "gnome-terminal-server",
        "xterm",
        "urxvt",
        "st",
        "ptyxis",
        "rio",
        "tilix",
        "terminator",
        "xfce4-terminal",
    ];
    const IDES: &[&str] = &["code", "code-oss", "vscodium", "antigravity", "cursor", "windsurf", "zed"];
    const SAFE_GUIS: &[&str] = &[
        "chromium",
        "google-chrome",
        "brave-browser",
        "brave",
        "firefox",
        "zen",
        "vivaldi-stable",
        "vivaldi",
        "discord",
        "slack",
        "obsidian",
        "nautilus",
        "dolphin",
        "thunar",
        "claude",
        "com.anthropic.claude",
        "chatgpt",
        "hermes",
        "com.nousresearch.hermes",
        "libreoffice-writer",
        "libreoffice-calc",
        "libreoffice-impress",
    ];
    let c = class.trim().to_ascii_lowercase();
    let ic = initial_class.trim().to_ascii_lowercase();
    if c.is_empty() && ic.is_empty() {
        return WindowKind::Unknown;
    }
    let matches_any = |list: &[&str]| list.iter().any(|&x| c == x || ic == x);
    if matches_any(TERMINALS) {
        return WindowKind::Terminal;
    }
    if matches_any(IDES) || c.starts_with("jetbrains-") || ic.starts_with("jetbrains-") {
        return WindowKind::IdeWithTerminal;
    }
    if matches_any(SAFE_GUIS) || c.starts_with("chrome-") || ic.starts_with("chrome-") {
        return WindowKind::SafeGui;
    }
    WindowKind::Unknown
}

pub fn select_text_route(raw: &str, kind: WindowKind, paste_opt_in: bool) -> Result<TextRoute, String> {
    let clean = sanitize_text_input(raw)?;
    let has_newline = clean.contains('\n');
    // Fail-closed: multiline text is only allowed on known-safe GUI apps (never terminal, IDE, or unknown).
    if has_newline && kind != WindowKind::SafeGui {
        return Err("multiline text blocked on terminal, IDE, or unknown window".into());
    }
    if clean.is_ascii() && !has_newline {
        return Ok(TextRoute::WtypeAscii(clean));
    }
    if !paste_opt_in {
        return Err("non-ASCII or multiline text requires FREEFALL_TYPE_PASTE=1 (overwrites clipboard)".into());
    }
    if kind == WindowKind::Unknown {
        return Err("clipboard paste blocked on unknown window".into());
    }
    let chord = if kind == WindowKind::Terminal {
        "ctrl+shift+v"
    } else {
        "ctrl+v"
    };
    Ok(TextRoute::ClipboardPaste { text: clean, chord })
}

pub trait ImeBackend {
    fn query_state(&mut self) -> Result<ImeState, String>;
    fn current_im_name(&mut self) -> Option<String>;
    fn deactivate(&mut self) -> Result<(), String>;
    fn activate_im(&mut self, name: Option<&str>) -> Result<(), String>;
    fn active_window_address(&mut self) -> Option<String>;
    fn sleep_ms(&mut self, ms: u64);
}

struct SystemImeBackend;

fn run_cmd_with_timeout(program: &str, args: &[&str], timeout: Duration) -> Result<Option<String>, String> {
    let mut child = match Proc::new(program)
        .args(args)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
    {
        Ok(c) => c,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(None),
        Err(e) => return Err(format!("{program} spawn: {e}")),
    };
    let deadline = Instant::now() + timeout;
    loop {
        match child.try_wait() {
            Ok(Some(status)) => {
                if !status.success() {
                    return Ok(None);
                }
                let mut buf = String::new();
                if let Some(mut out) = child.stdout.take() {
                    let _ = out.read_to_string(&mut buf);
                }
                return Ok(Some(buf));
            }
            Ok(None) => {
                if Instant::now() >= deadline {
                    let _ = child.kill();
                    let _ = child.wait();
                    return Err(format!("{program} timed out"));
                }
                std::thread::sleep(Duration::from_millis(5));
            }
            Err(e) => return Err(format!("{program} wait: {e}")),
        }
    }
}

pub fn query_active_window_info() -> Option<(String, String, String)> {
    let raw = hypr_ipc("j/activewindow")?;
    let v: serde_json::Value = serde_json::from_str(&raw).ok()?;
    let addr = v["address"].as_str()?.trim().to_string();
    if addr.is_empty() {
        return None;
    }
    let class = v["class"].as_str().unwrap_or_default().to_string();
    let initial_class = v["initialClass"].as_str().unwrap_or_default().to_string();
    Some((addr, class, initial_class))
}

impl ImeBackend for SystemImeBackend {
    fn query_state(&mut self) -> Result<ImeState, String> {
        match run_cmd_with_timeout("fcitx5-remote", &[], Duration::from_millis(200))? {
            None => Ok(ImeState::Unavailable),
            Some(out) => match out.trim() {
                "0" => Ok(ImeState::Unavailable),
                "1" => Ok(ImeState::Inactive),
                "2" => Ok(ImeState::Active),
                _ => Ok(ImeState::Invalid),
            },
        }
    }

    fn current_im_name(&mut self) -> Option<String> {
        run_cmd_with_timeout("fcitx5-remote", &["-n"], Duration::from_millis(200))
            .ok()
            .flatten()
            .map(|s| s.trim().to_string())
            .filter(|s| !s.is_empty())
    }

    fn deactivate(&mut self) -> Result<(), String> {
        run_cmd_with_timeout("fcitx5-remote", &["-c"], Duration::from_millis(200))?;
        Ok(())
    }

    fn activate_im(&mut self, name: Option<&str>) -> Result<(), String> {
        if let Some(im) = name.filter(|s| !s.is_empty()) {
            run_cmd_with_timeout("fcitx5-remote", &["-s", im], Duration::from_millis(200))?;
        } else {
            run_cmd_with_timeout("fcitx5-remote", &["-o"], Duration::from_millis(200))?;
        }
        Ok(())
    }

    fn active_window_address(&mut self) -> Option<String> {
        query_active_window_info().map(|(addr, _, _)| addr)
    }

    fn sleep_ms(&mut self, ms: u64) {
        std::thread::sleep(Duration::from_millis(ms));
    }
}

/// Best-effort RAII guard that temporarily deactivates fcitx5 during synthetic input and restores
/// the saved IM name only if focus stayed on the same window and IME remained inactive.
pub struct ImeGuard<B: ImeBackend> {
    backend: B,
    was_active: bool,
    saved_im: Option<String>,
    origin_addr: Option<String>,
}

impl<B: ImeBackend> ImeGuard<B> {
    pub fn acquire(mut backend: B) -> Result<Self, String> {
        let state = backend.query_state()?;
        match state {
            ImeState::Unavailable | ImeState::Inactive => Ok(Self {
                backend,
                was_active: false,
                saved_im: None,
                origin_addr: None,
            }),
            ImeState::Invalid => Err("unexpected fcitx5-remote state".into()),
            ImeState::Active => {
                let saved_im = backend.current_im_name();
                let origin_addr = backend.active_window_address();
                // Construct the guard BEFORE deactivate() so Drop always attempts restoration
                // even if deactivate() or subsequent polling returns an error.
                let mut guard = Self {
                    backend,
                    was_active: true,
                    saved_im,
                    origin_addr,
                };
                guard.backend.deactivate()?;
                let mut confirmed_inactive = false;
                for _ in 0..8 {
                    match guard.backend.query_state()? {
                        ImeState::Inactive | ImeState::Unavailable => {
                            confirmed_inactive = true;
                            break;
                        }
                        ImeState::Active => guard.backend.sleep_ms(15),
                        ImeState::Invalid => return Err("unexpected fcitx5-remote state after deactivate".into()),
                    }
                }
                if !confirmed_inactive {
                    return Err("fcitx5 remained active after deactivate".into());
                }
                guard.backend.sleep_ms(20);
                Ok(guard)
            }
        }
    }
}

impl<B: ImeBackend> Drop for ImeGuard<B> {
    fn drop(&mut self) {
        if !self.was_active {
            return;
        }
        // Let the target app finish consuming trailing synthetic keystrokes before re-enabling IME.
        self.backend.sleep_ms(30);
        let same_window = self.origin_addr.is_some() && self.backend.active_window_address() == self.origin_addr;
        let still_inactive = matches!(self.backend.query_state(), Ok(ImeState::Inactive));
        if same_window && still_inactive {
            let _ = self.backend.activate_im(self.saved_im.as_deref());
        }
    }
}

fn input_mutex() -> &'static Mutex<()> {
    static LOCK: OnceLock<Mutex<()>> = OnceLock::new();
    LOCK.get_or_init(|| Mutex::new(()))
}

fn copy_to_wayland_clipboard(text: &str) -> Result<(), String> {
    // Opt-in destructive overwrite (no clipboard restore to avoid Wayland selection races).
    // Let wl-copy self-daemonize; redirect stdout/stderr to null and bound parent exit with a timeout.
    let mut child = Proc::new("wl-copy")
        .args(["--type", "text/plain"])
        .stdin(Stdio::piped())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|e| format!("wl-copy spawn: {e}"))?;
    if let Some(mut stdin) = child.stdin.take() {
        if let Err(e) = stdin.write_all(text.as_bytes()) {
            let _ = child.kill();
            let _ = child.wait();
            return Err(format!("wl-copy write: {e}"));
        }
    }
    let deadline = Instant::now() + Duration::from_secs(2);
    loop {
        match child.try_wait() {
            Ok(Some(status)) => {
                if !status.success() {
                    return Err("wl-copy failed".into());
                }
                return Ok(());
            }
            Ok(None) => {
                if Instant::now() >= deadline {
                    let _ = child.kill();
                    let _ = child.wait();
                    return Err("wl-copy timed out".into());
                }
                std::thread::sleep(Duration::from_millis(5));
            }
            Err(e) => {
                let _ = child.kill();
                let _ = child.wait();
                return Err(format!("wl-copy wait: {e}"));
            }
        }
    }
}

/// Dispatch synthetic text input with input serialization, control-char filtering, IME guard,
/// and opt-in clipboard paste for non-ASCII / safe-GUI multiline text.
/// `can_continue` is checked before destructive side effects (clipboard write) and `run_spawned`
/// spawns + waits for the child while holding the caller's dispatch-ownership check.
pub fn dispatch_text_input<C, F>(
    raw: &str,
    paste_opt_in: bool,
    mut can_continue: C,
    mut run_spawned: F,
) -> Result<(), String>
where
    C: FnMut() -> bool,
    F: FnMut(&mut dyn FnMut() -> Option<Child>) -> bool,
{
    let _serial = input_mutex().lock().unwrap_or_else(|e| e.into_inner());
    if !can_continue() {
        return Err("cancelled before text input".into());
    }
    let win_info = query_active_window_info();
    let (origin_addr, kind) = match win_info {
        Some((addr, cls, icls)) => (Some(addr), classify_window(&cls, &icls)),
        None => (None, WindowKind::Unknown),
    };
    let route = select_text_route(raw, kind, paste_opt_in)?;
    let _ime_guard = ImeGuard::acquire(SystemImeBackend)?;
    if !can_continue() {
        return Err("cancelled after IME guard".into());
    }

    match route {
        TextRoute::WtypeAscii(clean) => {
            if origin_addr.is_some() && query_active_window_info().map(|(a, _, _)| a) != origin_addr {
                return Err("active window changed before wtype".into());
            }
            let mut spawn_fn = || {
                Proc::new("wtype")
                    .arg("--")
                    .arg(&clean)
                    .stdin(Stdio::null())
                    .stdout(Stdio::null())
                    .stderr(Stdio::null())
                    .spawn()
                    .ok()
            };
            if !run_spawned(&mut spawn_fn) {
                return Err("wtype failed or cancelled".into());
            }
            Ok(())
        }
        TextRoute::ClipboardPaste { text, chord } => {
            let Some(ref expected_addr) = origin_addr else {
                return Err("active window address unavailable for paste".into());
            };
            if !can_continue() {
                return Err("cancelled before clipboard copy".into());
            }
            copy_to_wayland_clipboard(&text)?;
            if query_active_window_info().map(|(a, _, _)| a).as_deref() != Some(expected_addr.as_str()) {
                return Err("active window changed before paste".into());
            }
            let mut spawn_fn = || spawn_key_chord(chord);
            if !run_spawned(&mut spawn_fn) {
                return Err("paste chord failed or cancelled".into());
            }
            std::thread::sleep(Duration::from_millis(120));
            Ok(())
        }
    }
}

/// Dispatch a key chord with input serialization, focus check, and IME guard.
pub fn dispatch_key_chord<C, F>(chord: &str, mut can_continue: C, mut run_spawned: F) -> Result<(), String>
where
    C: FnMut() -> bool,
    F: FnMut(&mut dyn FnMut() -> Option<Child>) -> bool,
{
    let _serial = input_mutex().lock().unwrap_or_else(|e| e.into_inner());
    if !can_continue() {
        return Err("cancelled before key chord".into());
    }
    let origin_addr = query_active_window_info().map(|(a, _, _)| a);
    let _ime_guard = ImeGuard::acquire(SystemImeBackend)?;
    if !can_continue() {
        return Err("cancelled after IME guard".into());
    }
    if origin_addr.is_some() && query_active_window_info().map(|(a, _, _)| a) != origin_addr {
        return Err("active window changed before key chord".into());
    }
    let mut spawn_fn = || spawn_key_chord(chord);
    if !run_spawned(&mut spawn_fn) {
        return Err("key chord failed or cancelled".into());
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::cell::RefCell;
    use std::rc::Rc;

    #[test]
    fn sanitize_rejects_empty_control_chars_and_normalizes_crlf() {
        assert!(sanitize_text_input("").is_err());
        assert!(sanitize_text_input("hello\tworld").is_err());
        assert!(sanitize_text_input("hello\x1b[201~rm -rf").is_err());
        assert!(sanitize_text_input("a\0b").is_err());
        assert!(sanitize_text_input("a\rb").is_err());
        assert!(sanitize_text_input("a\u{2028}b").is_err());
        assert!(sanitize_text_input("a\u{2029}b").is_err());
        assert_eq!(sanitize_text_input("a\r\nb").unwrap(), "a\nb");
        assert_eq!(sanitize_text_input("こんにちは").unwrap(), "こんにちは");
    }

    #[test]
    fn classify_window_is_fail_closed_and_checks_initial_class() {
        assert_eq!(classify_window("com.mitchellh.ghostty", ""), WindowKind::Terminal);
        assert_eq!(classify_window("", "Alacritty"), WindowKind::Terminal);
        assert_eq!(classify_window("footclient", ""), WindowKind::Terminal);
        assert_eq!(classify_window("antigravity", "antigravity"), WindowKind::IdeWithTerminal);
        assert_eq!(classify_window("jetbrains-idea", ""), WindowKind::IdeWithTerminal);
        assert_eq!(classify_window("chromium", ""), WindowKind::SafeGui);
        assert_eq!(classify_window("", ""), WindowKind::Unknown);
        assert_eq!(classify_window("custom-tui-app", ""), WindowKind::Unknown);
    }

    #[test]
    fn select_text_route_enforces_opt_in_and_multiline_safety() {
        assert_eq!(
            select_text_route("hello", WindowKind::Terminal, false).unwrap(),
            TextRoute::WtypeAscii("hello".into())
        );
        // Non-ASCII without opt-in fails cleanly instead of falling back to wtype.
        assert!(select_text_route("こんにちは", WindowKind::SafeGui, false).is_err());
        assert_eq!(
            select_text_route("こんにちは", WindowKind::SafeGui, true).unwrap(),
            TextRoute::ClipboardPaste {
                text: "こんにちは".into(),
                chord: "ctrl+v"
            }
        );
        assert_eq!(
            select_text_route("こんにちは", WindowKind::Terminal, true).unwrap(),
            TextRoute::ClipboardPaste {
                text: "こんにちは".into(),
                chord: "ctrl+shift+v"
            }
        );
        // Unknown windows reject clipboard paste fail-closed even when opt-in is enabled.
        assert!(select_text_route("こんにちは", WindowKind::Unknown, true).is_err());
        // Multiline is blocked on Terminal, IDE, and Unknown even when opt-in is enabled.
        assert!(select_text_route("a\nb", WindowKind::Terminal, true).is_err());
        assert!(select_text_route("a\nb", WindowKind::IdeWithTerminal, true).is_err());
        assert!(select_text_route("a\nb", WindowKind::Unknown, true).is_err());
        assert_eq!(
            select_text_route("a\nb", WindowKind::SafeGui, true).unwrap(),
            TextRoute::ClipboardPaste {
                text: "a\nb".into(),
                chord: "ctrl+v"
            }
        );
    }

    struct MockIme {
        states: Vec<Result<ImeState, String>>,
        idx: usize,
        im_name: Option<String>,
        addrs: Vec<Option<String>>,
        addr_idx: usize,
        log: Rc<RefCell<Vec<String>>>,
    }

    impl ImeBackend for MockIme {
        fn query_state(&mut self) -> Result<ImeState, String> {
            let r = self
                .states
                .get(self.idx)
                .cloned()
                .unwrap_or_else(|| self.states.last().cloned().unwrap_or(Ok(ImeState::Inactive)));
            self.idx += 1;
            r
        }
        fn current_im_name(&mut self) -> Option<String> {
            self.log.borrow_mut().push("get_name".into());
            self.im_name.clone()
        }
        fn deactivate(&mut self) -> Result<(), String> {
            self.log.borrow_mut().push("deactivate".into());
            Ok(())
        }
        fn activate_im(&mut self, name: Option<&str>) -> Result<(), String> {
            self.log.borrow_mut().push(format!("activate:{}", name.unwrap_or("")));
            Ok(())
        }
        fn active_window_address(&mut self) -> Option<String> {
            let a = self
                .addrs
                .get(self.addr_idx)
                .cloned()
                .unwrap_or_else(|| self.addrs.last().cloned().unwrap_or(None));
            self.addr_idx += 1;
            a
        }
        fn sleep_ms(&mut self, _ms: u64) {}
    }

    #[test]
    fn ime_guard_deactivates_restores_by_name_and_skips_restore_on_focus_change() {
        // Case 1: Active -> deactivate -> Inactive -> restore saved IM name "skk" on same window.
        let log = Rc::new(RefCell::new(Vec::new()));
        {
            let _g = ImeGuard::acquire(MockIme {
                states: vec![Ok(ImeState::Active), Ok(ImeState::Inactive), Ok(ImeState::Inactive)],
                idx: 0,
                im_name: Some("skk".into()),
                addrs: vec![Some("0x1".into()), Some("0x1".into())],
                addr_idx: 0,
                log: Rc::clone(&log),
            })
            .unwrap();
        }
        assert_eq!(*log.borrow(), vec!["get_name", "deactivate", "activate:skk"]);

        // Case 2: Focus changed before drop -> must NOT restore IME on the new window.
        let log2 = Rc::new(RefCell::new(Vec::new()));
        {
            let _g = ImeGuard::acquire(MockIme {
                states: vec![Ok(ImeState::Active), Ok(ImeState::Inactive), Ok(ImeState::Inactive)],
                idx: 0,
                im_name: Some("skk".into()),
                addrs: vec![Some("0x1".into()), Some("0x2".into())],
                addr_idx: 0,
                log: Rc::clone(&log2),
            })
            .unwrap();
        }
        assert_eq!(*log2.borrow(), vec!["get_name", "deactivate"]);

        // Case 3: Fails after deactivate (e.g. Invalid state during poll) -> Drop restores IM if inactive.
        let log3 = Rc::new(RefCell::new(Vec::new()));
        let err = ImeGuard::acquire(MockIme {
            states: vec![Ok(ImeState::Active), Ok(ImeState::Invalid), Ok(ImeState::Inactive)],
            idx: 0,
            im_name: Some("skk".into()),
            addrs: vec![Some("0x1".into()), Some("0x1".into())],
            addr_idx: 0,
            log: Rc::clone(&log3),
        });
        assert!(err.is_err());
        assert_eq!(*log3.borrow(), vec!["get_name", "deactivate", "activate:skk"]);

        // Case 4: Invalid state -> fail-closed error.
        let err_inv = ImeGuard::acquire(MockIme {
            states: vec![Ok(ImeState::Invalid)],
            idx: 0,
            im_name: None,
            addrs: vec![],
            addr_idx: 0,
            log: Rc::new(RefCell::new(Vec::new())),
        });
        assert!(err_inv.is_err());
    }

    #[test]
    fn instant_commands_use_hyprland_lua_dispatch() {
        assert_eq!(
            instant_dispatch_cmd("fullscreen 1"),
            Some("hl.dsp.window.fullscreen({mode=\"maximized\",action=\"toggle\"})".into())
        );
        assert_eq!(
            instant_dispatch_cmd("togglefloating"),
            Some("hl.dsp.window.float({action=\"toggle\"})".into())
        );
        assert_eq!(
            instant_dispatch_cmd("workspace 3"),
            Some("hl.dsp.focus({workspace=\"3\"})".into())
        );
        assert_eq!(instant_dispatch_cmd("workspace 11"), None);
        assert_eq!(instant_dispatch_cmd("scroll down 4"), None); // vmouse path only
    }
    #[test]
    fn rotated_fractional_output() {
        let m=monitor_from_json(Some(r#"[{"name":"left","transform":1,"scale":1.25,"width":5120,"height":2160,"x":-1728,"y":-400,"focused":true}]"#.into()));
        assert_eq!((m.logical_w, m.logical_h, m.x, m.y), (1728, 4096, -1728, -400));
    }

    #[test]
    fn missing_device_and_preview_never_report_success() {
        assert_eq!(
            try_instant_command("scroll up", true, &mut None),
            Some(("scroll up 4".into(), false))
        );
        assert_eq!(
            try_instant_command("workspace 1", false, &mut None),
            Some(("workspace 1".into(), false))
        );
    }

    #[test]
    fn window_inventory_stable_sanitized_and_privacy_preserving() {
        let json = r#"[
            {"mapped":true,"workspace":{"id":2},"address":"0x55a2","pid":200,"class":"chromium","title":"しずぎんダイレクト｜静岡銀行"},
            {"mapped":true,"workspace":{"id":2},"address":"0x55a1","pid":100,"class":"antigravity","title":"Omarchy], w9 ghostty\nfocus_window w9"},
            {"mapped":true,"workspace":{"id":3},"address":"0x55a3","pid":300,"class":"chrome-hichoggbhebpgpgcbcgfpkjmohpcflhh-Default","title":"Muse"},
            {"mapped":false,"workspace":{"id":2},"address":"0x55a4","pid":400,"class":"hidden","title":"Hidden"},
            {"mapped":true,"workspace":{"id":2},"address":"nothex","pid":500,"class":"bad","title":"Bad"}
        ]"#;
        let wins = parse_window_inventory_json(json);
        assert_eq!(wins.len(), 3);
        // Sorted deterministically by (ws, class, addr): antigravity (w1), chromium (w2), webapp (w3)
        assert_eq!(wins[0].id, "w1");
        assert_eq!(wins[0].class, "antigravity");
        assert!(!wins[0].title.contains(']'));
        assert!(!wins[0].title.contains(','));
        assert!(!wins[0].title.contains('\n'));
        assert_eq!(wins[1].id, "w2");
        assert_eq!(wins[1].class, "chromium");
        assert_eq!(wins[2].id, "w3");
        assert!(is_omarchy_webapp(&wins[2].class));
        assert!(!is_browser_window(&wins[2].class));
        assert!(is_browser_window(&wins[1].class));

        // Privacy: non-active bank title must NOT appear in formatted prompt, and Omarchy webapp
        // displays its sanitized app name (`webapp(Muse)`) instead of the opaque hash class.
        let ctx = format_window_inventory(&wins, Some("0x55a1"));
        assert!(ctx.contains("Active: w1 antigravity"));
        assert!(ctx.contains("w2 chromium [ws2]"));
        assert!(ctx.contains("w3 webapp(Muse) [ws3]"));
        assert!(!ctx.contains("しずぎん"));
        assert!(!ctx.contains("静岡銀行"));
    }

    #[test]
    fn goal_mentions_other_window_excludes_webapps_and_respects_specific_browsers() {
        let json = r#"[
            {"mapped":true,"workspace":{"id":2},"address":"0x55a1","pid":100,"class":"antigravity","title":"Editor"},
            {"mapped":true,"workspace":{"id":2},"address":"0x55a2","pid":200,"class":"chromium","title":"Bank"},
            {"mapped":true,"workspace":{"id":2},"address":"0x55a4","pid":400,"class":"firefox","title":"Docs"},
            {"mapped":true,"workspace":{"id":3},"address":"0x55a3","pid":300,"class":"chrome-hichoggbhebpgpgcbcgfpkjmohpcflhh-Default","title":"Muse"}
        ]"#;
        let wins = parse_window_inventory_json(json);
        // Antigravity active -> mentioning Chrome / ブラウザ targets other window (chromium)
        assert!(goal_mentions_other_window(
            "Chrome のウィンドウにいって、ヨドバシ.com のタブをひらいて",
            &wins,
            Some("0x55a1")
        ));
        assert!(goal_mentions_other_window("ブラウザを開いて", &wins, Some("0x55a1")));
        // Chromium active -> generic "ブラウザ" stays in active window, but specific "Firefox" targets Firefox!
        assert!(!goal_mentions_other_window("ブラウザで新しいタブを開いて", &wins, Some("0x55a2")));
        assert!(goal_mentions_other_window("Firefox に行って", &wins, Some("0x55a2")));
        // Only Omarchy webapp + Antigravity (no real browser) -> "Chrome" must NOT match Muse webapp
        let no_browser: Vec<_> = wins
            .into_iter()
            .filter(|w| w.class != "chromium" && w.class != "firefox")
            .collect();
        assert!(!goal_mentions_other_window("Chrome を開いて", &no_browser, Some("0x55a1")));
        assert!(goal_mentions_other_window("Muse に行って", &no_browser, Some("0x55a1")));
    }

    #[test]
    fn focus_window_uses_hyprland_lua_dispatch() {
        assert_eq!(
            hypr_focus_window_cmd("0x557051b32840"),
            "dispatch hl.dsp.focus({window=\"address:0x557051b32840\"})"
        );
    }
}
