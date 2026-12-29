"""Check the built Windows MSI and its client before anyone installs them. Stdlib only.

    python3 scripts/ci/check_msi.py tables <Freefall-x.y.z-x64.msi>
    python3 scripts/ci/check_msi.py imports <freefall-windows.exe>
    python3 scripts/ci/check_msi.py launchers <freefall.exe> [<freefall-brain.exe> ...]

The v0.2.0 MSI installed no launcher (no freefall.cmd, no freefall-brain on PATH),
no Start menu entry, and showed no setup pages: a progress bar that closed
with no last page, so to a new user the install looked like it had stopped
(public #1440, #1462). Its client also needed the Visual C++ runtime, which a
clean Windows does not have.

`tables` reads the MSI's own database, so it sees what the package ships, not
what the sources say. It fails unless the package has:
  - the launchers, the client, the brain's python.exe and LICENSE.txt, at
    their paths under the install folder;
  - the Start menu entry "Freefall" running freefall.cmd;
  - bin\\ added to PATH;
  - the setup pages (license, progress, a last page naming the folder);
  - the upgrade code of every earlier release, so it upgrades in place.
On Windows it reads the MSI through msi.dll; elsewhere through msiinfo
(msitools).

`imports` reads the client's PE import tables and fails when it needs a
Visual C++ runtime DLL (vcruntime, msvcp, ...), which only ships with
Windows as a separately installed redistributable.

`launchers` checks that bin\\freefall.exe and bin\\freefall-brain.exe are pip's
console-script launcher from the pip pinned in
clients/windows/packaging/build-pip-lock.txt: the distlib t64.exe that pip
vendors, byte for byte (its SHA-256 below), then a `#!` line naming the
bundled Python relative to the launcher, then the zip. A launcher from another
pip, or a changed one, fails the build.
"""

from __future__ import annotations

import hashlib
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path

UPGRADE_CODE = "{8CE23E8A-4ACA-422D-93C7-FC73103F1D20}"
# Paths under the install folder, compared without case.
REQUIRED_FILES = (
    "freefall.cmd",
    "bin\\freefall.exe",
    "bin\\freefall-brain.exe",
    "bin\\freefall-windows.exe",
    "brain\\python\\python.exe",
    "LICENSE.txt",
)
# pip 26.3.1's pip/_vendor/distlib/t64.exe (build-pip-lock.txt): its size and
# SHA-256. Bump with the pip pin.
LAUNCHER_STUB_SIZE = 108032
LAUNCHER_STUB_SHA256 = "81a618f21cb87db9076134e70388b6e9cb7c2106739011b6a51772d22cae06b7"
LAUNCHER_SHEBANG = b'#!"<launcher_dir>\\..\\brain\\python\\python.exe" -I -B\n'
# WixUI_Minimal: the license page first, then progress, then the last page.
REQUIRED_DIALOGS = ("WelcomeEulaDlg", "ProgressDlg", "ExitDialog")
# The tables the check reads. Only these are read: others, such as WixUI's
# Binary table, hold streams, which msi.dll will not return as a string.
TABLES = (
    "Directory",
    "Component",
    "File",
    "Shortcut",
    "Environment",
    "Dialog",
    "InstallUISequence",
    "CustomAction",
    "Property",
)
VC_RUNTIME = re.compile(r"^(vcruntime\d+(_\d+)?|msvcp\d+(_\w+)?|vccorlib\d+|concrt\d+)\.dll$", re.IGNORECASE)

Table = list[dict[str, str]]


# --- reading the MSI database ------------------------------------------------


def _read_msiinfo(msi: Path) -> dict[str, Table]:
    exe = shutil.which("msiinfo")
    if exe is None:
        raise SystemExit("check_msi: msiinfo not found (install msitools), or run this on Windows")
    names = subprocess.run([exe, "tables", str(msi)], check=True, capture_output=True, text=True).stdout.split()
    tables: dict[str, Table] = {}
    for name in names:
        if name not in TABLES:
            continue
        out = subprocess.run([exe, "export", str(msi), name], check=True, capture_output=True, text=True).stdout
        # Line 1: column names; 2: column types; 3: table name and keys; then rows.
        lines = out.split("\r\n") if "\r\n" in out else out.split("\n")
        columns = lines[0].split("\t")
        tables[name] = [dict(zip(columns, ln.split("\t"))) for ln in lines[3:] if ln]
    return tables


