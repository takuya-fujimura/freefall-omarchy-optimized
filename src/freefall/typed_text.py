"""Typed text never reaches a file or a log: only its length and a kind.

The brain types values for the running task (a search, a reply, a password
after the user said yes, a card number) and keeps them in memory while it
needs them. Every log goes through `scrub` first: the run logs
(runs/*.jsonl), task notes written to tasks.sqlite, and the brain's console
output, which the app keeps as brain.log. Task titles are the user's own
requests and are never scrubbed: a task is re-run from its title. `scrub`
replaces

1. the text of every type line in a string, quoted (`type "..."`,
   `type #N "..."`, `write "..."`) anywhere, unquoted (`type x`,
   `type: x`) where a command line stands, also a line that was refused, and
2. every value this brain typed or was asked to type (the parser and the
   instant commands call `remember`), wherever it appears: a done summary,
   an error, a decider's reason,

with `[typed 12 chars: text]`. The kind is `password` for a password field,
`credential` for a line the credentials rule asked about, `payment` for one
the payments rule asked about, `card number` for 13 to 19 digits that pass
the card checksum, and `text` otherwise. The values are held in this
process's memory only, the newest `MAX_VALUES`, and are never written.
"""

from __future__ import annotations

import re
import sys
import threading
from collections import OrderedDict
from typing import Any, TextIO

MAX_VALUES = 512
# Values shorter than this are scrubbed only inside type lines: a two-letter
# value ("ok", "42") would also scrub every ordinary word or number like it.
MIN_VALUE_CHARS = 3
# Values shorter than this are scrubbed only as a whole word, so a typed
# "done" does not eat the middle of "undone". Longer ones go wherever they are.
WORD_ONLY_BELOW = 6
KINDS = ("text", "payment", "credential", "password", "card number")  # weakest first

_lock = threading.Lock()
_values: OrderedDict[str, str] = OrderedDict()
_pattern: re.Pattern[str] | None = None

_QUOTES = {'"': '"', "'": "'", "“": "”", "”": "”", "‘": "’", "’": "’", "`": "`"}
# type / write, an optional element id, a space or a colon, then a quote: the
# rest of the line is the value (to its closing quote when there is one). The
# space or colon keeps a JSON key ("type": "object") out.
_TYPE_LINE = re.compile(r"""\b(type|write)(\s*#\s*\d+)?(?:\s+|\s*:\s*)(["'“”‘’`])([^\r\n]*)""", re.I)
# The unquoted forms the parser also takes (`type hunter2`, `type: hunter2`,
# `type #3 hunter2`), lowercase like a command, where a command line stands:
# at the start of a line (after bullets), after ": " (a summary, an error) or
# after two spaces (a printed command, a table column).
_TYPE_BARE = re.compile(
    r"""(?:^|(?<=: )|(?<=  ))([\s>*`-]*)(type|write)(\s*#\s*\d+)?(?:\s*:\s*|\s+)(?![\[#"'“”‘’`])([^\r\n]+)""", re.M
)
_PLACEHOLDER = re.compile(r"\[typed \d+ chars?: [a-z ]+\]")


def kind_of(value: str, hint: str = "text") -> str:
    """The kind a placeholder names: a card number by its shape, else `hint`."""
    digits = re.sub(r"[\s-]", "", value)
    if 13 <= len(digits) <= 19 and digits.isdigit() and _luhn(digits):
        return "card number"
    return hint if hint in KINDS else "text"


