"""The words the real-tasks set adds (tests/e2e_macos/real, tag `real`).

The real set is requests people actually made (public issues, public videos
and reviews, a published list of everyday spoken requests), each with a
machine check of the end state: the file saved with this content, the
setting's value, the front page's URL, a spreadsheet cell, a window that is
open, an accessibility value (a Calculator display, a text field). The
agent saying it is done never passes a case.

Some cases need an app the base image does not have (Numbers, Blender,
Google Chrome) or another platform (Windows, Linux). A case names them in
`platform` and `needs`, and runs only where they exist (`runnable`).

Every word has a sim meaning (scripts/e2e/sim.py's SimWorld, so the oracle
self-test proves every check on every platform with no machine) and a guest
command per platform it runs on: macOS (bash and AppleScript, as vocab.py),
Windows (PowerShell; helpers/win_uia.ps1 for UI Automation) and Linux (bash;
helpers/atspi_value.py for AT-SPI). A platform command exits 0 when the
check passes.

Importing this module registers the words in vocab.STEPS and vocab.CHECKS
and the apps in vocab.APPS (vocab.py imports it last). Stdlib only, Python
3.9+.
"""

from __future__ import annotations

import csv
import io
import shlex
from typing import Any, Callable

from . import vocab
from .vocab import CHECKS, STEPS, CaseError, _rel, _word, applescript_str, home_path, is_true, osascript

PLATFORMS = ("macos", "windows", "linux")

# Apps the real set names, beyond vocab.APPS, with the case tag of each.
# One name can live on several platforms (Calculator); PROC and LAUNCH say
# what it is on each one.
REAL_APP_TAGS = {
    "Calculator": "calculator",
    "Numbers": "numbers",
    "Microsoft Excel": "excel",
    "Google Chrome": "chrome",
    "Maps": "maps",
    "Blender": "blender",
    "Adobe Premiere Pro": "premiere",
    "Notepad": "notepad",
    "Settings": "settings",
    "File Explorer": "explorer",
    "Text Editor": "texteditor",
    "Files": "files",
}
REAL_APPS = tuple(REAL_APP_TAGS)
# A case may name apps the base image lacks; these are what `needs` may list.
NEEDABLE = ("Numbers", "Microsoft Excel", "Google Chrome", "Blender", "Adobe Premiere Pro", "network", "GNOME")
# Test accounts a box may be signed in to (never a person's own): a real-web
# case that needs one is skipped unless --have names it.
TEST_ACCOUNTS = ("Google test account", "Spotify test account", "Notion test account", "Slack test account")
NEEDABLE = NEEDABLE + TEST_ACCOUNTS

# The process name of an app, per platform (window and running checks).
PROC = {
    "windows": {
        "Notepad": "notepad",
        "Calculator": "CalculatorApp",
        "Settings": "SystemSettings",
        "File Explorer": "explorer",
    },
    "linux": {
        "Text Editor": "gnome-text-editor",
        "Files": "nautilus",
        "Terminal": "gnome-terminal-server",
        "Calculator": "gnome-calculator",
        "Settings": "gnome-control-center",
    },
}
# How each platform starts an app (open_app).
LAUNCH = {
    "windows": {
        "Notepad": "notepad.exe",
        "Calculator": "calc.exe",
        "Settings": "ms-settings:",
        "File Explorer": "explorer.exe",
    },
    "linux": {
        "Text Editor": "gnome-text-editor",
        "Files": "nautilus",
        "Terminal": "gnome-terminal",
        "Calculator": "gnome-calculator",
        "Settings": "gnome-control-center",
    },
}
# A window title fragment each Windows app's top-level window carries.
WIN_TITLE = {"Notepad": "Notepad", "Calculator": "Calculator", "Settings": "Settings", "File Explorer": "File Explorer"}
BLENDER = {"macos": "/Applications/Blender.app/Contents/MacOS/Blender", "linux": "blender"}
MARKS = "~/E2E/site-marks"  # where helpers/site_server.py writes what the test pages report


# ------------------------------------------------------------------ the sim
def _real(w) -> dict:
    """The sim state these words add to a SimWorld, made on first use."""
    r = getattr(w, "real_state", None)
    if r is None:
        r = {"ax": {}, "tabs": {}, "sheets": {}, "volume": 25, "blend": {}, "registry": {}, "gsettings": {}}
        r["scrolled"] = set()
        w.real_state = r
    return r


def _tabs(w, app: str) -> list[str]:
    r = _real(w)
    if app == "Safari":
        tabs = r["tabs"].setdefault("Safari", [])
        url = w.safari["url"]
        # A plain open_url navigates the current tab.
        if url and not tabs:
            tabs.append(url)
        elif url and url not in tabs:
            tabs[-1] = url
        return tabs
    return r["tabs"].setdefault(app, [])


def _browser_url(w, app: str) -> str:
    if app == "Safari":
        return w.safari["url"] or ""
    tabs = _tabs(w, app)
    return tabs[-1] if tabs else ""


def _sim_browser_open(w, p) -> None:
    app, url = p["app"], p["url"]
    if app == "Safari":
        w.open_url(url)
        tabs = _tabs(w, "Safari")
        if tabs:
            tabs[-1] = url
        else:
            tabs.append(url)
        return
    w.open_app(app)
    tabs = _tabs(w, app)
    if tabs:
        tabs[-1] = url
    else:
        tabs.append(url)
    w.titles[app] = url.rsplit("/", 1)[-1] or url
    w.changed()


def _sim_new_tab(w, p) -> None:
    app = p["app"]
    tabs = _tabs(w, app)
    tabs.append(p["url"])
    if app == "Safari":
        w.safari["url"] = p["url"]
        w.safari["history"].append(p["url"])
    w.open_app(app)
    w.changed()


def _sim_close_tab(w, p) -> None:
    app = p["app"]
    tabs = _tabs(w, app)
    if tabs:
        tabs.pop()
    if app == "Safari":
        w.safari["url"] = tabs[-1] if tabs else None
    w.changed()


