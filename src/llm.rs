//! Optional prose explanation of engine facts via the Claude API (`w` key).
//! The model only verbalises facts Stockfish/Maia computed; it never analyses on its own.
use anyhow::{anyhow, Result};
use serde_json::{json, Value};

const SYSTEM: &str = "You are a direct, practical chess coach talking to a club player during an opening \
training session. You receive facts computed by Stockfish (win% from the player's view, best lines) and \
Maia (how often humans at the given rating play a move). Use only these facts; never invent moves, lines \
or evaluations, and quote moves exactly in the SAN given. Explain the idea behind the moves in plain words: \
what the move does, what it allows, and the lesson to remember. Under 150 words, plain text, no markdown.";

fn auth() -> Result<(&'static str, String)> {
    if let Ok(k) = std::env::var("ANTHROPIC_API_KEY") {
        if !k.is_empty() {
            return Ok(("x-api-key", k));
        }
    }
    let out = std::process::Command::new("ant")
        .args(["auth", "print-credentials", "--access-token"])
        .output()
        .map_err(|_| anyhow!("no Claude credentials: run `ant auth login` or set ANTHROPIC_API_KEY"))?;
    let tok = String::from_utf8_lossy(&out.stdout).trim().to_string();
    if !out.status.success() || tok.is_empty() {
        return Err(anyhow!("no Claude credentials: run `ant auth login` or set ANTHROPIC_API_KEY"));
    }
    Ok(("authorization", format!("Bearer {tok}")))
}

pub fn explain(model: &str, facts: &str) -> Result<String> {
    let (header, value) = auth()?;
    let body = json!({
        "model": model,
        "max_tokens": 8000,
        "system": SYSTEM,
        "output_config": {"effort": "low"},
        // On a policy decline the API retries on a suitable fallback model.
        "fallbacks": "default",
        "messages": [{"role": "user", "content": facts}],
    });
    let resp = ureq::post("https://api.anthropic.com/v1/messages")
        .set(header, &value)
        .set("anthropic-version", "2026-10-21")
        .set("anthropic-beta", "server-side-fallback-2026-07-01")
        .set("content-type", "application/json")
        .timeout(std::time::Duration::from_secs(120))
        .send_json(body);
    let v: Value = match resp {
        Ok(r) => r.into_json()?,
        Err(ureq::Error::Status(code, r)) => {
            let msg = r.into_json::<Value>().ok()
                .and_then(|v| v["error"]["message"].as_str().map(str::to_string))
                .unwrap_or_default();
            return Err(anyhow!("Claude API error {code}: {msg}"));
        }
        Err(e) => return Err(anyhow!("could not reach the Claude API: {e}")),
    };
    if v["stop_reason"] == "refusal" {
        return Err(anyhow!("the model declined this request"));
    }
    let text: String = v["content"].as_array().into_iter().flatten()
        .filter(|b| b["type"] == "text")
        .filter_map(|b| b["text"].as_str())
        .collect();
    Ok(text.trim().to_string())
}
