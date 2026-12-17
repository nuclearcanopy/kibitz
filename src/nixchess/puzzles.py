"""Puzzle trainer: adaptive rating, your weak themes first, a short lesson per theme."""
from __future__ import annotations

import math
import sqlite3

from . import db
from .motifs import TAGS

LESSONS = {
    "fork": "Fork: one piece attacks two targets at once. Knights fork best; look for checks that also hit a loose piece.",
    "pin": "Pin: a piece can't move without exposing something more valuable behind it. Pile up on the pinned piece.",
    "skewer": "Skewer: attack a valuable piece so it moves and exposes the one behind it (reverse pin).",
    "discoveredAttack": "Discovered attack: move one piece to unmask another's line. The moving piece can make its own threat.",
    "doubleCheck": "Double check: two pieces give check; the king must move. Often decisive even with a piece hanging.",
    "hangingPiece": "Hanging piece: something is simply undefended or under-defended. Count attackers vs defenders.",
    "trappedPiece": "Trapped piece: a piece with no safe squares. Take its escape squares away, then attack it.",
    "deflection": "Deflection: lure a defender away from the square or piece it guards.",
    "attraction": "Attraction: sacrifice to pull a piece (often the king) onto a bad square.",
    "clearance": "Clearance: move or sacrifice a piece to open a line or square for another.",
    "interference": "Interference: drop a piece between a defender and what it defends.",
    "xRayAttack": "X-ray: a piece attacks or defends through another piece on the same line.",
    "zugzwang": "Zugzwang: the opponent would be fine if they could pass; every move worsens their position.",
    "quietMove": "Quiet move: no check or capture, but it sets up an unstoppable threat.",
    "intermezzo": "Intermezzo: before the expected recapture, insert a stronger in-between move.",
    "sacrifice": "Sacrifice: give material for a concrete gain. Calculate the forcing line to the end.",
    "capturingDefender": "Remove the defender: capture the piece that guards the real target.",
    "exposedKing": "Exposed king: few defenders and open lines; bring pieces with tempo, use checks.",
    "kingsideAttack": "Kingside attack: open lines toward the castled king and bring more attackers than defenders.",
    "attackingF2F7": "f2/f7: the weakest square at the start, defended only by the king.",
    "backRankMate": "Back-rank mate: the king is boxed in by its own pawns; a rook or queen on the back rank mates. Make luft!",
    "smotheredMate": "Smothered mate: a knight mates a king surrounded by its own pieces. Often after a queen sac on g8/g1.",
    "mateIn1": "Mate in 1: check every check first.",
    "mateIn2": "Mate in 2: forcing moves first (checks, captures, threats); look for a quiet move that leaves no escape.",
    "mateIn3": "Mate in 3: keep the king boxed; every move should take squares or check.",
    "mate": "Mating attack: checks, captures, threats, in that order. Count the king's escape squares.",
    "promotion": "Promotion: a pawn about to queen outweighs almost anything; deflect the blocker or defender.",
    "underPromotion": "Underpromotion: a knight promotion with check, or avoiding stalemate.",
    "advancedPawn": "Advanced pawn: pawns on the 6th/7th tie down pieces; push with support.",
    "defensiveMove": "Defensive move: the only move that parries a threat. Ask what the opponent wants first.",
    "endgame": "Endgame tactic: king activity and passed pawns decide; calculate races precisely.",
    "crushing": "Crushing: find the move that keeps or wins a decisive advantage.",
    "advantage": "Advantage: find the move that wins material or a clear positional edge.",
}

# nixchess motif tag -> lichess puzzle themes
def weak_themes(rep: dict, k: int = 3) -> list[str]:
    themes: list[str] = []
    for m in rep.get("motifs", []):
        for t in TAGS.get(m["tag"], ("", []))[1]:
            if t not in themes and t not in ("crushing", "endgame"):
                themes.append(t)
        if len(themes) >= k:
            break
    return themes


def count(con: sqlite3.Connection) -> int:
    row = con.execute("SELECT COUNT(*) FROM puzzles").fetchone()
    return row[0] if row else 0


def rating(con: sqlite3.Connection, default: int) -> float:
    return float(db.kv_get(con, "puzzle_rating", default))


def attempts(con: sqlite3.Connection) -> int:
    return con.execute("SELECT COUNT(*) FROM puzzle_attempts").fetchone()[0]


def pick(con: sqlite3.Connection, rating_: float, themes: list[str] | None = None, band: int = 100):
    """A random unseen puzzle near your rating, optionally matching any of `themes`."""
    for width in (band, band * 2, band * 4, 2000):
        where = "rating BETWEEN ? AND ? AND id NOT IN (SELECT id FROM puzzle_attempts)"
        args: list = [rating_ - width, rating_ + width]
        if themes:
            where += " AND (" + " OR ".join("(' ' || themes || ' ') LIKE ?" for _ in themes) + ")"
            args += [f"% {t} %" for t in themes]
        n = con.execute(f"SELECT COUNT(*) FROM puzzles WHERE {where}", args).fetchone()[0]
        if n:
            import random
            row = con.execute(f"SELECT * FROM puzzles WHERE {where} LIMIT 1 OFFSET ?",
                              [*args, random.randrange(n)]).fetchone()
            if row:
                return row
    return None


def update(con: sqlite3.Connection, puzzle_id: str, puzzle_rating: int, success: bool, default: int) -> float:
    r = rating(con, default)
    n = attempts(con)
    k = 40 if n < 30 else 20
    expected = 1 / (1 + math.pow(10, (puzzle_rating - r) / 400))
    r += k * ((1.0 if success else 0.0) - expected)
    db.kv_set(con, "puzzle_rating", round(r, 1))
    con.execute("INSERT INTO puzzle_attempts (id, success, rating_after) VALUES (?,?,?)",
                (puzzle_id, int(success), r))
    con.commit()
    return r


def lesson_for(themes: str) -> list[str]:
    return [LESSONS[t] for t in themes.split() if t in LESSONS]


def as_card(row) -> dict:
    """Convert a puzzle row into the card shape used by drill.CardRun."""
    import json

    import chess

    moves = row["moves"].split()
    b = chess.Board(row["fen"])
    b.push_uci(moves[0])
    themes = row["themes"].split()
    return {"id": None, "fen": b.fen(), "setup": json.dumps([moves[0]]), "line": json.dumps(moves[1:]),
            "alts": "[]", "kind": "mate" if "mate" in themes else "line",
            "prompt": f"Puzzle {row['id']} ({row['rating']}): {'White' if b.turn else 'Black'} to play",
            "note": f"https://lichess.org/training/{row['id']}", "tags": json.dumps(themes)}
