//! The deny patterns stay linear on adversarial input in the Rust engine
//! (review of #321). Same list and rules as
//! tests/test_gate_backtracking.py: every prefix with every unit of
//! fixtures/backtracking.json, repeated n times and to the 2,000-character
//! cap. A search must not grow faster than linear, must not hit the
//! backtrack limit (an error, which denies where Python may allow), and in a
//! release build must finish in a few ms at the cap.
//!
//! Two sets, picked by `FREEFALL_BACKTRACKING` (`make ci-rust` passes
//! `BACKTRACKING`; CI sets `pr` on pull requests). Both run every check on
//! every prefix with every unit: no pattern is left out.
//! - The full set (unset or `full`; pushes to main, the nightly run, local
//!   `make ci-rust`): each case is timed as below.
//! - The pull request set (`pr`): each case's half cap to cap pair is timed
//!   once, best of [`PR_RUNS`], and that pair gives the cap time too. The
//!   x 40 to x 80 pair runs only when the half cap and the cap answer
//!   differ (no half cap to cap pair). A pair or a cap time that fails this
//!   first try is retried exactly as in the full set (see [`fails_again`]),
//!   so a real regression fails in both sets. In a debug build the
//!   backtrack-limit test is left to the release step, which runs it on the
//!   same cases (the limit counts steps, so the build does not change it).

use std::path::PathBuf;
use std::thread::sleep;
use std::time::{Duration, Instant};

use freefall_gate::agent::{agent_search, starts_freefall_agent};
use freefall_gate::deny::{deny_text, normalize_for_deny, windows_asks, windows_deny_text};
use serde_json::Value;

/// Below this a timing is mostly noise, so growth is not judged on it.
const FLOOR_MS: f64 = 0.5;
/// Linear growth doubles the time when the input doubles; quadratic is 4x.
const MAX_RATIO: f64 = 3.0;
/// The slowest case at the cap, release build. M-series Mac: about 5 ms.
/// Linux and the rest: 13 to 15 ms on an idle 4-core AMD EPYC, and 15.6 to
/// 21.4 ms on the dev CI runners under load (windows "cmd /c " with the
/// units "/" and "\", which grow linearly: 6.6 ms at 1,000 characters, 89
/// ms at 16,000), so the cap there is about twice the loaded time. The
/// growth check above is the main guard; this one catches a slow pattern.
const CAP_MS: f64 = if cfg!(target_os = "macos") { 15.0 } else { 40.0 };
/// A search this slow at a small size is exponential: fail before larger ones.
const ABORT_MS: f64 = 500.0;
/// One case (a check on a prefix and a unit, every timing and retry) over
/// this fails: as tests/test_gate_backtracking.py's CASE_S.
const CASE_S: f64 = 10.0;
/// The whole sweep over this fails: the full set takes 10 to 12 minutes on
/// the dev CI runners, the pull request set about a quarter of that.
const FULL_BUDGET_S: f64 = 1800.0;
const PR_BUDGET_S: f64 = 600.0;
/// The pull request set's first try: best of this many runs per text.
const PR_RUNS: usize = 3;

/// Which set runs (see the module comment).
#[derive(Clone, Copy, PartialEq, Debug)]
enum Set {
    Full,
    Pr,
}

fn set() -> Set {
    match std::env::var("FREEFALL_BACKTRACKING").as_deref() {
        Ok("pr") => Set::Pr,
        Ok("full" | "") | Err(_) => Set::Full,
        Ok(other) => panic!("FREEFALL_BACKTRACKING={other:?}: want pr or full"),
    }
}

/// A check: Python deny_text after normalize_for_deny, windows_deny, or the
/// typed Freefall agent rule.
type Check = fn(&str) -> bool;

fn ms(check: Check, text: &str, runs: usize) -> f64 {
    (0..runs)
        .map(|_| {
            let start = Instant::now();
            check(text);
            start.elapsed().as_secs_f64() * 1000.0
        })
        .fold(f64::INFINITY, f64::min)
}

/// Best of `runs` for each text, the runs taken in turn: a burst of other
/// work on the machine slows both texts alike instead of only the bigger one.
fn ms_pair(check: Check, small: &str, big: &str, runs: usize) -> (f64, f64) {
    (0..runs).fold((f64::INFINITY, f64::INFINITY), |(s, b), _| {
        (s.min(ms(check, small, 1)), b.min(ms(check, big, 1)))
    })
}

/// Best-of runs for each try: a pair or a cap time fails only when every
/// try fails (other work on the machine makes single timings noisy).
const TRIES: [usize; 3] = [5, 15, 31];
/// A pair or a cap time fails when every try of the first round fails, as
/// before, and every try of at least one of the next two rounds fails too,
/// each after a longer pause: load that lasts through one round (public
/// #432: a busy CI runner) seldom lasts into the next. A pair that passes
/// the first round returns at once, so a passing case costs what it did,
/// and a real super-linear search is caught about as often as before.
const ROUNDS: u32 = 3;
const PAUSE: Duration = Duration::from_millis(250);