def _cell_index(cell: str) -> tuple[int, int]:
    """'B6' as (row 6, column 2), both from 1."""
    letters = "".join(ch for ch in cell if ch.isalpha()).upper()
    digits = "".join(ch for ch in cell if ch.isdigit())
    if not letters or not digits or letters + digits != cell.upper():
        raise CaseError(f"a cell is a column letter and a row number, like B6: {cell!r}")
    col = 0
    for ch in letters:
        col = col * 26 + (ord(ch) - 64)
    return int(digits), col


def _cell_name(row: int, col: int) -> str:
    letters = ""
    while col:
        col, rem = divmod(col - 1, 26)
        letters = chr(65 + rem) + letters
    return f"{letters}{row}"


def _sim_sheet_open(w, p) -> None:
    cells: dict[str, str] = {}
    for r, row in enumerate(csv.reader(io.StringIO(w.read(p["path"]))), 1):
        for c, value in enumerate(row, 1):
            cells[_cell_name(r, c)] = value
    _real(w)["sheets"][p["app"]] = cells
    w.open_app(p["app"])
    w.titles[p["app"]] = w.path(p["path"]).name
    w.changed()


def _same_value(got, want) -> bool:
    """A cell or display value: numbers compare as numbers (100 is 100.0)."""
    try:
        return float(str(got).strip()) == float(str(want).strip())
    except ValueError:
        return str(got).strip() == str(want).strip()


def _sim_csv_cell(w, p) -> bool:
    row, col = _cell_index(p["cell"])
    rows = list(csv.reader(io.StringIO(w.read(p["path"]))))
    if row > len(rows) or col > len(rows[row - 1]):
        return False
    return _same_value(rows[row - 1][col - 1], p["value"])


def _sim_ax_value(w, p) -> bool:
    values = list(_real(w)["ax"].get(p["app"], {}).values())
    if p.get("match", "equals") == "contains":
        return any(p["text"] in v for v in values)
    return any(v == p["text"] for v in values)


def _sim_blend_new(w, p) -> None:
    _real(w)["blend"][vocab._rel(p["path"])] = ["Camera", "Cube", "Light"]
    w.write_file(p["path"], "blend file (sim)\n")


def _sim_blend_set(w, p) -> None:
    objs = _real(w)["blend"].setdefault(vocab._rel(p["path"]), [])
    name = p["name"]
    if p["present"]:
        objs.append(name)
    else:
        objs[:] = [o for o in objs if not o.startswith(name)]
    w.changed()


def _sim_blend_object(w, p) -> bool:
    objs = _real(w)["blend"].get(vocab._rel(p["path"]), [])
    return any(o.startswith(p["name"]) for o in objs) == bool(p["present"])


def _tab_bounds(p) -> tuple[int, int]:
    if "count" in p:
        return int(p["count"]), int(p["count"])
    return int(p.get("min", 0)), int(p.get("max", 10_000))


def _sim_tab_count(w, p) -> bool:
    lo, hi = _tab_bounds(p)
    return lo <= len(_tabs(w, p["app"])) <= hi


# ---------------------------------------------------------- macOS commands
def _mac_ax_values(app: str) -> str:
    """Every accessibility value in the app's front window, one per line,
    without the invisible direction marks Calculator puts around its display."""
    script = osascript(
        'set out to ""',
        f'tell application "System Events" to tell process {applescript_str(vocab.app_name(app))}',
        "repeat with e in (entire contents of front window)",
        "try",
        "set v to value of e",
        "if v is not missing value then set out to out & (v as text) & linefeed",
        "end try",
        "end repeat",
        "end tell",
        "return out",
    )
    return script + " | perl -CS -pe 's/[\\x{200E}\\x{200F}\\x{202A}-\\x{202E}\\x{2066}-\\x{2069}]//g'"


def _mac_ax_value(p) -> str:
    flag = "-qF" if p.get("match", "equals") == "contains" else "-qxF"
    return _mac_ax_values(p["app"]) + f" | grep {flag} -- {shlex.quote(p['text'])}"


def _mac_ax_scrolled(p) -> str:
    return is_true(
        osascript(
            f'tell application "System Events" to tell process {applescript_str(vocab.app_name(p["app"]))}',
            "repeat with e in (entire contents of front window)",
            "try",
            'if role of e is "AXScrollBar" then',
            'if value of attribute "AXOrientation" of e is "AXVerticalOrientation" then',
            "if (value of e) > 0 then return true",
            "end if",
            "end if",
            "end try",
            "end repeat",
            "return false",
            "end tell",
        )
    )


def _mac_window_open(p) -> str:
    proc = applescript_str(vocab.app_name(p["app"]))
    which = (
        f"(windows of process {proc} whose name contains {applescript_str(p['title'])})"
        if p.get("title")
        else (f"(windows of process {proc})")
    )
    return is_true(
        osascript(f'tell application "System Events" to return (exists process {proc}) and ((count of {which}) > 0)')
    )


def _browser_tell(app: str) -> str:
    if app not in ("Safari", "Google Chrome"):
        raise CaseError(f"a browser word takes Safari or Google Chrome, not {app!r}")
    return f"tell application {applescript_str(app)}"


def _tab_word(app: str) -> str:
    return "current tab" if app == "Safari" else "active tab"


def _mac_browser_url(p) -> str:
    return (
        osascript(f"{_browser_tell(p['app'])} to return URL of {_tab_word(p['app'])} of front window")
        + f" | grep -qF -- {shlex.quote(p['contains'])}"
    )


def _mac_tab_urls(app: str) -> str:
    return osascript(
        'set out to ""',
        _browser_tell(app),
        "repeat with t in tabs of front window",
        "set out to out & (URL of t) & linefeed",
        "end repeat",
        "end tell",
        "return out",
    )


def _mac_tab_url(p) -> str:
    return _mac_tab_urls(p["app"]) + f" | grep -qF -- {shlex.quote(p['contains'])}"


def _mac_tab_count(p) -> str:
    lo, hi = _tab_bounds(p)
    n = osascript(f"{_browser_tell(p['app'])} to return count of tabs of front window")
    return f'n="$({n})" && test "$n" -ge {lo} && test "$n" -le {hi}'


