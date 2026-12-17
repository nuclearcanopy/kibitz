"""Optional natural-language coaching on top of engine facts (Claude API).

The model never analyses positions itself: it only verbalises the numbers,
lines and motif tags that Stockfish/Maia/nixchess already computed.
"""
from __future__ import annotations

import json
import sys

import chess

SYSTEM = """You are a direct, practical chess coach.
You receive facts computed by Stockfish (evaluations, best lines), Maia (how
human players at given ratings move) and a rule-based motif tagger.
Rules:
- Use only the supplied facts. Never invent evaluations, variations or moves.
- Quote moves exactly in the SAN given.
- Win% is from the player's point of view; "lost" means win% thrown away.
- Prioritise: the 2-3 habits costing the most points first, with the evidence.
- Give concrete, checkable training actions (which nixchess course to drill,
  which thought-process check to add before moving), not generic advice.
- Plain text, short headed sections, no tables."""


def _client():
    try:
        import anthropic
    except ImportError as e:  # pragma: no cover
        raise SystemExit("the `anthropic` package is required for LLM features") from e
    return anthropic, anthropic.Anthropic()


def stream(prompt: str, model: str, effort: str = "high", out=sys.stdout) -> str:
    anthropic, client = _client()
    try:
        with client.beta.messages.stream(
            model=model,
            max_tokens=16000,
            system=SYSTEM,
            messages=[{"role": "user", "content": prompt}],
            output_config={"effort": effort},
            # On a policy decline the API retries on a suitable fallback model.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        ) as s:
            for text in s.text_stream:
                out.write(text)
                out.flush()
            msg = s.get_final_message()
    except anthropic.AuthenticationError:
        raise SystemExit("Claude API auth failed: set ANTHROPIC_API_KEY or run `ant auth login`.")
    except anthropic.RateLimitError:
        raise SystemExit("Claude API rate limited; try again shortly.")
    except anthropic.APIConnectionError:
        raise SystemExit("Could not reach the Claude API.")
    except anthropic.APIStatusError as e:
        raise SystemExit(f"Claude API error {e.status_code}: {e.message}")
    out.write("\n")
    if msg.stop_reason == "refusal":
        out.write("[the model declined this request]\n")
    elif msg.stop_reason == "max_tokens":
        out.write("[output truncated]\n")
    return "".join(b.text for b in msg.content if b.type == "text")


def coach_prompt(report: dict, focus: str | None = None) -> str:
    slim = {k: v for k, v in report.items() if k not in ("thrown_wins", "saved_games")}
    slim["thrown_wins"] = len(report.get("thrown_wins", []))
    slim["saved_games"] = len(report.get("saved_games", []))
    for w in slim.get("worst", []):
        w["board"] = str(chess.Board(w["fen"]))
    ask = ("Write my coaching report: what to fix first, why (cite the numbers), and a 2-week training "
           "plan using these nixchess course types: mistakes, mates, motif <tag>, repeat, opening <preset>.")
    if focus:
        ask += f"\nI especially want to work on: {focus}"
    return f"{ask}\n\nPlayer profile (JSON):\n{json.dumps(slim, indent=1)}"


def explain_prompt(move: dict) -> str:
    return ("Explain this mistake to me in under 200 words: what I missed, why the engine move works, "
            "and the general lesson. Base everything on these facts:\n" + json.dumps(move, indent=1))
