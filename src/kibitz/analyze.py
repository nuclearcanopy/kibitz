"""Per-move game analysis: Stockfish evals + Maia human-likelihood + motif tags."""
from __future__ import annotations

import io
import json
import math
import sqlite3
from collections.abc import Callable

import chess
import chess.pgn

from .engines import Line, MaiaPool, Stockfish, StockfishPool, terminal_eval, win_pct
from .motifs import phase_of, tag_mistake

# Lichess thresholds, expressed in win% points (lichess uses winning chances in [-1, 1]).
INACCURACY, MISTAKE, BLUNDER = 5.0, 10.0, 15.0
RANK = {"best": 0, "good": 1, "inaccuracy": 2, "mistake": 3, "blunder": 4}


def move_accuracy(drop: float) -> float:
    return max(0.0, min(100.0, 103.1668 * math.exp(-0.04354 * drop) - 3.1669))


def classify(drop: float, is_best: bool) -> str:
    if is_best:
        return "best"
    if drop >= BLUNDER:
        return "blunder"
    if drop >= MISTAKE:
        return "mistake"
    if drop >= INACCURACY:
        return "inaccuracy"
    return "good"


def _base_seconds(tc: str | None) -> float | None:
    try:
        return float(tc.split("+")[0]) if tc and tc not in ("-", "?") else None
    except ValueError:
        return None


def _lines_json(board: chess.Board, lines: list[Line]) -> str:
    return json.dumps([
        {"uci": ln.move.uci(), "san": board.san(ln.move), "cp": ln.cp, "mate": ln.mate,
         "wp": round(ln.wp, 1), "pv": [m.uci() for m in ln.pv[:12]]}
        for ln in lines
    ])


def analyze_game(
    con: sqlite3.Connection,
    game_id: int,
    sf: Stockfish | StockfishPool,
    maia: MaiaPool | None,
    rating: int,
    depth: int,
    progress: Callable[[int, int], None] | None = None,
) -> int:
    row = con.execute("SELECT * FROM games WHERE id = ?", (game_id,)).fetchone()
    game = chess.pgn.read_game(io.StringIO(row["pgn"]))
    if game is None:
        return 0
    user = chess.WHITE if row["user_color"] == "white" else chess.BLACK if row["user_color"] == "black" else None
    elo = row["white_elo"] if user == chess.WHITE else row["black_elo"] if user == chess.BLACK else None
    user_level = MaiaPool.nearest(elo or rating)
    levels = maia.available() if maia else []
    base = _base_seconds(row["time_control"])

    nodes = list(game.mainline())
    board = game.board()
    boards = [board.copy()]
    for node in nodes:
        board.push(node.move)
        boards.append(board.copy())

    jobs = [(b, 3 if b.turn == user else 1) for b in boards]
    if isinstance(sf, StockfishPool):
        evals = sf.analyse_many(jobs, depth, progress)
    else:
        evals = []
        for i, (b, mpv) in enumerate(jobs):
            evals.append(sf.analyse(b, depth=depth, multipv=mpv))
            if progress:
                progress(i + 1, len(jobs))

    con.execute("DELETE FROM moves WHERE game_id = ?", (game_id,))
    for i, node in enumerate(nodes):
        before, after = boards[i], boards[i + 1]
        mover, mv = before.turn, node.move
        lines = evals[i]
        if not lines:
            continue
        best = lines[0]
        cp_b, mate_b, wp_b = best.cp, best.mate, best.wp
        if evals[i + 1]:
            nxt = evals[i + 1][0]
            cp_a = -nxt.cp if nxt.cp is not None else None
            mate_a = -nxt.mate if nxt.mate is not None else None
            wp_a = win_pct(cp_a, mate_a)
            refutation = nxt.pv
        elif after.is_checkmate():
            cp_a, mate_a, wp_a, refutation = None, 0, 100.0, []
        else:
            tc, tm = terminal_eval(after)
            cp_a, mate_a, wp_a, refutation = tc, tm, 50.0, []
        drop = max(0.0, wp_b - wp_a)
        is_best = mv == best.move or (after.is_checkmate())
        cls = classify(drop, is_best)
        missed_short_mate = mate_b is not None and 0 < mate_b <= 5 and not (mate_a is not None and (mate_a > 0 or after.is_checkmate()))
        if missed_short_mate and RANK[cls] < RANK["mistake"]:
            cls = "mistake"

        is_user = mover == user
        phase = phase_of(before, i)
        clock = node.clock()
        low_clock = clock is not None and clock < max(20.0, 0.1 * (base or 0))

        maia_probs, maia_top, motifs = None, None, None
        if is_user and maia and levels:
            probs = {}
            for lv in levels:
                pol = maia.get(lv).policy(before)
                probs[lv] = round(pol.get(mv, 0.0), 5)
                if lv == user_level and pol:
                    maia_top = next(iter(pol)).uci()
            maia_probs = json.dumps(probs)
        if is_user and RANK[cls] >= RANK["mistake"]:
            motifs = json.dumps(tag_mistake(before, mv, lines, refutation, mate_a, wp_b, wp_a, phase, low_clock))

        con.execute(
            """INSERT INTO moves (game_id, ply, fen, san, uci, is_user, phase, cp_before, mate_before,
               cp_after, mate_after, wp_before, wp_after, accuracy, class, best_uci, best_san, lines,
               refutation, maia, maia_top, motifs, clock)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (game_id, i, before.fen(), before.san(mv), mv.uci(), int(is_user), phase, cp_b, mate_b,
             cp_a, mate_a, round(wp_b, 2), round(wp_a, 2), round(move_accuracy(drop), 2), cls,
             best.move.uci(), before.san(best.move), _lines_json(before, lines),
             json.dumps([m.uci() for m in refutation[:12]]), maia_probs, maia_top, motifs, clock),
        )
    con.execute("UPDATE games SET analyzed = 1 WHERE id = ?", (game_id,))
    con.commit()
    return len(nodes)