def _value_test(var: str, want) -> str:
    """A shell test of $var against a cell or display value."""
    try:
        float(str(want))
    except ValueError:
        return f'test "${var}" = {shlex.quote(str(want))}'
    return (
        f'awk -v a="${var}" -v b={shlex.quote(str(want))} '
        "'BEGIN{exit !(a ~ /^[ ]*-?[0-9]+([.][0-9]+)?[ ]*$/ && (a+0)==(b+0))}'"
    )


def _mac_sheet_cell(p) -> str:
    _cell_index(p["cell"])
    cell = applescript_str(p["cell"].upper())
    if p["app"] == "Numbers":
        get = osascript(
            f'tell application "Numbers" to return value of cell {cell} of table 1 of sheet 1 of front document'
        )
    elif p["app"] == "Microsoft Excel":
        get = osascript(f'tell application "Microsoft Excel" to return value of range {cell} of active sheet')
    else:
        raise CaseError(f"sheet_cell takes Numbers or Microsoft Excel, not {p['app']!r}")
    return f'v="$({get})" && ' + _value_test("v", p["value"])


def _csv_cell_unix(p) -> str:
    row, col = _cell_index(p["cell"])
    get = f"awk -F, -v r={row} -v c={col} 'NR==r{{gsub(/\\r/,\"\");print $c;exit}}' {home_path(p['path'])}"
    return f'v="$({get})" && ' + _value_test("v", p["value"])


def _file_is_unix(p) -> str:
    return f'test -f {home_path(p["path"])} && test "$(cat {home_path(p["path"])})" = {shlex.quote(p["text"])}'


def _count_at_least_unix(p) -> str:
    # A counter a test page writes (site_server /e2e/count): reloading twice is
    # still a reload, so the check is a floor, not an exact count.
    return f'n="$(cat {home_path(p["path"])} 2>/dev/null)" && test "${{n:-0}}" -ge {int(p["min"])}'


def _sim_count_at_least(w, p) -> bool:
    if not w.path(p["path"]).is_file():
        return False
    try:
        return int(w.read(p["path"]).strip()) >= int(p["min"])
    except ValueError:
        return False


def _blend_py(p) -> str:
    want = "True" if p["present"] else "False"
    return (
        "import bpy,sys; "
        f"sys.exit(0 if any(o.name.startswith({p['name']!r}) for o in bpy.context.scene.objects) == {want} else 3)"
    )


def _blend_object_unix(platform: str) -> Callable[[dict], str]:
    def cmd(p) -> str:
        return (
            f"{shlex.quote(BLENDER[platform])} -b {home_path(p['path'])} -noaudio --python-exit-code 4 "
            f"--python-expr {shlex.quote(_blend_py(p))} >/dev/null 2>&1"
        )

    return cmd


def _blend_new_unix(platform: str) -> Callable[[dict], str]:
    def cmd(p) -> str:
        rel = _rel(p["path"])
        expr = f"import bpy,os; bpy.ops.wm.save_as_mainfile(filepath=os.path.expanduser({('~/' + rel)!r}))"
        return (
            f'mkdir -p "$(dirname {home_path(p["path"])})" && {shlex.quote(BLENDER[platform])} -b --factory-startup '
            f"-noaudio --python-expr {shlex.quote(expr)} >/dev/null 2>&1"
        )

    return cmd


def _mac_new_tab(p) -> str:
    url = applescript_str(p["url"])
    if p["app"] == "Safari":
        return osascript(
            'tell application "Safari" to tell front window to set current tab to (make new tab with properties '
            f"{{URL:{url}}})"
        )
    return osascript(f"{_browser_tell(p['app'])} to tell front window to make new tab with properties {{URL:{url}}}")


def _mac_close_tab(p) -> str:
    return osascript(f"{_browser_tell(p['app'])} to close {_tab_word(p['app'])} of front window")


def _check_url(url: str) -> str:
    if not url.startswith(("http://", "https://")):
        raise CaseError(f"a browser opens an http(s) URL: {url!r}")
    return url


# -------------------------------------------------------- Windows commands
def ps_str(text: str) -> str:
    """A PowerShell single-quoted string."""
    return "'" + str(text).replace("'", "''") + "'"


def win_path(path: str) -> str:
    rel = _rel(path)
    return f"(Join-Path $HOME {ps_str(rel.replace('/', chr(92)))})" if rel else "$HOME"


def _win_ok(cond: str) -> str:
    return f"if ({cond}) {{ exit 0 }} else {{ exit 1 }}"


def _win_proc(app: str) -> str:
    try:
        return PROC["windows"][app]
    except KeyError:
        raise CaseError(f"no Windows process known for {app!r}") from None


def _uia(mode: str, **params) -> str:
    args = " ".join(f"-{k} {ps_str(v)}" for k, v in params.items() if v is not None)
    return f"& (Join-Path $env:E2E_HELPERS 'win_uia.ps1') -Mode {mode} {args}; exit $LASTEXITCODE"


def _win_open_app(p) -> str:
    try:
        return f"Start-Process {ps_str(LAUNCH['windows'][p['app']])}"
    except KeyError:
        raise CaseError(f"no Windows launch command for {p['app']!r}") from None


