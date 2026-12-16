use crate::{geometry::Rect, os_actions::hypr_ipc};
use std::{
    io::Write,
    process::{Command, Stdio},
};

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
}
