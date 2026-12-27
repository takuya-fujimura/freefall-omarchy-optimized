"""The pull request quality check (.github/scripts/pr_quality.py), with fixture descriptions and a fake GitHub."""

from __future__ import annotations

import datetime as dt
import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / ".github" / "scripts" / "pr_quality.py"
WORKFLOW = ROOT / ".github" / "workflows" / "pr-quality.yml"
TEMPLATE = ROOT / ".github" / "pull_request_template.md"


@pytest.fixture(scope="module")
def q():
    spec = importlib.util.spec_from_file_location("pr_quality", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["pr_quality"] = mod  # dataclasses look the module up by name
    spec.loader.exec_module(mod)
    return mod


LOG = "```\n" + "\n".join(
    f"> step {i}: ask the agent to profile the capture loop and name the slow call" for i in range(8)
)
LOG += "\n```"
VIDEO = "https://www.loom.com/share/0123456789abcdef0123456789abcdef"
EVIDENCE = "Before: tests/test_capture.py::test_skip fails (1 failed). After: 1 passed.\n```\n1 passed in 0.4s\n```"
IMPACT = "Fixes #812. Each step waits on a full-screen capture, which makes every step slow for users."
COMMANDS = "```\npython3 scripts/latency_bench.py --compare main\n```"
MAC = f"{VIDEO}\nmacOS 26.2 on an M3 Pro."
REPO = "o/r"
# Issues that exist in the repository, with their labels. Anything else is not an issue.
ISSUES: dict[int, set[str]] = {812: set(), 9: set(), 12: set(), 44: set(), 55: {"go"}}


def body(log=LOG, video=VIDEO, evidence=EVIDENCE, impact=IMPACT, commands=COMMANDS, mac=None, extra=""):
    text = (
        f"## Agent log\n\n<!-- every prompt -->\n{log}\n\n"
        f"## Demo video\n\n{video}\n\n"
        f"## Before and after proof\n\n{evidence}\n\n"
        f"## Impact\n\n{impact}\n\n"
        f"## Commands to reproduce\n\n{commands}\n\n"
    )
    if mac is not None:
        text += f"## Mac recording\n\n{mac}\n\n"
    return text + f"## Checklist\n\n- [x] make ci passes on my machine and covers every changed line here\n{extra}"


def file(name, changes=40, status="modified", patch="@@ -1 +1 @@\n-a = 1\n+a = 2"):
    return {"filename": name, "status": status, "changes": changes, "patch": patch}


CODE = file("src/freefall/decide/planner.py")
TEST = file("tests/test_planner.py", changes=30)
FILES = [CODE, TEST]


def ev(q, text, files=FILES, issues=ISSUES):
    def lookup(n):
        if issues is None:
            raise RuntimeError("API down")
        return issues.get(n)

    return q.evaluate(text, files, REPO, lookup)


# ---------------------------------------------------------------- sections


def test_a_full_description_is_complete(q):
    v = ev(q, body())
    assert v.missing == [] and v.complete and v.text_ok and v.score == "7/7"


def test_the_template_has_every_heading_and_nothing_filled_in(q):
    text = TEMPLATE.read_text()
    assert set(q.sections(text)) == set(q.SECTIONS)
    assert all(v == "" for v in q.sections(text).values())  # its guidance is all in HTML comments
    v = ev(q, text, FILES + [file("app/Sources/Main.swift")])
    assert v.missing == ["log", "video", "evidence", "impact", "mac", "commands"]


@pytest.mark.parametrize(
    "kwargs, missing, section",
    [
        ({"log": ""}, ["log"], True),
        ({"log": "I used an agent."}, ["log"], False),  # there but thin: the 7-day wait
        ({"video": ""}, ["video"], True),
        ({"video": "https://example.com/demo"}, ["video"], False),
        ({"evidence": "works"}, ["evidence"], False),
        ({"impact": "It is nicer this way and people will like it a lot."}, ["impact"], False),
        ({"commands": "I ran the tests."}, ["commands"], False),
        ({"commands": "`make`"}, ["commands"], False),
        ({"log": "", "video": "", "evidence": "", "commands": ""}, ["log", "video", "evidence", "commands"], True),
    ],
)
def test_each_empty_or_thin_part_is_reported(q, kwargs, missing, section):
    v = ev(q, body(**kwargs))
    assert v.missing == missing and v.section_missing is section


def test_a_missing_heading_is_a_missing_section(q):
    v = ev(q, body().replace("## Demo video", "Some words"))
    assert v.missing == ["video"] and v.section_missing


def test_a_description_with_no_sections_at_all_gets_the_longer_wait(q):
    v = ev(q, "Made it faster. Fixes #812.")
    assert "log" in v.missing and not v.section_missing and v.grace == q.OTHER_GRACE


def test_html_comment_placeholders_do_not_count(q):
    v = ev(q, body(evidence="<!-- a failing test, then a passing one, with the output pasted -->"))
    assert v.missing == ["evidence"] and v.section_missing


@pytest.mark.parametrize(
    "log",
    ["https://gist.github.com/someone/0123abcd", "See `notes/agent-log.md` in this pull request.", "x" * 400],
)
def test_a_log_can_be_a_link_a_file_in_the_pr_or_a_long_block(q, log):
    assert ev(q, body(log=log), FILES + [file("notes/agent-log.md")]).missing == []


def test_headings_inside_a_pasted_log_do_not_end_it(q):
    log = "```\n## Impact\n" + "line\n" * 5 + "```\n### My step 2\n" + "y" * 400
    s = q.sections(body(log=log))
    assert "My step 2" in s["log"] and s["impact"] == IMPACT


def test_an_unclosed_fence_does_not_hide_the_rest(q):
    v = ev(q, body(log="```\n" + "z" * 400))
    assert v.missing == []


def test_bold_labels_and_text_on_the_heading_line_count(q):
    text = (
        f"**Agent log:** https://gist.github.com/someone/abc\n\n**Demo video:** {VIDEO}\n\n"
        f"## Before and after proof: {EVIDENCE}\n\n**Impact:** {IMPACT}\n\n**Commands to reproduce:**\n{COMMANDS}\n"
    )
    assert ev(q, text).missing == []


def test_parts_nested_under_one_heading_are_each_found(q):
    text = body().replace("## ", "### ")
    assert ev(q, "## Proof of work\n\n" + text).missing == []


def test_indented_fences_in_a_list_hide_their_comments(q):
    commands = "1. Run:\n\n    ```\n    # reproduce\n    make ci-python\n    ```\n"
    assert q.sections(body(commands=commands))["commands"].endswith("```")


# ---------------------------------------------------------------- linked issues and impact


@pytest.mark.parametrize(
    "impact",
    [
        "Step p50 410 to 180 ms on scripts/latency_bench.py --compare main:\n```\nstep p50 180 p95 300\n```",
        "scripts/e2e_suite.py passes 91 of 100, main passes 84: https://gist.github.com/someone/abc",
        "A safety fix: a delete in Finder no longer skips the confirmation when the window moves.",
    ],
)
def test_each_kind_of_impact_counts(q, impact):
    assert ev(q, body(impact=impact)).missing == []


def test_a_linked_issue_anywhere_is_the_bug_impact(q):
    text = "Fixes #12\n\n" + body(impact="Users no longer lose the session when the brain restarts.")
    assert ev(q, text).missing == []


def test_a_bench_claim_without_raw_output_does_not_count(q):
    v = ev(q, body(impact="latency_bench says it is 40 percent faster than main on my machine."))
    assert v.missing == ["impact"] and not v.section_missing


@pytest.mark.parametrize(
    "text",
    [
        "color #333 and step #3",  # not issues in this repository
        "```\nFixes #812\n```",  # inside code
        "https://github.com/someone/else/issues/812",  # another repository
        "see PR #7",  # a pull request, not an issue
    ],
)
def test_only_a_real_issue_in_this_repo_counts_as_linked(q, text):
    assert not ev(q, text, issues={**ISSUES, 333: None, 3: None, 7: None}).linked_issue


def test_an_issue_url_in_this_repo_counts(q):
    assert ev(q, "https://github.com/o/r/issues/9").linked_issue


def test_a_failed_issue_lookup_never_closes_at_once(q):
    v = ev(q, "typo, see #9", [doc("@@ -1 +1 @@\n-Teh\n+The")], issues=None)
    assert v.linked_issue and not v.close_as_typo


# ---------------------------------------------------------------- files: tests, size, Mac, maintainer-only


def test_proof_needs_a_test_in_the_pr(q):
    v = ev(q, body(), [CODE])
    assert v.missing == ["evidence"] and not v.section_missing and v.text_ok


@pytest.mark.parametrize(
    "name",
    ["tests/test_x.py", "clients/core/tests/x.rs", "app/Tests/FooTests.swift", "src/a/b_test.py", "tests/conftest.py"],
)
def test_test_files_are_recognised(q, name):
    assert q.is_test(file(name))


def test_an_inline_rust_test_counts(q):
    rs = file("clients/core/src/session.rs", patch="@@ -1 +1,4 @@\n a\n+#[cfg(test)]\n+mod tests {\n+    #[test]")
    assert ev(q, body(), [CODE, rs]).missing == []
    assert not q.is_test(file("clients/core/src/session.rs"))


def test_a_small_change_with_no_issue_only_asks_for_an_issue(q):
    files = [file("src/freefall/cli.py", changes=6), TEST]
    v = ev(q, body(impact="It makes the output nicer for everyone who reads it."), files)
    assert v.missing == ["issue"] and not v.section_missing and v.grace == q.OTHER_GRACE


def test_docs_and_dependency_bumps_are_not_code(q):
    files = [file("README.md", 300), file("pyproject.toml", 4), file("clients/Cargo.lock", 200)]
    assert q.code_lines(files) == 0
    assert ev(q, "", files).missing == ["issue"]


def test_a_small_change_with_an_issue_is_judged_normally(q):
    assert ev(q, body(), [file("src/freefall/cli.py", changes=6), TEST]).missing == []


def test_the_mac_app_needs_a_recording_with_version_and_chip(q):
    files = FILES + [file("app/Sources/Overlay.swift")]
    assert ev(q, body(), files).missing == ["mac"]
    assert ev(q, body(mac=VIDEO), files).missing == ["mac"]  # no version or chip
    assert ev(q, body(mac=MAC), files).missing == []


@pytest.mark.parametrize(
    "name",
    [
        "src/freefall/safety/gate.py",
        "src/freefall/act/executor.py",
        "src/freefall/capture/screen.py",
        "app/Sources/PermissionsView.swift",
        ".github/workflows/ci.yml",
        "scripts/build_dmg.sh",
        "packaging/homebrew/freefall.rb",
    ],
)
def test_maintainer_only_areas_need_an_issue_labeled_go(q, name):
    files = [file(name), TEST]
    mac = MAC if name.startswith("app/") else None
    assert "protected" in ev(q, body(mac=mac), files).missing  # #812 has no go label
    assert "protected" not in ev(q, body(impact="Fixes #55, invited.", mac=mac), files).missing


def test_a_pr_past_the_api_file_limit_is_treated_as_maintainer_only(q):
    files = [file(f"src/freefall/m{i}.py", changes=1) for i in range(3000)] + [TEST]
    assert "protected" in ev(q, body(), files).missing


# ---------------------------------------------------------------- video links


@pytest.mark.parametrize(
    "url, ok",
    [
        ("https://www.youtube.com/watch?v=abc123", True),
        ("https://youtu.be/abc123", True),
        ("https://youtube.com/shorts/abc123", True),
        ("https://m.youtube.com/watch?v=abc", True),
        ("https://www.loom.com/share/abc", True),
        ("https://vimeo.com/123456", True),
        ("https://asciinema.org/a/123", True),
        ("https://drive.google.com/file/d/abc/view", True),
        ("https://www.dropbox.com/scl/fi/abc/demo", True),
        ("https://github.com/user-attachments/assets/1b2c3d4e-0000-4000-8000-000000000000", True),
        ("https://example.com/files/demo.MP4", True),
        ("https://cdn.example.com/a/demo.webm", True),
        ("https://example.com/a/demo.gif", True),
        ("https://user-images.githubusercontent.com/1/demo.mov", True),
        ("https://www.youtube.com/", False),
        ("https://www.youtube.com/@channel", False),
        ("https://www.loom.com/", False),
        ("https://example.com/demo", False),
        ("https://example.com/screenshot.png", False),
        ("https://github.com/o/r/pull/1", False),
    ],
)
def test_video_links(q, url, ok):
    assert q.is_video_link(url) is ok


def test_a_markdown_video_link_is_found(q):
    assert ev(q, body(video=f"[the demo]({VIDEO}).")).missing == []


# ---------------------------------------------------------------- secrets

FAKE_KEYS = [
    "sk-" + "ant-" + "a1" * 20,
    "sk-" + "proj-" + "Zb9" * 15,
    "gh" + "p_" + "A1b2" * 9,
    "AK" + "IA" + "QWERTYUIOP234567",
    "AI" + "za" + "Sy" + "Bc" * 16 + "D",
    "xo" + "xb-" + "1234567890-abcdef",
    "-----BEGIN " + "RSA PRIVATE KEY-----",
    "api_" + 'key = "' + "abc123def456ghi789jkl012" + '"',
]


@pytest.mark.parametrize("key", FAKE_KEYS)
def test_a_key_in_the_log_is_caught(q, key):
    v = ev(q, body(log=LOG + f"\nexport KEY={key}\n"))
    assert v.missing == ["secret"] and not v.complete


@pytest.mark.parametrize(
    "text",
    [
        "sk-learn is a library",
        "the api_key setting",
        "api_key = os.environ['KEY']",
        "task-1234-abcd",
        "#1234",
        "sk-" + "ant-" + "x" * 32,  # a placeholder
        "AK" + "IA" + "IOSFODNN7EXAMPLE",  # AWS's documentation key
    ],
)
def test_ordinary_text_and_placeholders_are_not_keys(q, text):
    assert not q.has_secret(text)


def test_the_comment_never_contains_any_part_of_the_key(q):
    key = "sk-" + "ant-" + "Q7" * 20
    v = ev(q, body(log=LOG + "\n" + key))
    when = dt.datetime(2027, 1, 2, tzinfo=dt.timezone.utc)
    text = q.missing_comment(v, when, when + v.grace)
    assert "rotate that key" in text
    for i in range(len(key) - 8):
        assert key[i : i + 9] not in text


# ---------------------------------------------------------------- typo-only diffs


def doc(patch, name="README.md", status="modified"):
    return file(name, changes=2, status=status, patch=patch)


@pytest.mark.parametrize(
    "files",
    [
        [doc("@@ -1,3 +1,3 @@\n ctx\n-Teh app recieves input.\n+The app receives input.\n ctx")],
        [doc("@@ -1 +1 @@\n-trailing space   \n+trailing space")],
        [doc("@@ -1,2 +1,3 @@\n a\n+\n b"), doc("@@ -4 +4 @@\n-occured\n+occurred", "docs/guide.md")],
        [
            doc(
                "@@ -1 +1 @@\n-<p>Freefal runs</p>\n\\ No newline at end of file\n+<p>Freefall runs</p>",
                "docs/index.html",
            )
        ],
    ],
)
def test_typo_and_whitespace_only_doc_diffs(q, files):
    assert q.typo_only(files)


@pytest.mark.parametrize(
    "files",
    [
        [],
        [CODE],
        [doc("@@ -1 +1 @@\n-Teh\n+The"), CODE],
        [doc("@@ -1 +1 @@\n-Run it once.\n+Run it twice with the new flag enabled.")],
        [doc("@@ -1 +1,2 @@\n-one\n+one\n+a whole new paragraph")],
        [doc("@@ -0,0 +1 @@\n+new", status="added")],
        [doc(None)],
        [doc("@@ -1 +1 @@\n-x = 1\n+x = 2", name="docs/app.js")],
        [doc("@@ -1 +1 @@\n-httpx==0.28.0\n+httpx==0.28.1", name="scripts/ci/requirements-tools.txt")],
        [doc("@@ -1 +1 @@\n-Teh\n+The", name=f"d{i}.md") for i in range(11)],
    ],
)
def test_anything_more_is_not_typo_only(q, files):
    assert not q.typo_only(files)


def test_a_typo_pr_with_no_issue_closes_but_one_linking_an_issue_does_not(q):
    files = [doc("@@ -1 +1 @@\n-Teh\n+The")]
    assert ev(q, "Fixed a typo.", files).close_as_typo
    assert not ev(q, "Fixed a typo, see #44.", files).close_as_typo


# ---------------------------------------------------------------- the fake GitHub

NOW = dt.datetime(2027, 1, 10, 12, 0, tzinfo=dt.timezone.utc)
LIVE = dt.datetime(2027, 1, 1, tzinfo=dt.timezone.utc)
BOT = "github-actions[bot]"


class FakeGitHub:
    repo = REPO

    def __init__(self, files=None, go_live=LIVE, permission=()):
        self.files = files if files is not None else FILES
        self.live = go_live
        self.perm = set(permission)
        self.labels: dict[int, set[str]] = {}
        self.threads: dict[int, list[dict]] = {}
        self.prs: dict[int, dict] = {}
        self.closed_by: dict[int, str] = {}
        self.writes: list[tuple] = []
        self.next_id = 100
        self.fail_close: set[int] = set()

    def add_pr(self, pr):
        self.prs[pr["number"]] = pr
        self.labels[pr["number"]] = {x["name"] for x in pr.get("labels", [])}
        self.threads.setdefault(pr["number"], [])

    def view(self, n):
        pr = dict(self.prs[n])
        pr["labels"] = [{"name": x} for x in sorted(self.labels[n])]
        return pr

    # reads
    def permission(self, login):
        return self.perm if login != "maintainer" else {"write"}

    def pr_files(self, n):
        return self.files

    def comments(self, n):
        return [dict(c) for c in self.threads[n]]

    def pull(self, n):
        return self.view(n)

    def issue(self, n):
        return {"closed_by": {"login": self.closed_by.get(n)}}

    def issue_labels(self, n):
        return ISSUES.get(n)

    def open_with_label(self, label):
        return [self.view(n) for n in self.prs if label in self.labels[n] and self.prs[n]["state"] == "open"]

    def go_live(self):
        return self.live

    # writes
    def ensure_labels(self):
        pass

    def add_label(self, n, label):
        self.writes.append(("label", n, label))
        self.labels[n].add(label)

    def remove_label(self, n, label):
        self.writes.append(("unlabel", n, label))
        self.labels[n].discard(label)

    def comment(self, n, text, login=BOT, at=None, assoc="NONE"):
        self.writes.append(("comment", n))
        when = (at or NOW).strftime("%Y-%m-%dT%H:%M:%SZ")
        c = {"id": self.next_id, "body": text, "user": {"login": login}, "created_at": when}
        c["author_association"] = assoc
        self.threads[n].append(c)
        self.next_id += 1

    def edit_comment(self, cid, text):
        self.writes.append(("edit", cid))
        for thread in self.threads.values():
            for c in thread:
                if c["id"] == cid:
                    assert c["user"]["login"] == BOT, "edited a comment that is not the check's"
                    c["body"] = text

    def set_state(self, n, state):
        if n in self.fail_close:
            raise RuntimeError("PATCH: HTTP 403")
        self.writes.append(("state", n, state))
        self.prs[n]["state"] = state
        if state == "closed":
            self.closed_by[n] = BOT


def pr(n=7, text=None, created=dt.datetime(2027, 1, 5, tzinfo=dt.timezone.utc), assoc="NONE", login="someone", **kw):
    out = {
        "number": n,
        "body": body() if text is None else text,
        "state": "open",
        "created_at": created.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "author_association": assoc,
        "user": {"login": login},
        "labels": [],
    }
    out.update(kw)
    return out


def run(q, gh, n, action, now=NOW, sender="someone"):
    return q.check_pr(gh, gh.view(n), action, now, BOT, {"login": sender})


def bot_comments(gh, n):
    return [c for c in gh.threads[n] if c["user"]["login"] == BOT]


def kinds(gh):
    return [w[0] for w in gh.writes]


# ---------------------------------------------------------------- events


def test_incomplete_gets_the_label_and_one_comment_listing_what_is_missing(q):
    gh = FakeGitHub()
    gh.add_pr(pr(text=body(video="", evidence="")))
    run(q, gh, 7, "opened")
    assert gh.labels[7] == {q.NEEDS}
    [c] = bot_comments(gh, 7)
    text = c["body"]
    assert text.startswith("<!-- pr-quality -->\n" + q.INTRO + "\n\nThis PR is missing:\n")
    assert q.BULLETS["video"] in text and q.BULLETS["evidence"] in text
    assert q.BULLETS["log"] not in text and q.BULLETS["impact"] not in text
    assert "does not meet the bar on 2027-01-13, it will be closed" in text  # 72 hours: a section is missing
    assert text.rstrip().endswith("-->") and "state=missing since=2027-01-10T12:00:00Z" in text
    assert kinds(gh) == ["comment", "label"]  # the comment before the label


def test_only_judged_items_missing_gives_7_days(q):
    gh = FakeGitHub(files=[CODE])  # no test in the PR
    gh.add_pr(pr())
    run(q, gh, 7, "opened")
    assert "on 2027-01-17, it will be closed" in bot_comments(gh, 7)[0]["body"]


def test_later_events_edit_the_same_comment_and_never_post_again(q):
    gh = FakeGitHub()
    gh.add_pr(pr(text=body(video="", evidence="")))
    run(q, gh, 7, "opened")
    gh.prs[7]["body"] = body(video="")
    run(q, gh, 7, "edited", NOW + dt.timedelta(hours=1))
    run(q, gh, 7, "synchronize", NOW + dt.timedelta(hours=2))
    [c] = bot_comments(gh, 7)
    assert q.BULLETS["evidence"] not in c["body"] and q.BULLETS["video"] in c["body"]
    assert "since=2027-01-10T12:00:00Z" in c["body"]  # the clock does not restart on an edit
    assert kinds(gh).count("comment") == 1
    assert kinds(gh).count("edit") == 1  # the synchronize changed nothing, so no edit


def test_a_deadline_never_moves_earlier(q):
    gh = FakeGitHub(files=[CODE])
    gh.add_pr(pr())  # only the test is missing: 7 days
    run(q, gh, 7, "opened")
    gh.prs[7]["body"] = body(video="")  # now a section is missing too: 72 hours, but the 7 days stand
    run(q, gh, 7, "edited", NOW + dt.timedelta(days=4))
    assert "on 2027-01-17, it will be closed" in bot_comments(gh, 7)[0]["body"]
    assert q.sweep(gh, NOW + dt.timedelta(days=4, hours=1), BOT) == []


def test_completing_it_swaps_the_label_and_edits_the_comment(q):
    gh = FakeGitHub()
    gh.add_pr(pr(text=body(video="")))
    run(q, gh, 7, "opened")
    gh.prs[7]["body"] = body()
    run(q, gh, 7, "edited")
    assert gh.labels[7] == {q.READY}
    [c] = bot_comments(gh, 7)
    assert "state=complete" in c["body"] and "Thanks, the description now has everything" in c["body"]


def test_a_complete_pr_gets_ready_for_review_and_no_comment(q):
    gh = FakeGitHub()
    gh.add_pr(pr())
    run(q, gh, 7, "opened")
    assert gh.labels[7] == {q.READY} and gh.threads[7] == []


def test_breaking_a_complete_pr_moves_it_back(q):
    gh = FakeGitHub()
    gh.add_pr(pr())
    run(q, gh, 7, "opened")
    gh.prs[7]["body"] = body(video="")
    run(q, gh, 7, "edited")
    assert gh.labels[7] == {q.NEEDS} and len(bot_comments(gh, 7)) == 1


def test_a_key_blocks_ready_for_review_even_when_every_part_is_there(q):
    gh = FakeGitHub()
    gh.add_pr(pr(text=body(log=LOG + "\n" + "gh" + "p_" + "Z9y8" * 9)))
    run(q, gh, 7, "opened")
    assert gh.labels[7] == {q.NEEDS}
    assert q.BULLETS["secret"] in bot_comments(gh, 7)[0]["body"]


@pytest.mark.parametrize(
    "kw, perm",
    [
        ({"labels": [{"name": "maintainer-exempt"}]}, ()),
        ({"login": "dependabot[bot]", "assoc": "NONE"}, ()),
        ({"assoc": "OWNER"}, ()),
        ({"assoc": "COLLABORATOR"}, ("write",)),
        ({"assoc": "MEMBER"}, ("admin",)),
        ({"assoc": "COLLABORATOR"}, ("read", "maintain")),
        ({"draft": True}, ()),
    ],
)
def test_exempt_authors_drafts_and_labels_are_left_alone(q, kw, perm):
    gh = FakeGitHub(permission=perm)
    gh.add_pr(pr(text="tiny change", **kw))
    assert "exempt" in run(q, gh, 7, "opened")
    assert gh.writes == []


def test_a_read_only_collaborator_is_not_exempt(q):
    gh = FakeGitHub(permission=("read", "triage"))
    gh.add_pr(pr(text="tiny change", assoc="COLLABORATOR"))
    run(q, gh, 7, "opened")
    assert q.NEEDS in gh.labels[7]


def test_an_exempt_label_added_later_removes_needs_evidence(q):
    gh = FakeGitHub()
    gh.add_pr(pr(text="tiny"))
    run(q, gh, 7, "opened")
    gh.labels[7].add(q.EXEMPT)
    run(q, gh, 7, "edited")
    assert gh.labels[7] == {q.EXEMPT}


def test_a_docs_typo_pr_with_no_issue_closes_at_once(q):
    gh = FakeGitHub(files=[doc("@@ -1 +1 @@\n-Teh\n+The")])
    gh.add_pr(pr(text="typo"))
    run(q, gh, 7, "opened")
    assert gh.prs[7]["state"] == "closed"
    [c] = bot_comments(gh, 7)
    assert c["body"].startswith("<!-- pr-quality -->\n") and "reason=typo" in c["body"]
    assert q.NEEDS not in gh.labels[7]


def test_a_typo_pr_reopens_when_it_links_an_issue(q):
    gh = FakeGitHub(files=[doc("@@ -1 +1 @@\n-Teh\n+The")])
    gh.add_pr(pr(text="typo"))
    run(q, gh, 7, "opened")
    gh.prs[7]["body"] = "typo, Fixes #9"
    run(q, gh, 7, "edited")
    assert gh.prs[7]["state"] == "open" and q.NEEDS in gh.labels[7]


def test_a_small_pr_is_asked_for_an_issue_and_not_closed_at_once(q):
    gh = FakeGitHub(files=[file("src/freefall/cli.py", changes=3)])
    gh.add_pr(pr(text="Renamed a variable."))
    run(q, gh, 7, "opened")
    assert gh.prs[7]["state"] == "open"
    text = bot_comments(gh, 7)[0]["body"]
    assert q.BULLETS["issue"] in text and q.BULLETS["log"] not in text


def test_a_maintainer_reopening_a_closed_pr_exempts_it(q):
    gh = FakeGitHub()
    asked_pr(q, gh)
    q.sweep(gh, NOW + dt.timedelta(hours=73), BOT)
    gh.prs[7]["state"] = "open"
    assert "reopened by a maintainer" in run(q, gh, 7, "reopened", sender="maintainer")
    assert gh.labels[7] == {q.EXEMPT}
    q.sweep(gh, NOW + dt.timedelta(days=30), BOT)
    assert gh.prs[7]["state"] == "open"


# ---------------------------------------------------------------- PRs someone already asked, older PRs

ASKED = "<!-- pr-quality -->\nThanks for opening this. Freefall only reviews PRs that show their work..."


def asked_by_maintainer(gh, n=7, at=NOW, assoc="OWNER"):
    gh.comment(n, ASKED, login="maintainer", at=at, assoc=assoc)
    gh.writes.clear()


def test_a_pr_the_cleanup_comment_already_asked_gets_nothing_new(q):
    gh = FakeGitHub()
    gh.add_pr(pr(text="tiny", labels=[{"name": "needs-evidence"}]))
    asked_by_maintainer(gh)
    run(q, gh, 7, "edited")
    assert gh.writes == [] and len(gh.threads[7]) == 1


def test_a_marker_in_an_outsiders_comment_does_not_stop_the_check(q):
    gh = FakeGitHub()
    gh.add_pr(pr(text="tiny"))
    asked_by_maintainer(gh, assoc="NONE")
    run(q, gh, 7, "edited")
    assert len(bot_comments(gh, 7)) == 1 and q.NEEDS in gh.labels[7]


def test_a_pr_labeled_by_someone_else_gets_no_comment(q):
    gh = FakeGitHub()
    gh.add_pr(pr(text="tiny", labels=[{"name": "needs-evidence"}]))
    run(q, gh, 7, "edited")
    assert gh.threads[7] == [] and gh.writes == []


def test_an_already_asked_pr_still_gets_the_swap_to_ready_once_complete(q):
    gh = FakeGitHub()
    gh.add_pr(pr(labels=[{"name": "needs-evidence"}]))
    asked_by_maintainer(gh)
    run(q, gh, 7, "edited")
    assert gh.labels[7] == {q.READY} and gh.threads[7][0]["body"] == ASKED


def test_a_pr_opened_before_go_live_is_never_commented_on_or_closed(q):
    gh = FakeGitHub(files=[doc("@@ -1 +1 @@\n-Teh\n+The")])
    gh.add_pr(pr(text="typo", created=LIVE - dt.timedelta(days=3), labels=[{"name": "ready-for-review"}]))
    run(q, gh, 7, "edited")
    assert gh.writes == [] and gh.prs[7]["state"] == "open"  # and a maintainer's ready-for-review stays


def test_an_unknown_go_live_date_posts_and_closes_nothing(q):
    gh = FakeGitHub(go_live=None)
    gh.add_pr(pr(text="tiny"))
    run(q, gh, 7, "opened")
    assert gh.writes == []


def test_a_status_line_in_someone_elses_comment_is_not_taken_for_ours(q):
    c = {
        "id": 1,
        "body": "<!-- pr-quality:status state=missing -->",
        "user": {"login": "x"},
        "author_association": "OWNER",
    }
    t = q.read_thread([c], BOT)
    assert t.status is None and t.asked


# ---------------------------------------------------------------- the sweep


def asked_pr(q, gh, n=7, text=None, **kw):
    gh.add_pr(pr(n=n, text=body(video="") if text is None else text, **kw))
    run(q, gh, n, "opened")


def test_the_sweep_waits_72_hours(q):
    gh = FakeGitHub()
    asked_pr(q, gh)
    assert q.sweep(gh, NOW + dt.timedelta(hours=71), BOT) == []
    assert gh.prs[7]["state"] == "open"


def test_the_sweep_closes_a_missing_section_after_72_hours(q):
    gh = FakeGitHub()
    asked_pr(q, gh)
    [line] = q.sweep(gh, NOW + dt.timedelta(hours=73), BOT)
    assert line.startswith("#7: closed, missing video")
    assert gh.prs[7]["state"] == "closed"
    notes = bot_comments(gh, 7)
    assert len(notes) == 2 and notes[1]["body"].startswith("<!-- pr-quality -->\nClosing this for now")


def test_the_sweep_gives_judged_items_7_days(q):
    gh = FakeGitHub(files=[CODE])
    asked_pr(q, gh, text=body())
    assert q.sweep(gh, NOW + dt.timedelta(days=6), BOT) == []
    q.sweep(gh, NOW + dt.timedelta(days=7, hours=1), BOT)
    assert gh.prs[7]["state"] == "closed"


def test_the_sweep_swaps_instead_when_the_description_is_complete(q):
    gh = FakeGitHub()
    asked_pr(q, gh)
    gh.prs[7]["body"] = body()
    q.sweep(gh, NOW + dt.timedelta(hours=80), BOT)
    assert gh.prs[7]["state"] == "open" and gh.labels[7] == {q.READY}


def test_the_sweep_leaves_older_prs_alone(q):
    gh = FakeGitHub()
    gh.add_pr(pr(n=1, text="tiny", created=LIVE - dt.timedelta(days=1), labels=[{"name": "needs-evidence"}]))
    asked_by_maintainer(gh, 1, at=LIVE)
    assert q.sweep(gh, NOW + dt.timedelta(days=30), BOT) == []
    assert gh.writes == []


def test_the_sweep_runs_the_clock_from_a_maintainers_comment_and_never_edits_it(q):
    gh = FakeGitHub()
    gh.add_pr(pr(text="tiny", labels=[{"name": "needs-evidence"}]))
    asked_by_maintainer(gh, at=NOW)
    assert q.sweep(gh, NOW + dt.timedelta(days=6), BOT) == []
    q.sweep(gh, NOW + dt.timedelta(days=7, hours=1), BOT)
    assert gh.prs[7]["state"] == "closed" and gh.threads[7][0]["body"] == ASKED


def test_the_sweep_closes_nothing_when_go_live_is_unknown(q):
    gh = FakeGitHub()
    asked_pr(q, gh)
    gh.live = None
    q.sweep(gh, NOW + dt.timedelta(days=9), BOT)
    assert gh.prs[7]["state"] == "open"


def test_the_sweep_skips_a_pr_exempted_meanwhile(q):
    gh = FakeGitHub()
    asked_pr(q, gh)
    gh.labels[7].add(q.EXEMPT)
    q.sweep(gh, NOW + dt.timedelta(days=9), BOT)
    assert gh.prs[7]["state"] == "open"


def test_the_sweep_closes_at_most_50_a_run(q):
    gh = FakeGitHub()
    for n in range(1, 56):
        asked_pr(q, gh, n=n)
    log = q.sweep(gh, NOW + dt.timedelta(days=9), BOT)
    assert sum(p["state"] == "closed" for p in gh.prs.values()) == 50
    assert log[-1].startswith("close limit reached")


def test_a_failed_close_posts_no_note_and_does_not_stop_the_sweep(q):
    gh = FakeGitHub()
    asked_pr(q, gh, n=1)
    asked_pr(q, gh, n=2)
    gh.fail_close.add(1)
    log = q.sweep(gh, NOW + dt.timedelta(days=9), BOT)
    assert log[0].startswith("#1: skipped") and len(bot_comments(gh, 1)) == 1
    assert gh.prs[2]["state"] == "closed"


def test_a_stale_closed_pr_reopens_when_its_description_is_completed(q):
    gh = FakeGitHub()
    asked_pr(q, gh)
    q.sweep(gh, NOW + dt.timedelta(hours=73), BOT)
    gh.prs[7]["body"] = body(evidence="")  # still incomplete
    run(q, gh, 7, "edited", NOW + dt.timedelta(hours=74))
    assert gh.prs[7]["state"] == "closed"
    gh.prs[7]["body"] = body()
    run(q, gh, 7, "edited", NOW + dt.timedelta(hours=75))
    assert gh.prs[7]["state"] == "open" and gh.labels[7] == {q.READY}


def test_a_stale_closed_pr_reopens_on_its_description_even_with_a_stale_file_list(q):
    gh = FakeGitHub(files=[CODE])  # the test was pushed while closed; the API still lists the old files
    asked_pr(q, gh, text=body())
    q.sweep(gh, NOW + dt.timedelta(days=8), BOT)
    run(q, gh, 7, "edited", NOW + dt.timedelta(days=9))
    assert gh.prs[7]["state"] == "open" and gh.labels[7] == {q.NEEDS}
    assert f"since={q.iso(NOW + dt.timedelta(days=9))}" in bot_comments(gh, 7)[0]["body"]  # a fresh clock


def test_a_reopened_pr_gets_a_fresh_clock(q):
    gh = FakeGitHub()
    asked_pr(q, gh)
    later = NOW + dt.timedelta(days=5)
    run(q, gh, 7, "reopened", later)
    assert f"since={q.iso(later)}" in bot_comments(gh, 7)[0]["body"]


def test_a_pr_closed_by_someone_else_stays_closed(q):
    gh = FakeGitHub()
    asked_pr(q, gh)
    gh.prs[7]["state"] = "closed"
    gh.closed_by[7] = "maintainer"
    gh.prs[7]["body"] = body()
    run(q, gh, 7, "edited")
    assert gh.prs[7]["state"] == "closed"


# ---------------------------------------------------------------- the API client and the workflow


def test_paging_follows_next_links_and_dry_run_writes_nothing(q):
    gh = q.GitHub("t", "o/r", dry_run=True)
    pages = {
        "https://api.github.com/repos/o/r/issues/1/comments?per_page=100": (
            [{"id": 1}],
            {"Link": '<https://api.github.com/p2>; rel="next"'},
        ),
        "https://api.github.com/p2": ([{"id": 2}], {}),
    }
    calls = []

    def fake_call(method, path, body=None):
        calls.append((method, path))
        data, headers = pages[path]
        return 200, data, headers

    gh._call = fake_call
    assert [c["id"] for c in gh.comments(1)] == [1, 2]
    gh.comment(1, "x")
    gh.set_state(1, "closed")
    assert all(m == "GET" for m, _ in calls)


def test_issue_labels_tells_issues_from_pull_requests(q):
    gh = q.GitHub("t", "o/r")
    answers = {
        "/repos/o/r/issues/1": (200, {"labels": [{"name": "go"}]}, {}),
        "/repos/o/r/issues/2": (200, {"pull_request": {}, "labels": []}, {}),
        "/repos/o/r/issues/3": (404, None, {}),
        "/repos/o/r/issues/4": (502, None, {}),
    }
    gh._call = lambda method, path, body=None: answers[path]
    assert gh.issue_labels(1) == {"go"} and gh.issue_labels(2) is None and gh.issue_labels(3) is None
    with pytest.raises(RuntimeError):
        gh.issue_labels(4)


def test_go_live_is_the_oldest_commit_of_the_workflow(q):
    gh = q.GitHub("t", "o/r")
    newest_first = [
        {"commit": {"committer": {"date": "2027-01-09T00:00:00Z"}}},
        {"commit": {"committer": {"date": "2027-01-01T08:00:00Z"}}},
    ]
    gh.paged = lambda path, max_pages=30: newest_first if "path=.github" in path else []
    assert gh.go_live() == dt.datetime(2027, 1, 1, 8, tzinfo=dt.timezone.utc)
    gh.paged = lambda path, max_pages=30: []
    assert gh.go_live() is None


def test_the_workflow_never_checks_out_or_runs_the_pull_requests_code():
    lines = [l.split("#")[0] for l in WORKFLOW.read_text().splitlines()]
    code = "\n".join(lines)
    assert "pull_request_target" in code and "persist-credentials: false" in code
    assert "ref: ${{ github.event.repository.default_branch }}" in code and "head" not in code
    assert "permissions: {}" in code
    assert "pull-requests: write" in code and "issues: write" in code and "contents: read" in code
