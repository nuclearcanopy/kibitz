"""Aggregate analysed games into a weakness profile (pure stats, no LLM)."""
from __future__ import annotations

import math
import sqlite3
from collections import Counter, defaultdict

from .db import jl
from .motifs import TAGS

PHASES = ("opening", "middlegame", "endgame")


def pos_key(fen: str) -> str:
    return " ".join(fen.split()[:4])


def user_score(result: str, color: str) -> float | None:
    return {"1-0": 1.0, "0-1": 0.0, "1/2-1/2": 0.5}.get(result) if color == "white" else \
        {"1-0": 0.0, "0-1": 1.0, "1/2-1/2": 0.5}.get(result)


FAMILY_ENDS = ("Opening", "Game", "Defense", "Defence", "Gambit", "Attack", "System", "Countergambit")


def opening_family(name: str | None) -> str:
    """'Center Game: Halasz-McDonnell Gambit' and chess.com's 'Center Game Accepted' -> 'Center Game'."""
    name = (name or "Unknown").replace("'", "").split(":")[0].strip()
    words = name.split()
    for i, w in enumerate(words):
        if w in FAMILY_ENDS and i >= 1:
            return " ".join(words[: i + 1])
    return name


def build(con: sqlite3.Connection, last: int | None = None) -> dict:
    q = ("SELECT * FROM games WHERE analyzed = 1 AND user_color IS NOT NULL AND source != 'bot' "
         "ORDER BY date DESC, id DESC")
    games = con.execute(q + (f" LIMIT {int(last)}" if last else "")).fetchall()
    gids = [g["id"] for g in games]
    if not gids:
        return {"games": 0}
    marks = ",".join("?" * len(gids))
    moves = con.execute(f"SELECT * FROM moves WHERE game_id IN ({marks}) ORDER BY game_id, ply", gids).fetchall()
    by_game = defaultdict(list)
    for m in moves:
        by_game[m["game_id"]].append(m)

    rep: dict = {"games": len(games)}
    # Results
    res = Counter()
    for g in games:
        s = user_score(g["result"], g["user_color"])
        res[(g["user_color"], {1.0: "W", 0.5: "D", 0.0: "L"}.get(s, "?"))] += 1
    rep["results"] = {c: {k: res[(c, k)] for k in "WDL"} for c in ("white", "black")}

    um = [m for m in moves if m["is_user"]]
    rep["user_moves"] = len(um)
    phase = {}
    for ph in PHASES:
        ms = [m for m in um if m["phase"] == ph]
        if not ms:
            continue
        cls = Counter(m["class"] for m in ms)
        n = len(ms)
        phase[ph] = {
            "moves": n,
            "accuracy": round(sum(m["accuracy"] for m in ms) / n, 1),
            "per100": {c: round(100 * cls[c] / n, 1) for c in ("inaccuracy", "mistake", "blunder")},
            "winpct_lost": round(sum(max(0, m["wp_before"] - m["wp_after"]) for m in ms), 1),
            "winpct_per_game": round(sum(max(0, m["wp_before"] - m["wp_after"]) for m in ms) / len(games), 1),
        }
    rep["phases"] = phase

    # Motifs weighted by win% thrown away
    motif_n, motif_cost = Counter(), Counter()
    for m in um:
        for t in jl(m["motifs"], []):
            motif_n[t] += 1
            motif_cost[t] += max(0, m["wp_before"] - m["wp_after"])
    rep["motifs"] = [
        {"tag": t, "desc": TAGS.get(t, (t,))[0], "count": motif_n[t], "winpct_lost": round(motif_cost[t], 1),
         "avg_lost": round(motif_cost[t] / motif_n[t], 1)}
        for t, _ in motif_cost.most_common()
    ]

    # Openings
    fam = defaultdict(lambda: {"games": 0, "score": 0.0, "acc": [], "errors": 0, "color": Counter()})
    gmap = {g["id"]: g for g in games}
    for g in games:
        f = fam[opening_family(g["opening"])]
        f["games"] += 1
        f["score"] += user_score(g["result"], g["user_color"]) or 0
        f["color"][g["user_color"]] += 1
        for m in by_game[g["id"]]:
            if m["is_user"] and m["phase"] == "opening":
                f["acc"].append(m["accuracy"])
                f["errors"] += m["class"] in ("mistake", "blunder")
    rep["openings"] = sorted(
        ({"name": k, "games": v["games"], "score_pct": round(100 * v["score"] / v["games"]),
          "opening_accuracy": round(sum(v["acc"]) / len(v["acc"]), 1) if v["acc"] else None,
          "opening_errors": v["errors"], "as": dict(v["color"])} for k, v in fam.items()),
        key=lambda o: -o["games"],
    )

    # Same position, same mistake, again and again
    rep_pos = defaultdict(list)
    for m in um:
        if m["class"] in ("inaccuracy", "mistake", "blunder"):
            rep_pos[pos_key(m["fen"])].append(m)
    rep["repeated"] = sorted(
        ({"fen": ms[0]["fen"], "times": len(ms), "played": sorted({x["san"] for x in ms}),
          "best": ms[0]["best_san"], "games": [x["game_id"] for x in ms]}
         for ms in rep_pos.values() if len(ms) >= 2),
        key=lambda r: -r["times"],
    )

    # Clock
    errs = [m for m in um if m["class"] in ("mistake", "blunder")]
    tt = [m for m in errs if "time_trouble" in jl(m["motifs"], [])]
    rep["time_trouble_share"] = round(100 * len(tt) / len(errs), 1) if errs else 0.0

    # Conversion & resilience
    conv, saves = [], []
    for g in games:
        s = user_score(g["result"], g["user_color"])
        wps = [m["wp_after"] for m in by_game[g["id"]] if m["is_user"]]
        if not wps or s is None:
            continue
        if max(wps) >= 85 and s < 1:
            conv.append(g["id"])
        if min(wps) <= 15 and s > 0:
            saves.append(g["id"])
    rep["thrown_wins"] = conv
    rep["saved_games"] = saves

    rep["maia"] = _maia_profile(um)

    top = sorted(errs, key=lambda m: m["wp_after"] - m["wp_before"])[:10]
    rep["worst"] = [
        {"game": m["game_id"], "ply": m["ply"], "move": _moveno(m["ply"]) + m["san"], "best": m["best_san"],
         "lost": round(m["wp_before"] - m["wp_after"], 1), "motifs": jl(m["motifs"], []),
         "phase": m["phase"], "fen": m["fen"],
         "vs": gmap[m["game_id"]]["black" if gmap[m["game_id"]]["user_color"] == "white" else "white"]}
        for m in top
    ]
    return rep