/// True when `fails` holds on every try of the first round and of at least
/// one later round.
fn fails_again(mut fails: impl FnMut(usize) -> bool) -> bool {
    let mut round = |n: u32| {
        sleep(PAUSE * n);
        TRIES.iter().all(|&runs| fails(runs))
    };
    round(0) && (1..ROUNDS).any(round)
}

/// Whether the bigger text's time grows faster than linear.
fn too_steep(s: f64, b: f64) -> bool {
    b > FLOOR_MS && b > MAX_RATIO * s.max(FLOOR_MS / 2.0)
}

/// The two timings of the last failing try when the bigger text grows
/// faster than linear (see [`fails_again`]).
fn grows(check: Check, small: &str, big: &str) -> Option<(f64, f64)> {
    let mut last = (0.0, 0.0);
    let failed = fails_again(|runs| {
        let (s, b) = ms_pair(check, small, big, runs);
        last = (s, b);
        too_steep(s, b)
    });
    failed.then_some(last)
}

/// The pull request set's pair: `first` is a try already taken (best of
/// [`PR_RUNS`]). It passes when that try passes; when it fails, the pair is
/// judged as [`grows`] judges it, every try and round, so only the cost of a
/// passing pair is smaller.
fn grows_after(check: Check, small: &str, big: &str, first: (f64, f64)) -> Option<(f64, f64)> {
    if too_steep(first.0, first.1) {
        grows(check, small, big)
    } else {
        None
    }
}

/// One run: the time and the answer.
fn timed(check: Check, text: &str) -> (f64, bool) {
    let start = Instant::now();
    let answer = check(text);
    (start.elapsed().as_secs_f64() * 1000.0, answer)
}

/// [`ms_pair`] and both answers, which the runs give (no extra run).
fn ms_pair_answers(check: Check, small: &str, big: &str, runs: usize) -> ((f64, f64), (bool, bool)) {
    let (mut best, mut answers) = ((f64::INFINITY, f64::INFINITY), (false, false));
    for _ in 0..runs {
        let ((s, a), (b, c)) = (timed(check, small), timed(check, big));
        best = (best.0.min(s), best.1.min(b));
        answers = (a, c);
    }
    (best, answers)
}

/// The cases' inputs, from fixtures/backtracking.json.
struct Fixture {
    prefixes: Vec<String>,
    units: Vec<String>,
    sizes: Vec<usize>,
    cap: usize,
}

fn fixture() -> Fixture {
    let p = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/backtracking.json");
    let data: Value = serde_json::from_str(&std::fs::read_to_string(p).unwrap()).unwrap();
    let strs = |k: &str| -> Vec<String> {
        data[k]
            .as_array()
            .unwrap()
            .iter()
            .map(|v| v.as_str().unwrap().to_string())
            .collect()
    };
    Fixture {
        prefixes: strs("prefixes"),
        units: strs("units"),
        sizes: data["sizes"]
            .as_array()
            .unwrap()
            .iter()
            .map(|v| v.as_u64().unwrap() as usize)
            .collect(),
        cap: data["cap"].as_u64().unwrap() as usize,
    }
}

/// One case: `check` on `prefix` and `unit` repeated. Pushes each failure to
/// `slow` and returns the time at the cap (best of the first try).
fn case(set: Set, check: Check, label: &str, prefix: &str, unit: &str, f: &Fixture, slow: &mut Vec<String>) -> f64 {
    let text = |n: usize| format!("{prefix}{}", unit.repeat(n));
    if let Some(&n) = f.sizes.iter().find(|&&n| ms(check, &text(n), 1) > ABORT_MS) {
        slow.push(format!("{label} x {n}: over {ABORT_MS} ms"));
        return 0.0;
    }
    let last = f.sizes.len() - 1;
    let small_pair = (text(f.sizes[last - 1]), text(f.sizes[last]), "x 40 to x 80");
    let (half_text, cap_text) = (whole(prefix, unit, f.cap / 2), whole(prefix, unit, f.cap));
    let at_cap = match set {
        Set::Full => {
            let mut pairs = vec![small_pair];
            // Only runs with the same answer compare: a match ends early.
            if check(&half_text) == check(&cap_text) {
                pairs.push((half_text, cap_text.clone(), "half cap to cap"));
            }
            for (small, big, what) in pairs {
                if let Some((s, b)) = grows(check, &small, &big) {
                    slow.push(format!("{label}: {what} {s:.2} -> {b:.2} ms"));
                }
            }
            ms(check, &cap_text, TRIES[0])
        }
        Set::Pr => {
            let (first, (a, b)) = ms_pair_answers(check, &half_text, &cap_text, PR_RUNS);
            let found = if a == b {
                grows_after(check, &half_text, &cap_text, first).map(|g| (g, "half cap to cap"))
            } else {
                let (small, big, what) = small_pair;
                grows(check, &small, &big).map(|g| (g, what))
            };
            if let Some(((s, b), what)) = found {
                slow.push(format!("{label}: {what} {s:.2} -> {b:.2} ms"));
            }
            first.1
        }
    };
    // The full set times the cap on its own; the pull request set's first
    // try is the cap time it already has.
    let over = |runs: usize| ms(check, &cap_text, runs) > CAP_MS;
    let failed = !cfg!(debug_assertions)
        && match set {
            Set::Full => fails_again(over),
            Set::Pr => at_cap > CAP_MS && fails_again(over),
        };
    if failed {
        slow.push(format!("{label}: {at_cap:.1} ms at the cap (cap {CAP_MS} ms)"));
    }
    at_cap
}

