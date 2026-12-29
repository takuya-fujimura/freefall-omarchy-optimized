#!/usr/bin/env bash
# Public issue #3523 by hzeroyuke: Linux Background typing passes AT-SPI
# EditableText.InsertText a character count (clients/linux/src/atspi_dbus.rs),
# so GTK 3 (counts UTF-8 bytes) cuts Chinese and emoji text short and Qt 6
# (counts UTF-16 code units) mis-sizes it, while each insert still reports
# ax-insert. The dev port is public PR #953 by hzeroyuke (which includes
# E55BOMB's #2004 commit): one commit on dev main.
# Runs the Xvfb e2e tests (GTK 3 window and the opt-in Qt 6 QLineEdit) before
# and after the port, then cargo fmt, clippy and the clients workspace tests,
# keys unset. Cargo is offline (vendored crates); apt-get is the only network.
# Runs ONLY on a throwaway Ubuntu 24.04 box with no credentials in its
# environment, never a workstation or a shared machine. Delete the box as soon
# as this ends.
#
#   DEVMAIN  dev main at the PR's base
#   PORT     DEVMAIN + the #953 port (README, e2e.sh, qt_fixture.py,
#            atspi_dbus.rs, xvfb_e2e.rs)
# This script is committed one commit after PORT. That commit only adds this
# file, so PORT stays pinned to the code commit and the three trees tested are
# exactly the code under review.
#
# Expected (Ubuntu 24.04: GTK 3.24.41, Qt 6.4.2, at-spi2-core 2.52, as #3523):
#  1. BEFORE: PORT's tests, fixtures and e2e.sh with DEVMAIN's atspi_dbus.rs
#     (character count), FREEFALL_QT_E2E=1: xvfb_end_to_end FAILS (timed out
#     waiting for Name to contain exactly "Ada 李明🙂") and qt_insert_text
#     FAILS (QLineEdit after inserting " 🙂!": "café 🙂" instead of "café 🙂!").
#  2. BYTES (public #3063's approach): as 1 but DEVMAIN's atspi_dbus.rs sends
#     text.len(): xvfb_end_to_end passes, qt_insert_text FAILS (after inserting
#     "café"; Qt reads past the string). Shows why #3063 alone is not enough.
#  3. AFTER: PORT, FREEFALL_QT_E2E=1: both tests pass.
#  4. PORT: freefall-linux crate tests pass, including
#     insert_length_uses_bytes_except_for_qt_utf16_units and
#     unknown_toolkit_only_allows_unambiguous_lengths; cargo fmt --check and
#     clippy -D warnings clean; workspace cargo test passes. CI's rust job also
#     sets FREEFALL_PYTHON to a brain venv; this run has none, so a test that
#     needs the real brain may fail here: failing names go in out/summary.txt.
#
# Input, copied onto the machine next to this script (no credentials in either):
#  1. issue3523.bundle, made on the host from a dev checkout:
#       git fetch <remote> main <this PR's branch>
#       git branch -f r-devmain $DEVMAIN; git branch -f r-port $PORT   (SHAs below)
#       git bundle create issue3523.bundle r-devmain r-port
#       git branch -D r-devmain r-port
#  2. issue3523-vendor.tgz, every crate of clients/Cargo.lock (the same lock at both
#     SHAs), made on the host from the PORT checkout:
#       cd clients && cargo vendor --locked --versioned-dirs /tmp/v/vendor
#       tar czf issue3523-vendor.tgz -C /tmp/v vendor
# Copy this script into a folder with the bundle and the vendor tarball, copy
# that folder onto the box, and run it from there (allow up to an hour):
#   bash ./xvfb_3523.sh
# Needs Ubuntu 24.04 (apt-get with sudo or as root), git, cargo with rustfmt
# and clippy (CI pins 1.98.1: used when rustup has it, else the box's default;
# the version goes in out/heads.txt). Copy back issue3523-out.tgz.
set -euo pipefail
DEVMAIN=${DEVMAIN:-ba03fc7a9227abc8ae0b839b326961de03b48364}   # dev main at the PR's base
PORT=${PORT:-f899b87b13ffd84f041dacc41ad27d307754869f}         # the PR's code commit
for v in $(env | grep -o '^[A-Za-z_]*_API_KEY' || true); do unset "$v"; done
unset ASCII_TOKEN ASCII_API_URL ASCII_PORT GH_TOKEN GITHUB_TOKEN OPENAI_BASE_URL ANTHROPIC_BASE_URL
n=$(env | grep -cE "_API_KEY|^ASCII_(TOKEN|API_URL|PORT)=|^(GH|GITHUB)_TOKEN=" || true)
[[ $n == 0 ]] || { echo "FATAL: $n key variables still set" >&2; exit 3; }
export CARGO_NET_OFFLINE=true CARGO_TERM_COLOR=never