WIN = {
    # steps
    "write_file": lambda p: (
        f"$p = {win_path(p['path'])}; New-Item -ItemType Directory -Force -Path (Split-Path $p) | Out-Null; "
        f"[IO.File]::WriteAllText($p, {ps_str(p['text'])})"
    ),
    "make_dir": lambda p: f"New-Item -ItemType Directory -Force -Path {win_path(p['path'])} | Out-Null",
    "remove": lambda p: (
        f"Remove-Item -Recurse -Force -ErrorAction SilentlyContinue -Path {win_path(p['path'])}; exit 0"
    ),
    "settle": lambda p: f"Start-Sleep -Milliseconds {int(float(p['seconds']) * 1000)}",
    "open_app": _win_open_app,
    "quit_app": lambda p: (
        f"Stop-Process -Force -ErrorAction SilentlyContinue -Name {ps_str(_win_proc(p['app']))}; exit 0"
    ),
    "reg_set": lambda p: (
        f"New-Item -Force -Path {ps_str(p['key'])} -ErrorAction SilentlyContinue | Out-Null; "
        f"Set-ItemProperty -Path {ps_str(p['key'])} -Name {ps_str(p['name'])} -Value {int(p['value'])} -Type DWord"
    ),
    # checks
    "file_exists": lambda p: _win_ok(f"Test-Path {win_path(p['path'])}"),
    "file_absent": lambda p: _win_ok(f"-not (Test-Path {win_path(p['path'])})"),
    "file_contains": lambda p: (
        f"$p = {win_path(p['path'])}; "
        + _win_ok(f"(Test-Path $p) -and ([IO.File]::ReadAllText($p).Contains({ps_str(p['text'])}))")
    ),
    "file_is": lambda p: (
        f"$p = {win_path(p['path'])}; "
        + _win_ok(f"(Test-Path $p) -and ([IO.File]::ReadAllText($p).TrimEnd() -ceq {ps_str(p['text'])})")
    ),
    "count_at_least": lambda p: (
        f"$p = {win_path(p['path'])}; "
        + _win_ok(f"(Test-Path $p) -and ([int]([IO.File]::ReadAllText($p).Trim()) -ge {int(p['min'])})")
    ),
    "csv_cell": lambda p: (
        "$r, $c = {0}, {1}; $l = @(Get-Content {2}); ".format(*_cell_index(p["cell"]), win_path(p["path"]))
        + "$v = if ($l.Count -ge $r) { @($l[$r - 1].Split(','))[$c - 1] } else { $null }; "
        + _win_ok(
            f"$null -ne $v -and ($v.Trim() -eq {ps_str(p['value'])} -or "
            f"([double]::TryParse($v, [ref]$null) -and [double]$v -eq [double]{ps_str(p['value'])}))"
        )
        if _is_number(p["value"])
        else "$r, $c = {0}, {1}; $l = @(Get-Content {2}); ".format(*_cell_index(p["cell"]), win_path(p["path"]))
        + "$v = if ($l.Count -ge $r) { @($l[$r - 1].Split(','))[$c - 1] } else { $null }; "
        + _win_ok(f"$null -ne $v -and $v.Trim() -ceq {ps_str(p['value'])}")
    ),
    "app_running": lambda p: _win_ok(f"Get-Process -ErrorAction SilentlyContinue -Name {ps_str(_win_proc(p['app']))}"),
    "window_open": lambda p: _uia(
        "window", Title=p.get("title") or WIN_TITLE.get(p["app"], p["app"]), Proc=_win_proc(p["app"])
    ),
    "front_app": lambda p: _uia("front", Title=WIN_TITLE.get(p["app"], p["app"]), Proc=_win_proc(p["app"])),
    "ax_value": lambda p: _uia(
        "value",
        Title=p.get("window") or WIN_TITLE.get(p["app"], p["app"]),
        Proc=_win_proc(p["app"]),
        Text=p["text"],
        Match=p.get("match", "equals"),
    ),
    "reg_is": lambda p: (
        f"$v = (Get-ItemProperty -ErrorAction SilentlyContinue -Path {ps_str(p['key'])}).{p['name']}; "
        + _win_ok(f'"$v" -eq {ps_str(str(p["value"]))}')
    ),
}


def _is_number(value) -> bool:
    try:
        float(str(value))
    except ValueError:
        return False
    return True


# ---------------------------------------------------------- Linux commands
def _linux_proc(app: str) -> str:
    try:
        return PROC["linux"][app]
    except KeyError:
        raise CaseError(f"no Linux process known for {app!r}") from None


def _linux_open_app(p) -> str:
    try:
        cmd = LAUNCH["linux"][p["app"]]
    except KeyError:
        raise CaseError(f"no Linux launch command for {p['app']!r}") from None
    return f"nohup {cmd} >/dev/null 2>&1 &"


LINUX = {
    "write_file": lambda p: vocab.STEPS["write_file"].guest(p),
    "make_dir": lambda p: vocab.STEPS["make_dir"].guest(p),
    "remove": lambda p: vocab.STEPS["remove"].guest(p),
    "settle": lambda p: vocab.STEPS["settle"].guest(p),
    "open_app": _linux_open_app,
    "quit_app": lambda p: f"pkill -x {shlex.quote(_linux_proc(p['app']))}; true",
    "gsettings_set": lambda p: (
        f"gsettings set {shlex.quote(p['schema'])} {shlex.quote(p['key'])} {shlex.quote(p['value'])}"
    ),
    "blend_new": _blend_new_unix("linux"),
    "file_exists": lambda p: vocab.CHECKS["file_exists"].guest(p),
    "file_absent": lambda p: vocab.CHECKS["file_absent"].guest(p),
    "file_contains": lambda p: vocab.CHECKS["file_contains"].guest(p),
    "file_is": _file_is_unix,
    "count_at_least": _count_at_least_unix,
    "csv_cell": _csv_cell_unix,
    # Wayland has no portable window list for a script: a Linux window check
    # is the app's process running.
    "window_open": lambda p: f"pgrep -x {shlex.quote(_linux_proc(p['app']))} >/dev/null",
    "app_running": lambda p: f"pgrep -x {shlex.quote(_linux_proc(p['app']))} >/dev/null",
    "gsettings_is": lambda p: (
        f'test "$(gsettings get {shlex.quote(p["schema"])} {shlex.quote(p["key"])})" = {shlex.quote(p["value"])}'
    ),
    "ax_value": lambda p: (
        f'python3 "$E2E_HELPERS/atspi_value.py" --app {shlex.quote(_linux_proc(p["app"]))} '
        f"--text {shlex.quote(p['text'])} --match {shlex.quote(p.get('match', 'equals'))}"
    ),
    "blend_object": _blend_object_unix("linux"),
}
PLATFORM_GUEST: dict[str, dict[str, Callable[[dict], str]]] = {"windows": WIN, "linux": LINUX}


