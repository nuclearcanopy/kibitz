"""Endgame trainer: textbook positions you must win/hold against full Stockfish,
plus endgame positions from your own games. Goals were checked with Stockfish
(depth 30, see tests/test_endgames.py)."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass

import chess

from .db import jl


@dataclass(frozen=True)
class Endgame:
    id: str
    name: str
    category: str
    fen: str
    side: str        # side you play
    goal: str        # win | draw | hold
    lesson: str
    max_moves: int = 60   # your moves before the attempt ends
    hold_moves: int = 0   # draw goal: surviving this many of your moves also counts


CURRICULUM: list[Endgame] = [
    Endgame("kq-k", "Queen mate", "Basic mates", "8/8/8/4k3/8/8/8/3QK3 w - - 0 1", "white", "win",
            "Put the queen a knight's move from the enemy king to box it in, shrink the box, then walk your "
            "king up and mate on the edge. Before every queen move check the defender still has a move: "
            "stalemate is the classic way to throw this away.", 30),
    Endgame("kr-k", "Rook mate", "Basic mates", "8/8/8/4k3/8/8/8/R3K3 w - - 0 1", "white", "win",
            "Cut the king off along a rank or file with the rook. Bring your king opposite theirs, then check "
            "to push them back a rank. When the kings aren't opposite, make a waiting rook move along the cut.",
            40),
    Endgame("bb-k", "Two-bishop mate", "Basic mates", "8/8/8/4k3/8/8/8/2B1KB2 w - - 0 1", "white", "win",
            "Bishops side by side make a diagonal wall. Push the king to the edge, then into a corner, with your "
            "king helping. Mate needs the king in the corner (or next to it).", 45),
    Endgame("bn-k", "Bishop + knight mate", "Basic mates", "8/8/8/4k3/8/8/8/2B1KN2 w - - 0 1", "white", "win",
            "The hardest basic mate: you can only mate in a corner the bishop's colour. Drive the king to the "
            "edge, then herd it along the edge to the right corner with the knight's W-manoeuvre. 50-move rule "
            "applies.", 50),
    Endgame("kp-key", "King leads the pawn", "King & pawn", "8/8/4k3/8/4K3/8/4P3/8 w - - 0 1", "white", "win",
            "Key squares: with your king two ranks in front of its pawn (here d6/e6/f6) the pawn queens whatever "
            "the defender does. Lead with the king, keep the pawn back until the king has made room.", 30),
    Endgame("kp-opp", "Win with the opposition", "King & pawn", "8/8/8/4k3/8/4K3/4P3/8 b - - 0 1", "white", "win",
            "Opposition: kings on the same file with one square between and the OTHER side to move. Keep it "
            "and use it to outflank; spend a pawn move only when you need to hand the move over.", 30),
    Endgame("kp-defend", "Hold king vs king+pawn", "King & pawn", "8/8/4k3/8/4PK2/8/8/8 b - - 0 1", "black", "draw",
            "Stay in front of the pawn. When the enemy king steps up, take the opposition; when the pawn checks, "
            "step straight back (not sideways). Reaching the back rank in front of the pawn holds.", 40, 25),
    Endgame("rook-pawn", "Rook-pawn corner", "King & pawn", "7k/8/8/6KP/8/8/8/8 b - - 0 1", "black", "draw",
            "A rook pawn can't force your king out of the corner. Shuffle between h8 and g8 (h7) and the most "
            "they get is stalemate, which is a draw.", 30, 20),
    Endgame("square", "Square of the pawn", "King & pawn", "8/8/8/8/P7/5k2/8/7K b - - 0 1", "black", "draw",
            "Draw a square from the pawn to its queening rank. If your king can step into it, you catch the "
            "pawn. Head straight for the queening square.", 20, 12),
    Endgame("outside", "Outside passed pawn", "King & pawn", "8/5k2/8/p4p2/P4P2/8/4K3/8 w - - 0 1", "white", "win",
            "An outside passed pawn is a decoy: it drags the enemy king away while your king eats the other "
            "pawns. Activate the king first, push the decoy at the right moment.", 50),
    Endgame("break", "Pawn breakthrough", "King & pawn", "8/ppp5/8/PPP5/8/8/8/k6K w - - 0 1", "white", "win",
            "Three against three on the 5th rank: the middle pawn sacrifice (b6!) makes a passed pawn whichever "
            "way Black captures. Count the tempi before you start.", 20),
    Endgame("lucena", "Lucena: build a bridge", "Rook endings", "1K1k4/1P6/8/8/8/8/r7/2R5 w - - 0 1", "white", "win",
            "Check the defending king away from the pawn's file, then bring your rook to the 4th rank. When the "
            "side checks start, your king walks out and the rook blocks a check: the bridge.", 40),
    Endgame("philidor", "Philidor defence", "Rook endings", "3k4/8/8/3PK3/8/8/r7/7R b - - 0 1", "black", "draw",
            "Put your rook on your third rank (here the 6th) so the enemy king can't advance. Once the pawn "
            "steps onto that rank, swing the rook to the far side and check from behind.", 40, 25),
    Endgame("philidor2", "Philidor: keep the 6th", "Rook endings", "3k4/8/r7/3PK3/8/8/8/7R b - - 0 1", "black",
            "draw", "Same defence, rook already on the 6th: wait along the rank, don't let the king in, and switch "
            "to checks from behind when the pawn advances.", 40, 25),
    Endgame("rook-active", "Active rook vs a-pawn", "Rook endings", "8/8/r7/P5k1/8/8/6K1/R7 b - - 0 1", "black",
            "draw", "Rook + a-pawn vs rook is usually a draw if your rook stays active: harass from the side or "
            "behind, never sit passively in front of the pawn.", 40, 25),
    Endgame("r-vs-p", "Rook vs advanced pawn", "Rook endings", "8/8/8/8/8/1k6/1p6/4K2R w - - 0 1", "white", "win",
            "Rook vs pawn: stop the pawn with the rook from behind or along its queening rank, then bring your "
            "king to finish it off before the defender's king can help.", 30),
    Endgame("q-vs-p", "Queen vs pawn on the 7th", "Queen endings", "7Q/8/8/8/2K5/8/1p6/1k6 w - - 0 1", "white",
            "win", "Check or pin so the defending king must step in front of its pawn. Each time it does, you gain "
            "a tempo to bring your king a step closer.", 30),
    Endgame("q-vs-cp", "Queen vs c-pawn", "Queen endings", "7Q/8/8/8/8/8/K1pk4/8 w - - 0 1", "white", "win",
            "Against c- and a-pawns the defender has stalemate tricks; here your king is close enough. Use "
            "checks to force the king in front, then approach.", 30),
    Endgame("wrong-bishop", "Wrong bishop fortress", "Minor pieces", "7k/8/6KP/8/8/3B4/8/8 w - - 0 1", "black",
            "draw", "Rook pawn + a bishop that can't cover the queening square is a draw if your king reaches the "
            "corner. Just stay in the corner: stalemate is a draw.", 40, 25),
]
BY_ID = {e.id: e for e in CURRICULUM}


def own_endgames(con: sqlite3.Connection, limit: int = 40) -> list[Endgame]:
    """Endgame positions from your games where you went wrong: replay them to hold the eval."""
    rows = con.execute(
        """SELECT m.*, g.white, g.black, g.user_color FROM moves m JOIN games g ON g.id = m.game_id
           WHERE m.is_user = 1 AND m.phase = 'endgame' AND m.class IN ('mistake', 'blunder')
           ORDER BY (m.wp_before - m.wp_after) DESC LIMIT ?""", (limit,)).fetchall()
    out = []
    for m in rows:
        opp = m["black"] if m["user_color"] == "white" else m["white"]
        goal = "win" if m["wp_before"] >= 85 else "hold"
        tags = ", ".join(jl(m["motifs"], []))
        out.append(Endgame(
            f"g{m['game_id']}p{m['ply']}", f"vs {opp}: you played {m['san']}", "From your games", m["fen"],
            m["user_color"], goal,
            f"In the game you played {m['san']} here ({tags}); the engine preferred {m['best_san']}. "
            f"You stood at {m['wp_before']:.0f}% win. " + ("Convert it." if goal == "win" else
                                                          "Keep that level for 12 moves."),
            60 if goal == "win" else 12))
    return out


def record(con: sqlite3.Connection, eg_id: str, success: bool) -> None:
    con.execute("INSERT INTO endgame_results (id, success) VALUES (?, ?)", (eg_id, int(success)))
    con.commit()


def results(con: sqlite3.Connection) -> dict[str, tuple[int, int]]:
    rows = con.execute("SELECT id, SUM(success), COUNT(*) FROM endgame_results GROUP BY id").fetchall()
    return {r[0]: (r[1], r[2]) for r in rows}


def validate() -> list[str]:
    errs = []
    for e in CURRICULUM:
        b = chess.Board(e.fen)
        if b.status() != chess.STATUS_VALID:
            errs.append(f"{e.id}: invalid position ({b.status()})")
    return errs
