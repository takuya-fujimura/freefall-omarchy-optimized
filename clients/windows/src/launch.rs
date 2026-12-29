//! Background opens the app it is asked to share (Windows real set: 7 of 9
//! Windows runs failed because `--private` named an app that was not
//! running, "start it first"; opening an app is not a risky action).
//!
//! Only the apps in [`launch_for`], each started from the Windows folder by
//! its full path (never PATH or the current folder), and only in Background
//! and Drive: Dry run and Guide never start anything. File Explorer always
//! runs as the shell, so it counts as open only with a folder window.
//!
//! OS-neutral: the tests stand fakes in for the window lookup and the start.

use std::ffi::OsString;
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

use freefall_client_core::protocol::Mode;

use crate::winlist::{FOLDER_CLASSES, RawWindow, exe_matches};

/// How long a started app may take to show its window. A Store app's first
/// start can take several seconds.
pub const OPEN_WAIT: Duration = Duration::from_secs(20);
/// How often the window list is read while waiting.
pub const OPEN_POLL: Duration = Duration::from_millis(250);

/// How to start one app.
#[derive(Debug, Clone, PartialEq)]
pub struct Launch {
    pub program: PathBuf,
    pub args: Vec<String>,
    /// The app's everyday name, for the note.
    pub shown: &'static str,
    /// File Explorer: open only with a folder window, not just the shell.
    pub folder: bool,
    /// Other process names the started app may run as: on Windows Server,
    /// calc.exe starts the classic win32calc, not the Store CalculatorApp
    /// (a Windows Server 2025 test machine, build 26100).
    pub also: &'static [&'static str],
}

/// `--private` takes a process name (`notepad`, `CalculatorApp`): the apps
/// Background may open, by that name, started from `windows_dir`.
pub fn launch_for(name: &str, windows_dir: &Path) -> Option<Launch> {
    let stem = name
        .trim()
        .rsplit(['\\', '/'])
        .next()
        .unwrap_or_default()
        .to_lowercase();
    let stem = stem.strip_suffix(".exe").unwrap_or(&stem);
    let system = windows_dir.join("System32");
    let launch = |program: PathBuf, args: &[&str], shown, folder| Launch {
        program,
        args: args.iter().map(|a| a.to_string()).collect(),
        shown,
        folder,
        also: &[],
    };
    match stem {
        "notepad" => Some(launch(system.join("notepad.exe"), &[], "Notepad", false)),
        // calc.exe starts the Store Calculator, whose process is CalculatorApp,
        // or on Windows Server the classic win32calc.
        "calculatorapp" => Some(Launch {
            also: &["win32calc"],
            ..launch(system.join("calc.exe"), &[], "Calculator", false)
        }),
        // Settings is a Store app with no program of its own to start.
        "systemsettings" => Some(launch(
            windows_dir.join("explorer.exe"),
            &["ms-settings:"],
            "Settings",
            false,
        )),
        // A second explorer.exe asks the running shell for a folder window.
        "explorer" => Some(launch(windows_dir.join("explorer.exe"), &[], "File Explorer", true)),
        _ => None,
    }
}

/// The explorer.exe process that owns File Explorer's topmost visible folder
/// window (not the desktop or the taskbar, which it draws as the shell). With
/// "Launch folder windows in a separate process" on, that is not the shell's
/// process, whose taskbar is usually the topmost explorer window (code
/// review), so File Explorer is bound by this, never by its topmost window.
pub fn folder_owner(raws: &[RawWindow], image: &dyn Fn(u32) -> Option<String>) -> Option<u32> {
    raws.iter()
        .find(|w| {
            w.visible
                && !w.cloaked
                && FOLDER_CLASSES.contains(&w.class.as_str())
                && image(w.pid).is_some_and(|p| exe_matches(&p, "explorer"))
        })
        .map(|w| w.pid)
}

/// The Windows folder: `SystemRoot` when it is a drive path (`C:\...`),
/// else C:\Windows.
pub fn windows_dir(system_root: Option<OsString>) -> PathBuf {
    let drive_path = |s: &str| {
        let b = s.as_bytes();
        b.len() >= 3 && b[0].is_ascii_alphabetic() && b[1] == b':' && matches!(b[2], b'\\' | b'/')
    };
    system_root
        .and_then(|s| s.into_string().ok())
        .filter(|s| drive_path(s))
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from(r"C:\Windows"))
}