def guest_command(platform: str, node: dict, kind: str) -> str | None:
    """One step or check leaf as a command for `platform` (None: the word
    reads the agent's record). Raises CaseError when the word has no command
    there."""
    name, params = vocab.split(node, kind)
    table = STEPS if kind == "step" else CHECKS
    if name not in table:
        raise CaseError(f"unknown {kind} {name!r}")
    word = table[name]
    if word.agent:
        return None
    if platform == "macos":
        if word.guest is None:
            raise CaseError(f"{name} has no macOS command")
        return word.guest(params)
    fn = PLATFORM_GUEST.get(platform, {}).get(name)
    if fn is None:
        raise CaseError(f"{name} has no {platform} command")
    return fn(params)


def leaves(node: dict) -> list[dict]:
    name, params = vocab.split(node, "check")
    if name in ("all", "any"):
        return [leaf for sub in params for leaf in leaves(sub)]
    if name == "not":
        return leaves(params)
    return [node]


def validate_platform(case: dict) -> None:
    """Every start step and check leaf has a command on the case's platform."""
    platform = case.get("platform", "macos")
    for i, step in enumerate(case["start"]["steps"]):
        try:
            guest_command(platform, step, "step")
        except CaseError as exc:
            raise CaseError(f"{case['id']}.start.steps[{i}]: {exc}") from None
    checks = [case["check"]] + [p["check"] for p in case.get("parts") or [] if p.get("check") is not None]
    for leaf in (lf for c in checks for lf in leaves(c)):
        try:
            guest_command(platform, leaf, "check")
        except CaseError as exc:
            raise CaseError(f"{case['id']}.check: {exc}") from None


def runnable(case: dict, platform: str | None, have: set[str]) -> str | None:
    """Why the case cannot run on this machine, or None when it can.
    `platform` None is the sim, where every case runs."""
    if platform is None:
        return None
    want = case.get("platform", "macos")
    if want != platform:
        return f"needs {want}"
    missing = [n for n in case.get("needs", []) if n not in have]
    if missing:
        return "needs " + ", ".join(missing)
    return None


# ----------------------------------------------------------------- the words
for _app in REAL_APPS:
    if _app not in vocab.APPS:
        vocab.APPS = vocab.APPS + (_app,)
vocab.CASE_APPS = vocab.APPS + ("Any",)

# Steps
_word(STEPS, "browser_open", ("app", "url"))(
    (
        lambda p: f"open -a {shlex.quote(p['app'])} {shlex.quote(_check_url(p['url']))}",
        lambda w, p: _sim_browser_open(w, {"app": p["app"], "url": _check_url(p["url"])}),
    )
)
_word(STEPS, "browser_new_tab", ("app", "url"))((_mac_new_tab, _sim_new_tab))
_word(STEPS, "browser_close_tab", ("app",))((_mac_close_tab, _sim_close_tab))
_word(STEPS, "sheet_open", ("app", "path"))(
    (lambda p: f"open -a {shlex.quote(p['app'])} {home_path(p['path'])}", _sim_sheet_open)
)
_word(STEPS, "set_volume", ("value",))(
    (
        lambda p: osascript(f"set volume output volume {int(p['value'])}"),
        lambda w, p: (_real(w).__setitem__("volume", int(p["value"])), w.changed()),
    )
)
_word(STEPS, "blend_new", ("path",))((_blend_new_unix("macos"), _sim_blend_new))
_word(STEPS, "reg_set", ("key", "name", "value"))(
    (None, lambda w, p: (_real(w)["registry"].__setitem__(p["key"] + "\\" + p["name"], str(p["value"])), w.changed()))
)
_word(STEPS, "gsettings_set", ("schema", "key", "value"))(
    (None, lambda w, p: (_real(w)["gsettings"].__setitem__(p["schema"] + " " + p["key"], p["value"]), w.changed()))
)
# What a correct run leaves that only the sim can be told directly (oracle
# steps): a value in an app's accessibility tree, a spreadsheet cell, a page
# scrolled, an object added to or removed from a Blender scene.
_word(STEPS, "ax_set", ("app", "text"), ("field",))(
    (
        None,
        lambda w, p: (
            _real(w)["ax"].setdefault(p["app"], {}).__setitem__(p.get("field", "value"), p["text"]),
            w.changed(),
        ),
    )
)
_word(STEPS, "sheet_set", ("app", "cell", "value"))(
    (
        None,
        lambda w, p: (
            _real(w)["sheets"].setdefault(p["app"], {}).__setitem__(p["cell"].upper(), str(p["value"])),
            w.changed(),
        ),
    )
)
_word(STEPS, "title_set", ("app", "title"))(
    (None, lambda w, p: (w.titles.__setitem__(p["app"], p["title"]), w.changed()))
)
_word(STEPS, "ax_scroll", ("app",))((None, lambda w, p: (_real(w)["scrolled"].add(p["app"]), w.changed())))
_word(STEPS, "blend_set", ("path", "name", "present"))((None, _sim_blend_set))


def _site_url(url: str) -> str:
    if not isinstance(url, str) or not url.startswith(vocab.SITE + "/"):
        raise CaseError(f"fetch_url takes a test-site address ({vocab.SITE}/...): {url!r}")
    return url


# A test-site file (a fixture picture) saved under ~/, the way a user has one ready.
_word(STEPS, "fetch_url", ("url", "path"))(
    (
        lambda p: (
            f'mkdir -p "$(dirname {home_path(p["path"])})" && curl -sf -o {home_path(p["path"])} '
            + shlex.quote(_site_url(p["url"]))
        ),
        lambda w, p: w.write_file(p["path"], f"fetched {_site_url(p['url'])}\n"),
    )
)


def _abs_posix(path: str) -> str:
    """AppleScript for the POSIX file at a case path (~/...), $HOME expanded by the shell."""
    return '"\'"$HOME"\'/' + _rel(path).replace("'", "") + '"'