def _read_msidll(msi: Path, dll=None) -> dict[str, Table]:
    """Read TABLES through msi.dll; a test passes a stand-in for the DLL."""
    import ctypes
    from ctypes import wintypes

    handle = wintypes.ULONG
    no_more = 259  # ERROR_NO_MORE_ITEMS
    more_data = 234  # ERROR_MORE_DATA

    def ok(code: int, what: str) -> None:
        if code != 0:
            raise SystemExit(f"check_msi: {what} failed with {code}")

    def text(rec: int, field: int) -> str:
        size = wintypes.DWORD(256)
        buf = ctypes.create_unicode_buffer(size.value)
        code = dll.MsiRecordGetStringW(rec, field, buf, ctypes.byref(size))
        if code == more_data:
            size.value += 1
            buf = ctypes.create_unicode_buffer(size.value)
            code = dll.MsiRecordGetStringW(rec, field, buf, ctypes.byref(size))
        ok(code, "MsiRecordGetStringW")
        return buf.value

    def query(db: int, sql: str) -> list[list[str]]:
        view, rec = handle(), handle()
        ok(dll.MsiDatabaseOpenViewW(db, sql, ctypes.byref(view)), sql)
        try:
            ok(dll.MsiViewExecute(view, 0), sql)
            rows = []
            while True:
                code = dll.MsiViewFetch(view, ctypes.byref(rec))
                if code == no_more:
                    return rows
                ok(code, "MsiViewFetch")
                n = dll.MsiRecordGetFieldCount(rec)
                rows.append([text(rec.value, i) for i in range(1, n + 1)])
                dll.MsiCloseHandle(rec)
        finally:
            dll.MsiCloseHandle(view)

    def columns(db: int, name: str) -> list[str]:
        view, rec = handle(), handle()
        ok(dll.MsiDatabaseOpenViewW(db, f"SELECT * FROM `{name}`", ctypes.byref(view)), name)
        try:
            ok(dll.MsiViewGetColumnInfo(view, 0, ctypes.byref(rec)), "MsiViewGetColumnInfo")  # MSICOLINFO_NAMES
            try:
                return [text(rec.value, i) for i in range(1, dll.MsiRecordGetFieldCount(rec) + 1)]
            finally:
                dll.MsiCloseHandle(rec)
        finally:
            dll.MsiCloseHandle(view)

    if dll is None:  # pragma: no cover - Windows only
        dll = ctypes.WinDLL("msi.dll")
        dll.MsiOpenDatabaseW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.POINTER(handle)]
        dll.MsiDatabaseOpenViewW.argtypes = [handle, wintypes.LPCWSTR, ctypes.POINTER(handle)]
        dll.MsiRecordGetStringW.argtypes = [handle, wintypes.UINT, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    db = handle()
    ok(dll.MsiOpenDatabaseW(str(msi), None, ctypes.byref(db)), f"MsiOpenDatabaseW {msi}")  # read only
    try:
        names = [r[0] for r in query(db.value, "SELECT `Name` FROM `_Tables`") if r[0] in TABLES]
        return {n: [dict(zip(columns(db.value, n), r)) for r in query(db.value, f"SELECT * FROM `{n}`")] for n in names}
    finally:
        dll.MsiCloseHandle(db)


def read_tables(msi: Path) -> dict[str, Table]:
    return _read_msidll(msi) if sys.platform == "win32" else _read_msiinfo(msi)


# --- what the tables must hold ----------------------------------------------


def _long(name: str) -> str:
    """The long name of a FileName or DefaultDir value ("short|long" or "long")."""
    return name.split("|")[-1]


def install_paths(tables: dict[str, Table]) -> dict[str, str]:
    """File key -> its path under INSTALLFOLDER (empty when not under it)."""
    dirs = {d["Directory"]: d for d in tables.get("Directory", [])}

    def path(key: str, seen: tuple[str, ...] = ()) -> str | None:
        if key == "INSTALLFOLDER":
            return ""
        d = dirs.get(key)
        if d is None or key in seen or not d.get("Directory_Parent"):
            return None
        parent = path(d["Directory_Parent"], seen + (key,))
        if parent is None:
            return None
        # DefaultDir is "target" or "target:source"; "." adds no folder.
        name = _long(d["DefaultDir"].split(":")[0])
        return parent if name == "." else f"{parent}\\{name}" if parent else name

    comps = {c["Component"]: c["Directory_"] for c in tables.get("Component", [])}
    found = {}
    for f in tables.get("File", []):
        base = path(comps.get(f["Component_"], ""))
        if base is not None:
            found[f["File"]] = f"{base}\\{_long(f['FileName'])}" if base else _long(f["FileName"])
    return found


def problems(tables: dict[str, Table]) -> list[str]:
    out = []
    paths = install_paths(tables)
    shipped = {p.lower(): key for key, p in paths.items()}
    for want in REQUIRED_FILES:
        if want.lower() not in shipped:
            out.append(f"File table: no {want} in the install folder")

    if "Shortcut" not in tables:
        out.append("no Shortcut table: no Start menu entry")
    else:
        launcher = shipped.get("freefall.cmd")
        targets = {"[installfolder]freefall.cmd"} | ({f"[#{launcher}]".lower()} if launcher else set())
        entry = [
            s
            for s in tables["Shortcut"]
            if s.get("Directory_") == "ProgramMenuFolder"
            and _long(s.get("Name", "")) == "Freefall"
            and s.get("Target", "").lower() in targets
        ]
        if not entry:
            out.append("Shortcut table: no Start menu entry Freefall running freefall.cmd")

    if not any(
        re.fullmatch(r"[=+!*-]*PATH", e.get("Name", ""), re.IGNORECASE) and "[INSTALLFOLDER]bin" in e.get("Value", "")
        for e in tables.get("Environment", [])
    ):
        out.append("Environment table: bin\\ is not added to PATH")

    dialogs = {d["Dialog"] for d in tables.get("Dialog", [])}
    shown = {a["Action"] for a in tables.get("InstallUISequence", [])}
    for name in REQUIRED_DIALOGS:
        if name not in dialogs or name not in shown:
            out.append(
                f"no setup page {name} (Dialog and InstallUISequence tables): the installer closes with no last page"
            )
    if not any(
        c.get("Source") == "WIXUI_EXITDIALOGOPTIONALTEXT" and "[INSTALLFOLDER]" in c.get("Target", "")
        for c in tables.get("CustomAction", [])
    ):
        out.append("the last page does not say where Freefall went (WIXUI_EXITDIALOGOPTIONALTEXT)")

    props = {p["Property"]: p["Value"] for p in tables.get("Property", [])}
    if props.get("UpgradeCode", "").upper() != UPGRADE_CODE:
        out.append(f"UpgradeCode is {props.get('UpgradeCode')!r}, expected {UPGRADE_CODE}: it would not upgrade 0.2.0")
    return out


# --- what the client imports --------------------------------------------------


def pe_imports(data: bytes) -> list[str]:
    """DLL names in a PE file's import and delay-load import tables."""
    if data[:2] != b"MZ":
        raise ValueError("not a PE file (no MZ header)")
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe : pe + 4] != b"PE\0\0":
        raise ValueError("not a PE file (no PE signature)")
    nsec, opt_size = struct.unpack_from("<H", data, pe + 6)[0], struct.unpack_from("<H", data, pe + 20)[0]
    opt = pe + 24
    magic = struct.unpack_from("<H", data, opt)[0]
    dd = opt + {0x10B: 96, 0x20B: 112}[magic]
    sections = []
    for i in range(nsec):
        s = opt + opt_size + 40 * i
        vsize, va, rsize, raw = struct.unpack_from("<IIII", data, s + 8)
        sections.append((va, max(vsize, rsize), raw))

    def off(rva: int) -> int:
        for va, size, raw in sections:
            if va <= rva < va + size:
                return rva - va + raw
        raise ValueError(f"RVA {rva:#x} is in no section")

    def cstr(rva: int) -> str:
        o = off(rva)
        return data[o : data.index(b"\0", o)].decode("ascii")

    names = []
    # (directory index, descriptor size, offset of the name RVA in it)
    for index, size, name_at in ((1, 20, 12), (13, 32, 4)):
        rva, length = struct.unpack_from("<II", data, dd + 8 * index)
        if not rva or not length:
            continue
        o = off(rva)
        while True:
            desc = data[o : o + size]
            if len(desc) < size or not any(desc):
                break
            names.append(cstr(struct.unpack_from("<I", desc, name_at)[0]))
            o += size
    return names


