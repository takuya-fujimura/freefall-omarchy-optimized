//! A brain on another machine computes `screen_local` for its own computer.
//! With its Ollama on its own loopback it reports true, yet every frame goes
//! to that machine: the client never prints the local line for it, and names
//! its host, in the printed line and in the consent question.

use std::cell::RefCell;
use std::rc::Rc;

use freefall_client_core::consent;
use freefall_client_core::disclosure;
use freefall_client_core::protocol::SessionCreated;

const REMOTE_BRAIN: &str = "ws://gpu-box.lan:8765/v1/session";

fn created() -> SessionCreated {
    serde_json::from_str(
        r#"{"session":"s","brain":"freefall/0.4","provider":"ollama:qwen2.5vl:7b","decider":"local",
        "stt":"off","voice_local":false,"screen_local":true}"#,
    )
    .unwrap()
}

fn none(_: &str) -> Option<String> {
    None
}

#[test]
fn a_remote_brain_that_says_screen_local_is_named_not_local() {
    let line = disclosure::line_for(&created(), &none, REMOTE_BRAIN);
    assert!(!line.contains("stay on this computer"), "labelled local: {line}");
    assert!(line.contains("gpu-box.lan"), "host not named: {line}");
    let to = disclosure::recipients_for(&created(), &none, REMOTE_BRAIN);
    assert!(to.iter().any(|r| r.contains("gpu-box.lan")), "{to:?}");
}

#[test]
fn a_local_yes_is_asked_again_for_a_remote_brain() {
    let dir = std::env::temp_dir().join(format!("freefall-remote-brain-{}", std::process::id()));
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
    let asked = Rc::new(RefCell::new(0));
    let here = disclosure::recipients_for(&created(), &none, "ws://127.0.0.1:8765/v1/session");
    assert!(here.is_empty());
    gate(Some("\n"), asked.clone())
        .check(&here, &mut |_| {}, &mut || {})
        .unwrap();
    let asked = Rc::new(RefCell::new(0));
    let remote = disclosure::recipients_for(&created(), &none, REMOTE_BRAIN);
    let result = gate(None, asked.clone()).check(&remote, &mut |_| {}, &mut || {});
    assert_eq!(*asked.borrow(), 1, "the earlier local yes was reused");
    assert!(result.is_err());
    let _ = std::fs::remove_dir_all(&dir);
}