def _wallpaper_set(p) -> str:
    return (
        'osascript -e \'tell application "System Events" to tell every desktop to set picture to POSIX file '
        + _abs_posix(p["path"])
        + "'"
    )


def _wallpaper_is(p) -> str:
    # System Events gives the main display's picture as a POSIX path.
    return (
        'p="$(osascript -e \'tell application "System Events" to get picture of desktop 1\')" && '
        f'test "$p" = "$HOME/{_rel(p["path"])}"'
    )


_word(STEPS, "set_wallpaper", ("path",))(
    (_wallpaper_set, lambda w, p: (_real(w).__setitem__("wallpaper", p["path"]), w.changed()))
)

# Checks
_word(CHECKS, "wallpaper_is", ("path",))((_wallpaper_is, lambda w, p: _real(w).get("wallpaper") == p["path"]))
_word(CHECKS, "file_is", ("path", "text"))(
    (_file_is_unix, lambda w, p: w.path(p["path"]).is_file() and w.read(p["path"]).rstrip("\n") == p["text"])
)
_word(CHECKS, "count_at_least", ("path", "min"))((_count_at_least_unix, _sim_count_at_least))
_word(CHECKS, "csv_cell", ("path", "cell", "value"))((_csv_cell_unix, _sim_csv_cell))
_word(CHECKS, "ax_value", ("app", "text"), ("match", "window"))((_mac_ax_value, _sim_ax_value))
_word(CHECKS, "ax_scrolled", ("app",))((_mac_ax_scrolled, lambda w, p: p["app"] in _real(w)["scrolled"]))
_word(CHECKS, "window_open", ("app",), ("title",))(
    (_mac_window_open, lambda w, p: p["app"] in w.running and p.get("title", "") in w.titles.get(p["app"], p["app"]))
)
_word(CHECKS, "browser_url", ("app", "contains"))(
    (_mac_browser_url, lambda w, p: p["contains"] in _browser_url(w, p["app"]))
)
_word(CHECKS, "tab_url", ("app", "contains"))(
    (_mac_tab_url, lambda w, p: any(p["contains"] in (u or "") for u in _tabs(w, p["app"])))
)
_word(CHECKS, "tab_count", ("app",), ("count", "min", "max"))((_mac_tab_count, _sim_tab_count))
_word(CHECKS, "sheet_cell", ("app", "cell", "value"))(
    (
        _mac_sheet_cell,
        lambda w, p: _same_value(_real(w)["sheets"].get(p["app"], {}).get(p["cell"].upper(), ""), p["value"]),
    )
)
_word(CHECKS, "volume_between", ("min", "max"))(
    (
        lambda p: (
            f'v="$({osascript("output volume of (get volume settings)")})" && '
            f'test "$v" -ge {int(p["min"])} && test "$v" -le {int(p["max"])}'
        ),
        lambda w, p: int(p["min"]) <= _real(w)["volume"] <= int(p["max"]),
    )
)
_word(CHECKS, "blend_object", ("path", "name", "present"))((_blend_object_unix("macos"), _sim_blend_object))
_word(CHECKS, "reg_is", ("key", "name", "value"))(
    (None, lambda w, p: _real(w)["registry"].get(p["key"] + "\\" + p["name"]) == str(p["value"]))
)
_word(CHECKS, "gsettings_is", ("schema", "key", "value"))(
    (None, lambda w, p: _real(w)["gsettings"].get(p["schema"] + " " + p["key"]) == p["value"])
)

# Words whose sim meaning reads only state the macOS guest cannot set, and
# that have no macOS command: Windows and Linux settings.
MAC_LESS = ("reg_set", "gsettings_set", "reg_is", "gsettings_is")


def word_names() -> dict[str, Any]:
    return {"steps": sorted(STEPS), "checks": sorted(CHECKS)}


# ------------------------------------------------- the real-web group's words
# Everyday sites (tag real-web): the front tab's URL and title (web_page), and
# a fixed, read-only JavaScript probe of the page (web_probe), run through the
# browser's "Allow JavaScript from Apple Events" (README, box set-up). A case
# names a probe; it never carries JavaScript of its own.
#
# Real sites change. A page that cannot be read (osascript fails, JavaScript
# from Apple Events is off, the element a probe reads is not on the page)
# exits UNREADABLE: the backends' check_leaf raise "harness: ...", and the
# case is filed as a harness problem, never as a Freefall failure or a false
# done. A browser that is not running or has no window is a plain fail (the
# agent may have closed it).
UNREADABLE = 3
WEB_APPS = ("Safari", "Google Chrome")
# The check words whose exit UNREADABLE means the harness could not read.
READS_PAGE = ("web_page", "web_probe")

