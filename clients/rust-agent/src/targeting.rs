use crate::{geometry::Rect, os_actions::hypr_ipc};
use std::{
    io::{Read, Write},
    net::TcpStream,
    process::{Command, Stdio},
    time::{Duration, Instant},
};

const OCR_MIN_SCORE: f64 = 0.85;
const OCR_TOTAL_TIMEOUT_MS: u64 = 1500;
const OCR_MAX_RESPONSE_BYTES: usize = 2 * 1024 * 1024;

#[derive(Clone, Debug, PartialEq)]
pub struct OcrBox {
    pub text: String,
    pub x: i32,
    pub y: i32,
    pub w: i32,
    pub h: i32,
    pub score: f64,
}

pub fn enabled(key: &str) -> bool {
    std::env::var(key).as_deref() == Ok("1")
}

pub enum Lookup {
    Vision,
    Ambiguous,
    Exact(i32, i32),
}

impl Lookup {
    pub fn still_at(&self, expected: (i32, i32)) -> bool {
        matches!(self,Self::Exact(x,y) if (*x,*y)==expected)
    }
}

fn select(bounds: Rect, items: &[[i32; 5]]) -> Lookup {
    match items {
        [] => Lookup::Vision,
        [[_, x, y, w, h]] => {
            let rect = Rect {
                x: *x,
                y: *y,
                w: *w,
                h: *h,
            };
            if bounds.intersection(rect) != Some(rect) {
                return Lookup::Vision;
            }
            Lookup::Exact(x + w / 2, y + h / 2)
        }
        _ => Lookup::Ambiguous,
    }
}

fn request(goal: &str) -> Option<(&'static str, &str)> {
    if goal.contains(['\n', '\r']) {
        return None;
    }
    let goal = goal.trim();
    let (kind, label) = if let Some(label) = goal
        .strip_prefix("click ")
        .or_else(|| goal.strip_prefix("Click "))
        .or_else(|| goal.strip_suffix("をクリック"))
    {
        ("action", label)
    } else {
        let field = goal
            .strip_prefix("Focus ")
            .or_else(|| goal.strip_prefix("focus "))
            .or_else(|| goal.strip_suffix("にフォーカス"))?;
        let field = field.strip_prefix("the ").unwrap_or(field);
        (
            "field",
            field
                .strip_suffix(" field")
                .or_else(|| field.strip_suffix("欄"))
                .unwrap_or(field),
        )
    };
    let label = label.trim();
    (!label.is_empty()).then_some((kind, label))
}

pub fn lookup(bounds: Rect, goal: &str) -> Lookup {
    if !enabled("FREEFALL_ACCESSIBILITY") {
        return Lookup::Vision;
    }
    let Some((kind, label)) = request(goal) else {
        return Lookup::Vision;
    };
    let query = || -> Option<Lookup> {
        let v: serde_json::Value = serde_json::from_str(&hypr_ipc("j/activewindow")?).ok()?;
        let pid = v["pid"].as_u64()?;
        let mut child = Command::new("timeout")
            .args([
                "-k",
                "0.1",
                "0.35",
                "python3",
                "-I",
                "-c",
                include_str!("../../linux-companion/accessibility.py"),
                &pid.to_string(),
                kind,
            ])
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .ok()?;
        let sent = child.stdin.take()?.write_all(label.trim().as_bytes());
        let out = child.wait_with_output().ok()?;
        if !out.status.success() || sent.is_err() {
            return None;
        }
        let items: Vec<[i32; 5]> = serde_json::from_slice(&out.stdout).ok()?;
        Some(select(bounds, &items))
    };
    query().unwrap_or(Lookup::Vision)
}

/// Strictly validate an opt-in loopback OCR URL (`http://127.0.0.1:<port>` or `http://localhost:<port>`).
/// Rejects userinfo (`@`), spoofed hosts (`127.0.0.1.evil.com`), non-loopback hosts, and non-http schemes.
/// Always resolves `localhost` directly to `127.0.0.1` without DNS lookup.
pub fn parse_loopback_ocr_url(raw: &str) -> Option<(String, u16)> {
    let rest = raw.trim().strip_prefix("http://")?;
    if rest.contains('@') || rest.contains('?') || rest.contains('#') {
        return None;
    }
    let authority = rest.strip_suffix('/').unwrap_or(rest);
    if authority.contains('/') {
        return None;
    }
    let (host, port_s) = authority.rsplit_once(':')?;
    if host != "127.0.0.1" && host != "localhost" {
        return None;
    }
    let port: u16 = port_s.parse().ok()?;
    if port == 0 {
        return None;
    }
    Some(("127.0.0.1".into(), port))
}