def _luhn(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
    return total % 10 == 0


def placeholder(value: str, kind: str | None = None) -> str:
    """`[typed 12 chars: text]`: what is kept of a typed value."""
    n = len(value)
    return f"[typed {n} char{'' if n == 1 else 's'}: {kind or _known_kind(value)}]"


def _known_kind(value: str) -> str:
    with _lock:
        hint = _values.get(value, "text")
    return kind_of(value, hint)


def remember(value: Any, kind: str = "text") -> None:
    """Scrub `value` from everything written from now on. A stronger kind
    (a password) replaces a weaker one (text) for the same value."""
    global _pattern
    if not isinstance(value, str) or not value:
        return
    kind = kind if kind in KINDS else "text"
    with _lock:
        old = _values.pop(value, None)
        if old is not None and KINDS.index(old) > KINDS.index(kind):
            kind = old
        _values[value] = kind
        while len(_values) > MAX_VALUES:
            _values.popitem(last=False)
        _pattern = None


def holds_password(text: str) -> bool:
    """`text` holds a value this brain typed into a password field (kind
    `password`), found as `scrub` finds it: a value shorter than
    WORD_ONLY_BELOW only as a whole word."""
    if not isinstance(text, str) or not text:
        return False
    with _lock:
        values = [v for v, k in _values.items() if k == "password" and len(v) >= MIN_VALUE_CHARS]
    for v in values:
        if len(v) < WORD_ONLY_BELOW:
            if re.search(rf"(?<!\w){re.escape(v)}(?!\w)", text):
                return True
        elif v in text:
            return True
    return False


def forget_all() -> None:
    """Drop every remembered value (tests)."""
    global _pattern
    with _lock:
        _values.clear()
        _pattern = None


def _value_pattern() -> re.Pattern[str] | None:
    global _pattern
    with _lock:
        if _pattern is None:
            parts = []
            # Longest first, so a value that holds a shorter one is replaced whole.
            for v in sorted((v for v in _values if len(v) >= MIN_VALUE_CHARS), key=len, reverse=True):
                e = re.escape(v)
                parts.append(rf"(?<!\w){e}(?!\w)" if len(v) < WORD_ONLY_BELOW else e)
            _pattern = re.compile("|".join(parts)) if parts else re.compile(r"(?!)")
        return _pattern


def _line(m: re.Match[str]) -> str:
    verb, el, quote, body = m.group(1), m.group(2) or "", m.group(3), m.group(4)
    end = body.rfind(_QUOTES.get(quote, quote))
    value, tail = (body[:end], body[end + 1 :]) if end >= 0 else (body, "")
    if _PLACEHOLDER.fullmatch(value.strip()):
        return m.group(0)
    return f"{verb}{el} {placeholder(value)}{tail}"


def scrub(text: Any) -> Any:
    """`text` with every typed value replaced by its placeholder. Anything
    that is not a string comes back as it is."""
    if not isinstance(text, str) or not text:
        return text
    out = _TYPE_LINE.sub(_line, text)
    out = _TYPE_BARE.sub(lambda m: f"{m.group(1)}{m.group(2)}{m.group(3) or ''} {placeholder(m.group(4))}", out)
    pattern = _value_pattern()
    if pattern is not None and pattern.pattern != "(?!)":
        out = pattern.sub(lambda m: placeholder(m.group(0)), out)
    return out


SECRET_KINDS = frozenset(KINDS) - {"text"}


def _secret_kind(value: str) -> str | None:
    """The value's kind when it is a secret (a password, a credential, a
    payment value, a card number by its shape), else None."""
    kind = _known_kind(value)
    return kind if kind in SECRET_KINDS else None


# A quoted type value up to its own closing quote, read with the escapes
# commands.quote writes (\" \\ \n \t): several type lines joined on one line
# ("Recent: type "a" (ok); type "b" (ok)") are each found, and a value that
# holds a quote or a backslash is read whole.
_TYPE_QUOTED = re.compile(
    r"""\b(type|write)(\s*#\s*\d+)?(?:\s+|\s*:\s*)"""
    r"""(?:"((?:[^"\\\r\n]|\\.)*)"|'((?:[^'\\\r\n]|\\.)*)'|“([^”\r\n]*)”|`([^`\r\n]*)`)""",
    re.I,
)
_ESCAPES = {"n": "\n", "t": "\t", '"': '"', "'": "'", "\\": "\\"}


def _unescape(value: str) -> str:
    """A quoted value as the parser reads it (commands._unquote)."""
    out, i = [], 0
    while i < len(value):
        if value[i] == "\\" and i + 1 < len(value):
            out.append(_ESCAPES.get(value[i + 1], "\\" + value[i + 1]))
            i += 2
            continue
        out.append(value[i])
        i += 1
    return "".join(out)


def _escaped(value: str) -> str:
    """The value as it stands inside a quoted line (commands.quote without its quotes)."""
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\t", "\\t")


def _secret_line(m: re.Match[str]) -> str:
    verb, el = m.group(1), m.group(2) or ""
    raw = next(v for v in m.groups()[2:] if v is not None)
    value = _unescape(raw) if m.group(3) is not None or m.group(4) is not None else raw
    if _PLACEHOLDER.fullmatch(value.strip()) or (kind := _secret_kind(value) or _secret_kind(raw)) is None:
        return m.group(0)
    return f"{verb}{el} {placeholder(value, kind)}"


def _anywhere(value: str) -> bool:
    """Replaced wherever it stands (pass 2): long enough not to eat ordinary
    words and numbers. A short value or a short all-digit one (a CVV 737, a
    PIN) is replaced only as a type line's value: anywhere else it would
    also replace the 737 of "click 737 412" and move the decider's target."""
    if len(value) < MIN_VALUE_CHARS:
        return False
    return not (value.isdigit() and len(value) < WORD_ONLY_BELOW)


def scrub_secrets(text: Any) -> Any:
    """`text` with only the typed secrets replaced by their placeholders:
    1. the value of a quoted type line whose kind is a secret (SECRET_KINDS),
       escapes read as the parser reads them;
    2. a remembered secret right after a bare type verb (`type 737`);
    3. every remembered secret long enough (`_anywhere`) wherever it appears,
       as typed and as quoted (its escapes), in a status or an error.
    Plain typed text stays, so a check that reads the lines that ran (the
    done check, decide/base.lines_that_ran_text) still sees what was typed
    into a search box or a note, while a password never leaves the brain."""
    if not isinstance(text, str) or not text:
        return text
    out = _TYPE_QUOTED.sub(_secret_line, text)
    with _lock:
        secrets = [(v, kind_of(v, k)) for v, k in _values.items()]
    secrets = sorted(((v, k) for v, k in secrets if k in SECRET_KINDS), key=lambda vk: len(vk[0]), reverse=True)
    for value, kind in secrets:
        mark = placeholder(value, kind)
        bare = rf"\b(type|write)(\s*#\s*\d+)?(\s+|\s*:\s*){re.escape(value)}(?=$|[\s),;])"
        out = re.sub(bare, lambda m, mark=mark: f"{m.group(1)}{m.group(2) or ''} {mark}", out, flags=re.I)
        if _anywhere(value):
            for form in dict.fromkeys((value, _escaped(value))):
                e = re.escape(form)
                out = re.sub(rf"(?<!\w){e}(?!\w)" if len(form) < WORD_ONLY_BELOW else e, mark, out)
    return out


class ScrubbedStream:
    """A text stream that scrubs what is written to it, then passes it on."""

    def __init__(self, inner: TextIO):
        self._inner = inner

    def write(self, s: str) -> int:
        self._inner.write(scrub(s))
        return len(s)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def scrub_console() -> None:
    """Scrub everything this process prints on stdout and stderr (the brain
    the app starts: its output is brain.log). Safe to call twice."""
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name)
        if stream is not None and not isinstance(stream, ScrubbedStream):
            setattr(sys, name, ScrubbedStream(stream))


def scrub_obj(obj: Any, keep: frozenset[str] = frozenset()) -> Any:
    """`scrub` on every string in nested dicts, lists and tuples. Dict keys
    and the values of the keys in `keep` stay as they are."""
    if isinstance(obj, str):
        return scrub(obj)
    if isinstance(obj, dict):
        return {k: (v if k in keep else scrub_obj(v)) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [scrub_obj(v) for v in obj]
    return obj
