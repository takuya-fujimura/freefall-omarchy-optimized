# Factory Rules

Role definitions and orchestration policies are managed outside this repository.

## Verification Commands

All commands below match `.github/workflows/`, `Makefile`, and `CONTRIBUTING.md`. Run tests offline with `</dev/null` and temporary `HOME` and `XDG_*` directories; install Python dependencies only into `.venv` inside the checkout.

| Scope | Local command | Required tools | CI job (`ci.yml`) | Triggers (`on:`) | Local vs CI differences |
| --- | --- | --- | --- | --- | --- |
| Lint | `make ci-lint` (`ci-style` + `ci-types`) | Python 3.12 (`.venv`), `.tools/venv` (`ruff`, `mypy`), Rust `1.98.1` (`rustfmt`) | `lint` | `push` (`main`), `pull_request`, `workflow_dispatch` | Same (`mypy` is report-only). |
| Schema | `make ci-schema` (`pytest tests/test_protocol_spec.py`) | Python 3.12 (`.venv`) | `schema` | `push` (`main`), `pull_request`, `workflow_dispatch` | Same. |
| Python | `make ci-python` (`coverage run -m pytest` + `scripts/confirm_recall.py --check`) | Python 3.12 (`.venv` with `.[dev]`) | `python-ubuntu`, `python-macos`, `python-windows` | `push` (`main`), `pull_request`, `workflow_dispatch` | Coverage floor is `80.11%` on macOS and `0%` on Linux. Windows CI runs `pip install -e ".[dev]"` and `pytest -p no:cacheprovider` directly (no `make`, no `confirm_recall.py`). |
| Rust | `make ci-rust` (`clippy -D warnings`, Windows target clippy, `cargo test`, `ci-backtracking`) | Python 3.12 (`.venv`), Rust `1.98.1` (`clippy`, target `x86_64-pc-windows-msvc`) | `rust-ubuntu`, `rust-macos`, `rust-windows` | `push` (`main`), `pull_request`, `workflow_dispatch` | PRs set `BACKTRACKING=pr`; `push` to `main` and local default use `BACKTRACKING=full`. Windows CI runs `cargo clippy`, `cargo test`, and `FREEFALL_WINDOWS_E2E=1` `e2e_windows` directly. |
| Swift | `make ci-swift` (`ci-swift-lint`, `swift build`, `app/scripts/test.sh --no-parallel`) | macOS + Swift/CLT (`ci-swift-lint` uses `grep` only) | `swift` (`macos-latest`) | `push` (`main`), `pull_request`, `workflow_dispatch` | On non-macOS, `make ci-swift` runs `ci-swift-lint` and skips build/tests. |
| Linux E2E | `make e2e-linux`, `cargo build --locked --manifest-path clients/Cargo.toml -p freefall-linux --features pipewire`, `clients/linux/packaging/build-appimage-22.04.sh` | Xvfb, `at-spi2-core`, GTK/GI, `libpipewire-0.3-dev`, `clang`, Docker, Rust `1.98.1` | `linux-e2e` | `push` (`main`), `pull_request`, `workflow_dispatch` | CI-only aggregate job (not in `make ci`). |
| Security | `make ci-security` (`ci-secrets`, `ci-deps`, `ci-workflows`, `ci-leaks`, `ci-conflicts`) | `.tools/` via `scripts/ci/tools.sh` (`gitleaks`, `actionlint`, `cargo-deny`, `pip-audit`, `zizmor`), Rust `1.98.1`, Python 3.11+ | `gitleaks`, `audit`, `workflows`, `leak-scan` | `push` (`main`), `pull_request`, `workflow_dispatch` | `make ci-security` also runs `ci-conflicts` (`scripts/ci/gate.py conflicts`), which has no separate CI job. |
| CI-only jobs | None (CI-only) | macOS (`install`), Windows + Python 3.13 (`msi`), GitHub API (`dependency-review`) | `install`, `msi`, `dependency-review` | `ci.yml` (`dependency-review` runs only on `pull_request` in public repos) | Not run by `make ci` locally. |

Other workflows (`.github/workflows/`):
- `codeql.yml` (`codeql-python`, `codeql-rust`, `codeql-actions`, `codeql-swift`): `push` (`main`), `pull_request`, `schedule`, `workflow_dispatch`.
- `pr-quality.yml` (`check`): `pull_request_target` (`opened`, `edited`, `reopened`, `synchronize`, `ready_for_review`), `schedule`, `workflow_dispatch` (reads PR metadata/body only; skips drafts, maintainers, and Dependabot).
- `scorecard.yml` (`scorecard`): `push` (`main`), `schedule`, `branch_protection_rule`, `workflow_dispatch` (never runs on PRs).
- `release.yml` (`version`, `dmg`, `appimage`, `msi`, `draft-release`): `push` of `v*` tags only (never runs on PRs).

Additional `Makefile` targets: `make ci` (runs `ci-lint`, `ci-schema`, `ci-python`, `ci-rust`, `ci-swift`, `ci-security`), `make test-protocol`, `make test-gate-parity`, `make test-lines-parity`, `make check-windows`, `make check-linux`, `make fmt`, `make tools`.

Note: Fork-only `clients/rust-agent/` and `clients/linux-companion/` are outside `clients/Cargo.toml` and `ci.yml`, except that `ruff` in `lint` checks Python files in `clients/linux-companion/` and `leak-scan` scans tracked text files in both directories.

## Editable Scope and Prohibitions

- Edit only files explicitly named in the task specification.
- Minimize changes to upstream-tracked files (`src/`, `tests/`, `app/`, `clients/{protocol,core,windows,linux,brain}/`, `protocol/`, `scripts/`, `.github/`, `Makefile`) to avoid conflicts during upstream syncs.
- Do not hand-edit generated files:
  - `BENCHMARKS.md` (rendered by `make bench-report` from `benchmarks/`)
  - `clients/brain/gate/src/pypatterns.rs` and `clients/brain/pycompat/src/pyclass.rs`
  - `clients/Cargo.lock` and `clients/rust-agent/Cargo.lock`
  - `scripts/ci/requirements-tools.txt`, `scripts/brain-lock.txt`, `scripts/brain-lock-windows.txt`
  - Build/tool outputs: `.venv/`, `.tools/`, `.scratch/`, `clients/target/`, `clients/rust-agent/target/`, `app/.build/`, `app/build/`, `dist/`
- Sync upstream using a **merge commit** (never squash) to preserve upstream history (see fork PRs #70 and #71).
- Never push, open PRs, file issues, or comment on upstream (`walidboulanouar/freefall`). Always target the fork remote explicitly and pass `-R takuya-fujimura/freefall-omarchy-optimized` to `gh`.
- Owner-only operations are strictly limited to: switching GPU modes, and stopping or restarting model servers.
- Do not touch resident/background services, real desktop input, microphone, or screen capture unless explicitly required by the task specification.
- Never include local paths, hostnames, private repository details, personal data, or unredacted secrets in commits, docs, or PR descriptions.

## Merge Criteria

A PR may merge only when all four conditions hold:
1. All required checks that ran on the PR pass.
2. Independent verification against the latest commit passes.
3. All task acceptance criteria are satisfied.
4. Explicit owner approval is given.

Pre-existing failures caused by the fork environment or upstream may be excluded only when the PR records evidence showing the exact same failure reproduces on upstream or before the change (not a new regression; see PR #71). Automated workers never approve or merge PRs without owner permission.