fn normalize_ocr_label(raw: &str) -> String {
    let trimmed = raw
        .trim()
        .trim_matches(|c| matches!(c, '"' | '\'' | '`' | '「' | '」' | '『' | '』'));
    trimmed
        .chars()
        .filter(|c| !c.is_whitespace())
        .flat_map(|c| c.to_lowercase())
        .collect()
}

fn strip_leading_ui_icon(s: &str) -> &str {
    const UI_ICONS: &[char] = &[
        '+', '•', '·', '›', '»', '▸', '▶', '✓', '✔', '★', '☆', '○', '●', '◎', '◇', '◆', '□', '■', '✕', '×',
    ];
    s.trim_start_matches(|c: char| UI_ICONS.contains(&c))
}

/// Match OCR boxes against `label`.
/// Uniqueness is counted across the union of exact and leading-UI-icon matches (including low-score
/// candidates) so neither a low-score duplicate nor a decorated duplicate (`Save` vs `+ Save`) can
/// fabricate a unique match. Only a single match with `score >= min_score` returns `Lookup::Exact`.
pub fn match_ocr_boxes(
    boxes: &[OcrBox],
    img_w: usize,
    img_h: usize,
    bounds: Rect,
    label: &str,
    min_score: f64,
) -> Lookup {
    if img_w == 0 || img_h == 0 {
        return Lookup::Vision;
    }
    let want = normalize_ocr_label(label);
    if want.is_empty() {
        return Lookup::Vision;
    }
    let matched: Vec<&OcrBox> = boxes
        .iter()
        .filter(|b| {
            b.score.is_finite()
                && (0.0..=1.0).contains(&b.score)
                && b.x >= 0
                && b.y >= 0
                && b.w > 0
                && b.h > 0
                && (b.x as usize).saturating_add(b.w as usize) <= img_w
                && (b.y as usize).saturating_add(b.h as usize) <= img_h
        })
        .filter(|b| {
            let norm = normalize_ocr_label(&b.text);
            if norm == want {
                return true;
            }
            let stripped = strip_leading_ui_icon(&norm);
            !stripped.is_empty() && stripped == want
        })
        .collect();

    if matched.len() != 1 {
        return Lookup::Vision;
    }
    let hit = matched[0];
    if hit.score < min_score {
        return Lookup::Vision;
    }
    let cx = hit.x + hit.w / 2;
    let cy = hit.y + hit.h / 2;
    match bounds.point(cx, cy, img_w, img_h) {
        Some((lx, ly)) => Lookup::Exact(lx, ly),
        None => Lookup::Vision,
    }
}

fn post_ocr_loopback(host: &str, port: u16, jpeg: &[u8], timeout: Duration) -> Option<serde_json::Value> {
    let deadline = Instant::now() + timeout;
    let addr = format!("{host}:{port}");
    let sock_addr: std::net::SocketAddr = addr.parse().ok()?;
    let mut stream = TcpStream::connect_timeout(&sock_addr, timeout.min(Duration::from_millis(200))).ok()?;
    stream.set_nodelay(true).ok();

    let remaining = deadline.saturating_duration_since(Instant::now());
    if remaining.is_zero() {
        return None;
    }
    stream.set_write_timeout(Some(remaining)).ok();
    let header = format!(
        "POST /ocr HTTP/1.1\r\nHost: {addr}\r\nContent-Type: image/jpeg\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
        jpeg.len()
    );
    stream.write_all(header.as_bytes()).ok()?;
    stream.write_all(jpeg).ok()?;

    let mut raw = Vec::with_capacity(8192);
    let mut buf = [0u8; 4096];
    loop {
        let rem = deadline.saturating_duration_since(Instant::now());
        if rem.is_zero() {
            return None;
        }
        stream.set_read_timeout(Some(rem)).ok();
        match stream.read(&mut buf) {
            Ok(0) => break,
            Ok(n) => {
                if raw.len().saturating_add(n) > OCR_MAX_RESPONSE_BYTES {
                    return None;
                }
                raw.extend_from_slice(&buf[..n]);
            }
            Err(_) => return None,
        }
    }
    let split = raw.windows(4).position(|w| w == b"\r\n\r\n")?;
    let head = std::str::from_utf8(&raw[..split]).ok()?;
    if !head.lines().next().unwrap_or("").contains(" 200 ") {
        return None;
    }
    serde_json::from_slice(&raw[split + 4..]).ok()
}