HERE=$(pwd); OUT=$HERE/out; W=$HERE/work; rm -rf "$OUT" "$W"; mkdir -p "$OUT" "$W"
[[ -f $HERE/issue3523-vendor.tgz ]] || { echo "FATAL: issue3523-vendor.tgz missing (see the header)" >&2; exit 2; }

# System packages: as CI's linux-e2e job, plus PyQt6 for the Qt entry.
SUDO=(); [[ $(id -u) == 0 ]] || SUDO=(sudo)
export DEBIAN_FRONTEND=noninteractive
"${SUDO[@]}" apt-get update -q > "$OUT/apt.txt" 2>&1
"${SUDO[@]}" apt-get install -y -q --no-install-recommends xvfb at-spi2-core dbus dbus-x11 \
  python3-gi gir1.2-gtk-3.0 python3-pyqt6 qt6-qpa-plugins >> "$OUT/apt.txt" 2>&1

tar xzf "$HERE/issue3523-vendor.tgz" -C "$W"
git clone -q "$HERE/issue3523.bundle" "$W/repo" && cd "$W/repo"
for r in "$DEVMAIN" "$PORT"; do
  [[ $(git rev-parse --verify --quiet "$r^{commit}") == "$r" ]] || { echo "FATAL: missing $r in bundle" >&2; exit 2; }
done
[[ $(git rev-parse "$PORT^") == "$DEVMAIN" ]] || { echo "FATAL: PORT's parent is not DEVMAIN" >&2; exit 2; }
F=clients/linux/src/atspi_dbus.rs
[[ $(git diff --name-only "$DEVMAIN" "$PORT" | tr '\n' ' ') == \
   "clients/README.md clients/linux/fixtures/qt_fixture.py clients/linux/scripts/e2e.sh $F clients/linux/tests/xvfb_e2e.rs " ]] \
  || { echo "FATAL: unexpected files changed" >&2; exit 2; }
git diff --quiet "$DEVMAIN" "$PORT" -- clients/Cargo.lock || { echo "FATAL: Cargo.lock differs" >&2; exit 2; }

mkdir -p clients/.cargo   # vendored crates only (untracked, survives the checkouts below)
printf '[source.crates-io]\nreplace-with = "vendored-sources"\n\n[source.vendored-sources]\ndirectory = "%s"\n' \
  "$W/vendor" > clients/.cargo/config.toml
TC=()
if command -v rustup >/dev/null && rustup toolchain list 2>/dev/null | grep -q '^1\.98\.1'; then
  TC=(+1.98.1); export RUSTUP_TOOLCHAIN=1.98.1   # e2e.sh calls cargo itself
fi
export CARGO_TARGET_DIR=$W/target
cargo() { command cargo ${TC[@]+"${TC[@]}"} "$@"; }
{ echo "devmain $DEVMAIN"; echo "port $PORT"; uname -a; grep PRETTY /etc/os-release || true; cargo --version
  cargo clippy --version || true; cargo fmt --version || true; /usr/bin/python3 -V
  dpkg-query -W -f '${Package} ${Version}\n' at-spi2-core libgtk-3-0t64 libgtk-3-0 python3-pyqt6 libqt6core6t64 libqt6core6 2>/dev/null || true
} | tee "$OUT/heads.txt"

FAIL=0
say() { echo "$*" | tee -a "$OUT/summary.txt"; }
verdict() { grep -qE "^test $2 \.\.\. $3\$" "$1"; }  # verdict LOG TEST ok|FAILED
e2e() {  # e2e NAME: run the GTK and Qt Xvfb tests on the working tree
  local r=0
  rm -rf .scratch
  env -u FREEFALL_PYTHON FREEFALL_QT_E2E=1 clients/linux/scripts/e2e.sh > "$OUT/$1-e2e.txt" 2>&1 || r=$?
  [[ -d .scratch ]] && cp -r .scratch "$OUT/$1-scratch"
  echo "$r"
}

