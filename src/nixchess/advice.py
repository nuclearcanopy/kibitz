"""Rule-based personal advice from the report (no LLM)."""
from __future__ import annotations

from dataclasses import dataclass

from .motifs import TAGS
from .puzzles import weak_themes

TIPS = {
    "hanging_piece": "Before every move ask: what does my move leave undefended, and what can capture it?",
    "missed_capture": "Each move, scan for opponent pieces that are loose (attacked more than defended).",
    "allowed_fork": "Check knight jumps and queen double-attacks against your king and loose pieces before moving.",
    "missed_fork": "Look for squares where one of your pieces would attack two things, especially with check.",
    "allowed_pin": "Don't line up king/queen on a file or diagonal the opponent's bishop or rook can reach.",
    "missed_pin": "When an enemy piece stands in front of its king or queen, look for a pin and pile on.",
    "allowed_skewer": "Watch king and queen on the same line: a check can win the piece behind.",
    "missed_skewer": "Checks that line the king up with a piece behind it win material.",
    "allowed_discovered": "When the opponent has a piece between their slider and your king/queen, expect it to move with a threat.",
    "missed_discovered": "Your pieces in front of your own rooks/bishops can move with tempo and unmask an attack.",
    "allowed_mate": "When your king is short of defenders or squares, check every forcing move the opponent has.",
    "missed_mate": "Look at every check, every move. Forcing moves first.",
    "back_rank": "Make luft (h3/h6) once the position is calm; a boxed king loses to a single rook check.",
    "allowed_promotion": "Advanced enemy passers must be blockaded or watched every move.",
    "missed_promotion": "Count whether your passer can run; deflect the blocker.",
    "only_move": "In sharp positions, when everything looks bad, look for the single resource: slow down there.",
}


@dataclass
class Advice:
    title: str
    detail: str
    action: str = ""   # screen key: puzzles:<themes>, endgames, openings[:<family>], situations:<kind>, bot


def build(rep: dict) -> list[Advice]:
    if not rep.get("games"):
        return [Advice("Sync your games first", "Import and analyse your lichess/chess.com games so nixchess can "
                       "find your patterns.", "sync")]
    out: list[Advice] = []
    ph = rep.get("phases", {})
    if ph:
        worst = max(ph, key=lambda p: ph[p]["per100"]["blunder"] + 0.5 * ph[p]["per100"]["mistake"])
        others = [f"{p} {d['per100']['blunder']}" for p, d in ph.items() if p != worst]
        action = {"endgame": "endgames", "opening": "openings", "middlegame": "puzzles:"}[worst]
        out.append(Advice(
            f"Your {worst} costs you the most",
            f"{ph[worst]['per100']['blunder']} blunders per 100 moves in the {worst} "
            f"(vs {', '.join(others) or 'n/a'}); it costs you ~{ph[worst]['winpct_per_game']:.0f}% win per game.",
            action))

    tactical = [m for m in rep.get("motifs", []) if m["tag"] in TIPS][:3]
    for m in tactical:
        themes = TAGS[m["tag"]][1]
        out.append(Advice(f"{m['desc']} ({m['count']}x, about -{m['avg_lost']:.0f}% each)", TIPS[m["tag"]],
                          "puzzles:" + " ".join(themes)))

    mp = rep.get("maia", {})
    overall = mp.get("all", {}).get("style_rating")
    if overall:
        for p in ("opening", "middlegame", "endgame"):
            r = mp.get(p, {}).get("style_rating")
            if r and r <= overall - 200:
                out.append(Advice(f"Your {p} plays like ~{r}", f"Overall your moves match ~{overall} players, "
                                  f"but in the {p} they match ~{r}. That gap is the cheapest rating you can gain.",
                                  {"endgame": "endgames", "opening": "openings"}.get(p, "puzzles:")))
        if mp.get("blunders_total", 0) >= 5:
            typ, ovs, tot = mp["blunders_typical"], mp["blunders_oversight"], mp["blunders_total"]
            if ovs >= typ:
                out.append(Advice("Most blunders are oversights", f"{ovs}/{tot} of your blunders are moves players "
                                  "at your level rarely make (Maia <5%): this is concentration, not knowledge. "
                                  "Use a fixed blunder check (checks, captures, threats) before each move.",
                                  "situations:mistakes"))
            else:
                out.append(Advice("Your blunders are the typical ones", f"{typ}/{tot} of your blunders are the "
                                  "same mistakes most players at your level make. They're learnable patterns: "
                                  "drill them.", "situations:mistakes"))

    ops = [o for o in rep.get("openings", []) if o["games"] >= 3]
    if ops:
        worst = min(ops, key=lambda o: (o["score_pct"], -o["games"]))
        if worst["score_pct"] < 45:
            out.append(Advice(f"Trouble in the {worst['name']}", f"You score {worst['score_pct']}% over "
                              f"{worst['games']} games there. Practise the lines your opponents actually play.",
                              f"openings:{worst['name']}"))
        most = ops[0]
        out.append(Advice(f"Your most common opening: {most['name']}", f"{most['games']} games, "
                          f"{most['score_pct']}% score, {most['opening_errors']} opening mistakes. Drilling it "
                          "pays off in the most games.", f"openings:{most['name']}"))
    if rep.get("repeated"):
        out.append(Advice(f"Same mistake, {len(rep['repeated'])} positions", "You keep making the same error in "
                          "the same position. These are the quickest fixes you'll ever get.", "situations:repeat"))
    if rep.get("time_trouble_share", 0) >= 30:
        out.append(Advice("Time trouble", f"{rep['time_trouble_share']}% of your mistakes come with a low clock. "
                          "Spend less time in the opening (practise it here) and prefer increment games.",
                          "openings"))
    if len(rep.get("thrown_wins", [])) >= 2:
        out.append(Advice(f"{len(rep['thrown_wins'])} winning positions thrown", "You had >=85% and didn't win. "
                          "Practise converting: replay your won positions against Stockfish.", "situations:convert"))
    return out
