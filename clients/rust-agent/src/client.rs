//! OpenAI-compatible Vision SSE client with TLS support (via curl for https://),
//! hard timeouts, Bearer auth, and optional provider fast-path.

use base64::Engine;
use serde_json::json;
use std::io::{BufRead, BufReader, Write};
use std::net::TcpStream;
use std::process::{Command as Proc, Stdio};
use std::time::{Duration, Instant};

pub struct StreamResult {
    pub first_token_ms: f64,
    pub total_ms: f64,
    pub first_line: String,
    pub full_text: String,
}

pub fn query_vision_sse(
    host_port: &str,
    model: &str,
    jpeg_bytes: &[u8],
    goal: &str,
    max_tokens: u32,
    timeout: Duration,
) -> Result<StreamResult, String> {
    let base_url = if host_port.starts_with("http://") || host_port.starts_with("https://") {
        host_port.to_string()
    } else {
        format!("http://{host_port}/v1")
    };
    query_vision_sse_url(
        &base_url,
        model,
        "",
        "You are a desktop GUI agent on a 1280x720 screen. Output ONLY one Freefall command on the first line: `click <x> <y>` (integers in 0..1279, 0..719). No explanation, no markdown.",
        &[jpeg_bytes],
        goal,
        max_tokens,
        timeout,
    )
}

/// Send a multimodal chat completion request to any OpenAI-compatible base URL
/// (e.g. `http://127.0.0.1:8000/v1`, `https://api.openai.com/v1`).
/// Uses native TLS via `curl` for `https://` URLs (never downgrades HTTPS to plaintext TCP),
/// and zero-overhead streaming TCP for local `http://` endpoints.
fn build_vision_payload(
    model: &str,
    system_prompt: &str,
    content: &[serde_json::Value],
    max_tokens: u32,
    stream: bool,
    is_local_http: bool,
    include_reasoning_effort: bool,
) -> serde_json::Value {
    let mut payload = json!({
        "model": model,
        "messages": [
            { "role": "system", "content": system_prompt },
            {
                "role": "user",
                "content": content
            }
        ],
        "temperature": 0.0,
        "max_tokens": max_tokens,
        "stream": stream,
    });
    // Suppress reasoning tokens on local OpenAI-compatible servers that support chat_template_kwargs
    // and/or reasoning_effort (e.g. qwengine / Muse Glimmer ignores chat_template_kwargs).
    if is_local_http {
        payload["chat_template_kwargs"] = json!({"enable_thinking": false});
        if include_reasoning_effort {
            payload["reasoning_effort"] = json!("minimal");
        }
    }
    payload
}

fn is_rejected_param_status(status_line: &str) -> bool {
    status_line.contains(" 400 ") || status_line.contains(" 422 ")
}

fn send_local_sse(
    connect_addr: &str,
    host_port: &str,
    req_path: &str,
    api_key: &str,
    body: &str,
    timeout: Duration,
    t0: Instant,
) -> Result<StreamResult, (bool, String)> {
    let mut stream = TcpStream::connect(connect_addr).map_err(|e| (false, format!("connect: {e}")))?;
    stream.set_nodelay(true).ok();
    stream.set_read_timeout(Some(timeout)).ok();
    stream.set_write_timeout(Some(timeout)).ok();

    let auth_hdr = if api_key.trim().is_empty() {
        String::new()
    } else {
        format!("Authorization: Bearer {}\r\n", api_key.trim())
    };
    let req = format!(
        "POST {req_path} HTTP/1.1\r\nHost: {host_port}\r\n{auth_hdr}Content-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
        body.len(),
        body
    );
    stream
        .write_all(req.as_bytes())
        .map_err(|e| (false, format!("write: {e}")))?;

    let mut reader = BufReader::new(stream);
    let mut status_line = String::new();
    reader
        .read_line(&mut status_line)
        .map_err(|e| (false, format!("read status: {e}")))?;
    if !status_line.contains(" 200 ") {
        return Err((
            is_rejected_param_status(&status_line),
            format!("HTTP error: {}", status_line.trim()),
        ));
    }
    loop {
        let mut hdr = String::new();
        let n = reader
            .read_line(&mut hdr)
            .map_err(|e| (false, format!("read hdr: {e}")))?;
        if n == 0 || hdr == "\r\n" || hdr == "\n" {
            break;
        }
    }

    let mut first_ms: Option<f64> = None;
    let mut full = String::new();
    let mut line_buf = String::new();
    loop {
        line_buf.clear();
        let n = reader
            .read_line(&mut line_buf)
            .map_err(|e| (false, format!("read sse: {e}")))?;
        if n == 0 {
            break;
        }
        let trimmed = line_buf.trim();
        let Some(payload) = trimmed.strip_prefix("data: ") else {
            continue;
        };
        if payload == "[DONE]" {
            break;
        }
        if let Ok(v) = serde_json::from_str::<serde_json::Value>(payload) {
            if let Some(tok) = v["choices"][0]["delta"]["content"].as_str() {
                if !tok.is_empty() && first_ms.is_none() {
                    first_ms = Some(t0.elapsed().as_secs_f64() * 1000.0);
                }
                full.push_str(tok);
            }
        }
    }
    let total_ms = t0.elapsed().as_secs_f64() * 1000.0;
    if full.trim().is_empty() {
        return Err((false, "empty model response".into()));
    }
    let first_line = full.lines().next().unwrap_or("").trim().to_string();
    Ok(StreamResult {
        first_token_ms: first_ms.unwrap_or(total_ms),
        total_ms,
        first_line,
        full_text: full,
    })
}

