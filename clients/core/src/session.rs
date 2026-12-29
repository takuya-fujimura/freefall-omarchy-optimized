//! One client session with the brain: send frames and element tables, run the
//! brain's commands through the mode gate, answer confirmations and queries.
//!
//! Defaults are the safe ones: dry-run mode (plan, post nothing), full-screen
//! capture unless the user picks Private mode, confirmations denied by a
//! client without UI, Esc twice stops everything.

use std::collections::VecDeque;
use std::time::{Duration, Instant};

use serde::Serialize;
use serde_json::{Value, json};

use crate::backend::{AxAction, Backends, TypedCheck};
use crate::lines::{self, Line};
use crate::media::{self, MediaKind};
use crate::owner;
use crate::plan::{self, Mapping};
use crate::privacy::{self, AxNode, CaptureScope, FrameGuard, TargetBinding};
use crate::protocol::brain::AxFocus;
use crate::protocol::*;
use crate::safety::{self, ConfirmPolicy, Decision, InputArbiter, UserEvent};
use crate::transport::{Incoming, Transport, deadline_after};
use crate::typed::without_typed_text;

#[derive(Debug, Clone)]
pub struct ClientConfig {
    /// `client` in session.create, e.g. "freefall-windows/0.2".
    pub client_name: String,
    pub mode: Mode,
    pub scope: CaptureScope,
    pub drive_consent: bool,
    pub confirm: ConfirmPolicy,
    /// `platform` in session.create (macos, windows, linux): the brain plans
    /// ctrl shortcuts on Windows and Linux. From the client name by default.
    pub platform: Option<String>,
    /// The token the launcher started the brain with. Set: `start` sends
    /// the owner proof and fails unless the brain proves the same token, so
    /// nothing is captured for a program that only holds the port.
    pub owner_token: Option<String>,
    /// Black out password manager windows in every frame (on by default;
    /// `--show-password-managers` turns it off).
    pub hide_password_managers: bool,
}

impl ClientConfig {
    pub fn new(client_name: &str) -> Self {
        ClientConfig {
            client_name: client_name.to_string(),
            mode: Mode::DryRun,
            scope: CaptureScope::FullScreen { display: 1 },
            drive_consent: false,
            confirm: ConfirmPolicy::Deny,
            platform: platform_of(client_name).map(str::to_string),
            owner_token: None,
            hide_password_managers: true,
        }
    }
}

/// `start` with an owner token, when the brain did not prove it holds it.
pub const NOT_OURS: &str = "brain not verified: the program at the brain's address did not prove it is the brain \
     this launch started, so nothing was sent. Another program may hold the port; close Freefall and start it again";

/// The brain's close reason when it serves only the app that started it
/// (in the brain's server/__init__.py).
const OWNER_ONLY_REASON: &str = "serves only the app that started it";

/// Said instead of a bare close when another Freefall's brain holds the port.
pub const ANOTHER_FREEFALL: &str = "another Freefall is running, and its brain serves only the Freefall that started it, \
     so this run sent nothing. Close that Freefall first (on Windows, the \"Freefall brain\" window on the taskbar), \
     then start Freefall again";

fn closed(reason: Option<String>) -> String {
    match reason {
        Some(r) => format!("brain closed the session: {r}"),
        None => "brain closed the session".into(),
    }
}

/// A session refused because another Freefall started the brain gets the
/// plain words; any other error stays as it is.
fn another_freefall(error: String) -> String {
    if error.contains(OWNER_ONLY_REASON) {
        ANOTHER_FREEFALL.into()
    } else {
        error
    }
}

/// Drains the user's input since the last call (the OS monitor).
pub type UserMonitor = Box<dyn FnMut() -> Vec<UserEvent>>;

/// Names the planner and users give the apps the real set shares, by the
/// process name a session binds (`--private`): the planner writes
/// `open "Calculator"` for the `CalculatorApp` it sees. Only decides whether
/// an `open` names the app already shared; it never widens what is shared.
const APP_NAMES: [(&str, &[&str]); 7] = [
    ("calculatorapp", &["calculator", "calc", "calculatrice"]),
    (
        "systemsettings",
        &["settings", "windows settings", "paramètres", "parametres"],
    ),
    (
        "explorer",
        &[
            "file explorer",
            "windows explorer",
            "explorateur de fichiers",
            "explorateur",
        ],
    ),
    ("notepad", &["bloc-notes", "bloc notes"]),
    ("gnome-calculator", &["calculator"]),
    ("gnome-text-editor", &["text editor"]),
    ("nautilus", &["files"]),
];

/// Whether `open "name"` names the app bound as `target`.
fn names_app(name: &str, target: &str) -> bool {
    let norm = |s: &str| {
        // `--private C:\Windows\System32\notepad.exe` is the app `notepad`.
        let s = s.trim().rsplit(['\\', '/']).next().unwrap_or_default().to_lowercase();
        let s = s.strip_suffix(".exe").unwrap_or(&s).to_string();
        s.strip_prefix("the ").unwrap_or(&s).trim().to_string()
    };
    let (name, target) = (norm(name), norm(target));
    name == target
        || APP_NAMES
            .iter()
            .any(|(process, names)| *process == target && names.contains(&name.as_str()))
}

/// A key name as the planner reads it: Return or Space, under any alias.
fn submit_key(key: &str) -> Option<&'static str> {
    match key {
        "return" | "enter" | "ret" | "↩" => Some("return"),
        "space" | "spacebar" => Some("space"),
        _ => None,
    }
}

/// Lines whose keys go into the focused field: typing, Return with any
/// modifiers (Ctrl+Return can submit a form), Space with Shift at most
/// (Ctrl+Space and Win+Space are shortcuts), pressed or held.
fn into_focused_field(line: &Line) -> bool {
    match line {
        Line::Type { .. } => true,
        Line::Press { keys } => {
            keys.iter().any(|k| submit_key(k) == Some("return"))
                || (keys.iter().any(|k| submit_key(k) == Some("space"))
                    && keys.iter().all(|k| submit_key(k) == Some("space") || k == "shift"))
        }
        Line::Hold { key } => submit_key(key).is_some(),
        _ => false,
    }
}

