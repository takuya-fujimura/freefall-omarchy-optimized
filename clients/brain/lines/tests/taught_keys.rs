//! Key lines the planner prompt teaches parse to the keys they name, as in Python
//! (tests/test_prompt_mail_video_lines.py).

use freefall_lines::commands::{Parsed, parse_line};
use serde_json::json;

#[test]
fn press_cmd_grave_is_cmd_and_the_backtick_key() {
    match parse_line("press cmd+grave", None, None, 0, None, false) {
        Some(Parsed::Command(c)) => {
            assert_eq!(c.verb, "press");
            assert_eq!(c.args.get("keys"), Some(&json!(["cmd", "`"])));
        }
        other => panic!("not a press: {other:?}"),
    }
}