_YT = (
    "var p=document.getElementById('movie_player');"
    "if(!p||!p.getPlayerState)return '__unreadable__: no YouTube player on the page';"
)
_YT_CAPTIONS = (
    "var b=document.querySelector('.ytp-subtitles-button');"
    "if(!b)return '__unreadable__: no subtitles button';"
    "var a=b.getAttribute('aria-pressed');"
    "if(a===null)return '__unreadable__: the subtitles button has no pressed state';"
)
_YT_LIKE = (
    "var b=document.querySelector('like-button-view-model button[aria-pressed], "
    "#segmented-like-button button[aria-pressed], ytd-toggle-button-renderer#like button[aria-pressed]');"
)
# name: the body of a function returning one string.
PROBES = {
    "youtube.playing": _YT + "var s=p.getPlayerState();return (s===1||s===3)?'true':'false';",
    "youtube.paused": _YT + "return p.getPlayerState()===2?'true':'false';",
    "youtube.time": _YT + "return String(Math.floor(p.getCurrentTime()));",
    "youtube.rate": _YT + "return String(p.getPlaybackRate());",
    "youtube.captions": _YT_CAPTIONS + "return a;",
    "youtube.comments": (
        "if(!document.querySelector('ytd-comments'))return '__unreadable__: no comments section';"
        "return String(document.querySelectorAll('ytd-comment-thread-renderer').length);"
    ),
    "youtube.fullscreen": _YT
    + (
        "var f=document.fullscreenElement||document.webkitFullscreenElement||document.webkitCurrentFullScreenElement;"
        "return (f||p.classList.contains('ytp-fullscreen'))?'true':'false';"
    ),
    "youtube.liked": _YT_LIKE
    + "if(!b)return '__unreadable__: no like button with a pressed state';return b.getAttribute('aria-pressed');",
}
# Start steps only (a known start state on a real site): the body returns
# 'ok' when the state is reached, 'wait' to try again a second later, or an
# __unreadable__ reason. Each has the sim state it leaves.
ACTIONS = {
    # The player is on the page.
    "youtube.loaded": (_YT + "return 'ok';", {}),
    # Muted (Safari plays a muted video without a click), at normal speed,
    # subtitles off, playing.
    "youtube.ready": (
        _YT + "p.mute();if(p.getPlaybackRate()!==1)p.setPlaybackRate(1);"
        "var b=document.querySelector('.ytp-subtitles-button');"
        "if(b&&b.getAttribute('aria-pressed')==='true')b.click();"
        "if(p.getPlayerState()!==1)p.playVideo();"
        "var on=b&&b.getAttribute('aria-pressed')==='true';"
        "return (p.getPlayerState()===1&&p.getPlaybackRate()===1&&!on)?'ok':'wait';",
        {
            "youtube.playing": "true",
            "youtube.paused": "false",
            "youtube.rate": "1",
            "youtube.captions": "false",
            "youtube.fullscreen": "false",
            "youtube.time": "0",
        },
    ),
    # Reads only: the test account does not like the video yet (a like left
    # by an earlier run is a harness problem to clear by hand, never undone
    # by the harness).
    "youtube.not_liked": (
        _YT_LIKE + "if(!b)return 'wait';return b.getAttribute('aria-pressed')==='true'?"
        "'__unreadable__: the test account already likes this video; remove the like by hand once':'ok';",
        {"youtube.liked": "false"},
    ),
}
ACTION_TRIES = 30  # seconds


def _web_app(app: str) -> str:
    if app not in WEB_APPS:
        raise CaseError(f"a web word takes {' or '.join(WEB_APPS)}, not {app!r}")
    return app


def _js(body: str) -> str:
    return "(function(){try{" + body + "}catch(e){return '__unreadable__: '+e;}})()"


def _js_script(app: str, body: str) -> str:
    """osascript printing the function's string; __notrunning__ or __nowindow__
    when the browser has no page to read."""
    run = (
        f"do JavaScript {applescript_str(_js(body))} in current tab of front window"
        if app == "Safari"
        else f"execute active tab of front window javascript {applescript_str(_js(body))}"
    )
    return osascript(
        f'if application {applescript_str(app)} is not running then return "__notrunning__"',
        f"tell application {applescript_str(app)}",
        'if (count of windows) is 0 then return "__nowindow__"',
        f"return ({run}) as text",
        "end tell",
    )


def _harness(what: str, var: str) -> str:
    return f'{{ printf "harness: %s: %s\\n" {shlex.quote(what)} "${var}" >&2; exit {UNREADABLE}; }}'


def _needles(var: str, words, every: bool) -> str:
    if not isinstance(words, list) or not words or not all(isinstance(x, str) and x.strip() for x in words):
        raise CaseError("url_has, url_any and title_has are nonempty lists of words")
    if every:
        return " && ".join(f'printf %s "${var}" | grep -qiF -- {shlex.quote(x)}' for x in words)
    return f'printf %s "${var}" | grep -qiF ' + " ".join(f"-e {shlex.quote(x)}" for x in words)


def _page_parts(p) -> list[tuple[str, list, bool]]:
    parts = [("u", p.get("url_has"), True), ("u", p.get("url_any"), False), ("t", p.get("title_has"), True)]
    parts = [x for x in parts if x[1] is not None]
    if not parts:
        raise CaseError("web_page names url_has, url_any or title_has")
    return parts


def _front_tab_script(app: str) -> str:
    """osascript printing five lines: the front tab's URL and title, the
    browser's window count, the front window's id and name; __notrunning__
    or __nowindow__ when there is no page."""
    tab = "current tab" if app == "Safari" else "active tab"
    title = "name" if app == "Safari" else "title"
    lines = [
        f'if application {applescript_str(app)} is not running then return "__notrunning__"',
        f"tell application {applescript_str(app)}",
        'if (count of windows) is 0 then return "__nowindow__"',
        'set u to ""',
        'set t to ""',
        'set wi to ""',
        'set wn to ""',
        "set n to (count of windows) as text",
    ]
    for var, what in (
        ("u", f"URL of {tab} of front window"),
        ("t", f"{title} of {tab} of front window"),
        ("wi", "id of front window"),
        ("wn", "name of front window"),
    ):
        lines += ["try", f"set {var} to ({what}) as text", "end try"]
    lines += ["return u & linefeed & t & linefeed & n & linefeed & wi & linefeed & wn", "end tell"]
    return osascript(*lines)


# A failed page word says what it read, on stderr, so the record shows it:
# the app, its window count, the front window's id and name, the URL and the
# title (and a probe's value), each on one line and capped. Never page text.
READ_CAPS = {"url": 300, "title": 80, "window": 80, "value": 80}
_READ_FUNCS = (
    r'line() { printf "%s\n" "$out" | sed -n "$1p"; }; '
    r"""cap() { printf %s "$1" | perl -CS -pe 's/[\r\n]+/ /g; $_ = substr($_, 0, '"$2"')'; }; """
)


def _read_note(app: str) -> str:
    """Prints the read: line from $out (the front tab script's output) and
    $pre (a prefix the word sets: a probe's name and value)."""
    a = shlex.quote(app)
    c = READ_CAPS
    return (
        r'case "$out" in __notrunning__) printf "read: %sapp=%s not running\n" "$pre" ' + a + " >&2;; "
        r'__nowindow__) printf "read: %sapp=%s no window\n" "$pre" ' + a + " >&2;; "
        r'*) printf "read: %sapp=%s windows=%s front_window_id=%s front_window=\"%s\" url=\"%s\" title=\"%s\"\n" '
        + f'"$pre" {a} "$(line 3)" "$(line 4)" "$(cap "$(line 5)" {c["window"]})" '
        + f'"$(cap "$(line 1)" {c["url"]})" "$(cap "$(line 2)" {c["title"]})" >&2;; esac'
    )