/// Optional local CUDA OCR exact-label lookup for `action` clicks only (`field` is excluded in v1).
/// Any network, timeout, ambiguity, or validation failure falls back silently to `Lookup::Vision`.
pub fn lookup_ocr(bounds: Rect, goal: &str, ocr_url: &str) -> Lookup {
    let Some(("action", label)) = request(goal) else {
        return Lookup::Vision;
    };
    let Some((host, port)) = parse_loopback_ocr_url(ocr_url) else {
        return Lookup::Vision;
    };
    let out = match Command::new("grim")
        .args(["-g", &bounds.spec(), "-t", "jpeg", "-q", "85", "-"])
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .output()
    {
        Ok(o) if o.status.success() && !o.stdout.is_empty() => o.stdout,
        _ => return Lookup::Vision,
    };
    let Some(v) = post_ocr_loopback(&host, port, &out, Duration::from_millis(OCR_TOTAL_TIMEOUT_MS)) else {
        return Lookup::Vision;
    };
    let img_w = v["img_w"].as_u64().unwrap_or(0) as usize;
    let img_h = v["img_h"].as_u64().unwrap_or(0) as usize;
    let Some(arr) = v["boxes"].as_array() else {
        return Lookup::Vision;
    };
    let boxes: Vec<OcrBox> = arr
        .iter()
        .filter_map(|b| {
            Some(OcrBox {
                text: b["text"].as_str()?.to_string(),
                x: i32::try_from(b["x"].as_i64()?).ok()?,
                y: i32::try_from(b["y"].as_i64()?).ok()?,
                w: i32::try_from(b["w"].as_i64()?).ok()?,
                h: i32::try_from(b["h"].as_i64()?).ok()?,
                score: b["score"].as_f64()?,
            })
        })
        .collect();
    match_ocr_boxes(&boxes, img_w, img_h, bounds, label, OCR_MIN_SCORE)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn requests_are_single_step_and_role_scoped() {
        for goal in ["Focus Note", "Note欄にフォーカス"] {
            assert_eq!(request(goal), Some(("field", "Note")));
        }
        assert_eq!(
            request("Focus the library search field"),
            Some(("field", "library search"))
        );
        assert_eq!(request("検索欄にフォーカス"), Some(("field", "検索")));
        assert_eq!(request("Click Note"), Some(("action", "Note")));
        assert_eq!(request("Search and pin Birch"), None);
        assert_eq!(request("Focus A\nClick Save"), None);
    }
    #[test]
    fn exact_ambiguous_and_out_of_scope() {
        let r = Rect {
            x: -100,
            y: 0,
            w: 200,
            h: 200,
        };
        let item = [43, -50, 50, 20, 20];
        assert!(select(r, &[item]).still_at((-40, 60)));
        assert!(!select(r, &[item]).still_at((-41, 60)));
        assert!(!select(r, &[item, item]).still_at((-40, 60)));
        assert!(!select(r, &[]).still_at((-40, 60)));
        assert!(matches!(select(r, &[item, item]), Lookup::Ambiguous));
        assert!(matches!(select(r, &[[43, 95, 10, 10, 10]]), Lookup::Vision));
        assert!(matches!(select(r, &[]), Lookup::Vision));
    }

    #[test]
    fn loopback_ocr_url_rejects_spoofed_and_non_loopback_urls() {
        assert_eq!(parse_loopback_ocr_url("http://127.0.0.1:8781"), Some(("127.0.0.1".into(), 8781)));
        assert_eq!(parse_loopback_ocr_url("http://localhost:8781/"), Some(("127.0.0.1".into(), 8781)));
        assert_eq!(parse_loopback_ocr_url("http://127.0.0.1.evil.com:8781"), None);
        assert_eq!(parse_loopback_ocr_url("http://127.0.0.1:8781@evil.com"), None);
        assert_eq!(parse_loopback_ocr_url("http://0.0.0.0:8781"), None);
        assert_eq!(parse_loopback_ocr_url("http://192.168.1.10:8781"), None);
        assert_eq!(parse_loopback_ocr_url("https://127.0.0.1:8781"), None);
        assert_eq!(parse_loopback_ocr_url("http://127.0.0.1:0"), None);
        assert_eq!(parse_loopback_ocr_url(""), None);
    }

    #[test]
    fn ocr_matching_counts_low_score_duplicates_handles_leading_symbols_and_scales_coords() {
        // 5K2K @ 1.25x window: logical 1410x1665 at (-200, 50), physical image 1762x2081.
        let win = Rect { x: -200, y: 50, w: 1410, h: 1665 };
        let b = |text: &str, x, y, w, h, score| OcrBox {
            text: text.into(),
            x,
            y,
            w,
            h,
            score,
        };
        // Unique high-score match projects accurately into negative-origin logical space (±1px).
        // cx = 800 + 81 = 881 -> -200 + round(881 * 1410 / 1762) = -200 + 705 = 505
        // cy = 1000 + 40 = 1040 -> 50 + round(1040 * 1665 / 2081) = 50 + 832 = 882
        let hit = match_ocr_boxes(&[b("Terminal", 800, 1000, 162, 81, 0.95)], 1762, 2081, win, "\"Terminal\"", 0.85);
        assert!(matches!(hit, Lookup::Exact(lx, ly) if (lx - 505).abs() <= 1 && (ly - 882).abs() <= 1));

        // Low-score duplicate and decorated duplicate ("Save" + "+ Save") MUST be ambiguous -> Vision.
        let dup = match_ocr_boxes(
            &[b("Save", 100, 100, 60, 20, 0.96), b("Save", 300, 300, 60, 20, 0.40)],
            1762,
            2081,
            win,
            "Save",
            0.85,
        );
        assert!(matches!(dup, Lookup::Vision));
        let dec_dup = match_ocr_boxes(
            &[b("Save", 100, 100, 60, 20, 0.96), b("+ Save", 300, 300, 80, 20, 0.95)],
            1762,
            2081,
            win,
            "Save",
            0.85,
        );
        assert!(matches!(dec_dup, Lookup::Vision));

        // Leading UI icon "+ NewConversation" matches "New Conversation"; ".env" / "-5" / "C++" do NOT falsely match.
        let sym = match_ocr_boxes(
            &[b("+ NewConversation", 100, 100, 200, 30, 0.92)],
            1762,
            2081,
            win,
            "New Conversation",
            0.85,
        );
        assert!(matches!(sym, Lookup::Exact(_, _)));
        assert!(matches!(match_ocr_boxes(&[b("C++", 100, 100, 40, 20, 0.98)], 1762, 2081, win, "C", 0.85), Lookup::Vision));
        assert!(matches!(match_ocr_boxes(&[b(".env", 100, 100, 40, 20, 0.98)], 1762, 2081, win, "env", 0.85), Lookup::Vision));
        assert!(matches!(match_ocr_boxes(&[b("-5", 100, 100, 40, 20, 0.98)], 1762, 2081, win, "5", 0.85), Lookup::Vision));

        // Out-of-bounds or NaN box is ignored safely.
        let bad = match_ocr_boxes(
            &[b("Files", 1700, 100, 100, 20, 0.99), b("Files", 100, 100, 50, 20, f64::NAN)],
            1762,
            2081,
            win,
            "Files",
            0.85,
        );
        assert!(matches!(bad, Lookup::Vision));

        // Field goals are excluded from v1 OCR lookup.
        assert!(matches!(lookup_ocr(win, "Focus Search", "http://127.0.0.1:8781"), Lookup::Vision));
    }
}
