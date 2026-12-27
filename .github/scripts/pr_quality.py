#!/usr/bin/env python3
"""Pull request quality check: does a pull request show its work and clear the bar?

Run by .github/workflows/pr-quality.yml. Stdlib only. It reads a pull
request's description, labels, author and changed-file list from the GitHub
API and never checks out or runs the pull request's code.

    python3 .github/scripts/pr_quality.py   # a pull_request_target event checks that pull request;
                                            # any other event (schedule, manual) runs the sweep

The bar is in CONTRIBUTING.md, "What a PR needs". Sections the description
must have: the agent log, a demo video, before and after proof, the impact and
the commands to reproduce it. Judged from the changed files and linked issues:
a test changed, a Mac recording when the Mac app is touched, a linked issue
for a small change, and an issue a maintainer labeled `go` for a change in a
maintainer-only area. Anything missing gets the needs-evidence label and one
comment listing it, edited on later events and never posted again. The sweep
closes a pull request still missing a required section 72 hours after that
comment, and one still missing anything else after 7 days; completing the
description reopens it. A complete one gets ready-for-review, which means a
maintainer will look, not that it is accepted. A pull request that only fixes
typos or whitespace in the docs and links no issue is closed at once. Nothing
else closes without the comment first.

Exempt: collaborators with write access or more, Dependabot, drafts, and pull
requests labeled maintainer-exempt (added when a maintainer reopens one the
check closed). Pull requests opened before this check went live (the first
commit that added the workflow) are never commented on or closed here, and
neither are ones a maintainer's comment already asked; for those only the
swap to ready-for-review applies, and the sweep closes the latter 7 days after
that comment.

Environment: GITHUB_TOKEN, GITHUB_REPOSITORY, GITHUB_EVENT_NAME,
GITHUB_EVENT_PATH; PR_QUALITY_DRY_RUN=1 prints the writes instead of making
them; PR_QUALITY_BOT_LOGIN is the account whose comments are the check's own
(default github-actions[bot]). The log never contains the description.
"""

from __future__ import annotations

import datetime as dt
import difflib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field

NEEDS = "needs-evidence"
READY = "ready-for-review"
EXEMPT = "maintainer-exempt"
GO = "go"
LABELS = {
    NEEDS: ("d93f0b", "Missing part of what a PR needs (see CONTRIBUTING.md)"),
    READY: ("0e8a16", "Shows its work; waiting for a maintainer to look"),
    EXEMPT: ("c5def5", "Skips the pull request quality check"),
    GO: ("1d76db", "A maintainer agreed to this approach; a PR for it is welcome"),
}
WORKFLOW_PATH = ".github/workflows/pr-quality.yml"
SECTION_GRACE = dt.timedelta(hours=72)  # a required section is absent or empty
OTHER_GRACE = dt.timedelta(days=7)  # only judged items are missing
MAX_CLOSES_PER_SWEEP = 50
MAX_ISSUE_LOOKUPS = 5
WRITE_ACCESS = {"admin", "maintain", "write"}
TEAM = {"OWNER", "MEMBER", "COLLABORATOR"}  # author_association of people who may ask on the check's behalf
DEPENDABOT = "dependabot[bot]"
DEFAULT_BOT = "github-actions[bot]"

# Every comment about this bar starts with MARKER, whoever posts it. The
# check's own comment also ends with a STATUS line, its close notes a CLOSED line.
MARKER = "<!-- pr-quality"
STATUS = "<!-- pr-quality:status"
CLOSED = "<!-- pr-quality:closed"
STATUS_LINE = re.compile(r"<!-- pr-quality:status ([^>]*)-->")
CLOSED_REASON = re.compile(r"<!-- pr-quality:closed reason=(\w+) -->")

# ---------------------------------------------------------------- the comment

INTRO = (
    "Thanks for opening this. Freefall only reviews PRs that show their work and move the project forward, "
    "so we can spend review time on real fixes."
)
OUTRO = (
    "What we merge: real bugs with a repro, measured speed or accuracy gains on our own benchmark and "
    "100-case suite, and safety fixes. We do not take docs-only, typo, format, rename or small changes that "
    'fix no issue. The full rules are in CONTRIBUTING.md under "What a PR needs".'
)
# One line per missing item, in this order.
BULLETS = {
    "log": (
        "- **Agent log:** every prompt and message you sent to your AI or coding agent for this change "
        "(paste it, attach a file or link a gist; remove keys and personal data)."
    ),
    "video": "- **Demo video:** a short recording showing the problem, your fix working, and the tests.",
    "evidence": "- **Before and after proof:** a test that fails on main and passes on this PR.",
    "impact": (
        "- **Impact:** one of these, with raw output attached: a linked bug with a repro; a speed gain from "
        "`scripts/latency_bench.py --compare main` (step p50 and p95); an accuracy gain from "
        "`scripts/e2e_suite.py` (pass count versus main); or a safety fix."
    ),
    "mac": (
        "- **Mac recording:** this touches the Mac app, so please add a recording on a real Mac with your "
        "macOS version and chip."
    ),
    "issue": (
        "- **Linked issue:** this is a small change with no linked issue. Please open an issue describing the "
        "bottleneck first. Small or docs-only changes are closed."
    ),
    "commands": (
        "- **Commands to reproduce:** the exact commands behind every number, so we can rerun them on our own test Mac."
    ),
    "protected": (
        "- **Maintainer-only area:** this changes permissions, capture, input, safety, release, signing or CI "
        "files, which only maintainers change unless an issue invited it. Please link the issue where a "
        f"maintainer asked for it (it has the `{GO}` label)."
    ),
    "secret": (
        "- **No keys in the description:** something in the description looks like an API key or token. "
        "Delete it, then rotate that key (revoke it and make a new one); GitHub keeps earlier versions of a "
        "description, so deleting it is not enough."
    ),
}
ORDER = tuple(BULLETS)

