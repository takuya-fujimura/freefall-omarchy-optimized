//! A say line whose quoted text is followed by more words says only the quoted
//! part, as in Python (tests/test_say_quoted_only.py).

use freefall_lines::commands::{Parsed, parse_line};
use serde_json::json;

fn said(line: &str) -> serde_json::Value {
    match parse_line(line, None, None, 0, None, false) {
        Some(Parsed::Command(c)) => {
            assert_eq!(c.verb, "say");
            c.args.get("text").cloned().unwrap()
        }
        other => panic!("not a say: {other:?}"),
    }
}

#[test]
fn words_after_the_closing_quote_are_not_said() {
    let line = "say \"The video is playing; shall I pause it?\" - no. The task is satisfied: it is playing. Done.";
    assert_eq!(said(line), json!("The video is playing; shall I pause it?"));
    assert_eq!(said("say \"hi\" | more"), json!("hi"));
}

#[test]
fn other_say_lines_read_as_before() {
    assert_eq!(said("say \"ok\""), json!("ok"));
    assert_eq!(said("say 'Don't worry'"), json!("Don't worry"));
    assert_eq!(said("say \"a\" and \"b\""), json!("a\" and \"b"));
    assert_eq!(said("say Hello there"), json!("Hello there"));
}
