//! Which hosted services the brain sends the screen, text or audio to, read
//! from its `session.created` (provider, decider, stt), so the client says it
//! at the start of every run, as the Mac app's disclosure does. A brain can
//! use a company because its key is in the shell it was started from; this
//! line is where the user sees that.
//!
//! Same rule as the app (`Disclosure.recipient`): offline checks, push to
//! talk turned off and speech-to-text on this computer send nothing; a
//! self-hosted server (Ollama, LM Studio, vLLM, Nemotron, OpenAI-compatible)
//! is named only when its address is not loopback. Unlike the app, a vendor
//! this list does not know is named by its own id rather than left out.

use std::net::IpAddr;

use crate::protocol::SessionCreated;

/// Specs that send nothing anywhere, including the speech models the brain
/// runs itself (audio/local_speech.py).
const OFFLINE: &[&str] = &[
    "local",
    "heuristic",
    "none",
    "fake",
    "off",
    "whisper-local",
    "parakeet",
    "canary",
    "whisper",
];

fn company(vendor: &str) -> Option<&'static str> {
    Some(match vendor {
        "openrouter" => "OpenRouter",
        "openai" | "openai-responses" | "openai-realtime" | "realtime" | "openai-decisions" | "decisions"
        | "chatgpt" | "codex" => "OpenAI",
        "anthropic" | "claude" => "Anthropic",
        "gemini" | "google" | "gemini-live" | "gemini-computer-use" => "Google",
        "deepseek" => "DeepSeek",
        "dashscope" | "qwen" | "qwen-omni" => "Alibaba Cloud",
        "vercel" => "Vercel",
        "groq" => "Groq",
        "jev" | "typesafe" => "TypeSafe",
        _ => return None,
    })
}

/// The company behind a routed model id (`google/gemini-3.1-flash-lite`).
fn model_company(model: &str) -> Option<&'static str> {
    let (prefix, _) = model.split_once('/')?;
    Some(match prefix.to_ascii_lowercase().as_str() {
        "google" => "Google",
        "openai" => "OpenAI",
        "anthropic" => "Anthropic",
        "meta-llama" | "meta" => "Meta",
        "mistralai" | "mistral" => "Mistral",
        "qwen" => "Alibaba Cloud",
        "x-ai" | "xai" => "xAI",
        "deepseek" => "DeepSeek",
        "moonshotai" => "Moonshot AI",
        "z-ai" => "Zhipu AI",
        "amazon" => "Amazon",
        "microsoft" => "Microsoft",
        "cohere" => "Cohere",
        _ => return None,
    })
}

fn self_hosted(vendor: &str) -> Option<&'static str> {
    Some(match vendor {
        "ollama" => "Ollama",
        "lmstudio" => "LM Studio",
        "vllm" => "vLLM",
        "nemotron" => "Nemotron",
        "openai-compatible" => "OpenAI-compatible",
        _ => return None,
    })
}

/// The host of `url`, without scheme, credentials, port or IPv6 brackets.
fn host(url: &str) -> &str {
    let rest = url.split_once("://").map_or(url, |(_, r)| r);
    let authority = rest.split(['/', '?', '#']).next().unwrap_or("");
    let authority = authority.rsplit_once('@').map_or(authority, |(_, a)| a);
    if let Some(v6) = authority.strip_prefix('[') {
        return v6.split(']').next().unwrap_or("");
    }
    authority.split(':').next().unwrap_or("")
}

fn is_loopback(host: &str) -> bool {
    host.eq_ignore_ascii_case("localhost") || host.parse::<IpAddr>().is_ok_and(|ip| ip.is_loopback())
}

/// An Ollama cloud model (`gemma4:cloud`, `qwen3-vl:235b-cloud`): the server
/// on this computer passes its requests on to Ollama's servers, whatever its
/// address. Ollama also answers as `openai-compatible`, so the tag counts for
/// every vendor (the brain's rule, safety/egress.py `_ollama_cloud`).
fn ollama_cloud(spec: &str) -> bool {
    let spec = spec.trim().to_ascii_lowercase();
    spec.ends_with(":cloud") || spec.ends_with("-cloud")
}

/// Who `spec` sends data to; None when it stays on this computer.
/// `base_url`: a self-hosted vendor's address as the brain reads it (None:
/// not known here).
pub fn recipient(spec: &str, base_url: &dyn Fn(&str) -> Option<String>) -> Option<String> {
    screen_recipient(spec, base_url, Some(true))
}

