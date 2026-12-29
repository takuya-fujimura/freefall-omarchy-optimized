//! A screen that goes to a remote host is never labelled "this computer".
//!
//! Each case is the `session.created` a brain sends, as JSON, so the same file
//! also runs against clients that do not read `screen_local` yet: there, the
//! four remote cases print "stay on this computer" and fail.

use std::cell::RefCell;
use std::rc::Rc;

use freefall_client_core::consent;
use freefall_client_core::disclosure;
use freefall_client_core::protocol::SessionCreated;

const LOCAL: &str = "hosted services: none";

fn created(provider: &str, decider: &str, screen_local: &str) -> SessionCreated {
    let text = format!(
        r#"{{"session":"s","brain":"freefall/0.4","provider":"{provider}","decider":"{decider}",
        "stt":"off","voice_local":false{screen_local}}}"#
    );
    serde_json::from_str(&text).unwrap()
}

/// What this shell knows of the brain's server addresses: nothing (the brain
/// read them from its own environment or config file).
fn none(_: &str) -> Option<String> {
    None
}

fn assert_not_local(c: &SessionCreated, base_url: &dyn Fn(&str) -> Option<String>) {
    let line = disclosure::line(c, base_url);
    assert!(!line.starts_with(LOCAL), "labelled local: {line}");
    assert!(!disclosure::recipients(c, base_url).is_empty(), "{line}");
}

/// FREEFALL_OLLAMA_BASE_URL=https://ollama.example.com in the brain's own
/// shell only: it reports screen_local false.
#[test]
fn a_remote_https_ollama_url_only_the_brain_has() {
    assert_not_local(
        &created("ollama:qwen2.5vl:7b", "local", r#","screen_local":false"#),
        &none,
    );
}

/// base_urls.vllm = "https://gpu.example.com/v1" in the brain's config file,
/// for the safety check.
#[test]
fn a_remote_base_urls_entry_for_the_safety_check() {
    assert_not_local(
        &created(
            "ollama:qwen2.5vl:7b",
            "structured:vllm:qwen",
            r#","screen_local":false"#,
        ),
        &none,
    );
}

/// Ollama on this computer, a cloud model: Ollama's servers get the frames.
#[test]
fn an_ollama_cloud_tag_on_a_loopback_server() {
    let lo = |_: &str| Some("http://127.0.0.1:11434".to_string());
    for spec in ["ollama:gemma4:cloud", "ollama:qwen3-vl:235b-cloud"] {
        assert_not_local(&created(spec, "local", r#","screen_local":true"#), &lo);
    }
}

/// An older brain says nothing; a broken one sends something that is not a
/// boolean. Neither is a yes.
#[test]
fn a_missing_or_garbled_screen_local() {
    for extra in [
        "",
        r#","screen_local":"true""#,
        r#","screen_local":1"#,
        r#","screen_local":null"#,
    ] {
        assert_not_local(&created("ollama:qwen2.5vl:7b", "local", extra), &none);
    }
}

#[test]
fn a_real_local_ollama_still_stays_on_this_computer() {
    let lo = |_: &str| Some("http://127.0.0.1:11434".to_string());
    let c = created("ollama:qwen2.5vl:7b", "local", r#","screen_local":true"#);
    for base in [&none as &dyn Fn(&str) -> Option<String>, &lo] {
        assert!(disclosure::line(&c, base).starts_with(LOCAL));
        assert!(disclosure::recipients(&c, base).is_empty());
    }
}

/// A yes given while everything stayed on this computer does not cover a run
/// whose screen goes to a remote host: the gate asks again.
#[test]
fn a_local_yes_is_asked_again_for_a_remote_destination() {
    let dir = std::env::temp_dir().join(format!("freefall-screen-destination-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    let path = dir.join(consent::FILE);
    let gate = |answer: Option<&'static str>, asked: Rc<RefCell<usize>>| {
        consent::Gate::new(
            Some(path.clone()),
            false,
            Box::new(move |_q: &str, _idle: &mut dyn FnMut()| {
                *asked.borrow_mut() += 1;
                answer.map(String::from)
            }),
        )
    };
    let local = created("ollama:qwen2.5vl:7b", "local", r#","screen_local":true"#);
    let asked = Rc::new(RefCell::new(0));
    gate(Some("\n"), asked.clone())
        .check(&disclosure::recipients(&local, &none), &mut |_| {}, &mut || {})
        .unwrap();
    assert_eq!(*asked.borrow(), 1);
    let remote = created("ollama:qwen2.5vl:7b", "local", r#","screen_local":false"#);
    let asked = Rc::new(RefCell::new(0));
    let result = gate(None, asked.clone()).check(&disclosure::recipients(&remote, &none), &mut |_| {}, &mut || {});
    assert_eq!(*asked.borrow(), 1, "the earlier local yes was reused");
    assert!(result.is_err(), "no answer: no frame");
    let _ = std::fs::remove_dir_all(&dir);
}
