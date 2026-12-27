"""Public #2629: a look-alike repo copied the README and pointed to a Windows
download that was not Freefall. The README and the site's install section name
the only official download sources, say other repos or sites using the name
are not ours, say to check SHA256SUMS (with the command per platform), and say
where to report a look-alike. Every fact in the note is tied here to the file
or workflow that makes it true."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
# Dev tree: the public README and site sources; the public tree serves them as
# README.md and docs/ with {{REPO_URL}} filled in.
PUBLIC = ROOT / "scripts" / "public"
README = PUBLIC / "README.md" if PUBLIC.is_dir() else ROOT / "README.md"
SITE_DIR = PUBLIC / "site" if PUBLIC.is_dir() else ROOT / "docs"
SITE = SITE_DIR / "index.html"
LLMS = SITE_DIR / "llms.txt"
SECURITY = ROOT / "SECURITY.md"
RELEASE = ROOT / ".github" / "workflows" / "release.yml"
REPO_URL = r"(?:\{\{REPO_URL\}\}|https://github\.com/[\w.-]+/[\w.-]+)"
REPO_SLUG = r"(?:\{\{REPO_SLUG\}\}|[\w.-]+/[\w.-]+)"
INSTALLERS = ["Freefall-macOS.dmg", "Freefall-linux-x86_64.AppImage", "Freefall-windows-x64.msi"]


def install_note(page: Path) -> str:
    text = page.read_text(encoding="utf-8")
    install = text[text.index("Install") :]
    return install[: install.index("SHA256SUMS") + 400]


def check_section(page: Path) -> str:
    text = page.read_text(encoding="utf-8")
    if page.suffix == ".html":
        start = text.index('id="check-a-download"')
        end = re.compile(r"<h[23][ >]").search(text, start)
    else:
        start = text.index("### Check a download")
        end = re.compile(r"^#{2,3} ", re.M).search(text, start + 1)
    return text[start : end.start() if end else len(text)]


@pytest.mark.parametrize("page", [README, SITE], ids=["readme", "site"])
def test_the_install_section_names_the_official_downloads(page):
    text = page.read_text(encoding="utf-8")
    install = text[text.index("Install") :]
    note = install_note(page)
    assert "Security" in note and "only official downloads" in note
    assert re.search(REPO_URL + r"/releases", note) and "freefall.run" in note
    assert "SHA256SUMS" in note
    # The installer host the page itself prints ({{SITE_URL}}, the Pages site
    # after the export) is named as official, so the note never tells readers
    # to distrust the command under it.
    hosts = set(re.findall(r"curl -fsSL (\S+)/install\.sh", text))
    assert hosts, "the page prints no install.sh command"
    for host in hosts:
        assert host in note, f"the note does not name the installer host {host}"
    assert re.search(r"look-alike .*" + REPO_URL + r"/issues", note, re.S)
    # Near the top: before the first download link of the section.
    assert install.index("only official downloads") < install.index("/releases/latest/download/")


@pytest.mark.parametrize("page", [README, SITE], ids=["readme", "site"])
def test_the_note_says_what_is_not_ours_and_links_the_check(page):
    text = page.read_text(encoding="utf-8")
    # The whole note: it is one line in both pages, so no link is cut short.
    note = next(line for line in text.splitlines() if "only official downloads" in line)
    assert "Other repos or sites that use the Freefall name are not maintained by us" in note
    assert "built in CI" in note and "SBOM" in note
    assert "#check-a-download" in note
    # Facts only, about us: the only links are our repo, our installer hosts
    # and freefall.run; no other project's repo or site is named.
    ours = set(re.findall(r"curl -fsSL (\S+)/install\.sh", text)) | {"https://freefall.run"}
    for url in re.findall(r"https?://[^\s)\"'<>]+", note):
        assert re.match(REPO_URL + r"(?:/|$|#)", url) or any(url.startswith(h) for h in ours), url


@pytest.mark.parametrize("page", [README, SITE], ids=["readme", "site"])
def test_check_a_download_gives_a_command_per_platform(page):
    section = check_section(page)
    assert "shasum -a 256 -c --ignore-missing SHA256SUMS" in section  # macOS
    assert "sha256sum -c --ignore-missing SHA256SUMS" in section  # Linux
    assert "Get-FileHash Freefall-windows-x64.msi -Algorithm SHA256" in section  # Windows
    assert "Select-String -Path SHA256SUMS -Pattern Freefall-windows-x64.msi" in section
    assert re.search(r"gh attestation verify Freefall-macOS\.dmg --repo " + REPO_SLUG, section)
    # SHA256SUMS must come from the official release, not from where the file came from.
    assert "from the same release on the releases page" in section
    # Signed only where it is: the installers are not code signed today.
    assert "not code signed yet" in section and "ad-hoc signed" in section


def test_the_facts_match_the_release_workflow():
    workflow = RELEASE.read_text(encoding="utf-8")
    assert "sha256sum -- * > ../SHA256SUMS" in workflow
    assert "dependency-graph/sbom" in workflow and "freefall-sbom.spdx.json" in workflow
    assert "actions/attest-build-provenance@" in workflow and "subject-path: dist/*" in workflow
    for name in INSTALLERS:
        assert f"out/{name}" in workflow, f"release.yml no longer ships {name}"
    # The DMG is signed with a Developer ID only when the release environment
    # has the signing secrets; until then the docs say ad-hoc.
    assert "ad-hoc signed and not notarized" in workflow
    for page in (README, SITE):
        section = check_section(page)
        assert "freefall-sbom.spdx.json" in section and ".github/workflows/release.yml" in section


@pytest.mark.parametrize("path", [SECURITY, LLMS], ids=["security", "llms"])
def test_security_and_llms_name_the_official_downloads(path):
    text = path.read_text(encoding="utf-8")
    lines = [
        line for line in text.splitlines() if "only the release assets" in line or "only official downloads" in line
    ]
    assert len(lines) == 1, f"{path.name}: expected one official downloads line"
    line = lines[0]
    assert re.search(REPO_URL + r"/releases", line)
    assert "not maintained by us" in line and "SHA256SUMS" in line and "SBOM" in line


def test_the_readme_top_names_the_official_links():
    # AI answers linked look-alike sites as Freefall: the top of the README
    # names the one site and repo that are ours, and names the others as plain
    # text so they are never a link.
    text = README.read_text(encoding="utf-8")
    top = text[: text.index("## Install")]
    note = top[top.index("**Official links**") :]
    assert "[freefall.run](https://freefall.run), the only Freefall website we own" in note
    assert re.search(REPO_URL + r"/releases", note) and "Releases page" in note
    # Every look-alike in scripts/lookalikes.txt (the one list; the website keeps
    # the same names) is on the "Not ours" line, as plain text.
    names = lookalikes()
    not_ours = [line for line in note.splitlines() if line.startswith("> - Not ours:")]
    assert len(not_ours) == 1, "the Official links note has no single '> - Not ours:' line"
    missing = [n for n in names if not re.search(r"(?<![\w.-])" + re.escape(n) + r"(?![\w-]|\.\w)", not_ours[0])]
    assert missing == [], f"the Not ours line does not name: {missing}"
    for name in names:
        assert not re.search(r"\]\([^)]*" + re.escape(name), text) and "://" + name not in text, name


def lookalikes() -> list[str]:
    lines = (ROOT / "scripts" / "lookalikes.txt").read_text(encoding="utf-8").splitlines()
    names = [line.strip() for line in lines if line.strip() and not line.lstrip().startswith("#")]
    assert names, "scripts/lookalikes.txt lists no site or repo"
    return names


@pytest.mark.skipif(not PUBLIC.is_dir(), reason="dev tree only")
def test_the_dev_readme_names_the_official_downloads():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    install = text[text.index("## Install") :]
    assert "Official downloads" in install[:1200]
    assert "not maintained by us" in install[:1200]