/// [`recipient`] for a job that gets the screen (the planner, the safety
/// check). `screen_local`: what the brain reported in `session.created`. A
/// self-hosted server counts as this computer only when the brain says the
/// screen stays on it and the address known here, if any, is loopback: the
/// brain may read another address than this shell (its own environment or
/// config file). Anything else, unknown or garbled, is named.
fn screen_recipient(
    spec: &str,
    base_url: &dyn Fn(&str) -> Option<String>,
    screen_local: Option<bool>,
) -> Option<String> {
    let spec = spec.trim();
    if spec.is_empty() {
        return None;
    }
    let (vendor, rest) = spec.split_once(':').unwrap_or((spec, ""));
    let vendor = vendor.trim().to_ascii_lowercase();
    let rest = rest.trim();
    if OFFLINE.contains(&vendor.as_str()) {
        return None;
    }
    if vendor == "structured" {
        return screen_recipient(rest, base_url, screen_local); // structured:<provider spec>
    }
    if (vendor == "jev" || vendor == "typesafe") && rest.to_ascii_lowercase().starts_with("openrouter:") {
        return Some("OpenRouter".into());
    }
    if let Some(label) = self_hosted(&vendor) {
        if ollama_cloud(rest) {
            return Some(format!("Ollama's cloud ({rest})"));
        }
        let set_in_brain = || Some(format!("the {label} server set in the brain's config"));
        return match base_url(&vendor).filter(|u| !u.trim().is_empty()) {
            Some(url) if is_loopback(host(url.trim())) && screen_local == Some(true) => None,
            Some(url) if is_loopback(host(url.trim())) => set_in_brain(),
            Some(url) if host(url.trim()).is_empty() => set_in_brain(),
            Some(url) => Some(format!("the {label} server at {}", host(url.trim()))),
            // Ollama, LM Studio, vLLM and Nemotron default to this computer.
            None if vendor != "openai-compatible" && screen_local == Some(true) => None,
            None => set_in_brain(),
        };
    }
    let Some(company) = company(&vendor) else {
        return Some(vendor); // unknown here: say what the brain said
    };
    match model_company(rest) {
        Some(routed) if routed != company => Some(format!("{company} ({routed} model)")),
        _ => Some(company.into()),
    }
}

/// The brain itself, when `brain_url` is not on this computer: the screen
/// goes to that machine before any model sees it.
pub fn brain_recipient(brain_url: &str) -> Option<String> {
    let host = host(brain_url.trim());
    (!host.is_empty() && !is_loopback(host)).then(|| format!("the brain at {host}"))
}

/// `FREEFALL_<VENDOR>_BASE_URL` from this environment: what a brain
/// started from the same shell reads first.
pub fn env_base_url(vendor: &str) -> Option<String> {
    // Short lines: the public export renames the prefix, and rustfmt must lay
    // this out the same before and after.
    let upper = vendor.to_ascii_uppercase().replace('-', "_");
    let name = format!("FREEFALL_{upper}_BASE_URL");
    std::env::var(name).ok().filter(|v| !v.is_empty())
}