#[allow(clippy::too_many_arguments)]
pub fn query_vision_sse_url(
    base_url: &str,
    model: &str,
    api_key: &str,
    system_prompt: &str,
    frames: &[&[u8]],
    goal: &str,
    max_tokens: u32,
    timeout: Duration,
) -> Result<StreamResult, String> {
    let t0 = Instant::now();
    let trimmed = base_url.trim().trim_end_matches('/');
    let endpoint = if trimmed.ends_with("/chat/completions") {
        trimmed.to_string()
    } else if trimmed.ends_with("/v1") {
        format!("{trimmed}/chat/completions")
    } else {
        format!("{trimmed}/v1/chat/completions")
    };

    let mut content: Vec<_> = frames
        .iter()
        .map(|bytes| {
            let b64 = base64::engine::general_purpose::STANDARD.encode(bytes);
            json!({"type":"image_url","image_url":{"url":format!("data:image/jpeg;base64,{b64}")}})
        })
        .collect();
    content.push(json!({"type":"text","text":goal}));

    let is_local_http = endpoint.starts_with("http://");
    let body = build_vision_payload(
        model,
        system_prompt,
        &content,
        max_tokens,
        !endpoint.starts_with("https://"),
        is_local_http,
        true,
    )
    .to_string();

    // Secure TLS path for https:// endpoints (never downgrade to raw TCP!)
    if endpoint.starts_with("https://") {
        let mut cmd = Proc::new("curl");
        cmd.args([
            "-sS",
            "--fail-with-body",
            "--max-time",
            &timeout.as_secs().max(5).to_string(),
            "-X",
            "POST",
            &endpoint,
            "-H",
            "Content-Type: application/json",
            "--data-binary",
            "@-",
        ]);
        if !api_key.trim().is_empty() {
            cmd.args(["-H", &format!("Authorization: Bearer {}", api_key.trim())]);
        }
        let mut child = cmd
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .map_err(|e| format!("curl spawn: {e}"))?;
        if let Some(mut stdin) = child.stdin.take() {
            let _ = stdin.write_all(body.as_bytes());
        }
        let out = child.wait_with_output().map_err(|e| format!("curl wait: {e}"))?;
        if !out.status.success() {
            let err = String::from_utf8_lossy(&out.stderr);
            return Err(format!("HTTPS error: {}", err.trim()));
        }
        let v: serde_json::Value = serde_json::from_slice(&out.stdout).map_err(|e| format!("json: {e}"))?;
        let full = v["choices"][0]["message"]["content"]
            .as_str()
            .unwrap_or("")
            .trim()
            .to_string();
        if full.is_empty() {
            return Err("empty model response".into());
        }
        let total_ms = t0.elapsed().as_secs_f64() * 1000.0;
        let first_line = full.lines().next().unwrap_or("").trim().to_string();
        return Ok(StreamResult {
            first_token_ms: total_ms,
            total_ms,
            first_line,
            full_text: full,
        });
    }

    // Fast local HTTP/1.1 SSE path preserving custom URL path
    let rest = endpoint.strip_prefix("http://").unwrap_or(&endpoint);
    let (host_port, req_path) = match rest.find('/') {
        Some(i) => (&rest[..i], &rest[i..]),
        None => (rest, "/v1/chat/completions"),
    };
    let connect_addr = if host_port.contains(':') {
        host_port.to_string()
    } else {
        format!("{host_port}:80")
    };

    match send_local_sse(&connect_addr, host_port, req_path, api_key, &body, timeout, t0) {
        Ok(res) => Ok(res),
        Err((true, _)) if is_local_http => {
            // Some local servers (e.g. Ollama / older vLLM) reject reasoning_effort="minimal" with 400/422.
            let fallback_body = build_vision_payload(
                model,
                system_prompt,
                &content,
                max_tokens,
                true,
                true,
                false,
            )
            .to_string();
            send_local_sse(&connect_addr, host_port, req_path, api_key, &fallback_body, timeout, t0)
                .map_err(|(_, e)| e)
        }
        Err((_, e)) => Err(e),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn payload_omits_local_thinking_fields_on_https_and_fallback() {
        let content = vec![json!({"type": "text", "text": "hi"})];
        let local = build_vision_payload("m", "sys", &content, 256, true, true, true);
        assert_eq!(local["chat_template_kwargs"]["enable_thinking"], json!(false));
        assert_eq!(local["reasoning_effort"], json!("minimal"));

        let fallback = build_vision_payload("m", "sys", &content, 256, true, true, false);
        assert_eq!(fallback["chat_template_kwargs"]["enable_thinking"], json!(false));
        assert!(fallback.get("reasoning_effort").is_none());

        let remote = build_vision_payload("m", "sys", &content, 256, false, false, true);
        assert!(remote.get("chat_template_kwargs").is_none());
        assert!(remote.get("reasoning_effort").is_none());

        assert!(is_rejected_param_status("HTTP/1.1 400 Bad Request"));
        assert!(is_rejected_param_status("HTTP/1.1 422 Unprocessable Entity"));
        assert!(!is_rejected_param_status("HTTP/1.1 500 Internal Server Error"));
    }
}
