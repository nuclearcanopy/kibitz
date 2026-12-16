"""Interactive drills with SM-2 spaced repetition."""
from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

import chess

from .board import render
from .db import jl
from .engines import Stockfish

Ask = Callable[[str], str]
Out = Callable[[str], None]


def now() -> datetime:
    return datetime.now(timezone.utc)


def sm2(ease: float, interval: float, reps: int, lapses: int, grade: int) -> tuple[float, float, int, int, datetime]:
    """Returns (ease, interval_days, reps, lapses, due)."""
    if grade < 3:
        reps, lapses, interval = 0, lapses + 1, 10 / 1440  # retry in 10 minutes
    else:
        reps += 1
        interval = 1 if reps == 1 else 3 if reps == 2 else round(interval * ease, 2)
        ease = max(1.3, ease + 0.1 - (5 - grade) * (0.08 + (5 - grade) * 0.02))
    return ease, interval, reps, lapses, now() + timedelta(days=interval)


def due_cards(con: sqlite3.Connection, course_ids: list[int], new_limit: int = 20, review_limit: int = 200):
    marks = ",".join("?" * len(course_ids))
    due = con.execute(
        f"SELECT * FROM cards WHERE course_id IN ({marks}) AND due IS NOT NULL AND due <= ? ORDER BY due LIMIT ?",
        (*course_ids, now().isoformat(), review_limit)).fetchall()
    new = con.execute(
        f"SELECT * FROM cards WHERE course_id IN ({marks}) AND due IS NULL ORDER BY weight DESC, id LIMIT ?",
        (*course_ids, new_limit)).fetchall()
    return list(due) + list(new)


def record(con: sqlite3.Connection, card, grade: int) -> datetime:
    ease, interval, reps, lapses, due = sm2(card["ease"], card["interval"], card["reps"], card["lapses"], grade)
    con.execute("UPDATE cards SET ease=?, interval=?, reps=?, lapses=?, due=? WHERE id=?",
                (ease, interval, reps, lapses, due.isoformat(), card["id"]))
    con.commit()
    return due


def parse_move(board: chess.Board, text: str) -> chess.Move | None:
    text = text.strip()
    for parse in (board.parse_san, board.parse_uci):
        try:
            return parse(text)
        except ValueError:
            continue
    return None


class Judge:
    """Decides whether a move that differs from the stored line is also acceptable."""

    def __init__(self, sf: Stockfish | None, depth: int = 14):
        self.sf, self.depth = sf, depth

    def keeps_mate(self, board: chess.Board, mv: chess.Move) -> bool:
        b = board.copy()
        b.push(mv)
        if b.is_checkmate():
            return True
        if not self.sf:
            return False
        lines = self.sf.analyse(b, depth=self.depth)
        return bool(lines) and lines[0].mate is not None and lines[0].mate < 0

    def close_enough(self, board: chess.Board, mv: chess.Move, tol: float = 2.0) -> bool:
        if not self.sf:
            return False
        before = self.sf.analyse(board, depth=self.depth)
        b = board.copy()
        b.push(mv)
        after = self.sf.analyse(b, depth=self.depth)
        if not before or not after:
            return b.is_checkmate()
        return before[0].wp - (100 - after[0].wp) <= tol

    def reply(self, board: chess.Board) -> chess.Move | None:
        if not self.sf:
            return None
        lines = self.sf.analyse(board, depth=self.depth)
        return lines[0].move if lines else None


