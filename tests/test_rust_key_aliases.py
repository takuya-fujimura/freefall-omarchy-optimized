"""The Windows and Linux clients read every key name the brain accepts.

The brain checks a `press`, `hold` or `release` line with act/keys.py, then
sends it to the client as the model wrote it. The Rust clients read the names
with `KEY_ALIASES` in clients/core/src/lines.rs. A name the brain accepts and
that table lacks is refused by the client after the safety gate passed the
line, which ends the task, so the two tables must hold the same names.
"""

from __future__ import annotations

import re
from pathlib import Path

from freefall.act import keys

LINES_RS = Path(__file__).resolve().parents[1] / "clients/core/src/lines.rs"


def _rust_aliases() -> dict[str, str]:
    src = LINES_RS.read_text(encoding="utf-8")
    table = re.search(r"const KEY_ALIASES: &\[\(&str, &str\)\] = &\[\n(.*?)\n\];", src, re.S)
    assert table, "KEY_ALIASES not found in clients/core/src/lines.rs"
    out: dict[str, str] = {}
    for row in table.group(1).splitlines():
        m = re.fullmatch(r'\s*\("((?:[^"\\]|\\.)+)", "((?:[^"\\]|\\.)+)"\),', row)
        assert m, f"KEY_ALIASES row not read: {row!r}"
        alias, key = (text.replace("\\\\", "\\") for text in m.groups())
        assert alias not in out, f"{alias!r} is listed twice in KEY_ALIASES"
        out[alias] = key
    return out


def test_the_rust_clients_read_every_key_name_the_brain_accepts():
    # The clients have a key of their own for Backspace, under that name. The
    # brain calls it "delete" (the macOS name), but on Windows the word delete
    # is the forward Delete key (public issue #63), and public PR #280 is where the clients'
    # key maps are to be aligned with that. So Backspace's other names read as
    # `backspace`, never as `delete`, and `backspace` itself is no alias.
    want = {
        alias: "backspace" if key == "delete" else key for alias, key in keys.ALIASES.items() if alias != "backspace"
    }
    got = _rust_aliases()
    missing = sorted(set(want) - set(got))
    assert not missing, (
        f"the brain accepts {missing} for a key and the Windows and Linux clients would refuse it: "
        "add it to KEY_ALIASES in clients/core/src/lines.rs"
    )
    assert got == want