# ---------------------------------------------------------------- sections

SECTIONS = ("log", "video", "evidence", "impact", "commands", "mac")
REQUIRED = ("log", "video", "evidence", "impact", "commands")
MIN_LOG_CHARS = 400  # a pasted log shorter than this is not a log
MIN_TEXT_CHARS = 40  # proof or impact described in fewer characters is a placeholder

HEADING = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+?)[ \t#]*$")
BOLD_LABEL = re.compile(r"^\s*\*\*([^*\n]{3,60}?):?\*\*:?[ \t]*(.*)$")
FENCE = re.compile(r"^\s*(`{3,}|~{3,})")
HTML_COMMENT = re.compile(r"<!--.*?-->", re.S)
URL = re.compile(r"https?://[^\s<>()\[\]\"'`]+")
ISSUE_REF = re.compile(r"(?<![\w&/])#(\d{1,7})\b|github\.com/([\w.-]+/[\w.-]+)/issues/(\d{1,7})\b")
VIDEO_EXT = (".mp4", ".mov", ".webm", ".m4v", ".mkv", ".avi", ".gif")
RAW_OUTPUT = re.compile(r"^\s*(`{3,}|~{3,})|https?://", re.M)  # a fenced block or a link to it
BENCH = re.compile(r"latency_bench|e2e_suite")
SAFETY = re.compile(r"(?i)\b(safety|security)\b")
COMMAND = re.compile(r"^\s*(`{3,}|~{3,})|`[^`\n]{2,}\s[^`\n]{2,}`", re.M)  # a fenced block or `cmd arg`
MACOS_VERSION = re.compile(r"(?i)\bmacOS\s*\d{2}\b|\b(Ventura|Sonoma|Sequoia|Tahoe)\b")
CHIP = re.compile(r"(?i)\bM[1-9](?:\s*(?:Pro|Max|Ultra))?\b|\bIntel\b|\bApple silicon\b")


def part_of(heading: str) -> str | None:
    h = heading.lower()
    if "agent log" in h or "prompt" in h:
        return "log"
    if "mac" in h and "recording" in h:
        return "mac"
    if "video" in h or "demo" in h:
        return "video"
    if ("before" in h and "after" in h) or "evidence" in h or ("proof" in h and "of work" not in h):
        return "evidence"
    if "command" in h or "reproduc" in h:
        return "commands"
    if "impact" in h or "issue" in h or "bottleneck" in h:
        return "impact"
    return None


def _top_heading(line: str) -> bool:
    h = HEADING.match(line)
    return bool(h and len(h.group(1)) <= 2 and part_of(h.group(2).split(":")[0]))


def _parse(lines: list[str], headings_end_fences: bool) -> tuple[dict[str, list[str]], bool]:
    out: dict[str, list[str]] = {}
    current: str | None = None
    level = 0
    fence: str | None = None
    for line in lines:
        f = FENCE.match(line)
        if fence and headings_end_fences and _top_heading(line):
            fence = None  # a fence left open runs into the next template heading, and stops there
        if fence:
            if f and f.group(1)[0] == fence[0] and len(f.group(1)) >= len(fence):
                fence = None
        elif f:
            fence = f.group(1)
        else:
            h = HEADING.match(line)
            b = None if h else BOLD_LABEL.match(line)
            if h or b:
                text = h.group(2) if h else b.group(1)
                part = part_of(text.split(":")[0] if h else text)
                depth = len(h.group(1)) if h else 7
                if part:  # a known heading always starts its part, even nested under another
                    current, level = part, min(depth, 6) if h else level or 6
                    out.setdefault(part, [])
                    rest = text.split(":", 1)[1] if h and ":" in text else (b.group(2) if b else "")
                    if rest.strip():
                        out[part].append(rest)
                    continue
                if h and not (current and depth > level):
                    current = None  # an unknown heading at the part's level or above ends it
                    continue
        if current:
            out[current].append(line)
    return out, fence is not None


def sections(body: str) -> dict[str, str]:
    """The text under each known heading or bold label, HTML comments removed.

    A heading inside a fenced code block is text; an unknown deeper heading
    continues the part (a pasted log can have its own headings). When the
    fences do not pair up, a template heading (## Demo video) ends an open
    fence, so one unclosed fence cannot hide the rest.
    """
    lines = HTML_COMMENT.sub("", body).splitlines()
    out, unclosed = _parse(lines, headings_end_fences=False)
    if unclosed:
        out, _ = _parse(lines, headings_end_fences=True)
    return {k: "\n".join(v).strip() for k, v in out.items()}


def prose(body: str) -> str:
    """The description without HTML comments and fenced code blocks (unpaired fences as in sections())."""
    lines = HTML_COMMENT.sub("", body).splitlines()
    for headings_end_fences in (False, True):
        out, fence = [], None
        for line in lines:
            f = FENCE.match(line)
            if fence and headings_end_fences and _top_heading(line):
                fence = None
            if fence:
                if f and f.group(1)[0] == fence[0] and len(f.group(1)) >= len(fence):
                    fence = None
            elif f:
                fence = f.group(1)
            else:
                out.append(line)
        if fence is None:
            break
    return "\n".join(out)


def issue_refs(body: str, repo: str) -> list[int]:
    """Issue numbers this description names in this repository, outside code, at most MAX_ISSUE_LOOKUPS."""
    nums: list[int] = []
    for m in ISSUE_REF.finditer(prose(body)):
        if m.group(1):
            n = int(m.group(1))
        elif m.group(2).lower() == repo.lower():
            n = int(m.group(3))
        else:
            continue
        if n not in nums:
            nums.append(n)
    return nums[:MAX_ISSUE_LOOKUPS]


def urls(text: str) -> list[str]:
    return [u.rstrip(".,;:!?*_") for u in URL.findall(text)]


def is_video_link(url: str) -> bool:
    try:
        p = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    host = (p.hostname or "").lower()
    for prefix in ("www.", "m."):
        host = host.removeprefix(prefix)
    path = p.path
    if host in ("youtube.com", "youtube-nocookie.com"):
        return (path == "/watch" and "v=" in p.query) or path.startswith(("/shorts/", "/embed/", "/live/"))
    if host == "youtu.be":
        return len(path) > 1
    if host == "loom.com":
        return path.startswith(("/share/", "/embed/"))
    if host in ("vimeo.com", "player.vimeo.com"):
        return re.match(r"^/(?:video/)?\d+", path) is not None
    if host == "asciinema.org":
        return path.startswith("/a/")
    if host == "drive.google.com":
        return path.startswith("/file/")
    if host == "dropbox.com":
        return path.startswith(("/s/", "/scl/"))
    if host == "github.com" and path.startswith("/user-attachments/assets/"):
        return True  # a video uploaded into the description
    return path.lower().endswith(VIDEO_EXT)


def has_video(text: str) -> bool:
    return any(is_video_link(u) for u in urls(text))


def log_ok(text: str, files: list[str]) -> bool:
    if urls(text) or len(text) >= MIN_LOG_CHARS:
        return True
    return any(name in text for name in files if len(name) > 3)  # a log added as a file in the PR


def impact_ok(text: str) -> bool:
    """Bench or suite numbers with their raw output, or a safety fix. A linked bug is checked by the caller."""
    if BENCH.search(text) and RAW_OUTPUT.search(text):
        return True
    return bool(SAFETY.search(text)) and len(text) >= MIN_TEXT_CHARS


# ---------------------------------------------------------------- secrets

# Shapes of real keys and tokens. A match is never printed or quoted anywhere.
SECRET_PATTERNS = [
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),  # AWS access key
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b"),  # GitHub tokens
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{40,}\b"),
    re.compile(r"\bglpat-[A-Za-z0-9_-]{20,}\b"),  # GitLab
    re.compile(r"\bsk-(?:ant-|proj-|or-v1-)?[A-Za-z0-9_-]{32,}"),  # Anthropic, OpenAI, OpenRouter
    re.compile(r"\b(?:sk|rk)_live_[A-Za-z0-9]{20,}\b"),  # Stripe
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),  # Google
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"),  # Slack
    re.compile(r"\bhf_[A-Za-z0-9]{30,}\b"),  # Hugging Face
    re.compile(r"\bgsk_[A-Za-z0-9]{40,}\b"),  # Groq
    re.compile(r"\bxai-[A-Za-z0-9]{40,}\b"),  # xAI
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),  # JWT
    re.compile(r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----"),
    re.compile(
        r"(?i)\b(?:api[_-]?key|secret[_-]?key|access[_-]?token|auth[_-]?token)\b[\"']?\s*[:=]\s*[\"']?"
        r"(?=[A-Za-z0-9_\-]*\d)(?=[A-Za-z0-9_\-]*[A-Za-z])[A-Za-z0-9_\-]{24,}"
    ),
]
PLACEHOLDER = re.compile(r"(?i)example|(.)\1{7,}|x{6,}")  # sk-ant-xxxx..., AWS's AKIA...EXAMPLE