/// The bound app for `--private name`: found as on main, or in Background
/// and Drive, opened first when it has no window yet. `find` is the
/// window lookup, `folder` the instance that owns File Explorer's topmost
/// folder window ([`folder_owner`]), `start` starts a [`Launch`].
#[allow(clippy::too_many_arguments)]
pub fn find_or_open<T: PartialEq>(
    name: &str,
    mode: Mode,
    windows_dir: &Path,
    find: &mut dyn FnMut(&str) -> Result<T, String>,
    folder: &mut dyn FnMut() -> Option<T>,
    start: &mut dyn FnMut(&Launch) -> Result<(), String>,
    wait: Duration,
    poll: Duration,
    note: &mut dyn FnMut(String),
) -> Result<T, String> {
    let launch = match mode {
        Mode::Background | Mode::Drive => launch_for(name, windows_dir),
        _ => None,
    };
    let Some(launch) = launch else {
        return find(name);
    };
    // File Explorer: the process that owns a folder window. Any other app:
    // the name asked for first, then the other names the same app runs as.
    let mut find = |name: &str| {
        if launch.folder {
            return folder().ok_or_else(|| "no File Explorer folder window".to_string());
        }
        let first = find(name);
        if first.is_ok() {
            return first;
        }
        launch
            .also
            .iter()
            .map(|other| find(other))
            .find(Result::is_ok)
            .unwrap_or(first)
    };
    let found = find(name);
    if found.is_ok() {
        return found;
    }
    start(&launch).map_err(|e| format!("{} is not open and could not be opened: {e}", launch.shown))?;
    note(format!(
        "{} was not open, so Freefall opened it to share it",
        launch.shown
    ));
    // Bound only once two reads in a row find the same instance: a starter
    // (Win11's notepad.exe can hand off to the Store Notepad) may show a
    // window of its own and exit (second opinion).
    let deadline = Instant::now() + wait;
    let mut last: Option<T> = None;
    loop {
        std::thread::sleep(poll);
        let why = match find(name) {
            Ok(now) => {
                if last.as_ref() == Some(&now) {
                    return Ok(now);
                }
                last = Some(now);
                "its window kept changing".to_string()
            }
            Err(e) => {
                last = None;
                e
            }
        };
        if Instant::now() >= deadline {
            return Err(format!(
                "Freefall opened {} but no window of it appeared within {} s: {why}",
                launch.shown,
                wait.as_secs()
            ));
        }
    }
}

