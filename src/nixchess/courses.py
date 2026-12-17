"""Course builders. Every card is derived from engine output or the lichess
puzzle DB; nothing here needs an LLM."""
from __future__ import annotations

import csv
import io
import json
import sqlite3
import urllib.request
from collections.abc import Callable, Iterable
from pathlib import Path

import chess

from .db import jl
from .motifs import TAGS
from .openings import Tree, walk
from .report import _moveno, pos_key

PUZZLE_URL = "https://database.lichess.org/lichess_db_puzzle.csv.zst"
MATE_THEMES = ["mateIn1", "mateIn2", "mateIn3", "mateIn4", "mateIn5", "backRankMate", "smotheredMate",
               "anastasiaMate", "arabianMate", "bodenMate", "doubleBishopMate", "dovetailMate", "hookMate"]


def course_id(con: sqlite3.Connection, name: str, kind: str, meta: dict | None = None, replace: bool = False) -> int:
    row = con.execute("SELECT id FROM courses WHERE name = ?", (name,)).fetchone()
    if row and replace:
        con.execute("DELETE FROM courses WHERE id = ?", (row["id"],))
        row = None
    if row:
        con.execute("UPDATE courses SET meta = ? WHERE id = ?", (json.dumps(meta or {}), row["id"]))
        return row["id"]
    return con.execute("INSERT INTO courses (name, kind, meta) VALUES (?,?,?)",
                       (name, kind, json.dumps(meta or {}))).lastrowid


def add_card(con: sqlite3.Connection, cid: int, key: str, fen: str, line: list[str], kind: str, prompt: str,
             *, setup: list[str] | None = None, alts: Iterable[str] = (), note: str = "",
             tags: Iterable[str] = (), weight: float = 1.0) -> bool:
    """Insert or refresh content; keeps SRS state for existing cards."""
    cur = con.execute(
        """INSERT INTO cards (course_id, key, fen, setup, line, alts, kind, prompt, note, tags, weight)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT (course_id, key) DO UPDATE SET fen=excluded.fen, setup=excluded.setup,
             line=excluded.line, alts=excluded.alts, kind=excluded.kind, prompt=excluded.prompt,
             note=excluded.note, tags=excluded.tags, weight=excluded.weight""",
        (cid, key, fen, json.dumps(setup or []), json.dumps(line), json.dumps(sorted(set(alts))), kind,
         prompt, note, json.dumps(sorted(set(tags))), weight),
    )
    return bool(cur.rowcount)


def _user_moves(con, where: str, args=()):
    return con.execute(
        f"""SELECT m.*, g.white, g.black, g.user_color FROM moves m JOIN games g ON g.id = m.game_id
            WHERE m.is_user = 1 AND {where}""", args).fetchall()


def _opp(m) -> str:
    return m["black"] if m["user_color"] == "white" else m["white"]


def _alts(m, tol: float = 2.0) -> list[str]:
    lines = jl(m["lines"], [])
    if not lines:
        return []
    top = lines[0]["wp"]
    return [ln["uci"] for ln in lines[1:] if top - ln["wp"] <= tol and ln["uci"] != m["uci"]]


def build_mistakes(con, name="My mistakes", motif: str | None = None, phase: str | None = None,
                   min_class: str = "mistake") -> int:
    classes = {"inaccuracy": ("inaccuracy", "mistake", "blunder"), "mistake": ("mistake", "blunder"),
               "blunder": ("blunder",)}[min_class]
    where = f"m.class IN ({','.join('?' * len(classes))})"
    args: list = list(classes)
    if phase:
        where += " AND m.phase = ?"
        args.append(phase)
    rows = _user_moves(con, where, args)
    cid = course_id(con, name, "mistakes", {"motif": motif, "phase": phase, "min_class": min_class})
    n = 0
    for m in rows:
        tags = jl(m["motifs"], [])
        if motif and motif not in tags:
            continue
        lost = m["wp_before"] - m["wp_after"]
        mate = m["mate_before"]
        if mate and mate > 0:
            pv = jl(m["lines"], [{}])[0].get("pv", [m["best_uci"]])[: 2 * mate - 1]
            kind, line = "mate", pv
            prompt = f"Mate in {mate}. (vs {_opp(m)}, you played {_moveno(m['ply'])}{m['san']})"
        else:
            kind, line = "move", [m["best_uci"]]
            prompt = f"Find the best move. (vs {_opp(m)}, you played {_moveno(m['ply'])}{m['san']}, -{lost:.0f}% win)"
        refute = jl(m["refutation"], [])
        note = _describe(m, tags, refute)
        n += add_card(con, cid, f"g{m['game_id']}p{m['ply']}", m["fen"], line, kind, prompt,
                      alts=_alts(m), note=note, tags=tags, weight=lost)
    con.commit()
    return n