def has_secret(text: str) -> bool:
    return any(not PLACEHOLDER.search(m.group(0)) for p in SECRET_PATTERNS for m in p.finditer(text))


# ---------------------------------------------------------------- the changed files

DOC_EXT = (".md", ".mdx", ".rst", ".adoc")
DEPENDENCY_FILES = re.compile(
    r"(?:^|/)(?:pyproject\.toml|Cargo\.toml|Cargo\.lock|Package\.swift|Package\.resolved|uv\.lock|"
    r"requirements[^/]*\.(?:txt|in)|brain-lock[^/]*\.txt)$"
)
TEST_FILE = re.compile(
    r"(?:^|/)(?:tests?|Tests)/|(?:^|/)test_[^/]+\.py$|_test\.(?:py|rs)$|Tests?\.swift$|(?:^|/)conftest\.py$"
)
RUST_TEST = re.compile(r"^\+.*#\[(?:cfg\(test\)|(?:\w+::)?test)\]", re.M)  # an inline Rust test added
MAC_FILE = re.compile(r"^app/|\.swift$")
# Maintainer-only unless an issue invited the change: permissions, capture,
# input and safety, and the release, signing and CI files.
PROTECTED = re.compile(
    r"^src/freefall/(?:act|capture|safety)/|^src/freefall/(?:privacy|redact)\.py$|"
    r"^app/Sources/.*(?:Permission|Capture|Input|Safety)[^/]*$|"
    r"^\.github/|^packaging/|^clients/windows/packaging/|^scripts/ci/|"
    r"^scripts/(?:build_dmg\.sh|check_dmg\.sh|dmg_brain\.py|install\.sh)$"
)
MAX_API_FILES = 3000  # the API lists no more; beyond it, assume the worst
MIN_CODE_LINES = 20
MAX_TYPO_FILES = 10
MAX_TYPO_LINES = 30