/// Typed text that leaves the field (Tab, backtab, Escape or another control
/// character but a line break) and then types or presses more.
fn leaves_field_then_types(line: &Line) -> bool {
    let Line::Type { text } = line else {
        return false;
    };
    let breaks = ['\n', '\r'];
    match text
        .char_indices()
        .find(|(_, ch)| ch.is_control() && !breaks.contains(ch))
    {
        Some((i, ch)) => text[i + ch.len_utf8()..]
            .chars()
            .any(|c| breaks.contains(&c) || !c.is_control()),
        None => false,
    }
}

const KEEP_FRAMES: usize = 16;
const KEEP_TABLES: usize = 8;
/// How long after a command a focus read is sent again: the brain counts a
/// `client.state` focus only once it arrives 1.2 s after a line that may
/// have moved focus (`FOCUS_REPORT_LAG_S` in server/dispatch.py), plus room
/// for the result to reach it.
pub const FOCUS_SETTLE: Duration = Duration::from_millis(1500);

const POINTER_REFUSAL_HINT: &str =
    "Background pointer input refused. Check that the requested point is inside the target window and unobstructed.";
const KEYBOARD_REFUSAL_HINT: &str = "Background keyboard/text input refused. Check that the target window is still open and the intended field is selected.";

struct InputRefusal {
    cmd_id: String,
    hint: &'static str,
}

/// A posted line's `observed` with its typed-text read-back (public #3454):
/// `verified: true` when a fresh read showed the text, `verified: false` and
/// `unverified: <reason>` when the text went out but nothing showed that it
/// arrived. Absent when the line typed nothing the backend reads back.
fn typed_observed(mut observed: Value, check: Option<TypedCheck>) -> Value {
    match check {
        Some(TypedCheck::Verified) => observed["verified"] = json!(true),
        Some(TypedCheck::Unverified(why)) => {
            observed["verified"] = json!(false);
            observed["unverified"] = json!(why);
        }
        None => {}
    }
    observed
}

/// Only attribute refusals when the plan identifies exactly one input family.
fn refusal_hint(events: &[plan::PlannedEvent]) -> Option<&'static str> {
    let (mut pointer, mut keys) = (false, false);
    for e in events {
        match e {
            plan::PlannedEvent::MouseMove { .. }
            | plan::PlannedEvent::MouseDown { .. }
            | plan::PlannedEvent::MouseUp { .. }
            | plan::PlannedEvent::Scroll { .. } => pointer = true,
            plan::PlannedEvent::KeyDown { .. }
            | plan::PlannedEvent::KeyUp { .. }
            | plan::PlannedEvent::Unicode { .. } => keys = true,
            plan::PlannedEvent::Sleep { .. } => {}
        }
    }
    match (pointer, keys) {
        (true, false) => Some(POINTER_REFUSAL_HINT),
        (false, true) => Some(KEYBOARD_REFUSAL_HINT),
        _ => None,
    }
}

pub struct Client<T: Transport> {
    pub cfg: ClientConfig,
    t: T,
    b: Backends,
    started: Instant,
    ids: u64,
    pub session: Option<String>,
    seq: u32,
    frames: VecDeque<(u32, Mapping)>,
    /// Only ax.query needs the mask, and it always uses the newest frame.
    last_keep: Option<Vec<[f64; 4]>>,
    guard: FrameGuard,
    tables: VecDeque<(String, Vec<AxElement>)>,
    /// The last table sent, its gate-only rows (`privacy::gate_table`), and
    /// the frame size: the same again goes out as `unchanged`.
    last_table: Option<(Vec<AxElement>, Vec<AxElement>, [u32; 2])>,
    table_serial: u32,
    arbiter: InputArbiter,
    /// Successful Background actions not yet answered with a fresh frame (public #549).
    background_actions: u8,
    /// Commands not finished yet, the running one first.
    queue: VecDeque<WireCommand>,
    /// When the `wait` at the front of the queue is over.
    wake: Option<Instant>,
    /// Results not sent yet.
    finished: Vec<CommandResult>,
    stopped: bool,
    /// The OS user-input monitor (low-level hooks on Windows), polled between
    /// brain messages and before every command, so takeover and Esc twice
    /// fire while a batch runs.
    monitor: Option<UserMonitor>,
    /// The last pixel click this client posted, with the frame it was in:
    /// a password field under it has focus for the `type` after it.
    clicked: Option<((i64, i64), Mapping)>,
    /// The last element line acted on a password field (`focus #N`,
    /// `press #N`, a confirmed `type #N`).
    secure_focus: bool,
    /// Local-only notes (never sent to the brain or a model).
    pub log: Vec<String>,
    pub said: Vec<String>,
    pub labels: Vec<String>,
    pub results: Vec<CommandResult>,
    /// Local Windows diagnostics, kept separate from the session log and wire results.
    refusals: Vec<InputRefusal>,
    /// The id of the last command this client ran (`ax_focus.after_cmd`).
    last_ran: Option<String>,
    /// When it ran, and whether the focus read since was sent once that long
    /// ago that the brain counts it (`FOCUS_SETTLE`).
    last_ran_at: Option<Instant>,
    focus_settled: bool,
    /// The `ax_focus` of the last `client.state` sent (None: none, as before
    /// the first report).
    reported_focus: Option<AxFocus>,
    /// What [`Client::keep_alive`] read and did not act on, oldest first;
    /// `pump` hands it over before reading the socket again.
    unread: VecDeque<Result<Incoming, String>>,
    /// The hold reported in `client.state` while the Private-mode target has
    /// no window on screen: the reason and since when (public #3401).
    frames_held: Option<(String, f64)>,
}

/// `frames_held` while the Private-mode target has no window on screen. X11
/// and Windows list a minimized window and one on another desktop alike.
pub const WINDOW_AWAY: &str = "the window is minimized or on another desktop";

/// Messages `keep_alive` holds at most; past that it stops reading (TCP holds
/// the brain back) until `pump` catches up.
const KEEP_UNREAD: usize = 256;