/// Start `launch` detached, from the Windows folder, without the model keys
/// or the brain's owner token in its environment, and with no console
/// handles of this client. `spawn` starts the command: on Windows one that
/// does not hand the app this client's own standard handles (`win::spawn_alone`).
pub fn start(
    launch: &Launch,
    windows_dir: &Path,
    spawn: impl FnOnce(&mut std::process::Command) -> std::io::Result<()>,
) -> Result<(), String> {
    use std::process::{Command, Stdio};
    let mut cmd = Command::new(&launch.program);
    cmd.args(&launch.args)
        .current_dir(windows_dir)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null());
    for (key, _) in std::env::vars_os() {
        let k = key.to_string_lossy().to_uppercase();
        if k.ends_with("_API_KEY") || k.starts_with("FREEFALL_OWNER_") {
            cmd.env_remove(&key);
        }
    }
    spawn(&mut cmd).map_err(|e| format!("{}: {e}", launch.program.display()))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::cell::RefCell;

    fn win() -> PathBuf {
        PathBuf::from(r"C:\Windows")
    }

    #[test]
    fn the_apps_background_opens_start_from_the_windows_folder_only() {
        let notepad = launch_for("notepad", &win()).unwrap();
        assert_eq!(notepad.program, win().join("System32").join("notepad.exe"));
        assert_eq!(launch_for("Notepad.exe", &win()), Some(notepad));
        assert_eq!(
            launch_for("CalculatorApp", &win()).unwrap().program,
            win().join("System32").join("calc.exe")
        );
        let settings = launch_for("SystemSettings", &win()).unwrap();
        assert_eq!(
            (settings.program, settings.args),
            (win().join("explorer.exe"), vec!["ms-settings:".to_string()])
        );
        assert!(launch_for("explorer", &win()).unwrap().folder);
        // Nothing else, and never a name with a folder of its own.
        for other in ["cmd", "powershell", "calc", "x", "", "notepad\\", "explorer.exe.lnk"] {
            assert_eq!(launch_for(other, &win()), None, "{other}");
        }
        // A path keeps only its file name: the program still comes from the Windows folder.
        assert_eq!(
            launch_for(r"D:\tools\notepad.exe", &win()).unwrap().program,
            win().join("System32").join("notepad.exe")
        );
    }

    #[test]
    fn only_a_visible_explorer_folder_window_counts() {
        let w = |pid, class: &str, visible, cloaked| RawWindow {
            pid,
            class: class.into(),
            visible,
            cloaked,
            ..RawWindow::default()
        };
        let image = |pid: u32| match pid {
            1 => Some(r"C:\Windows\explorer.exe".to_string()),
            _ => Some(r"C:\Tools\other.exe".to_string()),
        };
        let shell = [w(1, "Progman", true, false), w(1, "Shell_TrayWnd", true, false)];
        assert_eq!(folder_owner(&shell, &image), None);
        assert_eq!(folder_owner(&[w(1, "CabinetWClass", true, false)], &image), Some(1));
        assert_eq!(
            folder_owner(&[w(1, "CabinetWClass", false, false)], &image),
            None,
            "hidden"
        );
        assert_eq!(
            folder_owner(&[w(1, "CabinetWClass", true, true)], &image),
            None,
            "another desktop"
        );
        assert_eq!(
            folder_owner(&[w(2, "CabinetWClass", true, false)], &image),
            None,
            "not explorer.exe"
        );
    }

    #[test]
    fn file_explorer_in_a_separate_process_binds_the_folder_windows_process() {
        // "Launch folder windows in a separate process": the shell (pid 1)
        // draws the taskbar on top; the folder window is pid 3's.
        let w = |pid, class: &str| RawWindow {
            pid,
            class: class.into(),
            visible: true,
            ..RawWindow::default()
        };
        let image = |pid: u32| match pid {
            1 | 3 => Some(r"C:\Windows\explorer.exe".to_string()),
            _ => Some(r"C:\Tools\other.exe".to_string()),
        };
        let raws = [
            w(1, "Shell_TrayWnd"),
            w(2, "CabinetWClass"),
            w(1, "Progman"),
            w(3, "CabinetWClass"),
        ];
        assert_eq!(folder_owner(&raws, &image), Some(3));
        // find_or_open binds that process, never the shell's topmost window.
        let got = find_or_open(
            "explorer",
            Mode::Background,
            &win(),
            &mut |_: &str| Ok::<u32, String>(1),
            &mut || folder_owner(&raws, &image),
            &mut |_: &Launch| panic!("a folder window is open: nothing starts"),
            Duration::from_millis(30),
            Duration::from_millis(1),
            &mut |_| {},
        );
        assert_eq!(got, Ok(3));
    }

    #[test]
    fn the_windows_folder_comes_from_system_root_when_it_is_absolute() {
        assert_eq!(windows_dir(Some(r"D:\Win".into())), PathBuf::from(r"D:\Win"));
        assert_eq!(windows_dir(Some("relative".into())), win());
        assert_eq!(windows_dir(None), win());
    }

    /// A window lookup that finds the app after `starts` starts.
    fn run(
        mode: Mode,
        name: &str,
        found_after_start: bool,
        folder: bool,
    ) -> (Result<u32, String>, Vec<Launch>, Vec<String>) {
        let started = RefCell::new(Vec::new());
        let mut notes = Vec::new();
        let mut find = |_: &str| {
            if found_after_start && !started.borrow().is_empty() {
                Ok(7)
            } else {
                Err("no visible window of an app named it; start it first".to_string())
            }
        };
        let mut folder = || folder.then_some(7);
        let mut start = |l: &Launch| {
            started.borrow_mut().push(l.clone());
            Ok(())
        };
        let got = find_or_open(
            name,
            mode,
            &win(),
            &mut find,
            &mut folder,
            &mut start,
            Duration::from_millis(30),
            Duration::from_millis(1),
            &mut |n| notes.push(n),
        );
        (got, started.into_inner(), notes)
    }

    #[test]
    fn background_opens_a_known_app_that_is_not_running_and_binds_it() {
        let (got, started, notes) = run(Mode::Background, "CalculatorApp", true, false);
        assert_eq!(got, Ok(7));
        assert_eq!(started.len(), 1);
        assert_eq!(notes, ["Calculator was not open, so Freefall opened it to share it"]);
        let (got, started, _) = run(Mode::Drive, "notepad", true, false);
        assert_eq!((got, started.len()), (Ok(7), 1));
    }

    #[test]
    fn calculator_on_windows_server_binds_the_classic_win32calc() {
        // On a Windows Server 2025 test machine calc.exe started win32calc, and the bind
        // waited 20 s for a CalculatorApp that never came.
        let started = RefCell::new(0);
        let asked = RefCell::new(Vec::new());
        let mut find = |n: &str| {
            asked.borrow_mut().push(n.to_string());
            if n == "win32calc" && *started.borrow() > 0 {
                Ok::<u32, String>(9)
            } else {
                Err(format!("no visible window of an app named {n:?}; start it first"))
            }
        };
        let got = find_or_open(
            "CalculatorApp",
            Mode::Background,
            &win(),
            &mut find,
            &mut || None,
            &mut |_: &Launch| {
                *started.borrow_mut() += 1;
                Ok(())
            },
            Duration::from_millis(30),
            Duration::from_millis(1),
            &mut |_| {},
        );
        assert_eq!((got, *started.borrow()), (Ok(9), 1));
        assert_eq!(
            asked.borrow()[..2],
            ["CalculatorApp", "win32calc"],
            "the asked name first"
        );
        // Only Calculator has another name: Notepad never binds win32calc.
        assert!(launch_for("notepad", &win()).unwrap().also.is_empty());
    }

    #[test]
    fn dry_run_guide_and_unknown_apps_never_start_anything() {
        for mode in [Mode::DryRun, Mode::Guide] {
            let (got, started, notes) = run(mode, "notepad", true, false);
            assert!(got.unwrap_err().contains("start it first"));
            assert!(started.is_empty() && notes.is_empty());
        }
        let (got, started, _) = run(Mode::Background, "mspaint", true, false);
        assert!(got.unwrap_err().contains("start it first") && started.is_empty());
    }

    #[test]
    fn a_window_that_never_comes_says_so_after_the_wait() {
        let (got, started, _) = run(Mode::Background, "notepad", false, false);
        let err = got.unwrap_err();
        assert!(
            err.starts_with("Freefall opened Notepad but no window of it appeared within 0 s"),
            "{err}"
        );
        assert_eq!(started.len(), 1, "started once, not on every poll");
    }

    #[test]
    fn file_explorer_counts_as_open_only_with_a_folder_window() {
        // The shell's windows are found, but no folder window: open one.
        let started = RefCell::new(0);
        let mut find = |_: &str| Ok::<u32, String>(1);
        let mut folder = || (*started.borrow() > 0).then_some(4);
        let mut start = |_: &Launch| {
            *started.borrow_mut() += 1;
            Ok(())
        };
        let got = find_or_open(
            "explorer",
            Mode::Background,
            &win(),
            &mut find,
            &mut folder,
            &mut start,
            Duration::from_millis(30),
            Duration::from_millis(1),
            &mut |_| {},
        );
        assert_eq!((got, *started.borrow()), (Ok(4), 1), "the folder window's process");
        // With a folder window already open, nothing starts.
        let mut starts = 0;
        let got = find_or_open(
            "explorer",
            Mode::Background,
            &win(),
            &mut |_: &str| Ok::<u32, String>(1),
            &mut || Some(4),
            &mut |_: &Launch| {
                starts += 1;
                Ok(())
            },
            Duration::from_millis(30),
            Duration::from_millis(1),
            &mut |_| {},
        );
        assert_eq!((got, starts), (Ok(4), 0));
    }
}