def run_card(card, judge: Judge, ask: Ask, out: Out, color: bool | None = None) -> int | None:
    """Plays one card. Returns SM-2 grade, or None if the user quit."""
    board = chess.Board(card["fen"])
    setup = [chess.Move.from_uci(u) for u in jl(card["setup"], [])]
    line = [chess.Move.from_uci(u) for u in jl(card["line"], [])]
    alts = {chess.Move.from_uci(u) for u in jl(card["alts"], [])}
    me = board.turn
    last = setup[-1] if setup else None
    if setup:
        if (b := _rewind(board, setup)) is not None:
            out("Line: " + b.variation_san(setup))
    out("")
    out(card["prompt"])
    hint_used = failed = alt_used = False
    i = 0
    engine_mode = False
    plies_left = len(line) + 6
    while True:
        if i >= len(line) and not engine_mode:
            break
        if board.is_game_over() or plies_left <= 0:
            break
        out(render(board, me, last, color))
        expected = line[i] if i < len(line) and not engine_mode else None
        text = ask(f"{'White' if me else 'Black'} to move (h=hint, s=show, q=quit) > ").strip()
        if text == "q":
            return None
        if text == "h":
            hint_used = True
            if expected:
                p = board.piece_at(expected.from_square)
                out(f"Hint: move your {chess.piece_name(p.piece_type) if p else 'piece'} on {chess.square_name(expected.from_square)}")
            continue
        if text == "s":
            failed = True
            mv = expected or judge.reply(board)
            if mv is None:
                break
            out(f"Solution: {board.san(mv)}")
        else:
            mv = parse_move(board, text)
            if mv is None:
                out("Not a legal move here. Use SAN (Nf3) or UCI (g1f3).")
                continue
            ok = finish = False
            is_opening = "opening" in jl(card["tags"], [])
            if expected is not None and mv == expected:
                ok = True
            elif card["kind"] == "mate":
                ok = judge.keeps_mate(board, mv)
                engine_mode = engine_mode or ok
            elif i == 0 and mv in alts:
                ok = alt_used = finish = True
                if is_opening and expected:
                    out(f"Playable, but your repertoire move is {board.san(expected)}.")
            elif not is_opening and judge.close_enough(board, mv):
                ok = alt_used = finish = True
            if not ok:
                failed = True
                right = expected or judge.reply(board)
                out(f"✗ {board.san(mv)} is not it." + (f" Correct: {board.san(right)}" if right else ""))
                if right is None:
                    break
                mv = right
            else:
                out(f"✓ {board.san(mv)}" + ("  (also good)" if alt_used else ""))
                if finish:
                    board.push(mv)
                    last = mv
                    break
        board.push(mv)
        last = mv
        plies_left -= 1
        i += 1
        if board.is_game_over():
            break
        reply = line[i] if i < len(line) and not engine_mode else (judge.reply(board) if engine_mode else None)
        if reply is None:
            break
        if reply not in board.legal_moves:
            break
        out(f"  ...{board.san(reply)}")
        board.push(reply)
        last = reply
        plies_left -= 1
        i += 1
        if engine_mode and card["kind"] == "mate" and board.is_checkmate():
            break
    out(render(board, me, last, color))
    if board.is_checkmate():
        out("Checkmate.")
    if card["note"]:
        out(card["note"])
    if failed:
        return 1
    if hint_used:
        return 3
    return 4 if alt_used else 5


def _rewind(board: chess.Board, setup: list[chess.Move]) -> chess.Board | None:
    """Board before the setup moves, if they lead to board (otherwise None)."""
    b = chess.Board()
    for mv in setup:
        if mv not in b.legal_moves:
            break
        b.push(mv)
    else:
        if b.board_fen() == board.board_fen():
            return chess.Board()
    # Puzzle setups start from the puzzle FEN, not the initial position.
    return None


def session(con: sqlite3.Connection, course_ids: list[int], judge: Judge, ask: Ask = input, out: Out = print,
            new_limit: int = 20, color: bool | None = None) -> dict:
    cards = due_cards(con, course_ids, new_limit)
    stats = {"done": 0, "correct": 0}
    if not cards:
        out("Nothing due. Come back later or raise --new.")
        return stats
    out(f"{len(cards)} cards ({sum(c['due'] is None for c in cards)} new)")
    for n, card in enumerate(cards, 1):
        out(f"\n── card {n}/{len(cards)} " + "─" * 30)
        grade = run_card(card, judge, ask, out, color)
        if grade is None:
            break
        due = record(con, card, grade)
        stats["done"] += 1
        stats["correct"] += grade >= 3
        out(f"next review: {due.astimezone().strftime('%Y-%m-%d %H:%M')}")
    out(f"\nSession: {stats['correct']}/{stats['done']} correct")
    return stats


def course_stats(con: sqlite3.Connection) -> list[dict]:
    rows = con.execute(
        """SELECT c.id, c.name, c.kind, COUNT(k.id) AS cards,
                  SUM(k.id IS NOT NULL AND k.due IS NULL) AS new,
                  SUM(k.due IS NOT NULL AND k.due <= ?) AS due,
                  SUM(k.reps >= 3) AS learned
           FROM courses c LEFT JOIN cards k ON k.course_id = c.id GROUP BY c.id ORDER BY c.id""",
        (now().isoformat(),)).fetchall()
    return [dict(r) for r in rows]