impl<T: Transport> Client<T> {
    pub fn new(cfg: ClientConfig, t: T, b: Backends) -> Self {
        let guard = FrameGuard::new(&cfg.scope);
        Client {
            cfg,
            t,
            b,
            started: Instant::now(),
            ids: 0,
            session: None,
            seq: 0,
            frames: VecDeque::new(),
            last_keep: None,
            guard,
            tables: VecDeque::new(),
            last_table: None,
            table_serial: 0,
            arbiter: InputArbiter::new(),
            background_actions: 0,
            queue: VecDeque::new(),
            wake: None,
            finished: Vec::new(),
            stopped: false,
            monitor: None,
            clicked: None,
            secure_focus: false,
            log: Vec::new(),
            said: Vec::new(),
            labels: Vec::new(),
            results: Vec::new(),
            refusals: Vec::new(),
            last_ran: None,
            last_ran_at: None,
            focus_settled: true,
            reported_focus: None,
            unread: VecDeque::new(),
            frames_held: None,
        }
    }

    /// Read the brain socket for up to `timeout` without acting on anything:
    /// reading is what answers the brain's keepalive pings (the WebSocket
    /// library sends the pong on its next read). What arrives is held for
    /// `pump`, so a wait outside the session loop (the consent question) keeps
    /// the session open and acts on nothing before the user said yes. Stops
    /// reading once the brain closed or the socket failed.
    pub fn keep_alive(&mut self, timeout: Duration) {
        if self.unread.len() >= KEEP_UNREAD || matches!(self.unread.back(), Some(Ok(Incoming::Closed)) | Some(Err(_))) {
            return;
        }
        match self.t.recv(timeout) {
            Ok(None) => {}
            Ok(Some(m)) => self.unread.push_back(Ok(m)),
            Err(e) => self.unread.push_back(Err(e)),
        }
    }

    pub fn now(&self) -> f64 {
        self.started.elapsed().as_secs_f64()
    }

    pub fn stopped(&self) -> bool {
        self.stopped
    }

    fn record_action(&mut self) {
        if self.cfg.mode == Mode::Background {
            self.background_actions = self.background_actions.saturating_add(1);
        }
    }

    /// Successful Background actions since the last call, including those
    /// before a refusal (public #549: each gets a fresh frame).
    pub(crate) fn take_background_actions(&mut self) -> u8 {
        std::mem::take(&mut self.background_actions)
    }

    fn send(&mut self, kind: &str, data: &impl Serialize) -> Result<(), String> {
        self.ids += 1;
        let text = encode(kind, self.session.as_deref(), self.now(), self.ids, data);
        self.t.send_text(text)
    }

    fn binding(&self) -> Option<TargetBinding> {
        self.cfg.scope.binding()
    }

    /// Send `session.create` and wait for `session.created`.
    pub fn start(&mut self, timeout: Duration) -> Result<SessionCreated, String> {
        let mut modes = vec![Mode::DryRun];
        if self.cfg.mode != Mode::DryRun {
            modes.push(self.cfg.mode);
        }
        let target_app = match &self.cfg.scope {
            CaptureScope::Private { name, .. } => Some(name.clone()),
            CaptureScope::FullScreen { .. } => None,
        };
        let mut capabilities = vec![CAPABILITIES[0].to_string()];
        if target_app.is_some() {
            capabilities.push(CAPABILITIES[1].to_string()); // element tables need a bound target
        }
        // The brain uses the first display until the frame metadata arrives.
        let mut displays = self.b.capture.displays();
        if self.cfg.platform.as_deref() == Some("windows")
            && let CaptureScope::Private { display, .. } = self.cfg.scope
            && let Some(index) = displays.iter().position(|d| d.id == display)
        {
            displays[..=index].rotate_right(1);
        }
        let mut create = SessionCreate {
            client: self.cfg.client_name.clone(),
            displays,
            modes,
            mode: self.cfg.mode,
            input_backend: if self.cfg.mode.posts_nothing() {
                "dry-run".into()
            } else {
                self.b.input.name().into()
            },
            target_app,
            capabilities,
            drive_consent: (self.cfg.mode == Mode::Drive).then_some(self.cfg.drive_consent),
            platform: self.cfg.platform.clone(),
            owner_nonce: None,
            owner_proof: None,
        };
        let mut expected = None;
        if let Some(token) = &self.cfg.owner_token {
            let nonce = owner::random_hex()?;
            create.owner_proof = Some(owner::proof(token, owner::Role::App, &nonce));
            expected = Some(owner::proof(token, owner::Role::Brain, &nonce));
            create.owner_nonce = Some(nonce);
        }
        self.send(ev::SESSION_CREATE, &create)?;
        // No arithmetic that can panic (public #3210): a huge timeout does
        // not overflow the deadline, and the time left is zero, not a panic,
        // when the deadline passes between the check and the subtraction.
        let deadline = deadline_after(timeout);
        let left = || deadline.saturating_duration_since(Instant::now());
        let Some(expected) = expected else {
            while Instant::now() < deadline {
                let event = self.pump(left()).map_err(another_freefall)?;
                if let Some(BrainEvent::SessionCreated(c)) = event {
                    return Ok(c);
                }
            }
            return Err("no session.created from the brain".into());
        };
        // Until the brain proves the token, nothing it sends is acted on:
        // only session.created is read and every other event is dropped (no
        // command runs, no element table or confirmation reply goes out), as
        // in the Mac app. A brain started with a token closes a session that
        // does not prove it; one that does not answer is no more ours.
        while Instant::now() < deadline {
            let text = match self.t.recv(left()) {
                Ok(None) | Ok(Some(Incoming::Binary(_))) => continue,
                Ok(Some(Incoming::Text(t))) => t,
                Ok(Some(Incoming::Closed)) => {
                    let why = closed(self.t.close_reason());
                    return Err(another_freefall(format!("{NOT_OURS} ({why})")));
                }
                Err(e) => return Err(format!("{NOT_OURS} ({e})")),
            };
            let Ok(BrainEvent::SessionCreated(c)) = BrainEvent::parse(&text) else {
                continue;
            };
            if !c.owner_proof.as_deref().is_some_and(|p| owner::matches(p, &expected)) {
                return Err(NOT_OURS.into());
            }
            self.handle(&BrainEvent::SessionCreated(c.clone()))?;
            return Ok(c);
        }
        Err(format!("{NOT_OURS} (no session.created from the brain)"))
    }

    pub fn send_text(&mut self, text: &str) -> Result<(), String> {
        self.send(ev::INPUT_TEXT_APPEND, &json!({ "text": text }))
    }