def _describe(m, tags: list[str], refute: list[str]) -> str:
    parts = [TAGS[t][0] for t in tags if t in TAGS]
    b = chess.Board(m["fen"])
    try:
        b.push_uci(m["uci"])
        if refute:
            parts.append("Punishment: " + b.variation_san([chess.Move.from_uci(u) for u in refute[:6]]))
    except ValueError:
        pass
    best = jl(m["lines"], [{}])[0]
    if best.get("pv"):
        try:
            parts.append("Best line: " + chess.Board(m["fen"]).variation_san(
                [chess.Move.from_uci(u) for u in best["pv"][:8]]))
        except ValueError:
            pass
    return ". ".join(parts)


def build_mates(con, name="Mates", max_n: int = 5, rating: int = 1500, puzzles: int = 150) -> int:
    cid = course_id(con, name, "mates", {"max_n": max_n})
    n = 0
    # Your own games: mates you had (found or missed), and mates you allowed.
    for m in _user_moves(con, "m.mate_before > 0 AND m.mate_before <= ?", (max_n,)):
        mate = m["mate_before"]
        pv = jl(m["lines"], [{}])[0].get("pv", [])[: 2 * mate - 1]
        if not pv:
            continue
        missed = m["uci"] != m["best_uci"] and not (m["mate_after"] is not None and m["mate_after"] >= 0
                                                     and m["wp_after"] >= 99)
        prompt = f"Mate in {mate} from your game vs {_opp(m)}" + (" (you missed it)" if missed else "")
        n += add_card(con, cid, f"g{m['game_id']}p{m['ply']}", m["fen"], pv, "mate", prompt,
                      tags=jl(m["motifs"], []) + ["own_game"], weight=(3 if missed else 1) + 1 / mate,
                      note=_describe(m, jl(m["motifs"], []), []))
    for m in _user_moves(con, "m.motifs LIKE '%allowed_mate%'"):
        n += add_card(con, cid, f"d{m['game_id']}p{m['ply']}", m["fen"], [m["best_uci"]], "move",
                      f"Defend: your move {m['san']} here allowed mate. Find the safe move.",
                      alts=_alts(m, 5), tags=["allowed_mate"], weight=2.5,
                      note=_describe(m, jl(m["motifs"], []), jl(m["refutation"], [])))
    n += _add_puzzles(con, cid, MATE_THEMES, rating, puzzles)
    con.commit()
    return n


def build_motif(con, tag: str, rating: int = 1500, puzzles: int = 100, name: str | None = None) -> int:
    if tag not in TAGS:
        raise KeyError(f"unknown motif {tag!r}; known: {', '.join(TAGS)}")
    desc, themes = TAGS[tag]
    cid = course_id(con, name or f"Motif: {desc}", "motif", {"tag": tag})
    n = build_mistakes_into(con, cid, tag)
    if themes:
        n += _add_puzzles(con, cid, themes, rating, puzzles)
    con.commit()
    return n


def build_mistakes_into(con, cid: int, tag: str) -> int:
    n = 0
    for m in _user_moves(con, "m.motifs LIKE ?", (f'%"{tag}"%',)):
        lost = m["wp_before"] - m["wp_after"]
        n += add_card(con, cid, f"g{m['game_id']}p{m['ply']}", m["fen"], [m["best_uci"]], "move",
                      f"From your game vs {_opp(m)} (you played {m['san']}, -{lost:.0f}%)",
                      alts=_alts(m), tags=jl(m["motifs"], []) + ["own_game"], weight=2 + lost / 10,
                      note=_describe(m, jl(m["motifs"], []), jl(m["refutation"], [])))
    return n


def build_repeated(con, name="Repeat offenders") -> int:
    rows = _user_moves(con, "m.class IN ('inaccuracy','mistake','blunder')")
    groups: dict[str, list] = {}
    for m in rows:
        groups.setdefault(pos_key(m["fen"]), []).append(m)
    cid = course_id(con, name, "repeat")
    n = 0
    for key, ms in groups.items():
        if len(ms) < 2:
            continue
        m = ms[0]
        played = "/".join(sorted({x["san"] for x in ms}))
        n += add_card(con, cid, key, m["fen"], [m["best_uci"]], "move",
                      f"You reached this position {len(ms)}x and played {played}. What's right?",
                      alts=_alts(m), tags=jl(m["motifs"], []), weight=len(ms),
                      note=_describe(m, jl(m["motifs"], []), jl(m["refutation"], [])))
    con.commit()
    return n