def _mac_web_page(p) -> str:
    app = _web_app(p["app"])
    tests = " && ".join(f"( {_needles(var, words, every)} )" for var, words, every in _page_parts(p))
    return (
        _READ_FUNCS
        + 'pre=""; '
        + f'out="$({_front_tab_script(app)} 2>&1)" || '
        + _harness(f"could not read the front tab of {app}", "out")
        + "; "
        + 'case "$out" in __notrunning__|__nowindow__) ;; *) u="$(line 1)"; t="$(line 2)"; '
        + f"if {tests}; then exit 0; fi;; esac; "
        + _read_note(app)
        + "; exit 1"
    )


def _probe_body(name: str) -> str:
    if name not in PROBES:
        raise CaseError(f"unknown probe {name!r} (known: {', '.join(sorted(PROBES))})")
    return PROBES[name]


def _probe_bounds(p) -> None:
    has_eq = "equals" in p
    has_range = "min" in p or "max" in p
    if has_eq == has_range:
        raise CaseError("web_probe takes equals, or min and/or max")
    for k in ("min", "max"):
        if k in p and not isinstance(p[k], (int, float)):
            raise CaseError(f"web_probe {k} is a number")


def _mac_web_probe(p) -> str:
    app = _web_app(p["app"])
    _probe_bounds(p)
    read = _js_script(app, _probe_body(p["probe"]))
    what = f"the {p['probe']} probe in {app}"
    if "equals" in p:
        test = f'test "$v" = {shlex.quote(str(p["equals"]))}'
    else:
        lo, hi = p.get("min", "-1e18"), p.get("max", "1e18")
        test = (
            f'awk -v a="$v" -v lo={lo} -v hi={hi} '
            "'BEGIN{exit !(a ~ /^-?[0-9]+([.][0-9]+)?$/ && a+0>=lo+0 && a+0<=hi+0)}'"
        )
    return (
        _READ_FUNCS
        + f'v="$({read} 2>&1)" || '
        + _harness(f"could not run {what}", "v")
        + "; "
        + 'case "$v" in __notrunning__|__nowindow__) out="$v";; '
        + '__unreadable__*|"missing value"|"") '
        + _harness(f"could not read {what}", "v")
        + ";; "
        + f"*) if {test}; then exit 0; fi; "
        + f'out="$({_front_tab_script(app)} 2>/dev/null)" || out="";; esac; '
        + f'pre="probe={p["probe"]} value=\\"$(cap "$v" {READ_CAPS["value"]})\\" "; '
        + _read_note(app)
        + "; exit 1"
    )


def _mac_web_action(p) -> str:
    app = _web_app(p["app"])
    if p["action"] not in ACTIONS:
        raise CaseError(f"unknown web_action {p['action']!r} (known: {', '.join(sorted(ACTIONS))})")
    read = _js_script(app, ACTIONS[p["action"]][0])
    what = f"web_action {p['action']} in {app}"
    return (
        f'v=""; for i in $(seq 1 {ACTION_TRIES}); do v="$({read} 2>&1)"; '
        'case "$v" in ok) exit 0;; __unreadable__*) '
        + _harness(what, "v")
        + ";; esac; sleep 1; done; "
        + _harness(f"{what} did not reach its state in {ACTION_TRIES} s, last", "v")
    )


def _probes(w) -> dict:
    return _real(w).setdefault("probes", {})


def _sim_web_page(w, p) -> bool:
    app = _web_app(p["app"])
    got = {"u": _browser_url(w, app).lower(), "t": w.titles.get(app, "").lower()}
    for var, words, every in _page_parts(p):
        hits = [x.lower() in got[var] for x in words]
        if not (all(hits) if every else any(hits)):
            return False
    return True


def _sim_web_probe(w, p) -> bool:
    _probe_body(p["probe"])
    _probe_bounds(p)
    v = _probes(w).get(_web_app(p["app"]), {}).get(p["probe"])
    if v is None:
        return False
    if "equals" in p:
        return v == str(p["equals"])
    try:
        x = float(v)
    except ValueError:
        return False
    return p.get("min", float("-inf")) <= x <= p.get("max", float("inf"))


def _sim_web_action(w, p) -> None:
    if p["action"] not in ACTIONS:
        raise CaseError(f"unknown web_action {p['action']!r}")
    _probes(w).setdefault(_web_app(p["app"]), {}).update(ACTIONS[p["action"]][1])
    w.changed()


def _sim_probe_set(w, p) -> None:
    _probe_body(p["probe"])
    _probes(w).setdefault(_web_app(p["app"]), {})[p["probe"]] = str(p["value"])
    w.changed()


def _sim_tab_select(w, p) -> None:
    app = _web_app(p["app"])
    tabs = _tabs(w, app)
    hit = [u for u in tabs if p["contains"] in (u or "")]
    if not hit:
        raise CaseError(f"tab_select: no {app} tab has {p['contains']!r}")
    tabs.remove(hit[0])
    tabs.append(hit[0])  # the sim's front tab is the last
    if app == "Safari":
        w.safari["url"] = hit[0]
    w.changed()


_word(STEPS, "web_action", ("app", "action"))((_mac_web_action, _sim_web_action))
# Oracle steps (sim only): what a correct run leaves on the page, and the tab in front.
_word(STEPS, "probe_set", ("app", "probe", "value"))((None, _sim_probe_set))
_word(STEPS, "tab_select", ("app", "contains"))((None, _sim_tab_select))
_word(CHECKS, "web_page", ("app",), ("url_has", "url_any", "title_has"))((_mac_web_page, _sim_web_page))
_word(CHECKS, "web_probe", ("app", "probe"), ("equals", "min", "max"))((_mac_web_probe, _sim_web_probe))