    /// Capture and send one frame if the scope allows it, then the target's
    /// element table (Private mode). Returns whether a frame was sent.
    pub fn capture_once(&mut self) -> Result<bool, String> {
        if self.stopped || self.guard.tripped().is_some() {
            return Ok(false);
        }
        // Live layout first (#748): bounds, windows and input must agree
        // with the OS right now, not with startup coordinates.
        self.b.capture.refresh();
        let display = self.cfg.scope.display();
        let bounds = self.b.capture.display_bounds(display).ok_or("unknown display")?;
        let windows = self.b.capture.windows();
        let mut plan = match privacy::plan_capture(&self.cfg.scope, bounds, &windows) {
            Ok(p) => p,
            Err(why) => {
                self.log.push(format!("no frame: {why:?}"));
                // Tell the brain at once: its last picture is old now. Its
                // settle waits 1.5 s after an action and the next turn
                // starts right after, so a later report came too late for
                // a window minimized just after a press (public #3401).
                if self.frames_held.is_none() {
                    self.frames_held = Some((WINDOW_AWAY.into(), self.now()));
                    let held = self.b.input.held();
                    self.send_state(held, Point { x: 0.0, y: 0.0 }, None)?;
                }
                return Ok(false);
            }
        };
        if self.cfg.hide_password_managers {
            // Read before the grab; the backend reads again after it (CapturePlan::hidden_after_grab).
            plan.hide = privacy::hidden_rects(
                &self.b.capture.password_manager_windows_for(plan.target_pid),
                plan.region,
            );
            plan.hide_password_managers = true;
        }
        // Commands run in this same loop, so every input acknowledged so far
        // was posted before this instant and none during the grab.
        let captured = self.now();
        let frame = self.b.capture.grab(display, &plan)?;
        if !self.guard.allow(frame.owner, self.b.probe.as_ref()) {
            self.log
                .push(format!("capture stopped: {}", self.guard.tripped().unwrap_or("guard")));
            return Ok(false);
        }
        if self.frames_held.take().is_some() {
            // The clear goes out before the frame: the brain counts only
            // frames that arrive after it as fresh.
            let held = self.b.input.held();
            self.send_state(held, Point { x: 0.0, y: 0.0 }, None)?;
        }
        self.seq += 1;
        let seq = self.seq;
        let size = [frame.width, frame.height];
        self.t
            .send_binary(media::encode(MediaKind::ScreenFrame, self.now(), seq, &frame.jpeg))?;
        let private = plan.keep.is_some();
        let meta = FrameMeta {
            seq,
            width: frame.width,
            height: frame.height,
            display,
            scale: frame.width as f64 / plan.region[2],
            changed_rect: None,
            region: private.then_some(plan.region),
            windows: plan.windows,
            captured: Some(captured),
        };
        self.send(ev::FRAME_META, &meta)?;
        self.frames.push_back((
            seq,
            Mapping {
                region: plan.region,
                frame: size,
            },
        ));
        self.last_keep = plan.keep;
        while self.frames.len() > KEEP_FRAMES {
            self.frames.pop_front();
        }
        if let Some(target) = self.binding() {
            self.send_table(target, seq, plan.region, size)?;
        }
        Ok(true)
    }

    fn send_table(&mut self, target: TargetBinding, seq: u32, region: [f64; 4], size: [u32; 2]) -> Result<(), String> {
        let tree = self.b.ax.tree(target, region, size)?;
        self.report_focus(&tree, target)?;
        let (elements, truncated) = privacy::element_table(&tree, target, size);
        let offscreen = privacy::gate_table(&tree, target, size, &elements);
        if self.last_table.as_ref() == Some(&(elements.clone(), offscreen.clone(), size))
            && let Some((table, _)) = self.tables.back()
        {
            let table = table.clone();
            return self.send(
                ev::AX_ELEMENTS,
                &AxElements {
                    table,
                    frame_seq: seq,
                    frame: size,
                    app: None,
                    covered: None,
                    elements: None,
                    truncated: None,
                    unchanged: Some(true),
                    offscreen: None,
                    read_t: None,
                },
            );
        }
        self.table_serial += 1;
        let table = format!("t{}", self.table_serial);
        self.tables.push_back((table.clone(), elements.clone()));
        while self.tables.len() > KEEP_TABLES {
            self.tables.pop_front();
        }
        self.last_table = Some((elements.clone(), offscreen.clone(), size));
        self.send(
            ev::AX_ELEMENTS,
            &AxElements {
                table,
                frame_seq: seq,
                frame: size,
                app: None,
                covered: None,
                elements: Some(elements),
                truncated: truncated.then_some(true),
                unchanged: None,
                offscreen: (!offscreen.is_empty()).then_some(offscreen),
                // Not stamped here: the brain then pairs as before.
                read_t: None,
            },
        )
    }

    /// Receive and handle at most one message, and carry on after a `wait`
    /// that is over. Returns early when a `wait` ends before `timeout`.
    pub fn pump(&mut self, timeout: Duration) -> Result<Option<BrainEvent>, String> {
        let left = |t: Instant| t.saturating_duration_since(Instant::now());
        let timeout = self.wake.map_or(timeout, |t| timeout.min(left(t)));
        let incoming = match self.unread.pop_front() {
            Some(unread) => Some(unread?),
            None => self.t.recv(timeout)?,
        };
        let text = match incoming {
            // Only when nothing has arrived: a stop already sent comes first.
            None => return self.run_queue().map(|_| None),
            Some(Incoming::Binary(_)) => return Ok(None), // agent voice: not in this skeleton
            Some(Incoming::Closed) => return Err(closed(self.t.close_reason())),
            Some(Incoming::Text(t)) => t,
        };
        let event = BrainEvent::parse(&text)?;
        self.handle(&event)?;
        Ok(Some(event))
    }