# ---- 1. BEFORE: the port's tests with dev main's character count
git checkout -q --detach "$PORT"
git show "$DEVMAIN:$F" > "$F"
grep -q 'let length = text.chars().count() as i32;' "$F" || { echo "FATAL: dev main no longer counts chars" >&2; exit 2; }
r=$(e2e before)
say "before (dev main atspi_dbus.rs): exit $r (expected non-zero, both FAILED)"
for t in xvfb_end_to_end qt_insert_text; do
  verdict "$OUT/before-e2e.txt" "$t" FAILED && say "  $t FAILED" || { say "UNEXPECTED: $t did not fail before"; FAIL=1; }
done
grep -qF 'Name to contain exactly "Ada 李明🙂"' "$OUT/before-e2e.txt" || { say "UNEXPECTED: GTK cut not seen before"; FAIL=1; }
grep -qF 'QLineEdit after inserting " 🙂!"' "$OUT/before-e2e.txt" || { say "UNEXPECTED: Qt emoji cut not seen before"; FAIL=1; }

# ---- 2. BYTES: dev main with a UTF-8 byte length (#3063): GTK passes, Qt fails
sed -i 's/let length = text.chars().count() as i32;/let length = text.len() as i32;/' "$F"
r=$(e2e bytes)
say "bytes (text.len(), as public #3063): exit $r (expected non-zero: GTK ok, Qt FAILED)"
verdict "$OUT/bytes-e2e.txt" xvfb_end_to_end ok && say "  xvfb_end_to_end ok" || { say "UNEXPECTED: GTK did not pass with bytes"; FAIL=1; }
verdict "$OUT/bytes-e2e.txt" qt_insert_text FAILED && say "  qt_insert_text FAILED" || { say "UNEXPECTED: Qt did not fail with bytes"; FAIL=1; }
git checkout -q -- "$F"

# ---- 3. AFTER: the port
r=$(e2e after)
say "after (port): exit $r (expected 0, both ok)"; [[ $r == 0 ]] || FAIL=1
for t in xvfb_end_to_end qt_insert_text; do
  verdict "$OUT/after-e2e.txt" "$t" ok && say "  $t ok" || { say "UNEXPECTED: $t did not pass on the port"; FAIL=1; }
done

# ---- 4. PORT: crate tests, fmt, clippy, the whole workspace (as CI's rust job)
M=clients/Cargo.toml
r=0; cargo test --locked --manifest-path "$M" -p freefall-linux > "$OUT/port-linux.txt" 2>&1 || r=$?
say "port freefall-linux: exit $r; $(grep -E '^test result' "$OUT/port-linux.txt" | tr '\n' ' ')"; [[ $r == 0 ]] || FAIL=1
for t in atspi_dbus::tests::insert_length_uses_bytes_except_for_qt_utf16_units \
         atspi_dbus::tests::unknown_toolkit_only_allows_unambiguous_lengths; do
  verdict "$OUT/port-linux.txt" "$t" ok || { say "UNEXPECTED: $t did not pass"; FAIL=1; }
done
r=0; (cd clients && cargo fmt --all -- --check) > "$OUT/port-fmt.txt" 2>&1 || r=$?
say "port cargo fmt --check: exit $r"; [[ $r == 0 ]] || FAIL=1
r=0; cargo clippy --locked --manifest-path "$M" --workspace --all-targets -- -D warnings > "$OUT/port-clippy.txt" 2>&1 || r=$?
say "port cargo clippy -D warnings: exit $r"; [[ $r == 0 ]] || FAIL=1
r=0; cargo test --locked --manifest-path "$M" > "$OUT/port-workspace.txt" 2>&1 || r=$?
p=$(grep -E '^test result' "$OUT/port-workspace.txt" | grep -oE '[0-9]+ passed' | awk '{s+=$1} END {print s+0}')
f=$(grep -E '^test result' "$OUT/port-workspace.txt" | grep -oE '[0-9]+ failed' | awk '{s+=$1} END {print s+0}')
say "port cargo test (workspace): exit $r, $p passed, $f failed"; [[ $r == 0 ]] || FAIL=1
grep -E '^test .* FAILED$' "$OUT/port-workspace.txt" | sed 's/^/  failed: /' | tee -a "$OUT/summary.txt" || true

cd "$HERE"; rm -rf "$W"
echo; cat "$OUT/summary.txt"
tar czf "$HERE/issue3523-out.tgz" -C "$HERE" out   # copy this back, then delete the machine
[[ $FAIL == 0 ]] || { echo "FAIL (see out/summary.txt)" >&2; exit 1; }
echo "PASS"