def build_opening(con, name: str, tree: Tree, meta: dict) -> int:
    cid = course_id(con, name, "opening", meta, replace=True)
    n = 0
    color = tree.color
    # Learn the move order of the defining line too.
    b = chess.Board()
    for i, mv in enumerate(tree.start):
        if b.turn == color:
            n += add_card(con, cid, f"s{i}", b.fen(), [mv.uci()], "move",
                          f"{name}: play the line's move", setup=[m.uci() for m in b.move_stack],
                          tags=["opening"], weight=10 - i * 0.1)
        b.push(mv)
    for board, node, setup in walk(tree):
        if not node.ours:
            continue
        prev_note = ""
        if board.move_stack:
            prev = board.copy()
            opp = prev.pop()
            prev_note = f"after {_moveno(len(prev.move_stack))}{prev.san(opp)}"
        n += add_card(con, cid, pos_key(board.fen()), board.fen(), [node.move.uci()], "move",
                      f"{name}: your move {prev_note}".strip(), setup=[m.uci() for m in setup],
                      note=f"Reached in ~{node.reach:.0%} of games. {node.comment}", tags=["opening"],
                      weight=node.reach * 10 - len(setup) * 0.01)
    con.commit()
    return n


def _add_puzzles(con, cid: int, themes: list[str], rating: int, limit: int) -> int:
    if not limit or not con.execute("SELECT 1 FROM puzzles LIMIT 1").fetchone():
        return 0
    likes = " OR ".join("(' ' || themes || ' ') LIKE ?" for _ in themes)
    rows = con.execute(
        f"""SELECT * FROM puzzles WHERE rating BETWEEN ? AND ? AND ({likes})
            ORDER BY popularity DESC, abs(rating - ?) LIMIT ?""",
        (rating - 250, rating + 250, *[f"% {t} %" for t in themes], rating, limit),
    ).fetchall()
    n = 0
    for p in rows:
        moves = p["moves"].split()
        try:
            b = chess.Board(p["fen"])
            b.push_uci(moves[0])
        except (ValueError, IndexError):
            continue
        kind = "mate" if "mate" in p["themes"].split() else "line"
        n += add_card(con, cid, f"lp{p['id']}", b.fen(), moves[1:], kind,
                      f"Puzzle {p['id']} ({p['rating']}): {'mate' if kind == 'mate' else 'find the best line'}",
                      setup=[moves[0]], tags=p["themes"].split(), weight=0.5,
                      note=f"https://lichess.org/training/{p['id']}")
    return n


def import_puzzles(con, source: str | Path | None, lo: int, hi: int, min_popularity: int = 80,
                   min_plays: int = 300, log: Callable[[str], None] = print) -> int:
    """Stream the lichess puzzle DB (.csv or .csv.zst), keeping a rating band."""
    from compression import zstd

    if source is None or str(source).startswith("http"):
        url = str(source or PUZZLE_URL)
        log(f"streaming {url} (large download, filtering on the fly)")
        raw = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "nixchess-chess-coach"}),
                                     timeout=120)
        name = url
    else:
        raw = open(source, "rb")
        name = str(source)
    stream = zstd.ZstdFile(raw) if name.endswith(".zst") else raw
    text = io.TextIOWrapper(stream, encoding="utf-8", newline="")
    n = 0
    batch = []
    for i, row in enumerate(csv.DictReader(text)):
        try:
            r, pop, plays = int(row["Rating"]), int(row["Popularity"]), int(row["NbPlays"])
        except (KeyError, ValueError):
            continue
        if lo <= r <= hi and pop >= min_popularity and plays >= min_plays:
            batch.append((row["PuzzleId"], row["FEN"], row["Moves"], r, pop, row["Themes"]))
        if len(batch) >= 5000:
            n += _flush(con, batch)
        if i and i % 500_000 == 0:
            log(f"  scanned {i:,} puzzles, kept {n + len(batch):,}")
    n += _flush(con, batch)
    raw.close()
    return n


def _flush(con, batch: list) -> int:
    con.executemany("INSERT OR REPLACE INTO puzzles VALUES (?,?,?,?,?,?)", batch)
    con.commit()
    k = len(batch)
    batch.clear()
    return k