    fn handle(&mut self, event: &BrainEvent) -> Result<(), String> {
        match event {
            BrainEvent::SessionCreated(c) => self.session = Some(c.session.clone()),
            BrainEvent::Label(l) => {
                if matches!(l.label.as_str(), "Paused" | "Listening") {
                    // The task ended. As on macOS, what is left never runs and
                    // nothing stays held; the brain forgets its holds here too.
                    self.queue.clear();
                    self.wake = None;
                    self.release_input();
                }
                self.labels.push(l.label.clone());
            }
            BrainEvent::Say(s) => self.said.push(s.text.clone()),
            BrainEvent::Error(e) => self
                .log
                .push(without_typed_text(&format!("brain error {}: {}", e.code, e.message))),
            BrainEvent::Commands(c) => {
                self.queue.extend(c.cmds.iter().cloned());
                self.run_queue()?;
            }
            BrainEvent::ConfirmRequest(r) => {
                let approved = self.cfg.confirm == ConfirmPolicy::Approve && !self.stopped;
                // The summary is the line asked about: a typed value prints as its length.
                self.log
                    .push(without_typed_text(&format!("confirm {:?}: {}", approved, r.summary)));
                self.send(
                    ev::CONFIRM_REPLY,
                    &ConfirmReply {
                        confirm_id: r.confirm_id.clone(),
                        approved,
                    },
                )?;
            }
            BrainEvent::AxQuery(q) => {
                // Only the bound target's elements; without one, nothing (no other app is read).
                let (elements, frame, windows) = match (self.binding(), self.frames.back()) {
                    (Some(target), Some((_, m))) => {
                        let tree = self.b.ax.tree(target, m.region, m.frame)?;
                        let windows = self
                            .last_keep
                            .as_ref()
                            .map(|rects| rects.iter().map(|&r| m.mask_rect(r)).collect());
                        (privacy::element_table(&tree, target, m.frame).0, Some(m.frame), windows)
                    }
                    _ => (Vec::new(), None, None),
                };
                let app = match &self.cfg.scope {
                    CaptureScope::Private { name, .. } => Some(name.clone()),
                    CaptureScope::FullScreen { .. } => None,
                };
                self.send(
                    ev::AX_RESULT,
                    &AxResult {
                        query_id: q.query_id.clone(),
                        app,
                        elements,
                        frame,
                        windows,
                    },
                )?;
            }
            BrainEvent::TaskUpdated(_) | BrainEvent::Other(_) => {}
        }
        Ok(())
    }

    /// Run queued commands up to a `wait` that is not over, and send their
    /// results. It never sleeps: frames, queries and stop go on meanwhile.
    fn run_queue(&mut self) -> Result<(), String> {
        while let Some(c) = self.queue.front().cloned() {
            // The user moves first: a takeover or Esc twice since the last
            // command NACKs the rest, which then never run.
            if self.poll_user()? != Decision::Ignore {
                break;
            }
            if let Ok(Line::Wait { ms }) = lines::parse(&c.line)
                && !self.stopped
            {
                let now = Instant::now();
                if now < *self.wake.get_or_insert(now + Duration::from_millis(ms)) {
                    break;
                }
                self.wake = None;
            }
            let result = self.execute(&c);
            self.finished.push(result);
            self.queue.pop_front();
        }
        self.send_results()
    }

    fn send_results(&mut self) -> Result<(), String> {
        if self.finished.is_empty() {
            return Ok(());
        }
        let results = std::mem::take(&mut self.finished);
        self.results.extend(results.iter().cloned());
        self.send(ev::COMMAND_RESULTS, &CommandResults { results })
    }

    fn execute(&mut self, c: &WireCommand) -> CommandResult {
        let outcome = self.run(c);
        self.last_ran = Some(c.cmd_id.clone());
        self.last_ran_at = Some(Instant::now());
        self.focus_settled = false;
        let at = self.now();
        match outcome {
            Ok(observed) => CommandResult {
                cmd_id: c.cmd_id.clone(),
                ok: true,
                at,
                error: None,
                observed: Some(observed),
            },
            Err(error) => CommandResult {
                cmd_id: c.cmd_id.clone(),
                ok: false,
                at,
                error: Some(error),
                observed: None,
            },
        }
    }

    fn run(&mut self, c: &WireCommand) -> Result<Value, String> {
        if self.stopped {
            return Err("bad_command: stopped by the user".into());
        }
        let line = lines::parse(&c.line).map_err(|e| format!("bad_command: {e}"))?;
        if !line.posts_input() {
            return Ok(json!({ "via": "noop" }));
        }
        let target = self.binding();
        safety::check_mode(self.cfg.mode, c.mode, self.cfg.drive_consent, target.is_some())?;
        if line.is_element() {
            return self.run_element(c, &line);
        }
        if matches!(&line, Line::Release { key } if key == "all") {
            if self.cfg.mode == Mode::DryRun {
                return Ok(json!({ "via": "dry-run", "planned": ["release all"] }));
            }
            // The brain's own `release all` ends a drag where the pointer is.
            let released = self.release(false);
            return Ok(json!({ "via": "hid-events", "released": released }));
        }
        if let Line::Open { target } = &line {
            return self.open(target);
        }
        let mapping = if plan::needs_mapping(&line) {
            let seq = c.frame_seq.or(c.seq).ok_or("no_frame_mapping")?;
            let mapping = self
                .frames
                .iter()
                .find(|(s, _)| *s == seq)
                .map(|(_, m)| *m)
                .ok_or("no_frame_mapping")?;
            Some(mapping)
        } else {
            None
        };
        let events = match mapping {
            Some(mapping) => plan::plan(&line, &mapping)?,
            None => plan::plan_unmapped(&line)?,
        };
        if self.cfg.mode == Mode::DryRun {
            let planned: Vec<String> = events.iter().map(ToString::to_string).collect();
            return Ok(json!({ "via": "dry-run", "planned": planned }));
        }
        // Fail closed: typing into a password field needs the user's yes on
        // this very line, whatever the brain could name. Nothing is typed;
        // the brain asks and sends the line again with `confirmed`.
        // Return submits the field and Space presses what has focus, so they
        // need the yes too; text that leaves the field with Tab and goes on
        // lands in a field this read never saw, so it needs one whatever the
        // focus (found in review).
        // On a frame this client no longer holds (or none named), those
        // lines stay refused even with the yes, as before keys and text ran
        // without their frame: credentials are only typed against the frame
        // the user saw. Keys and text into any other field still run.
        let frame_retained = c
            .frame_seq
            .or(c.seq)
            .is_some_and(|seq| self.frames.iter().any(|(s, _)| *s == seq));
        if mapping.is_none()
            && !frame_retained
            && (leaves_field_then_types(&line) || (into_focused_field(&line) && self.types_into_secure()))
        {
            return Err("no_frame_mapping".into());
        }
        if c.confirmed != Some(true)
            && (leaves_field_then_types(&line) || (into_focused_field(&line) && self.types_into_secure()))
        {
            return Err(privacy::SECURE_FIELD.into());
        }
        let via = self.post(&c.cmd_id, &events, target)?;
        if !matches!(
            line,
            Line::Move { .. } | Line::Release { .. } | Line::Scroll { dx: 0, dy: 0, .. }
        ) {
            self.record_action();
        }
        match line {
            Line::Click { x, y, .. } | Line::Double { x, y } => {
                self.clicked = Some(((x, y), mapping.expect("click requires a frame mapping")));
                self.secure_focus = false;
            }
            _ => {}
        }
        Ok(typed_observed(json!({ "via": via }), self.b.input.take_typed_check()))
    }

