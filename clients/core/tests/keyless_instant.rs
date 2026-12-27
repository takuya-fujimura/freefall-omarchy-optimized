//! public #2555 and its review: with no model key set, a Windows or Linux run
//! names the missing key before the consent question, and an instant command
//! (which the brain runs without a model) still runs. The real Python brain
//! with a hosted model spec and no key, the fake OS backends, any OS.
//!
//! Runs when FREEFALL_PYTHON points at a Python with the brain installed
//! (`make test-clients` sets it); skipped otherwise.

use std::cell::RefCell;
use std::io::{BufRead, BufReader};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::rc::Rc;

use freefall_client_core::consent;
use freefall_client_core::fakes;
use freefall_client_core::runner::{self, RunHooks};

struct Brain(Child);

impl Drop for Brain {
    fn drop(&mut self) {
        drop(self.0.stdin.take());
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}

/// The real brain with `provider` and no key in its environment.
fn brain(provider: &str, name: &str) -> Option<(Brain, String)> {
    let Ok(python) = std::env::var("FREEFALL_PYTHON") else {
        eprintln!("skipped: set FREEFALL_PYTHON to a Python with the brain installed");
        return None;
    };
    let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("..").join("..");
    let data = root.join(".scratch").join(format!("fake-brain-keyless-{name}"));
    std::fs::create_dir_all(&data).unwrap();
    let mut child = Command::new(python)
        .arg(root.join("clients").join("scripts").join("fake_brain.py"))
        .args(["--provider", provider])
        .arg("--data-dir")
        .arg(&data)
        .current_dir(&root)
        // Its own home: the acting lock (~/.freefall) is per user, and
        // these brains run side by side.
        .env("HOME", &data)
        .env("USERPROFILE", &data)
        .env_remove("OPENAI_API_KEY")
        .env_remove("ANTHROPIC_API_KEY")
        .env_remove("GEMINI_API_KEY")
        .env_remove("OPENROUTER_API_KEY")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::inherit())
        .spawn()
        .expect("start the fake brain");
    let mut line = String::new();
    BufReader::new(child.stdout.take().unwrap())
        .read_line(&mut line)
        .unwrap();
    let port = line
        .trim()
        .strip_prefix("PORT ")
        .unwrap_or_else(|| panic!("fake brain said {line:?}"))
        .to_string();
    Some((Brain(child), format!("ws://127.0.0.1:{port}/v1/session")))
}

/// A real run (consent gate answering Enter) of `text` as `client`: whether
/// it ended ok, and every printed line with "QUESTION" where it asked.
fn run(url: &str, client: &str, name: &str, text: &str) -> (Result<(), String>, Vec<String>) {
    let dir = std::env::temp_dir().join(format!("freefall-keyless-{name}-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    let seen = Rc::new(RefCell::new(Vec::<String>::new()));
    let asked = seen.clone();
    let gate = consent::Gate::new(
        Some(dir.join(consent::FILE)),
        false,
        Box::new(move |_q: &str, _idle: &mut dyn FnMut()| {
            asked.borrow_mut().push("QUESTION".into());
            Some("\n".into())
        }),
    );
    let hooks = RunHooks {
        consent: Some(gate),
        ..RunHooks::fake()
    };
    let args: Vec<String> = ["--brain", url, "--text", text, "--seconds", "20"]
        .iter()
        .map(|s| s.to_string())
        .collect();
    let a = runner::parse_args(&args).unwrap();
    let printed = seen.clone();
    let result = runner::run_with_output(client, &a, fakes::backends(None).0, hooks, |l| {
        printed.borrow_mut().push(l)
    });
    let _ = std::fs::remove_dir_all(&dir);
    let lines = seen.borrow().clone();
    (result, lines)
}

#[test]
fn a_keyless_instant_command_still_runs_on_windows_and_linux_after_the_key_fix() {
    for (client, name) in [("freefall-windows/0.2", "windows"), ("freefall-linux/0.2", "linux")] {
        let Some((_b, url)) = brain("openrouter:test", name) else {
            return;
        };
        let (result, lines) = run(&url, client, name, "scroll down");
        assert_eq!(result, Ok(()), "{client}: {lines:?}");
        let at = |want: &str| lines.iter().position(|l| l.contains(want));
        let fix = at("OPENROUTER_API_KEY").unwrap_or_else(|| panic!("{client}: no key fix: {lines:?}"));
        assert!(
            fix < at("QUESTION").unwrap(),
            "{client}: the fix before the question: {lines:?}"
        );
        assert!(
            lines.iter().any(|l| l.starts_with("c_") && l.contains("ok=true")),
            "{client}: the instant command ran: {lines:?}"
        );
    }
}

#[test]
fn a_keyless_planner_request_still_ends_with_the_brains_key_error() {
    let Some((_b, url)) = brain("openrouter:test", "planner") else {
        return;
    };
    let (result, lines) = run(
        &url,
        "freefall-linux/0.2",
        "planner",
        "write a poem about the sea in Notes",
    );
    let err = result.unwrap_err();
    assert!(err.contains("OPENROUTER_API_KEY"), "{err} {lines:?}");
}
