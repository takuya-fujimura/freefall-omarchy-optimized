//! Resolution-independent monitor discovery, instant OS-native fast-path commands (< 5ms,
//! zero LLM roundtrip), and lightweight compositor window context (Linux counterpart to macOS AX.swift).

use crate::uinput::VirtualMouse;
use std::io::{Read, Write};
use std::os::unix::net::UnixStream;
use std::process::{Command as Proc, Stdio};
use std::time::Duration;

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

#[cfg(test)]
mod tests {
    use super::*;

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
}
