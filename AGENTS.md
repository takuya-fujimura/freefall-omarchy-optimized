# AGENTS.md

`freefall-omarchy-optimized` is a fork of upstream Freefall (an open-source, model-agnostic voice-and-screen computer-use agent with a Python brain and macOS/Windows/Linux clients). Alongside upstream, this fork adds an Omarchy (Hyprland + Quickshell) Wayland companion daemon and UI.

For verification gates, editable scope, prohibitions, and merge criteria, see [FACTORY.md](FACTORY.md).

## Repository Layout

- `src/freefall/` — Python brain (planner, providers, deciders, safety gate, MCP/WebSocket server)
- `tests/` — Python brain test suite (`tests/test_protocol_spec.py` checks wire protocol parity)
- `protocol/` — Wire protocol JSON Schema (`protocol/freefall-protocol.v1.json`) and docs ([protocol/README.md](protocol/README.md))
- `app/` — macOS Swift client and `FixtureApp`
- `clients/` — Upstream Rust workspace (`clients/Cargo.toml`: `protocol`, `core`, `windows`, `linux`, `brain/{pycompat,gate,lines}`); layout in [clients/MONOREPO.md](clients/MONOREPO.md)
- `clients/rust-agent/` — Fork-only standalone Rust companion daemon (not in `clients/Cargo.toml`)
- `clients/linux-companion/` — Fork-only Quickshell QML UI, Omarchy top bar plugin (`omarchy-plugin/`), Python helpers, and evaluation scripts ([clients/linux-companion/README.md](clients/linux-companion/README.md))
- `scripts/` — Install, packaging, benchmark, and CI gate scripts (`scripts/ci/`)
- `.github/workflows/` — CI, CodeQL, PR quality, Scorecard, and Release workflows

## Build and Test Entry Points

- Full merge gate and setup details: [CONTRIBUTING.md](CONTRIBUTING.md) and [Makefile](Makefile) (`make ci`, `make ci-lint`, `make ci-schema`, `make ci-python`, `make ci-rust`, `make ci-swift`, `make ci-security`, `make test-protocol`, `make test-gate-parity`, `make test-lines-parity`, `make fmt`).
- Monorepo client build/test matrix: [clients/MONOREPO.md](clients/MONOREPO.md).
- Fork companion build/run/evaluation: [clients/linux-companion/README.md](clients/linux-companion/README.md) and [clients/linux-companion/evaluation/README.md](clients/linux-companion/evaluation/README.md) (`cargo test --locked --manifest-path clients/rust-agent/Cargo.toml`).

## Commit and PR Conventions

- Push and open PRs only against this fork (`takuya-fujimura/freefall-omarchy-optimized`, base `main`); never push, PR, or comment on upstream.
- Keep PRs single-topic with clean history and minimal edits to upstream files.
- Merge upstream changes with a merge commit (never squash) to preserve upstream history.
- Record executed verification commands, exit codes, and any pre-existing failure evidence in the PR body (see [FACTORY.md](FACTORY.md)).

## Easy-to-Break Areas

- **Wire protocol (`protocol/freefall-protocol.v1.json`)**: `additionalProperties: false` is enforced across Python, Swift, and Rust (`make test-protocol`). Edit the schema first.
- **Safety gate and dry-run defaults**: Dry-run stays the default; confirmation rules and parity fixtures (`make test-gate-parity`, `make test-lines-parity`) are strictly checked ([SECURITY.md](SECURITY.md)).
- **Exact dependency pins**: `pyproject.toml` and `clients/Cargo.toml` pin exact versions (`==` / `=`); `make ci-deps` runs `scripts/ci/gate.py pins` (`pyproject.toml` `==` pins only), `scripts/ci/gate.py audit-ignores` (stale `--ignore-vuln` entries), `pip-audit`, and `cargo-deny --locked` on `clients/Cargo.toml`.
- **macOS Swift views**: Bare `@State` fails under CLT; use `@ViewState` (`make ci-swift-lint`).
- **Generated files**: Never hand-edit `BENCHMARKS.md`, lockfiles, or generated Rust parity tables (listed in [FACTORY.md](FACTORY.md)).
- **Fork vs upstream boundary**: `clients/rust-agent/` and `clients/linux-companion/` are outside `clients/Cargo.toml` and `ci.yml`, but `ruff` and `leak-scan` still scan them.