    fn post(
        &mut self,
        cmd_id: &str,
        events: &[plan::PlannedEvent],
        target: Option<TargetBinding>,
    ) -> Result<&'static str, String> {
        self.b.input.post(events, self.cfg.mode, target).inspect_err(|e| {
            // Part of the events may have gone out: let go of anything
            // the agent still holds before reporting the failure.
            let released = self.release_input();
            if !released.is_empty() {
                self.log.push(format!("released after a failed post: {released:?}"));
            }
            if self.cfg.platform.as_deref() == Some("windows")
                && self.cfg.mode == Mode::Background
                && e == "off_target_window"
                && let Some(hint) = refusal_hint(events)
            {
                self.refusals.push(InputRefusal {
                    cmd_id: cmd_id.to_string(),
                    hint,
                });
            }
        })
    }

    /// Whether keys would land in a password field of the bound target: the
    /// last element line focused one, it has keyboard focus, or the last
    /// click landed in one. Reads roles, frames and focus only (no value).
    /// Fails closed: a read that fails (a timeout, a dead bus) or no frame
    /// to read it for counts as a password field. Without a target nothing
    /// is read (no other app's tree): Background needs a target, and this
    /// client refuses Drive, so it counts as one too.
    fn types_into_secure(&mut self) -> bool {
        if self.secure_focus {
            return true;
        }
        let Some(target) = self.binding() else {
            return true;
        };
        let (clicked, m) = match self.clicked {
            Some((p, m)) => (Some(p), m),
            None => match self.frames.back() {
                Some((_, m)) => (None, *m),
                None => return true,
            },
        };
        match self.b.ax.tree(target, m.region, m.frame) {
            Ok(tree) => privacy::types_into_secure(&tree, target, clicked),
            Err(e) => {
                self.log
                    .push(format!("focus read failed, counted as a password field: {e}"));
                true
            }
        }
    }

    /// Let go of every key and button the agent holds (drive mode), as a stop
    /// does: a held mouse button goes back to where it went down first.
    /// Returns the names released; a failure is logged, never fatal.
    pub fn release_input(&mut self) -> Vec<String> {
        self.release(true)
    }

    fn release(&mut self, back: bool) -> Vec<String> {
        if self.cfg.mode.posts_nothing() {
            return Vec::new();
        }
        let res = if back {
            self.b.input.let_go()
        } else {
            self.b.input.release_all()
        };
        match res {
            Ok(names) => names,
            Err(e) => {
                self.log.push(format!("release failed: {e}"));
                Vec::new()
            }
        }
    }

    /// The OS user-input monitor, polled between brain messages and before
    /// every command.
    pub fn set_user_monitor(&mut self, monitor: UserMonitor) {
        self.monitor = Some(monitor);
    }

    /// Feed everything the user did since the last poll to the session.
    /// Returns the strongest decision (KillAll over Interrupt over Ignore).
    pub fn poll_user(&mut self) -> Result<Decision, String> {
        let events = match self.monitor.as_mut() {
            Some(m) => m(),
            None => return Ok(Decision::Ignore),
        };
        let mut strongest = Decision::Ignore;
        for e in events {
            match self.on_user_event(e)? {
                Decision::KillAll => strongest = Decision::KillAll,
                Decision::Interrupt if strongest == Decision::Ignore => strongest = Decision::Interrupt,
                _ => {}
            }
        }
        Ok(strongest)
    }

    /// `open "name"`: no input events. A session with a target app opens only
    /// that app (`Notepad` is `notepad.exe`, `Calculator` is the
    /// `CalculatorApp` it is shared as). Dry-run plans it. The shared app is
    /// open while its bound process runs (the Windows client opens it at the
    /// start when it was not), so that answers `already-open` instead
    /// of a refusal the planner kept working around. Anything else: the
    /// clients have no launcher, so acting says so instead of acknowledging it.
    fn open(&self, name: &str) -> Result<Value, String> {
        if let CaptureScope::Private {
            name: target, binding, ..
        } = &self.cfg.scope
        {
            if !names_app(name, target) {
                return Err("off_target_app".into());
            }
            if self.cfg.mode == Mode::DryRun {
                return Ok(json!({ "via": "dry-run", "planned": ["open"] }));
            }
            if self.b.probe.start_time(binding.pid) != Some(binding.start_time) {
                return Err("target_exited: target exited or its pid was reused".into());
            }
            // A live process is not enough: a Store app can stay suspended
            // with no window after it was closed (second opinion).
            let shown = self
                .b
                .capture
                .windows()
                .iter()
                .any(|w| w.owner == *binding && w.on_screen);
            if !shown {
                return Err("target_not_shown: the shared app has no window on screen".into());
            }
            return Ok(json!({ "via": "already-open" }));
        }
        if self.cfg.mode == Mode::DryRun {
            return Ok(json!({ "via": "dry-run", "planned": ["open"] }));
        }
        Err("bad_command: this client cannot open apps or folders yet".into())
    }

    fn run_element(&mut self, c: &WireCommand, line: &Line) -> Result<Value, String> {
        let target = self.binding().ok_or("no_target_app")?;
        let r = c.element.as_ref().ok_or("bad_command: element line without a table")?;
        let n = match line {
            Line::PressElement { n } | Line::TypeElement { n, .. } | Line::FocusElement { n } => *n,
            _ => unreachable!(),
        };
        if n != r.n {
            return Err("bad_command: element id differs from the table reference".into());
        }
        let (_, table) = self.tables.iter().find(|(t, _)| *t == r.table).ok_or("stale_target")?;
        let el = table.iter().find(|e| e.n == Some(n)).cloned().ok_or("stale_target")?;
        // Re-read: the element must still be there with the same role, name and frame.
        let m = self.frames.back().map(|(_, m)| *m).ok_or("no_frame_mapping")?;
        let tree = self.b.ax.tree(target, m.region, m.frame)?;
        let (now, _) = privacy::element_table(&tree, target, m.frame);
        let same = |e: &AxElement| {
            e.role == el.role
                && (
                    e.title.as_ref(),
                    e.label.as_ref(),
                    e.placeholder.as_ref(),
                    e.id.as_ref(),
                ) == (
                    el.title.as_ref(),
                    el.label.as_ref(),
                    el.placeholder.as_ref(),
                    el.id.as_ref(),
                )
                && (e.x - el.x).abs() <= 1
                && (e.y - el.y).abs() <= 1
                && (e.w - el.w).abs() <= 1
                && (e.h - el.h).abs() <= 1
        };
        let current = now.into_iter().find(same).ok_or("stale_target")?;
        let action = match line {
            Line::PressElement { .. } => AxAction::Press,
            Line::FocusElement { .. } => AxAction::Focus,
            Line::TypeElement { text, .. } => AxAction::Insert(text.clone()),
            _ => unreachable!(),
        };
        if current.enabled == Some(false) && action != AxAction::Focus {
            return Err("element_disabled".into());
        }
        // Background mode must not steal foreground focus (#747): a Focus
        // action (or Press on a text field, which focuses) is refused
        // recoverably so the planner can use coordinates or ask for Drive.
        // Dry-run above already planned it without posting anything.
        // A password row: every element line on it would focus it (`type #N`
        // focuses it before the keys), so in Background it is refused here,
        // before the `secure_field` check, whether or not the line carries the
        // yes: the user is never asked for a line that cannot run.
        let secure_row = current.role == privacy::SECURE_ROLE;
        if self.cfg.mode == Mode::Background && secure_row {
            return Err(privacy::SECURE_BACKGROUND_FOCUS.into());
        }
        if self.cfg.mode == Mode::Background
            && (matches!(action, AxAction::Focus)
                || (matches!(action, AxAction::Press)
                    && matches!(current.role.as_str(), "field" | "combobox" | "document")))
        {
            return Err(
                "background_focus: focusing would steal the foreground in Background mode; use coordinates or Drive mode"
                    .into(),
            );
        }
        let read_back = json!({ "role": current.role, "title": current.title, "label": current.label });
        if self.cfg.mode == Mode::DryRun {
            let verb = match action {
                AxAction::Press => "press",
                AxAction::Focus => "focus",
                AxAction::Insert(_) => "insert",
            };
            return Ok(json!({ "via": "dry-run", "planned": [format!("ax {verb} #{n}")], "element": read_back }));
        }
        // Focus moves to this element (or stays where it was if acting fails).
        self.clicked = None;
        let secure = current.role == privacy::SECURE_ROLE;
        if secure && let AxAction::Insert(text) = &action {
            // Never typed into without the user's yes on this line. With it:
            // AX focus, then the keys (a password field's value is never read
            // or set through accessibility).
            if c.confirmed != Some(true) {
                return Err(privacy::SECURE_FIELD.into());
            }
            self.b.ax.act(target, &current, &AxAction::Focus)?;
            self.secure_focus = true;
            let events = plan::plan(&Line::Type { text: text.clone() }, &m)?;
            let via = self.post(&c.cmd_id, &events, Some(target))?;
            self.record_action();
            return Ok(json!({ "via": via, "element": read_back }));
        }
        let via = self.b.ax.act(target, &current, &action)?;
        self.secure_focus = secure;
        self.record_action();
        Ok(json!({ "via": via, "element": read_back }))
    }

    /// Feed one user input event from the OS monitor. Esc twice stops the
    /// session for good; other user input NACKs what is in flight.
    ///
    /// Takeover follows the macOS client: it applies while commands are in
    /// flight or the agent holds a key or button, and not in background or
    /// guide mode (the user keeps working elsewhere there). Esc twice applies
    /// in every mode. Both let go of whatever the agent holds.
    pub fn on_user_event(&mut self, e: UserEvent) -> Result<Decision, String> {
        let interrupts = !matches!(self.cfg.mode, Mode::Background | Mode::Guide);
        let busy = interrupts && (!self.queue.is_empty() || !self.b.input.held().is_empty());
        let d = self.arbiter.observe(e, busy);
        let scope = match d {
            Decision::Ignore => return Ok(d),
            Decision::Interrupt => NackScope::UserInput,
            Decision::KillAll => {
                self.stopped = true;
                NackScope::Escape
            }
        };
        let released = self.release_input();
        self.wake = None;
        let cmd_ids: Vec<String> = self.queue.drain(..).map(|c| c.cmd_id).collect();
        let at = self.now();
        self.finished.extend(cmd_ids.iter().map(|id| CommandResult {
            cmd_id: id.clone(),
            ok: false,
            at,
            error: Some("bad_command: interrupted by the user".into()),
            observed: None,
        }));
        let nack = InputNack {
            scope,
            cmd_ids,
            released,
        };
        self.send(ev::INPUT_NACK, &nack)?;
        self.send_results()?;
        Ok(d)
    }

    /// `client.state` with the pointer and held keys. `frontmost` is the
    /// frontmost app instance; only the target's name is ever sent.
    pub fn send_state(
        &mut self,
        held: Vec<String>,
        pointer: Point,
        frontmost: Option<TargetBinding>,
    ) -> Result<(), String> {
        let state = ClientState {
            held,
            frontmost_app: privacy::frontmost_for_wire(frontmost, &self.cfg.scope),
            pointer,
            drive_consent: (self.cfg.mode == Mode::Drive).then_some(self.cfg.drive_consent),
            ax_focus: self.reported_focus.clone(),
            frames_held: self.frames_held.as_ref().map(|(why, _)| why.clone()),
            frames_held_since: self.frames_held.as_ref().map(|(_, since)| *since),
        };
        self.send(ev::CLIENT_STATE, &state)
    }

    /// Tell the brain what has keyboard focus in the bound target, read from
    /// the tree of the frame just captured: `client.state` `ax_focus` with the
    /// element's role and name, never its value, and `after_cmd`, the last
    /// command run before the read (the brain ignores a report older than a
    /// line that may have moved focus). Sent when it changed, and once more
    /// on the first frame `FOCUS_SETTLE` after the last command: the brain
    /// does not count a report that arrives sooner after a line that may have
    /// moved focus, and would never get a later one. Without it the
    /// gate cannot tell what Space or Return would press, so every typed
    /// space asked and a headless client refused it (public #3003, #1966).
    /// A report without `ax_focus` (nothing of the target has focus) clears
    /// the brain's last one. The pointer is not tracked here: it is sent as
    /// (0, 0), which the brain does not read (a request's pointer comes with
    /// the request).
    fn report_focus(&mut self, tree: &[AxNode], target: TargetBinding) -> Result<(), String> {
        let focus = privacy::focused_element(tree, target).map(|(role, title)| AxFocus {
            role,
            title,
            context: None,
            after_cmd: self.last_ran.clone(),
            bundle: None,
        });
        let settled = self.last_ran_at.is_none_or(|t| t.elapsed() >= FOCUS_SETTLE);
        let resend = !self.focus_settled && settled && focus.is_some();
        if self.reported_focus == focus && !resend {
            return Ok(());
        }
        self.reported_focus = focus;
        self.focus_settled = settled;
        let held = self.b.input.held();
        self.send_state(held, Point { x: 0.0, y: 0.0 }, None)
    }

    /// The CLI prints these once at exit, after releasing input.
    pub fn refusal_hints(&self) -> impl Iterator<Item = String> + '_ {
        self.refusals.iter().map(|r| format!("{}: {}", r.cmd_id, r.hint))
    }
}