/// The prefix and as many whole units as fit in `length` characters.
fn whole(prefix: &str, unit: &str, length: usize) -> String {
    let n = (length.saturating_sub(prefix.chars().count()) / unit.chars().count()).max(1);
    format!("{prefix}{}", unit.repeat(n))
}

fn deny(t: &str) -> bool {
    deny_text(&normalize_for_deny(t))
}

/// The typed Freefall agent rule (agent.rs): denies or asks, or neither.
fn agent(t: &str) -> bool {
    starts_freefall_agent(t).is_some()
}

#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "timing: make ci-rust and test-gate-parity run it with --release"
)]
fn every_deny_pattern_stays_linear_on_adversarial_repeats() {
    let set = set();
    let f = fixture();
    let checks: [(&str, Check); 4] = [
        ("deny", deny),
        ("windows", windows_deny_text),
        ("windows_ask", windows_asks),
        ("agent", agent),
    ];
    let budget = if set == Set::Pr { PR_BUDGET_S } else { FULL_BUDGET_S };
    let sweep = Instant::now();
    let (mut slow, mut cases) = (vec![], 0usize);
    let mut worst = (0.0, String::new());
    for prefix in &f.prefixes {
        for unit in &f.units {
            for (name, check) in checks {
                let label = format!("{name} {prefix:?} + {unit:?}");
                let start = Instant::now();
                let at_cap = case(set, check, &label, prefix, unit, &f, &mut slow);
                let took = start.elapsed().as_secs_f64();
                if took > CASE_S {
                    slow.push(format!("{label}: the case took {took:.1} s (limit {CASE_S} s)"));
                }
                if at_cap > worst.0 {
                    worst = (at_cap, label);
                }
                cases += 1;
            }
        }
    }
    let took = sweep.elapsed().as_secs_f64();
    eprintln!(
        "{set:?} set: {cases} cases in {took:.1} s; slowest at the cap: {:.2} ms, {}",
        worst.0, worst.1
    );
    assert_eq!(
        cases,
        f.prefixes.len() * f.units.len() * checks.len(),
        "every case runs in every set"
    );
    if took > budget {
        slow.push(format!("the {set:?} set took {took:.0} s (limit {budget} s)"));
    }
    assert!(slow.is_empty(), "{}", slow.join("\n"));
}

/// Quadratic on purpose: every character against every other one.
fn quadratic(t: &str) -> bool {
    let b = t.as_bytes();
    let mut same = 0usize;
    for &x in b {
        for &y in b {
            same += usize::from(std::hint::black_box(x == y));
        }
    }
    std::hint::black_box(same) == 0
}

/// The pauses, rounds and interleaving above must not hide real growth. The
/// text triples here, so a quadratic grows 9x against the 3x limit and
/// noise on a busy machine cannot bring it under (doubling gives 4x, close
/// enough to 3x that a loaded run can read under it on one try).
#[test]
#[cfg_attr(
    debug_assertions,
    ignore = "timing: make ci-rust and test-gate-parity run it with --release"
)]
fn the_growth_check_still_catches_a_quadratic_search() {
    let (small, big) = ("a".repeat(1500), "a".repeat(4500));
    let grown = grows(quadratic, &small, &big);
    assert!(grown.is_some(), "a quadratic search passed the growth check");
    // The pull request set's first try, then its retries.
    let first = ms_pair(quadratic, &small, &big, PR_RUNS);
    let grown = grows_after(quadratic, &small, &big, first);
    assert!(
        grown.is_some(),
        "a quadratic search passed the pull request set's growth check"
    );
}

/// The backtrack limit is an error, which denies: none of these may hit it,
/// in the deny patterns or in the agent patterns (agent.rs).
#[test]
fn no_adversarial_repeat_reaches_the_backtrack_limit() {
    // 90 to 120 s in a debug build on the dev CI runners, 18 s in release.
    if cfg!(debug_assertions) && set() == Set::Pr {
        eprintln!("pull request set: the release step (make ci-rust) runs this test");
        return;
    }
    let f = fixture();
    for prefix in &f.prefixes {
        for unit in &f.units {
            let t = whole(prefix, unit, f.cap);
            assert!(
                freefall_gate::deny::deny_search(&normalize_for_deny(&t)).is_ok(),
                "deny {t:?}"
            );
            assert!(freefall_gate::deny::windows_search(&t).is_ok(), "windows {t:?}");
            assert!(agent_search(&t).is_ok(), "agent {t:?}");
        }
    }
}