/// Who receives what: each hosted service with the brain's jobs that send
/// to it, in the order planner, safety check, speech-to-text.
fn recipients_with_jobs(
    created: &SessionCreated,
    base_url: &dyn Fn(&str) -> Option<String>,
) -> Vec<(String, Vec<&'static str>)> {
    // A job the brain did not report (an older brain) may leave the computer:
    // it is named as unknown. Speech-to-text the brain keeps here is not a job.
    let stt = if created.voice_local == Some(true) {
        Some(None)
    } else {
        created.stt.as_deref().map(Some)
    };
    // The planner and the safety check get the screen: a server of theirs is
    // on this computer only when the brain says so too (`screen_local`).
    // Speech-to-text gets the voice, which `screen_local` does not cover.
    let screen = created.screen_local;
    let jobs = [
        ("planner", created.provider.as_deref().map(Some), screen),
        ("safety check", created.decider.as_deref().map(Some), screen),
        ("speech-to-text", stt, Some(true)),
    ];
    let mut to: Vec<(String, Vec<&'static str>)> = Vec::new();
    for (job, spec, screen_local) in jobs {
        let name = match spec {
            None => "an unknown service".to_string(),
            Some(spec) => match spec.and_then(|s| screen_recipient(s, base_url, screen_local)) {
                Some(name) => name,
                None => continue,
            },
        };
        match to.iter_mut().find(|(n, _)| *n == name) {
            Some((_, js)) => js.push(job),
            None => to.push((name, vec![job])),
        }
    }
    to
}

/// The hosted services the brain sends to, as the consent step names them.
/// Empty when everything stays on this computer.
pub fn recipients(created: &SessionCreated, base_url: &dyn Fn(&str) -> Option<String>) -> Vec<String> {
    recipients_with_jobs(created, base_url)
        .into_iter()
        .map(|(name, _)| name)
        .collect()
}

/// One line for the start of a run: who receives what.
pub fn line(created: &SessionCreated, base_url: &dyn Fn(&str) -> Option<String>) -> String {
    let to = recipients_with_jobs(created, base_url);
    if to.is_empty() {
        return "hosted services: none, the brain's planner, safety check and speech-to-text stay on this computer"
            .into();
    }
    format!(
        "hosted services the brain sends screen, text or audio to: {}",
        with_jobs(&to)
    )
}

fn with_jobs(to: &[(String, Vec<&'static str>)]) -> String {
    let parts: Vec<String> = to.iter().map(|(n, js)| format!("{n} ({})", js.join(", "))).collect();
    parts.join("; ")
}

/// `created` as this client may read it: a brain on another machine speaks
/// of its own computer, so its `screen_local` never means this one (the Mac
/// app does the same, AppState `brainReportsScreenLocal`).
fn as_seen_from_here(created: &SessionCreated, brain_url: &str) -> SessionCreated {
    let mut c = created.clone();
    if brain_recipient(brain_url).is_some() {
        c.screen_local = Some(false);
    }
    c
}

/// [`recipients`] for a run against the brain at `brain_url`: a brain on
/// another machine is named itself, and its servers are never this computer.
pub fn recipients_for(
    created: &SessionCreated,
    base_url: &dyn Fn(&str) -> Option<String>,
    brain_url: &str,
) -> Vec<String> {
    let mut to = recipients(&as_seen_from_here(created, brain_url), base_url);
    to.extend(brain_recipient(brain_url));
    to
}

/// [`line`] for a run against the brain at `brain_url`. A brain on another
/// machine gets every frame first, so the line names it and never says the
/// screen stays on this computer.
pub fn line_for(created: &SessionCreated, base_url: &dyn Fn(&str) -> Option<String>, brain_url: &str) -> String {
    let Some(brain) = brain_recipient(brain_url) else {
        return line(created, base_url);
    };
    let to = recipients_with_jobs(&as_seen_from_here(created, brain_url), base_url);
    let on = if to.is_empty() {
        "it names no hosted service".to_string()
    } else {
        format!("hosted services it sends them on to: {}", with_jobs(&to))
    };
    format!("screen, text and audio go to {brain}, not this computer; {on}")
}

#[cfg(test)]
mod tests {
    use super::*;

    fn none(_: &str) -> Option<String> {
        None
    }

    fn created(provider: &str, decider: &str, stt: &str, voice_local: bool) -> SessionCreated {
        SessionCreated {
            session: "s".into(),
            brain: "freefall/0.2".into(),
            missing_key_env: None,
            provider: Some(provider.into()),
            decider: Some(decider.into()),
            stt: Some(stt.into()),
            voice_local: Some(voice_local),
            // What a brain with a local planner and safety check reports;
            // hosted companies are named whatever it says.
            screen_local: Some(true),
            owner_proof: None,
        }
    }

    #[test]
    fn a_key_in_the_shell_shows_up_as_a_named_company() {
        let c = created(
            "anthropic:claude-sonnet-5",
            "openai:gpt-6-luna",
            "openai:gpt-4o-mini-transcribe",
            false,
        );
        assert_eq!(
            line(&c, &none),
            "hosted services the brain sends screen, text or audio to: Anthropic (planner); \
             OpenAI (safety check, speech-to-text)"
        );
    }

    #[test]
    fn recipients_are_the_companies_the_line_names() {
        let c = created(
            "anthropic:claude-sonnet-5",
            "openai:gpt-6-luna",
            "openai:gpt-4o-mini-transcribe",
            false,
        );
        assert_eq!(recipients(&c, &none), ["Anthropic", "OpenAI"]);
        let local = created("ollama:qwen2.5vl:7b", "local", "off", false);
        assert!(recipients(&local, &none).is_empty());
    }

    #[test]
    fn an_older_brain_that_does_not_say_is_named_as_unknown() {
        let mut old = created("ollama:qwen2.5vl:7b", "local", "", false);
        old.stt = None;
        old.voice_local = None;
        old.screen_local = None;
        // It does not say where its Ollama server is: named, not "this computer".
        assert_eq!(
            line(&old, &none),
            "hosted services the brain sends screen, text or audio to: \
             the Ollama server set in the brain's config (planner); an unknown service (speech-to-text)"
        );
        old.voice_local = Some(true);
        old.screen_local = Some(true);
        assert!(line(&old, &none).starts_with("hosted services: none"));
    }

    #[test]
    fn offline_jobs_and_local_voice_are_not_named() {
        let c = created("ollama:qwen2.5vl:7b", "local", "openai:gpt-4o-mini-transcribe", true);
        assert_eq!(
            line(&c, &none),
            "hosted services: none, the brain's planner, safety check and speech-to-text stay on this computer"
        );
        let off = created("openrouter:google/gemini-3.1-flash-lite", "local", "off", false);
        assert_eq!(
            line(&off, &none),
            "hosted services the brain sends screen, text or audio to: OpenRouter (Google model) (planner)"
        );
    }

    #[test]
    fn specs_name_their_company_like_the_app() {
        assert_eq!(recipient("openai:gpt-6-luna", &none).as_deref(), Some("OpenAI"));
        assert_eq!(
            recipient("structured:openrouter:google/gemini-2.5-flash", &none).as_deref(),
            Some("OpenRouter (Google model)")
        );
        assert_eq!(
            recipient("jev:openrouter:typesafe/jev-1.14", &none).as_deref(),
            Some("OpenRouter")
        );
        assert_eq!(recipient("jev", &none).as_deref(), Some("TypeSafe"));
        assert_eq!(recipient("groq:whisper-large-v3", &none).as_deref(), Some("Groq"));
        assert_eq!(recipient("whisper-local", &none), None);
        for local in ["parakeet:v3", "canary:180m-flash", "whisper:small", "off"] {
            assert_eq!(recipient(local, &none), None, "{local}");
        }
        assert_eq!(recipient("someco:model", &none).as_deref(), Some("someco"));
    }

    #[test]
    fn self_hosted_servers_are_named_only_off_this_computer() {
        let lan = |_: &str| Some("http://gpu-box.lan:8000/v1".to_string());
        let lo = |_: &str| Some("http://127.0.0.1:11434".to_string());
        let v6 = |_: &str| Some("http://[::1]:8000/v1".to_string());
        assert_eq!(recipient("nemotron", &none), None);
        assert_eq!(recipient("ollama:qwen2.5vl:7b", &lo), None);
        assert_eq!(recipient("vllm:x", &v6), None);
        assert_eq!(
            recipient("nemotron", &lan).as_deref(),
            Some("the Nemotron server at gpu-box.lan")
        );
        assert_eq!(
            recipient("openai-compatible:x", &none).as_deref(),
            Some("the OpenAI-compatible server set in the brain's config")
        );
    }

    #[test]
    fn a_brain_on_another_machine_is_a_recipient() {
        assert_eq!(
            brain_recipient("ws://gpu-box.lan:8765/v1/session").as_deref(),
            Some("the brain at gpu-box.lan")
        );
        assert_eq!(brain_recipient("ws://127.0.0.1:8765/v1/session"), None);
        assert_eq!(brain_recipient("ws://[::1]:8765/v1/session"), None);
        assert_eq!(brain_recipient("ws://localhost:8765/v1/session"), None);
    }

    const LOCAL_LINE: &str =
        "hosted services: none, the brain's planner, safety check and speech-to-text stay on this computer";

    /// A brain started with `FREEFALL_OLLAMA_BASE_URL=https://ollama.example.com`
    /// in its own shell: this shell does not have it, the brain reports
    /// screen_local false.
    #[test]
    fn a_remote_ollama_only_the_brain_knows_is_not_this_computer() {
        let mut c = created("ollama:qwen2.5vl:7b", "local", "off", false);
        c.screen_local = Some(false);
        assert_eq!(
            line(&c, &none),
            "hosted services the brain sends screen, text or audio to: \
             the Ollama server set in the brain's config (planner)"
        );
        // This shell sets a loopback address, the brain reads another one.
        let lo = |_: &str| Some("http://127.0.0.1:11434".to_string());
        assert_eq!(recipients(&c, &lo), ["the Ollama server set in the brain's config"]);
        // Known here: named by its host.
        let remote = |_: &str| Some("https://ollama.example.com".to_string());
        assert_eq!(recipients(&c, &remote), ["the Ollama server at ollama.example.com"]);
        // A garbled address names no host, and is still not this computer.
        let garbled = |_: &str| Some("https://".to_string());
        c.screen_local = Some(true);
        assert_eq!(
            recipients(&c, &garbled),
            ["the Ollama server set in the brain's config"]
        );
    }

    /// `base_urls.vllm = "https://gpu.example.com/v1"` in the brain's config
    /// file, for the safety check.
    #[test]
    fn a_remote_base_urls_entry_for_the_safety_check_is_named() {
        let mut c = created("ollama:qwen2.5vl:7b", "structured:vllm:qwen", "off", false);
        c.screen_local = Some(false);
        assert_eq!(
            line(&c, &none),
            "hosted services the brain sends screen, text or audio to: \
             the Ollama server set in the brain's config (planner); \
             the vLLM server set in the brain's config (safety check)"
        );
    }

    #[test]
    fn an_ollama_cloud_tag_leaves_this_computer_whatever_the_address() {
        let lo = |_: &str| Some("http://127.0.0.1:11434".to_string());
        // Even a brain that says the screen stays (an older or wrong one).
        let c = created("ollama:gemma4:cloud", "local", "off", false);
        assert_eq!(recipients(&c, &lo), ["Ollama's cloud (gemma4:cloud)"]);
        assert_ne!(line(&c, &lo), LOCAL_LINE);
        for spec in [
            "ollama:qwen3-vl:235b-cloud",
            "ollama:Qwen3-VL:235B-Cloud",
            "openai-compatible:gemma4:cloud",
            "structured:ollama:gemma4:cloud",
        ] {
            let name = screen_recipient(spec, &lo, Some(true)).unwrap_or_default();
            assert!(name.starts_with("Ollama's cloud ("), "{spec}: {name}");
        }
        // Only the tag's end says so.
        assert_eq!(screen_recipient("ollama:cloud-vl:7b", &lo, Some(true)), None);
    }

    #[test]
    fn a_missing_or_garbled_screen_local_is_not_this_computer() {
        for extra in [
            "",
            r#","screen_local":"true""#,
            r#","screen_local":1"#,
            r#","screen_local":null"#,
        ] {
            let text = format!(
                r#"{{"session":"s","brain":"b","provider":"ollama:qwen2.5vl:7b","decider":"local",
                "stt":"off","voice_local":false{extra}}}"#
            );
            let c: SessionCreated = serde_json::from_str(&text).unwrap();
            assert_eq!(c.screen_local, None, "{extra}");
            assert_eq!(
                recipients(&c, &none),
                ["the Ollama server set in the brain's config"],
                "{extra}"
            );
        }
    }

    #[test]
    fn a_real_local_ollama_still_stays_on_this_computer() {
        let lo = |_: &str| Some("http://127.0.0.1:11434".to_string());
        let v6 = |_: &str| Some("http://[::1]:11434".to_string());
        let named = |_: &str| Some("http://localhost:11434/v1".to_string());
        let c = created(
            "ollama:qwen2.5vl:7b",
            "structured:ollama:qwen2.5vl:7b",
            "parakeet:v3",
            false,
        );
        for base in [&none as &dyn Fn(&str) -> Option<String>, &lo, &v6, &named] {
            assert_eq!(line(&c, base), LOCAL_LINE);
            assert!(recipients(&c, base).is_empty());
        }
    }

    /// `--brain ws://gpu-box.lan:8765/...`: that brain's Ollama is on its own
    /// loopback, so it reports screen_local true. That speaks of gpu-box.lan,
    /// not of this computer.
    #[test]
    fn a_brain_on_another_machine_is_never_this_computer() {
        let remote = "ws://gpu-box.lan:8765/v1/session";
        let c = created("ollama:qwen2.5vl:7b", "local", "off", false);
        assert_eq!(
            line_for(&c, &none, remote),
            "screen, text and audio go to the brain at gpu-box.lan, not this computer; \
             hosted services it sends them on to: the Ollama server set in the brain's config (planner)"
        );
        assert_eq!(
            recipients_for(&c, &none, remote),
            [
                "the Ollama server set in the brain's config",
                "the brain at gpu-box.lan"
            ]
        );
        // Nothing hosted at all: still the brain's host, never "this computer".
        let fake = created("fake:demo", "local", "off", false);
        assert_eq!(
            line_for(&fake, &none, remote),
            "screen, text and audio go to the brain at gpu-box.lan, not this computer; it names no hosted service"
        );
        assert_eq!(recipients_for(&fake, &none, remote), ["the brain at gpu-box.lan"]);
        // A brain on this computer keeps its word.
        for here in [
            "ws://127.0.0.1:8765/v1/session",
            "ws://[::1]:8765/v1/session",
            "ws://localhost:8765/v1/session",
        ] {
            assert_eq!(line_for(&c, &none, here), LOCAL_LINE, "{here}");
            assert!(recipients_for(&c, &none, here).is_empty(), "{here}");
        }
    }
}