def runtime_imports(data: bytes) -> list[str]:
    return [n for n in pe_imports(data) if VC_RUNTIME.match(n)]


def launcher_problems(data: bytes) -> list[str]:
    """Why `data` is not the pinned pip's launcher for the bundled Python, or []."""
    stub = data[:LAUNCHER_STUB_SIZE]
    if hashlib.sha256(stub).hexdigest() != LAUNCHER_STUB_SHA256:
        return ["its launcher part is not the t64.exe of the pip pinned in build-pip-lock.txt"]
    rest = data[LAUNCHER_STUB_SIZE:]
    if not rest.startswith(LAUNCHER_SHEBANG):
        return [f"its #! line is not {LAUNCHER_SHEBANG!r}: {rest[:80]!r}"]
    if not rest[len(LAUNCHER_SHEBANG) :].startswith(b"PK\x03\x04"):
        return ["no zip right after its #! line"]
    return []


def main(argv: list[str]) -> int:
    if len(argv) >= 3 and argv[1] == "launchers":
        bad = 0
        for name in argv[2:]:
            target = Path(name)
            found = launcher_problems(target.read_bytes())
            for p in found:
                print(f"{target.name}: {p}", file=sys.stderr)
            if not found:
                print(f"{target.name}: the pinned pip's launcher for the bundled Python")
            bad += bool(found)
        return 1 if bad else 0
    if len(argv) != 3 or argv[1] not in ("tables", "imports"):
        print(__doc__.split("\n\n")[1], file=sys.stderr)
        return 2
    target = Path(argv[2])
    if argv[1] == "tables":
        found = problems(read_tables(target))
        what = f"{target.name}: the package"
    else:
        found = [f"needs {n}, which a clean Windows does not have" for n in runtime_imports(target.read_bytes())]
        what = f"{target.name}: the client"
    for p in found:
        print(f"{what}: {p}", file=sys.stderr)
    if not found:
        print(f"{what} is complete" if argv[1] == "tables" else f"{what} needs no Visual C++ runtime DLL")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
