# Freefall for Omarchy (Hyprland + Quickshell + Rust)

An ultra-low-latency Linux Wayland companion for [Freefall](https://github.com/walidboulanouar/freefall), tailored for **Omarchy** desktops (**Hyprland** + **Quickshell** + **PipeWire**).

It pairs a zero-bloat Rust daemon (`clients/rust-agent`) with an **Omarchy-native** Wayland layer-shell Quickshell UI (`clients/linux-companion`) — live-themed from `~/.local/state/omarchy/current/theme/colors.toml` with sharp Hyprland corners, monospace typography, and a native Omarchy Top Bar widget (`WidgetButton` + `PopupCard`) — while cutting end-to-end latency for local or remote OpenAI-compatible Vision LLMs.

---

## Screenshots & UI Tour (Live Omarchy Theme)

<p align="center">
  <img src="assets/omarchy-demo.gif" alt="Freefall for Omarchy animated UI tour" width="760">
</p>

| Onboarding (7-Step Wizard) | Popover | 7-Pane Settings |
| :---: | :---: | :---: |
| ![Omarchy Onboarding](assets/omarchy-onboarding.png) | ![Omarchy Popover](assets/omarchy-popover.png) | ![Omarchy Settings](assets/omarchy-settings.png) |

---

## Highlights

- **100% Native Omarchy UI (`OmarchyTheme.qml`, `shell.qml`, `SettingsModal.qml`, `OnboardingModal.qml`)**
  - Reads `~/.local/state/omarchy/current/theme/colors.toml` live (`FileView` watcher) so running `omarchy theme set ...` re-themes every panel, border, toggle, and the Drop pointer automatically without restarting.
  - Click-through Drop pointer with 60 Hz Hyprland IPC cursor tracking, spring follow, quadratic Bezier flight arc + trailing dots, landing click ripple, listening rings, thinking shimmer, error shake, `SpeechBubble`, `LabelPill`, and `ConfirmPill`.
  - Sharp-cornered `Popover`, 7-pane `Settings` (`General`, `Models`, `Voice`, `Safety`, `Shortcuts`, `Privacy`, `About`), and 7-step `Onboarding` with live Wayland tool checks and a guaranteed `dry_run: true` test.
- **Native Omarchy Bar Widget (`omarchy-plugin/`)**
  - Built with Omarchy's native `WidgetButton` + `PopupCard` + `Commons.Color` / `Style` tokens (EN / JA i18n included). Drops directly into `~/.config/omarchy/plugins/freefall.companion`. Left-click toggles the Popover; right-click opens a native Omarchy `PopupCard` menu.
- **Resolution-Independent Capture (1080p, 4K, 5K, 5K2K)**
  - Queries compositor monitor geometry dynamically and scales by vertical legibility (`540p` Fast / `720p` Normal, capped at `1920px` width) without distorting aspect ratio.
  - Supports **Private / Active-Window Crop** (`grim -g`) with automatic coordinate offset mapping, plus structured compositor window context injection.
- **Low-Latency Local & Cloud Pipeline**
  - **Speculative Vision Pre-warm**: captures and warms the VLM prefix cache while you are still speaking, cutting post-speech TTFT dramatically on prefix-caching servers.
  - **Zero-Disk Voice Capture**: streams PipeWire PCM (`pw-record`) directly in memory with RMS silence VAD auto-send (1.8 s silence in toggle mode) and posts WAV directly to any OpenAI-compatible `/v1/audio/transcriptions` endpoint.
  - **Instant OS Fast-Paths**: common actions (`scroll down/up`, `fullscreen`, `workspace N`) execute via compositor IPC / `/dev/uinput` in `< 5 ms` with zero LLM roundtrip.
  - **Pure-Rust `/dev/uinput` Live Mode**: zero external crates for click, double-click, right-click, and scroll, paired with `wtype` for typing and key chords.
- **Safety & Privacy First**
  - Defaults to **Dry-run** mode; every action passes through `safety.rs` (blocks destructive patterns and out-of-bounds coordinates).
  - Loopback-only HTTP daemon (`127.0.0.1:8769`), no CORS wildcard, native TLS via `curl` for `https://` endpoints, atomic `0600` config persistence at `$XDG_CONFIG_HOME/freefall/config.json`, write-only API key handling (`has_api_key` only in `/state`), and automatic key clearing on endpoint host change.

---

## Requirements

| Component | Package / Tool | Purpose |
| --- | --- | --- |
| Rust toolchain | `cargo` / `rustc` | Builds `clients/rust-agent` |
| Wayland UI | `quickshell` | Drop pointer overlay, Popover, Settings, Onboarding |
| Screen capture | `grim` | Full-screen and active-window Wayland screenshots |
| Microphone | `pw-record` (PipeWire) | In-memory 16 kHz mono PCM voice capture |
| HTTP / TLS | `curl` | `https://` TLS requests and launcher fast-path |
| Live text input *(optional)* | `wtype` | Typing and key chords in Live mode |
| Live pointer *(optional)* | `/dev/uinput` access | Native virtual mouse clicks & scroll in Live mode |
| Spoken replies *(optional)* | `espeak-ng` | Optional TTS when Voice replies are enabled |

---

## Quickstart

### 1. Build the Rust daemon

```bash
cd clients/rust-agent
cargo build --release
cd ../..
```

### 2. Link the launcher (optional, recommended)

From the repository root:

```bash
mkdir -p ~/.local/bin
ln -sf "$(pwd)/clients/linux-companion/freefall-companion" ~/.local/bin/freefall-companion
```

### 3. Install the Omarchy Top Bar widget (optional)

```bash
cp -r clients/linux-companion/omarchy-plugin ~/.config/omarchy/plugins/freefall.companion
```

Then enable **Freefall** in Omarchy's bar plugin settings (or restart the shell).

### 4. Start Freefall Companion

```bash
freefall-companion start
```

Manage the background user units anytime:

```bash
freefall-companion status
freefall-companion restart
freefall-companion stop
freefall-companion popover   # toggle the Popover
freefall-companion voice     # toggle voice listening
freefall-companion abort     # stop current task / clear overlay
```

---

## Recommended Hyprland Keybindings (Omarchy)

Add to `~/.config/hypr/bindings.lua` (adjust keys to match your keyboard):

```lua
-- Toggle Freefall voice listening (auto-sends on silence or second press)
bindd("CTRL", "Space", "Freefall voice", "exec", "freefall-companion voice")

-- Toggle Freefall Popover panel
bindd("SUPER SHIFT", "V", "Freefall popover", "exec", "freefall-companion popover")

-- Emergency stop / clear overlay
bindd("SUPER SHIFT", "Escape", "Freefall abort", "exec", "freefall-companion abort")
```

---

## Enabling `/dev/uinput` for Live Mode

Live mode uses a pure-Rust `/dev/uinput` virtual pointer. Ensure your user is in the `input` group and `/dev/uinput` is group-writable:

```bash
sudo usermod -aG input "$USER"
echo 'KERNEL=="uinput", MODE="0660", GROUP="input", OPTIONS+="static_node=uinput"' \
  | sudo tee /etc/udev/rules.d/99-uinput.rules
sudo udevadm control --reload-rules && sudo udevadm trigger
```

*(Log out and back in once for group membership to take effect.)*

---

## Configuration

All settings can be edited from the **Settings** or **Onboarding** modal and are persisted to:

```text
$XDG_CONFIG_HOME/freefall/config.json   (mode 0600)
```

Optional environment variable overrides (used as initial defaults before config is saved):

- `FREEFALL_LLM_URL` — OpenAI-compatible Vision base URL (default: `http://127.0.0.1:8000/v1`)
- `FREEFALL_MODEL` — Model name (default: `default`)
- `FREEFALL_API_KEY` — API key for remote endpoints (optional for local servers)
- `FREEFALL_STT_URL` — OpenAI-compatible STT base URL (e.g. local Whisper / speech.cpp server)
- `FREEFALL_STT_MODEL` — STT model name (default: `whisper-1`)
- `FREEFALL_COMPANION_ADDR` — Loopback bind address (default: `127.0.0.1:8769`)

---

## Vision Grounding & Latency Benchmark

A stdlib-only Python benchmark is included to measure cold/warm streaming TTFT, total latency, click-grounding accuracy across `720p` / `540p` / `432p`, and 2-way concurrent throughput against any OpenAI-compatible Vision server:

```bash
python3 clients/linux-companion/bench_skydive_gap.py \
  --base-url http://127.0.0.1:8000/v1
```

### Foreground step measurements

The local `/state` response includes `step_timings` for the most recent session with completed turns. Match both `session_id` and `step`. Samples are published after a turn returns while it still owns the session. Interrupted turns may be absent. The list contains no prompts, pixels or tokens.

- `plan_ms` includes capture, grounding, refinement and target validation.
- `approval_ms` covers the pending confirmation until its decision is observed.
- `dispatch_ms` includes final admission checks and input attempts. Instant commands charge their full turn here, including previews.
- `verify_ms` includes post-action observation and result handling.
- `total_ms` sums those intervals. `vision_calls` counts foreground model requests including refinement and verification, excluding speculative warmup.

Use these measurements for diagnosis. They exclude speech recognition and do not measure the first physical input or prove success. Keep failed trials in the separate release ledger.

Fast mode requests scaled PPM output from grim before JPEG encoding. On a 4096 × 1728 logical output at 125% scale the expected RGB payload drops from 5120 × 2160 × 3 to 1280 × 540 × 3 bytes (93.75% less, excluding headers). This estimate describes pipe traffic only. It does not predict compositor work or wall-clock speed. Approval patches retain their original resolution.

### Optional field lookup

With `FREEFALL_ACCESSIBILITY=1`, a single instruction such as `Focus Note`, `Focus Search library` or `検索欄にフォーカス` can use the focused application's AT-SPI tree. Field names must match exactly after case folding and trimming. Hidden, disabled, read-only and password fields cannot supply an accessible match. Multiple matches stop the step. Missing matches follow the usual vision path. A unique result is checked again before dispatch, and existing confirmation rules apply. This optimization skips the planning model on a hit. It still captures a frame and verifies the result.
