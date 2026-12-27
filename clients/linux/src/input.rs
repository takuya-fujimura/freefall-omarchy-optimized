//! Planned events to Linux input operations, and the background-mode rule.
//!
//! Background mode never touches the pointer or the keyboard: on Linux it
//! acts only through AT-SPI on the bound target's elements (`press #N`,
//! `type #N`, `focus #N`), so coordinate input is refused there. Drive mode
//! posts system input through XTest (X11) or the RemoteDesktop portal
//! (Wayland); both use the operations below.

use freefall_client_core::backend::Input;
use freefall_client_core::lines::Button;
use freefall_client_core::plan::{Held, PlannedEvent};
use freefall_client_core::privacy::TargetBinding;
use freefall_client_core::protocol::Mode;

use crate::keysyms;

#[derive(Debug, Clone, PartialEq)]
pub enum Op {
    /// Absolute pointer position in global points (X11 root pixels).
    Motion {
        x: f64,
        y: f64,
    },
    Button {
        button: Button,
        press: bool,
    },
    /// X button 4 to 7, `count` clicks.
    Scroll {
        x_button: u8,
        count: u32,
    },
    Key {
        keysym: u32,
        press: bool,
    },
    Sleep {
        ms: u64,
    },
}

pub fn ops(events: &[PlannedEvent]) -> Result<Vec<Op>, String> {
    let mut out = Vec::new();
    for e in events {
        match e {
            PlannedEvent::MouseMove { x, y } => out.push(Op::Motion { x: *x, y: *y }),
            PlannedEvent::MouseDown { button } => out.push(Op::Button {
                button: *button,
                press: true,
            }),
            PlannedEvent::MouseUp { button } => out.push(Op::Button {
                button: *button,
                press: false,
            }),
            PlannedEvent::Scroll { dx, dy } => {
                for (b, n) in keysyms::scroll_buttons(*dx, *dy) {
                    out.push(Op::Scroll { x_button: b, count: n });
                }
            }
            PlannedEvent::KeyDown { key } => out.push(Op::Key {
                keysym: keysyms::keysym(key)?,
                press: true,
            }),
            PlannedEvent::KeyUp { key } => out.push(Op::Key {
                keysym: keysyms::keysym(key)?,
                press: false,
            }),
            PlannedEvent::Unicode { text } => {
                for c in text.chars() {
                    let keysym = keysyms::char_keysym(c).ok_or("bad_command: control character in text")?;
                    out.push(Op::Key { keysym, press: true });
                    out.push(Op::Key { keysym, press: false });
                }
            }
            PlannedEvent::Sleep { ms } => out.push(Op::Sleep { ms: *ms }),
        }
    }
    Ok(out)
}

/// Post drive-mode events one at a time and track what the agent holds.
/// An event counts as held only once it went out. If one fails part way
/// through, everything already held is let go (`Held::let_go_events`)
/// before the error is returned, as the `Input` contract asks.
pub fn drive_post(
    held: &mut Held,
    events: &[PlannedEvent],
    mut send: impl FnMut(&PlannedEvent) -> Result<(), String>,
) -> Result<&'static str, String> {
    for event in events {
        if let Err(err) = send(event) {
            let _ = release_with(held, Held::let_go_events, &mut send);
            return Err(err);
        }
        held.apply(event);
    }
    Ok("hid-events")
}

/// Let go of everything in `held` with `events_for` (`Held::release_events`
/// or `Held::let_go_events`) and return the names released. `held` is
/// cleared either way: retrying a release the system refused would only
/// repeat. Every release is tried even after one fails.
pub fn release_with(
    held: &mut Held,
    events_for: fn(&Held) -> Vec<PlannedEvent>,
    mut send: impl FnMut(&PlannedEvent) -> Result<(), String>,
) -> Result<Vec<String>, String> {
    if held.is_empty() {
        return Ok(Vec::new());
    }
    let names = held.names();
    let events = events_for(held);
    held.clear();
    let mut first_err = None;
    for event in &events {
        if let Err(err) = send(event)
            && first_err.is_none()
        {
            first_err = Some(err);
        }
    }
    match first_err {
        Some(err) => Err(err),
        None => Ok(names),
    }
}

/// Modifier keysyms the "user holds a modifier" check looks at: all of them
/// except the ones the agent holds itself, so the agent's own held Shift
/// does not refuse its next batch.
pub fn user_modifiers(held: &Held) -> Vec<u32> {
    let mine: Vec<u32> = held.keys().iter().filter_map(|k| keysyms::keysym(k).ok()).collect();
    keysyms::MODIFIERS.into_iter().filter(|m| !mine.contains(m)).collect()
}

pub const BACKGROUND_REFUSAL: &str = "bad_command: background mode on Linux acts on elements only (press #N, type #N, focus #N); pointer and keys need drive mode";

/// Background and dry-run input: posts nothing. Drive mode gets a real backend.
pub struct ElementsOnly;