def _moveno(ply: int) -> str:
    return f"{ply // 2 + 1}{'.' if ply % 2 == 0 else '...'}"


def _maia_profile(um) -> dict:
    """Which Maia level best predicts your moves, per phase, and how 'human' your blunders are."""
    out: dict = {}
    for ph in (*PHASES, "all"):
        ms = [m for m in um if m["maia"] and (ph == "all" or m["phase"] == ph)]
        if len(ms) < 15:
            continue
        ll = Counter()
        for m in ms:
            for lv, p in jl(m["maia"], {}).items():
                ll[int(lv)] += math.log(max(p, 1e-4))
        if ll:
            best = max(ll, key=ll.get)
            out[ph] = {"style_rating": best, "moves": len(ms),
                       "match_pct": round(100 * sum(m["uci"] == m["maia_top"] for m in ms) / len(ms), 1)}
    bl = [m for m in um if m["class"] == "blunder" and m["maia"]]
    if bl:
        lvl_probs = []
        for m in bl:
            d = jl(m["maia"], {})
            lvl_probs.append(sum(d.values()) / len(d) if d else 0)
        typical = sum(p >= 0.2 for p in lvl_probs)
        out["blunders_typical"] = typical
        out["blunders_oversight"] = sum(p < 0.05 for p in lvl_probs)
        out["blunders_total"] = len(bl)
    return out


def render(rep: dict) -> str:
    if not rep.get("games"):
        return "No analysed games. Run `nixchess import ...` then `nixchess analyze`."
    L = []
    w, b = rep["results"]["white"], rep["results"]["black"]
    L.append(f"Games analysed: {rep['games']}   moves: {rep['user_moves']}")
    L.append(f"  as White  +{w['W']} ={w['D']} -{w['L']}    as Black  +{b['W']} ={b['D']} -{b['L']}")
    L.append("\nBy phase            acc   inacc/100  mist/100  blund/100  win% lost/game")
    for ph, d in rep["phases"].items():
        p = d["per100"]
        L.append(f"  {ph:<12} {d['accuracy']:>9}  {p['inaccuracy']:>9}  {p['mistake']:>8}  {p['blunder']:>9}  {d['winpct_per_game']:>13}")
    if rep["motifs"]:
        L.append("\nWhere your points go (motif, times, avg win% lost each)")
        for m in rep["motifs"][:12]:
            L.append(f"  {m['desc']:<46} {m['count']:>4}  {m['avg_lost']:>8}")
    mp = rep.get("maia", {})
    if mp:
        L.append("\nMaia style profile (rating whose human moves best match yours)")
        for ph in (*PHASES, "all"):
            if ph in mp:
                L.append(f"  {ph:<12} plays like ~{mp[ph]['style_rating']}  (top-move match {mp[ph]['match_pct']}%)")
        if mp.get("blunders_total"):
            L.append(f"  blunders: {mp['blunders_typical']}/{mp['blunders_total']} are 'typical' human errors (Maia p>=20%),"
                     f" {mp['blunders_oversight']} are pure oversights (p<5%)")
    if rep["openings"]:
        L.append("\nOpenings                                   games  score  open.acc  errors")
        for o in rep["openings"][:12]:
            acc = o["opening_accuracy"] if o["opening_accuracy"] is not None else "-"
            L.append(f"  {o['name'][:40]:<40} {o['games']:>6} {o['score_pct']:>5}%  {acc:>8}  {o['opening_errors']:>6}")
    if rep["repeated"]:
        L.append("\nSame position, same mistake (you keep doing this)")
        for r in rep["repeated"][:8]:
            L.append(f"  {r['times']}x  played {'/'.join(r['played'])}, best {r['best']}   {r['fen']}")
    L.append(f"\nTime trouble: {rep['time_trouble_share']}% of your mistakes/blunders came with low clock")
    L.append(f"Thrown wins (had >=85% and didn't win): {len(rep['thrown_wins'])}   Saved bad positions: {len(rep['saved_games'])}")
    if rep["worst"]:
        L.append("\nMost expensive moves")
        for m in rep["worst"]:
            L.append(f"  game {m['game']:<5} {m['move']:<10} best {m['best']:<8} -{m['lost']:>5}%  {', '.join(m['motifs'])}")
    return "\n".join(L)