def is_doc(path: str) -> bool:
    if DEPENDENCY_FILES.search(path):
        return False
    p = path.lower()
    return p.endswith(DOC_EXT) or (p.startswith("docs/") and p.endswith(".html"))


def is_code(path: str) -> bool:
    return not (is_doc(path) or TEST_FILE.search(path) or DEPENDENCY_FILES.search(path))


def is_test(f: dict) -> bool:
    name = f.get("filename", "")
    return bool(TEST_FILE.search(name)) or (name.endswith(".rs") and bool(RUST_TEST.search(f.get("patch") or "")))


def code_lines(files: list[dict]) -> int:
    """Lines added and removed outside tests, docs and dependency pins."""
    return sum(int(f.get("changes") or 0) for f in files if is_code(f.get("filename", "")))


def _distance(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def small_edit(old: str, new: str) -> bool:
    """Whitespace only, or at most two words each changed by a few letters."""
    a, b = old.split(), new.split()
    if a == b:
        return True
    changed = 0
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        changed += max(i2 - i1, j2 - j1)
        if changed > 2 or _distance(" ".join(a[i1:i2]), " ".join(b[j1:j2])) > 3:
            return False
    return True


def change_runs(patch: str) -> list[tuple[list[str], list[str]]]:
    """(removed lines, added lines) for each run of changes in a unified diff."""
    runs: list[tuple[list[str], list[str]]] = []
    minus: list[str] = []
    plus: list[str] = []
    for line in patch.splitlines():
        if line.startswith("-"):
            if plus:  # a removal after additions starts a new run
                runs.append((minus, plus))
                minus, plus = [], []
            minus.append(line[1:])
        elif line.startswith("+"):
            plus.append(line[1:])
        elif line.startswith("\\"):
            continue  # "\ No newline at end of file"
        else:
            if minus or plus:
                runs.append((minus, plus))
            minus, plus = [], []
    if minus or plus:
        runs.append((minus, plus))
    return runs


def typo_only(files: list[dict]) -> bool:
    """True only when sure: every file is a modified doc whose changes are small word or whitespace fixes."""
    if not files or len(files) > MAX_TYPO_FILES:
        return False
    lines = 0
    for f in files:
        patch = f.get("patch")
        if f.get("status") != "modified" or not is_doc(f.get("filename", "")) or not patch:
            return False
        for minus, plus in change_runs(patch):
            minus = [m for m in minus if m.strip()]
            plus = [p for p in plus if p.strip()]
            if len(minus) != len(plus):
                return False
            lines += len(plus)
            if lines > MAX_TYPO_LINES or not all(small_edit(m, p) for m, p in zip(minus, plus)):
                return False
    return True


# ---------------------------------------------------------------- the verdict


@dataclass
class Verdict:
    missing: list[str] = field(default_factory=list)  # BULLETS keys, in ORDER
    section_missing: bool = False  # a required section is absent or empty: the 72-hour close
    text_ok: bool = False  # the description alone clears the bar (the file list may be stale)
    typo_only: bool = False
    linked_issue: bool = False
    score: str = ""  # checks passed of checks that apply, for the log

    @property
    def complete(self) -> bool:
        return not self.missing

    @property
    def close_as_typo(self) -> bool:
        return self.typo_only and not self.linked_issue

    @property
    def grace(self) -> dt.timedelta:
        return SECTION_GRACE if self.section_missing else OTHER_GRACE


# An issue's labels, None when the number is not an issue (a pull request, or
# missing); raises when the lookup fails.
IssueLookup = Callable[[int], "set[str] | None"]


def evaluate(body: str, files: list[dict], repo: str = "", lookup: IssueLookup | None = None) -> Verdict:
    names = [f.get("filename", "") for f in files]
    s = sections(body)
    linked = invited = False
    for n in issue_refs(body, repo):
        try:
            labels = lookup(n) if lookup else None
        except Exception:  # unknown: never close at once on a guess, never count it as an invitation
            linked = True
            continue
        if labels is not None:
            linked = True
            invited = invited or GO in labels
    small = code_lines(files) < MIN_CODE_LINES

    present = {k: bool(s.get(k)) for k in REQUIRED}
    evidence = len(s.get("evidence", "")) >= MIN_TEXT_CHARS or bool(urls(s.get("evidence", "")))
    checks = {
        "log": log_ok(s.get("log", ""), names),
        "video": has_video(s.get("video", "")),
        "evidence": evidence and any(is_test(f) for f in files),
        "impact": linked or impact_ok(s.get("impact", "")),
        "commands": bool(COMMAND.search(s.get("commands", ""))),
        "secret": not has_secret(body),
    }
    mac_ok = True
    if any(MAC_FILE.search(n) for n in names):
        mac = s.get("mac", "")
        checks["mac"] = mac_ok = has_video(mac) and bool(MACOS_VERSION.search(mac)) and bool(CHIP.search(mac))
    if len(files) >= MAX_API_FILES or any(PROTECTED.search(n) for n in names):
        checks["protected"] = invited
    checks["issue"] = linked or not small
    text_ok = all(checks[k] for k in ("log", "video", "impact", "commands", "secret")) and evidence and mac_ok
    if not checks["issue"]:
        # A small change with no issue: only "open an issue first" applies.
        missing = ["issue"] + (["secret"] if not checks["secret"] else [])
        section_missing = False
    else:
        missing = [k for k in ORDER if k in checks and not checks[k]]
        # Nothing parsed at all may be the check's mistake: give it the longer wait.
        section_missing = any(present.values()) and not all(present.values())
    return Verdict(
        missing=missing,
        section_missing=section_missing,
        text_ok=text_ok,
        typo_only=typo_only(files),
        linked_issue=linked,
        score=f"{sum(checks.values())}/{len(checks)}",
    )


# ---------------------------------------------------------------- comments


def iso(t: dt.datetime) -> str:
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_time(s: str | None) -> dt.datetime | None:
    if not s:
        return None
    try:
        return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


def missing_comment(v: Verdict, since: dt.datetime, deadline: dt.datetime) -> str:
    return "\n".join(
        [
            "<!-- pr-quality -->",
            INTRO,
            "",
            "This PR is missing:",
            *(BULLETS[k] for k in v.missing),
            "",
            f"Please edit the description to add these. If it still does not meet the bar on "
            f"{deadline.astimezone(dt.timezone.utc):%Y-%m-%d}, it will be closed. You can reopen it, or open a "
            "new one, any time once it does.",
            "",
            OUTRO,
            f"{STATUS} state=missing since={iso(since)} deadline={iso(deadline)} score={v.score} -->",
        ]
    )


def complete_comment() -> str:
    return "\n".join(
        [
            "<!-- pr-quality -->",
            f"Thanks, the description now has everything this check looks for. It is labeled {READY}, and "
            "maintainers review in their own order.",
            f"{STATUS} state=complete -->",
        ]
    )


def stale_close_comment() -> str:
    return "\n".join(
        [
            "<!-- pr-quality -->",
            "Closing this for now: it still does not meet the bar listed above. No problem: edit the description "
            "to add what is missing and this PR reopens for review on its own, or open a new one any time. "
            "Thanks for your work on it.",
            f"{CLOSED} reason=stale -->",
        ]
    )


def typo_close_comment(v: Verdict) -> str:
    lines = [
        "<!-- pr-quality -->",
        INTRO,
        "",
        "This PR only fixes typos or whitespace in the docs and links no issue, so we are closing it. If it "
        "fixes a reported issue, link it in the description (for example Fixes #123) and it reopens for review.",
    ]
    if "secret" in v.missing:
        lines += ["", BULLETS["secret"]]
    lines += ["", OUTRO, f"{CLOSED} reason=typo -->"]
    return "\n".join(lines)


# ---------------------------------------------------------------- GitHub API


class GitHub:
    """The few REST calls the check makes. With dry_run, writes are printed instead."""

    def __init__(self, token: str, repo: str, api: str = "https://api.github.com", dry_run: bool = False):
        self.token, self.repo, self.api, self.dry_run = token, repo, api.rstrip("/"), dry_run
        self._labels_ready = False

    def _call(self, method: str, path: str, body: dict | None = None) -> tuple[int, object, dict]:
        url = path if path.startswith("http") else f"{self.api}{path}"
        data = json.dumps(body).encode() if body is not None else None
        for attempt in range(3):
            req = urllib.request.Request(url, data=data, method=method)
            req.add_header("Accept", "application/vnd.github+json")
            req.add_header("Authorization", f"Bearer {self.token}")
            req.add_header("X-GitHub-Api-Version", "2022-11-28")
            if data is not None:
                req.add_header("Content-Type", "application/json")
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    raw = r.read()
                    return r.status, (json.loads(raw) if raw else None), dict(r.headers)
            except urllib.error.HTTPError as e:
                limited = e.code == 429 or (e.code == 403 and e.headers.get("x-ratelimit-remaining") == "0")
                if attempt < 2 and (e.code >= 500 or limited or e.headers.get("retry-after")):
                    time.sleep(min(60, int(e.headers.get("retry-after") or 5 * (attempt + 1))))
                    continue
                return e.code, None, dict(e.headers)
        return 0, None, {}

    def get(self, path: str) -> object:
        status, data, _ = self._call("GET", path)
        if status != 200:
            raise RuntimeError(f"GET {path.split('?')[0]}: HTTP {status}")
        return data

    def paged(self, path: str, max_pages: int = 30) -> list:
        out: list = []
        url = f"{self.api}{path}{'&' if '?' in path else '?'}per_page=100"
        for _ in range(max_pages):
            status, data, headers = self._call("GET", url)
            if status != 200:
                raise RuntimeError(f"GET {path.split('?')[0]}: HTTP {status}")
            out += data or []
            m = re.search(r'<([^>]+)>;\s*rel="next"', headers.get("Link") or headers.get("link") or "")
            if not m:
                break
            url = m.group(1)
        return out

    def write(self, method: str, path: str, body: dict | None = None, what: str = "") -> object:
        if self.dry_run:
            print(f"dry run: would {what or method + ' ' + path}")
            return {"id": 0}
        status, data, _ = self._call(method, path, body)
        if status not in (200, 201, 204):
            raise RuntimeError(f"{method} {path}: HTTP {status}")
        return data

    # reads
    def permission(self, login: str) -> set[str]:
        status, data, _ = self._call("GET", f"/repos/{self.repo}/collaborators/{urllib.parse.quote(login)}/permission")
        if status != 200 or not isinstance(data, dict):
            return set()
        return {data.get("permission") or "", data.get("role_name") or ""}

    def pr_files(self, n: int) -> list[dict]:
        return self.paged(f"/repos/{self.repo}/pulls/{n}/files")

    def comments(self, n: int) -> list[dict]:
        return self.paged(f"/repos/{self.repo}/issues/{n}/comments")

    def pull(self, n: int) -> dict:
        return self.get(f"/repos/{self.repo}/pulls/{n}")  # type: ignore[return-value]

    def issue(self, n: int) -> dict:
        return self.get(f"/repos/{self.repo}/issues/{n}")  # type: ignore[return-value]

    def issue_labels(self, n: int) -> set[str] | None:
        status, data, _ = self._call("GET", f"/repos/{self.repo}/issues/{n}")
        if status in (404, 410):
            return None
        if status != 200 or not isinstance(data, dict):
            raise RuntimeError(f"GET issue {n}: HTTP {status}")
        if "pull_request" in data:
            return None
        return {lb.get("name", "") for lb in data.get("labels") or [] if isinstance(lb, dict)}

    def open_with_label(self, label: str) -> list[dict]:
        q = urllib.parse.quote(label)
        return [i for i in self.paged(f"/repos/{self.repo}/issues?state=open&labels={q}") if "pull_request" in i]

    def go_live(self) -> dt.datetime | None:
        """When the workflow first landed on the default branch, or None when unknown."""
        try:
            commits = self.paged(f"/repos/{self.repo}/commits?path={urllib.parse.quote(WORKFLOW_PATH)}")
        except RuntimeError:
            return None
        if not commits:
            return None
        return parse_time(((commits[-1].get("commit") or {}).get("committer") or {}).get("date"))

    # writes
    def ensure_labels(self) -> None:
        if self._labels_ready:
            return
        for name, (color, desc) in LABELS.items():
            status, _, _ = self._call("GET", f"/repos/{self.repo}/labels/{urllib.parse.quote(name)}")
            if status == 404:
                body = {"name": name, "color": color, "description": desc}
                self.write("POST", f"/repos/{self.repo}/labels", body, f"create label {name}")
        self._labels_ready = True

    def add_label(self, n: int, label: str) -> None:
        self.ensure_labels()
        self.write("POST", f"/repos/{self.repo}/issues/{n}/labels", {"labels": [label]}, f"label #{n} {label}")

    def remove_label(self, n: int, label: str) -> None:
        q = urllib.parse.quote(label)
        self.write("DELETE", f"/repos/{self.repo}/issues/{n}/labels/{q}", None, f"remove {label} from #{n}")

    def comment(self, n: int, body: str) -> None:
        self.write("POST", f"/repos/{self.repo}/issues/{n}/comments", {"body": body}, f"comment on #{n}")

    def edit_comment(self, cid: int, body: str) -> None:
        self.write("PATCH", f"/repos/{self.repo}/issues/comments/{cid}", {"body": body}, f"edit comment {cid}")

    def set_state(self, n: int, state: str) -> None:
        self.write("PATCH", f"/repos/{self.repo}/pulls/{n}", {"state": state}, f"set #{n} {state}")


# ---------------------------------------------------------------- decisions


def label_names(item: dict) -> set[str]:
    return {lb["name"] for lb in item.get("labels") or [] if isinstance(lb, dict) and "name" in lb}


def has_write(login: str, assoc: str, gh: GitHub) -> bool:
    if assoc == "OWNER":
        return True
    return assoc in ("MEMBER", "COLLABORATOR") and bool(gh.permission(login) & WRITE_ACCESS)


def exempt_reason(pr: dict, labels: set[str], gh: GitHub) -> str | None:
    login = (pr.get("user") or {}).get("login") or ""
    if EXEMPT in labels:
        return "labeled " + EXEMPT
    if login == DEPENDABOT:
        return "Dependabot"
    if pr.get("draft"):
        return "draft"
    if has_write(login, pr.get("author_association") or "", gh):
        return "write access"
    return None


@dataclass
class Thread:
    status: dict | None = None  # the check's own comment
    state: str | None = None  # its state: missing or complete
    since: dt.datetime | None = None  # when it first asked; the close clock starts here
    deadline: dt.datetime | None = None  # the date its comment gave
    asked: bool = False  # a maintainer's pr-quality comment asked first
    asked_at: dt.datetime | None = None
    closed_reason: str | None = None  # why the check last closed it, if it did


def read_thread(comments: list[dict], bot: str) -> Thread:
    """The check's own comment, its close notes, and whether a maintainer's comment already asked.

    A comment someone else posted is never edited; a maintainer's one only
    starts the clock. A marker in anyone else's comment means nothing.
    """
    t = Thread()
    for c in comments:
        body = c.get("body") or ""
        if MARKER not in body:
            continue
        ours = (c.get("user") or {}).get("login") == bot
        m = STATUS_LINE.search(body)
        if ours and m and t.status is None:
            fields = dict(kv.split("=", 1) for kv in m.group(1).split() if "=" in kv)
            t.status, t.state = c, fields.get("state")
            t.since, t.deadline = parse_time(fields.get("since")), parse_time(fields.get("deadline"))
        elif ours and CLOSED in body:
            r = CLOSED_REASON.search(body)
            t.closed_reason = r.group(1) if r else None
        elif not ours and not t.asked and c.get("author_association") in TEAM:
            t.asked, t.asked_at = True, parse_time(c.get("created_at"))
    return t


def swap_to_ready(gh: GitHub, n: int, labels: set[str]) -> None:
    if NEEDS in labels:
        gh.remove_label(n, NEEDS)
    if READY not in labels:
        gh.add_label(n, READY)


def check_pr(gh: GitHub, pr: dict, action: str, now: dt.datetime, bot: str, sender: dict | None = None) -> str:
    """Check one pull request after an event. Returns what it did, for the log."""
    n = pr["number"]
    labels = label_names(pr)
    reason = exempt_reason(pr, labels, gh)
    if reason:
        if NEEDS in labels and reason != "draft":
            gh.remove_label(n, NEEDS)
        return f"#{n}: exempt ({reason})"

    who = (sender or {}).get("login") or ""
    author = (pr.get("user") or {}).get("login") or ""
    if action == "reopened" and who and who != author and who != bot and gh.permission(who) & WRITE_ACCESS:
        gh.add_label(n, EXEMPT)  # a maintainer reopened it: the check steps aside
        if NEEDS in labels:
            gh.remove_label(n, NEEDS)
        return f"#{n}: reopened by a maintainer, now {EXEMPT}"

    files = gh.pr_files(n)
    v = evaluate(pr.get("body") or "", files, gh.repo, gh.issue_labels)
    t = read_thread(gh.comments(n), bot)

    if pr.get("state") == "closed":
        closed_by = (gh.issue(n).get("closed_by") or {}).get("login")
        if action != "edited" or closed_by != bot or not t.closed_reason:
            return f"#{n}: closed, left alone"
        # A closed pull request's file list can be stale, so the description decides.
        if (t.closed_reason == "stale" and not v.text_ok) or (t.closed_reason == "typo" and not v.linked_issue):
            return f"#{n}: closed by this check, still short of the bar (score {v.score})"
        gh.set_state(n, "open")
        action = "reopened"
        files = gh.pr_files(n)
        v = evaluate(pr.get("body") or "", files, gh.repo, gh.issue_labels)

    if v.complete:
        swap_to_ready(gh, n, labels)
        if t.status and t.state != "complete":
            gh.edit_comment(t.status["id"], complete_comment())
        return f"#{n}: complete (score {v.score})"

    go_live = gh.go_live()
    created = parse_time(pr.get("created_at"))
    new = go_live is not None and created is not None and created >= go_live
    if not new or (t.status is None and (t.asked or NEEDS in labels)):
        return f"#{n}: short of the bar; opened before this check or already asked, nothing posted"

    if v.close_as_typo and t.status is None:
        gh.set_state(n, "closed")
        gh.comment(n, typo_close_comment(v))
        return f"#{n}: closed, docs typo or whitespace only and no linked issue"

    if READY in labels:
        gh.remove_label(n, READY)
    keep = t.status is not None and t.state == "missing" and t.since is not None and action != "reopened"
    since = t.since if keep and t.since else now
    deadline = since + v.grace
    if keep and t.deadline and t.deadline > deadline:
        deadline = t.deadline  # a deadline the comment gave never moves earlier
    body = missing_comment(v, since, deadline)
    if t.status is None:
        gh.comment(n, body)  # the comment first: a label with no comment would never be swept
    elif (t.status.get("body") or "") != body:
        gh.edit_comment(t.status["id"], body)
    if NEEDS not in labels:
        gh.add_label(n, NEEDS)
    return f"#{n}: missing {', '.join(v.missing)} (score {v.score})"


def sweep(gh: GitHub, now: dt.datetime, bot: str) -> list[str]:
    """Close pull requests opened after go-live that are still short of the bar when their time is up."""
    go_live = gh.go_live()
    if go_live is None:
        return ["go-live date unknown, nothing closed"]
    gh.ensure_labels()
    log, closed = [], 0
    for issue in gh.open_with_label(NEEDS):
        n = issue["number"]
        created = parse_time(issue.get("created_at"))
        if created is None or created < go_live or EXEMPT in label_names(issue):
            continue
        try:
            t = read_thread(gh.comments(n), bot)
            # The clock starts at the check's own comment, or at a maintainer's comment that asked first.
            if t.status is not None:
                if t.state != "missing" or t.since is None:
                    continue
                since, promised = t.since, t.deadline
            elif t.asked and t.asked_at is not None:
                since, promised = t.asked_at, t.asked_at + OTHER_GRACE  # that comment gave 7 days
            else:
                continue
            if now - since < SECTION_GRACE:
                continue
            pr = gh.pull(n)
            labels = label_names(pr)
            if pr.get("state") != "open" or exempt_reason(pr, labels, gh):
                continue
            v = evaluate(pr.get("body") or "", gh.pr_files(n), gh.repo, gh.issue_labels)
            if v.complete:  # completed without an event reaching the check
                swap_to_ready(gh, n, labels)
                if t.status is not None:
                    gh.edit_comment(t.status["id"], complete_comment())
                log.append(f"#{n}: complete")
                continue
            due = max(since + v.grace, promised or since)
            if now < due:
                continue
            if closed >= MAX_CLOSES_PER_SWEEP:
                log.append("close limit reached, the rest wait for the next sweep")
                break
            gh.set_state(n, "closed")  # close first: a failed close posts no note, so no note is ever repeated
            gh.comment(n, stale_close_comment())
            closed += 1
            log.append(f"#{n}: closed, missing {', '.join(v.missing)} (score {v.score})")
        except RuntimeError as e:  # one pull request's failure does not stop the sweep
            log.append(f"#{n}: skipped, {e}")
    return log


def main() -> int:
    token = os.environ.get("GITHUB_TOKEN", "")
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if not token or not repo:
        print("GITHUB_TOKEN and GITHUB_REPOSITORY are required", file=sys.stderr)
        return 2
    api = os.environ.get("GITHUB_API_URL", "https://api.github.com")
    gh = GitHub(token, repo, api, dry_run=os.environ.get("PR_QUALITY_DRY_RUN") == "1")
    bot = os.environ.get("PR_QUALITY_BOT_LOGIN") or DEFAULT_BOT
    now = dt.datetime.now(dt.timezone.utc)
    if os.environ.get("GITHUB_EVENT_NAME") == "pull_request_target":
        with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as f:
            event = json.load(f)
        print(check_pr(gh, event["pull_request"], event.get("action", ""), now, bot, event.get("sender")))
    else:
        for line in sweep(gh, now, bot):
            print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