/// Exit, an error or a panic: never leave a key or button down.
impl<T: Transport> Drop for Client<T> {
    fn drop(&mut self) {
        let _ = self.release_input();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_typed_lines_read_back_is_named_in_observed() {
        let base = || json!({ "via": "pid-events" });
        assert_eq!(typed_observed(base(), None), base());
        assert_eq!(
            typed_observed(base(), Some(TypedCheck::Verified)),
            json!({ "via": "pid-events", "verified": true })
        );
        assert_eq!(
            typed_observed(base(), Some(TypedCheck::Unverified("read_failed"))),
            json!({ "via": "pid-events", "verified": false, "unverified": "read_failed" })
        );
    }

    #[test]
    fn an_open_names_the_shared_app_by_its_process_or_its_everyday_name() {
        // On a Windows test machine: --private CalculatorApp, and the planner wrote open "Calculator".
        assert!(names_app("Calculator", "CalculatorApp"));
        assert!(names_app("calculatrice", "CalculatorApp"));
        assert!(names_app("the Settings", "SystemSettings"));
        assert!(names_app("File Explorer", "explorer"));
        assert!(names_app("Bloc-notes", "notepad"));
        assert!(names_app("notepad.exe", "Notepad"));
        assert!(names_app(" NOTEPAD ", "notepad.exe"));
        assert!(
            names_app("Notepad", r"C:\Windows\System32\notepad.exe"),
            "--private as a path"
        );
        // Never another app, and never the other way round.
        assert!(!names_app("Calculator", "notepad"));
        assert!(!names_app("CalculatorApp", "calculator"));
        assert!(!names_app("Settings", "explorer"));
        assert!(!names_app("", "notepad"));
    }

    #[test]
    fn a_refusal_hint_needs_one_unambiguous_input_family() {
        use crate::lines::parse;
        use crate::plan::plan;
        let m = Mapping {
            region: [0.0, 0.0, 10.0, 10.0],
            frame: [10, 10],
        };
        let planned = |l: &str| plan(&parse(l).unwrap(), &m).unwrap();
        assert_eq!(refusal_hint(&planned("click 1 1")), Some(POINTER_REFUSAL_HINT));
        assert_eq!(refusal_hint(&planned(r#"type "x""#)), Some(KEYBOARD_REFUSAL_HINT));
        assert_eq!(refusal_hint(&planned("press a")), Some(KEYBOARD_REFUSAL_HINT));
        assert_eq!(refusal_hint(&planned("wait 10")), None, "sleeps only");
        assert_eq!(refusal_hint(&[]), None, "nothing to post");
        let mixed = [planned("click 1 1"), planned("press a")].concat();
        assert_eq!(refusal_hint(&mixed), None, "both families: no guess");
    }

    // Public #3210: Client::start never panics on its deadline arithmetic.
    fn client(token: Option<&str>) -> (Client<crate::transport::MemTransport>, crate::transport::MemTransport) {
        let (transport, brain) = crate::transport::mem_pair();
        let (backends, _) = crate::fakes::backends(None);
        let mut cfg = ClientConfig::new("freefall-test/0.1");
        cfg.owner_token = token.map(str::to_string);
        (Client::new(cfg, transport, backends), brain)
    }

    fn created(brain: &mut crate::transport::MemTransport) {
        let body = json!({"session": "s_1", "brain": "test"});
        brain
            .send_text(encode(ev::SESSION_CREATED, Some("s_1"), 0.0, 1, &body))
            .unwrap();
    }

    #[test]
    fn start_with_the_longest_timeout_does_not_overflow() {
        let (mut c, mut brain) = client(None);
        created(&mut brain);
        let got = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| c.start(Duration::MAX)));
        assert!(got.is_ok(), "start panicked on Duration::MAX");
        assert_eq!(got.unwrap().unwrap().session, "s_1");
    }

    #[test]
    fn start_with_a_passed_deadline_returns_an_error() {
        for token in [None, Some("t0ken")] {
            let (mut c, _brain) = client(token);
            let got = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| c.start(Duration::ZERO)));
            let err = got.expect("start panicked").expect_err("no session.created arrived");
            assert!(err.contains("no session.created"), "{err}");
        }
    }

    #[test]
    fn start_with_a_silent_brain_returns_an_error_after_its_timeout() {
        let (mut c, _brain) = client(None);
        let t0 = Instant::now();
        let err = c.start(Duration::from_millis(30)).expect_err("nothing was sent");
        assert!(err.contains("no session.created"), "{err}");
        assert!(t0.elapsed() < Duration::from_secs(5));
    }
}
