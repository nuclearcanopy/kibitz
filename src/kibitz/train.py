"""Interactive drills with SM-2 spaced repetition."""
from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

import chess

from .board import render
from .db import jl
from .drill import CardRun, Judge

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


def run_card(card, judge: Judge, ask: Ask, out: Out, color: bool | None = None) -> int | None:
    """Plays one card in the terminal. Returns SM-2 grade, or None if the user quit."""
    run = CardRun(card, judge)
    if text := run.setup_text():
        out("Line: " + text)
    out("")
    out(card["prompt"])
    while not run.done:
        out(render(run.board, run.me, run.last, color))
        cmd = ask(f"{'White' if run.me else 'Black'} to move (h=hint, s=show, q=quit) > ").strip()
        if cmd == "q":
            return None
        if cmd == "h":
            out(run.hint().message)
            continue
        if cmd == "s":
            step = run.give_up()
        else:
            mv = parse_move(run.board, cmd)
            if mv is None:
                out("Not a legal move here. Use SAN (Nf3) or UCI (g1f3).")
                continue
            step = run.user_move(mv)
        out(step.message)
        if run.pending_reply:
            before = run.board.copy()
            if (r := run.reply()) is not None:
                out(f"  ...{before.san(r)}")
    out(render(run.board, run.me, run.last, color))
    if run.board.is_checkmate():
        out("Checkmate.")
    if card["note"]:
        out(card["note"])
    return run.grade()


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