impl Input for ElementsOnly {
    fn name(&self) -> &'static str {
        "at-spi"
    }
    fn post(
        &mut self,
        _events: &[PlannedEvent],
        mode: Mode,
        _target: Option<TargetBinding>,
    ) -> Result<&'static str, String> {
        match mode {
            Mode::Background => Err(BACKGROUND_REFUSAL.into()),
            Mode::Drive => Err("bad_command: drive mode was not set up for this session".into()),
            Mode::DryRun | Mode::Guide => Err("bad_command: this mode posts nothing".into()),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn scroll_commands_keep_the_page_direction() {
        // Public #322: `scroll X Y DX DY` is in screenshot pixels, DY > 0
        // down. 120 px (the brain's NOTCH_PX) are one click.
        use freefall_client_core::lines::parse;
        use freefall_client_core::plan::{Mapping, plan};

        let map = Mapping {
            region: [0.0, 0.0, 128.0, 96.0],
            frame: [128, 96],
        };
        let scroll = |s: &str| ops(&plan(&parse(s).unwrap(), &map).unwrap()).unwrap();
        assert_eq!(
            scroll("scroll 64 48 0 360")[1..],
            [Op::Scroll { x_button: 5, count: 3 }]
        );
        assert_eq!(
            scroll("scroll 64 48 80 -120")[1..],
            [
                Op::Scroll { x_button: 4, count: 1 },
                Op::Scroll { x_button: 7, count: 1 },
            ]
        );
        assert_eq!(scroll("scroll 64 48 0 3")[1..], [Op::Scroll { x_button: 5, count: 1 }]);
        assert_eq!(
            scroll("scroll 64 48 -80000 0")[1..],
            [Op::Scroll {
                x_button: 6,
                count: 100
            }]
        );
    }

    #[test]
    fn events_to_ops() {
        let ev = vec![
            PlannedEvent::MouseMove { x: 10.5, y: 20.5 },
            PlannedEvent::MouseDown { button: Button::Left },
            PlannedEvent::MouseUp { button: Button::Left },
            PlannedEvent::Scroll { dx: 0, dy: -6 },
            PlannedEvent::KeyDown { key: "ctrl".into() },
            PlannedEvent::KeyUp { key: "ctrl".into() },
            PlannedEvent::Unicode { text: "é\n".into() },
            PlannedEvent::Sleep { ms: 5 },
        ];
        let o = ops(&ev).unwrap();
        assert_eq!(o[0], Op::Motion { x: 10.5, y: 20.5 });
        assert_eq!(o[3], Op::Scroll { x_button: 5, count: 2 });
        assert_eq!(
            o[4],
            Op::Key {
                keysym: 0xffe3,
                press: true
            }
        );
        assert_eq!(
            &o[6..10],
            &[
                Op::Key {
                    keysym: 0xe9,
                    press: true
                },
                Op::Key {
                    keysym: 0xe9,
                    press: false
                },
                Op::Key {
                    keysym: 0xff0d,
                    press: true
                },
                Op::Key {
                    keysym: 0xff0d,
                    press: false
                },
            ]
        );
        assert!(ops(&[PlannedEvent::KeyDown { key: "hyper".into() }]).is_err());
        assert!(ops(&[PlannedEvent::Unicode { text: "\u{7}".into() }]).is_err());
    }

    /// A `press` line the brain accepted and sent on as the model wrote it is
    /// posted as the key the brain read: no name is refused after the safety
    /// gate has passed it, and a Mac key symbol is never typed as a character.
    #[test]
    fn key_names_the_brain_accepts_are_pressed_as_that_key() {
        use freefall_client_core::lines::parse;
        use freefall_client_core::plan::{Mapping, plan};

        let map = Mapping {
            region: [0.0, 0.0, 100.0, 100.0],
            frame: [100, 100],
        };
        for (name, keysym) in [
            ("pgup", 0xff55),
            ("page_up", 0xff55),
            ("pgdn", 0xff56),
            ("page_down", 0xff56),
            ("del", 0xffff),
            ("bksp", 0xff08),
            ("ret", 0xff0d),
            ("spacebar", 0x20),
            ("arrowleft", 0xff51),
            ("arrowup", 0xff52),
            ("arrowright", 0xff53),
            ("arrowdown", 0xff54),
            ("enter", 0xff0d),
            ("esc", 0xff1b),
            ("command", 0xffeb),
            ("meta", 0xffeb),
            ("super", 0xffeb),
            ("win", 0xffeb),
            ("alt", 0xffe9),
            ("opt", 0xffe9),
            ("ctrl", 0xffe3),
            ("ctl", 0xffe3),
            ("rightctrl", 0xffe4),
            ("rightalt", 0xffea),
            ("rightwin", 0xffec),
            ("minus", 0x2d),
            ("plus", 0x2b),
            ("equal", 0x3d),
            ("equals", 0x3d),
            ("comma", 0x2c),
            ("period", 0x2e),
            ("slash", 0x2f),
            ("backslash", 0x5c),
            ("semicolon", 0x3b),
            ("quote", 0x27),
            ("backtick", 0x60),
            ("grave", 0x60),
            ("⌘", 0xffeb),
            ("⌥", 0xffe9),
            ("⌃", 0xffe3),
            ("⇧", 0xffe1),
            ("↩", 0xff0d),
        ] {
            let events = plan(&parse(&format!("press {name}")).unwrap(), &map).unwrap();
            assert_eq!(
                ops(&events),
                Ok(vec![Op::Key { keysym, press: true }, Op::Key { keysym, press: false }]),
                "press {name}"
            );
        }
        // A name the brain does not accept is still refused, never typed.
        for line in [
            "press nope",
            "press fn",
            "press ctrl+nope",
            "press pgdown",
            "hold hyper",
        ] {
            let events = plan(&parse(line).unwrap(), &map).unwrap();
            assert!(ops(&events).unwrap_err().contains("unsupported Linux key"), "{line}");
        }
    }

    #[test]
    fn background_never_posts_coordinates() {
        let mut i = ElementsOnly;
        let r = i.post(&[PlannedEvent::MouseMove { x: 1.0, y: 1.0 }], Mode::Background, None);
        assert_eq!(r, Err(BACKGROUND_REFUSAL.into()));
        assert!(i.post(&[], Mode::Guide, None).is_err());
    }

    #[test]
    fn drive_post_tracks_what_is_held_and_lets_go_of_it() {
        let mut held = Held::default();
        let events = vec![
            PlannedEvent::MouseMove { x: 10.0, y: 20.0 },
            PlannedEvent::MouseDown { button: Button::Left },
            PlannedEvent::MouseMove { x: 50.0, y: 60.0 },
            PlannedEvent::KeyDown { key: "shift".into() },
        ];
        let mut sent = Vec::new();
        let via = drive_post(&mut held, &events, |e| {
            sent.push(e.clone());
            Ok(())
        })
        .unwrap();
        assert_eq!(via, "hid-events");
        assert_eq!(sent, events);
        assert_eq!(held.names(), vec!["shift", "mouse_left"]);

        // A stop moves the held button back to where it went down first.
        let mut released = Vec::new();
        let names = release_with(&mut held, Held::let_go_events, |e| {
            released.push(e.clone());
            Ok(())
        })
        .unwrap();
        assert_eq!(names, vec!["shift", "mouse_left"]);
        assert!(held.is_empty());
        assert_eq!(
            released,
            vec![
                PlannedEvent::MouseMove { x: 10.0, y: 20.0 },
                PlannedEvent::MouseUp { button: Button::Left },
                PlannedEvent::KeyUp { key: "shift".into() },
            ]
        );
        // Nothing held: nothing sent.
        assert_eq!(
            release_with(&mut held, Held::release_events, |_| panic!("sent")),
            Ok(vec![])
        );
    }

    #[test]
    fn a_failed_event_lets_go_of_what_already_went_down() {
        let mut held = Held::default();
        let events = vec![
            PlannedEvent::MouseMove { x: 10.0, y: 20.0 },
            PlannedEvent::MouseDown { button: Button::Left },
            PlannedEvent::MouseMove { x: 50.0, y: 60.0 },
            PlannedEvent::KeyDown { key: "shift".into() },
        ];
        let mut sent = Vec::new();
        let err = drive_post(&mut held, &events, |e| {
            if matches!(e, PlannedEvent::KeyDown { .. }) {
                return Err("boom".into());
            }
            sent.push(e.clone());
            Ok(())
        })
        .unwrap_err();
        assert_eq!(err, "boom");
        assert!(held.is_empty());
        assert_eq!(
            &sent[3..],
            &[
                PlannedEvent::MouseMove { x: 10.0, y: 20.0 },
                PlannedEvent::MouseUp { button: Button::Left },
            ]
        );
    }

    #[test]
    fn a_release_that_fails_still_tries_the_rest_and_forgets_them() {
        let mut held = Held::default();
        held.apply(&PlannedEvent::KeyDown { key: "ctrl".into() });
        held.apply(&PlannedEvent::KeyDown { key: "shift".into() });
        let mut tried = 0;
        let r = release_with(&mut held, Held::release_events, |_| {
            tried += 1;
            Err("refused".into())
        });
        assert_eq!(r, Err("refused".into()));
        assert_eq!(tried, 2);
        assert!(held.is_empty());
    }

    #[test]
    fn the_modifier_check_skips_only_what_the_agent_holds() {
        let mut held = Held::default();
        assert_eq!(user_modifiers(&held), keysyms::MODIFIERS.to_vec());
        held.apply(&PlannedEvent::KeyDown { key: "shift".into() });
        let shift = keysyms::keysym("shift").unwrap();
        let left = user_modifiers(&held);
        assert!(!left.contains(&shift));
        assert_eq!(left.len(), keysyms::MODIFIERS.len() - 1);
        assert!(left.contains(&keysyms::keysym("ctrl").unwrap()));
    }
}
