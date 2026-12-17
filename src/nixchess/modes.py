"""Interactive training modes, UI-agnostic. Engine-bound methods block; the TUI
calls them from worker threads."""
from __future__ import annotations

import json
import random
import uuid
from dataclasses import dataclass
from datetime import datetime

import chess
import chess.pgn

from . import courses, puzzles
from .analyze import analyze_game
from .bots import Bot, MirrorBot
from .drill import CardRun, Judge
from .endgames import Endgame, record as record_endgame
from .explorer import Explorer
from .report import _moveno
from .service import Hub
from .train import record as record_card


@dataclass
class Note:
    text: str
    kind: str = "info"   # good | bad | warn | info | lesson


class Mode:
    title = ""
    keys: dict[str, str] = {}   # extra key -> label shown in the sidebar

    def __init__(self, hub: Hub, user: chess.Color, board: chess.Board | None = None):
        self.hub, self.user = hub, user
        self.board = board or chess.Board()
        self.start = self.board.copy(stack=False)
        self.finished = False
        self.marks: set[chess.Square] = set()

    @property
    def last(self) -> chess.Move | None:
        return self.board.move_stack[-1] if self.board.move_stack else None

    def intro(self) -> list[Note]:
        return []

    def user_turn(self) -> bool:
        return not self.finished and self.board.turn == self.user

    def opponent_pending(self) -> bool:
        return not self.finished and self.board.turn != self.user

    def play_user(self, mv: chess.Move) -> list[Note]:
        raise NotImplementedError

    def play_opponent(self) -> list[Note]:
        return []

    def hint(self) -> list[Note]:
        lines = self.hub.analyse(self.board, 16)
        if not lines:
            return [Note("No hint here.")]
        self.marks = {lines[0].move.from_square, lines[0].move.to_square}
        return [Note(f"Hint: {self.board.san(lines[0].move)}", "warn")]

    def undo(self) -> list[Note]:
        popped = 0
        while self.board.move_stack and (popped == 0 or self.board.turn != self.user) and \
                len(self.board.move_stack) > len(self.start.move_stack):
            self.board.pop()
            popped += 1
        self.finished = False
        return [Note("Took back." if popped else "Nothing to take back.")]

    def status(self) -> str:
        return ""

    def next(self) -> list[Note] | None:
        """Advance to the next item (drills); None if not supported."""
        return None

    def san_moves(self) -> str:
        b = self.start.copy()
        return b.variation_san(self.board.move_stack[len(self.start.move_stack):]) if self.board.move_stack else ""

    def close(self) -> None:
        pass


# ── playing a bot ────────────────────────────────────────────────────────

@dataclass
class Goal:
    kind: str            # win | draw | hold
    max_moves: int = 60
    hold_moves: int = 0
    start_wp: float = 50.0
    eg_id: str | None = None


class BotGame(Mode):
    keys = {"r": "resign", "v": "review", "n": "restart"}

    def __init__(self, hub: Hub, bot: Bot, user: chess.Color, board: chess.Board | None = None,
                 goal: Goal | None = None, title: str | None = None, lesson: str = ""):
        super().__init__(hub, user, board)
        self.bot, self.goal, self.lesson = bot, goal, lesson
        self.title = title or f"You ({'White' if user else 'Black'}) vs {bot.name}"
        self.user_moves = 0
        self.result = ""
        self.game_id: int | None = None
        self.success: bool | None = None

    def intro(self):
        notes = [Note(self.title, "info")]
        if self.lesson:
            notes.append(Note(self.lesson, "lesson"))
        if self.goal:
            g = self.goal
            what = {"win": "Win it (checkmate)", "draw": "Hold the draw", "hold": "Keep your advantage"}[g.kind]
            extra = f", or survive {g.hold_moves} moves" if g.hold_moves else ""
            notes.append(Note(f"Goal: {what} within {g.max_moves} moves{extra}.", "warn"))
        return notes

    def play_user(self, mv):
        if mv not in self.board.legal_moves:
            return [Note("Illegal move.", "bad")]
        self.marks = set()
        self.board.push(mv)
        self.user_moves += 1
        return self._after()

    def play_opponent(self):
        mv = self.bot.move(self.board)
        if mv is None:
            return self._after()
        san = self.board.san(mv)
        self.board.push(mv)
        notes = []
        if isinstance(self.bot, MirrorBot) and self.bot.last_book:
            c, t = self.bot.last_book
            notes.append(Note(f"{san}: your opponents played this in {c}/{t} games", "info"))
        return notes + self._after()

    def _after(self) -> list[Note]:
        notes: list[Note] = []
        b = self.board
        if self.goal:
            notes += self._check_goal()
        if not self.finished and b.is_game_over(claim_draw=True):
            self._end(self._result_text())
            notes.append(Note(self.result, "warn"))
        return notes

    def _result_text(self) -> str:
        b = self.board
        if b.is_checkmate():
            return "Checkmate, you win!" if b.turn != self.user else "Checkmate, you lose."
        o = b.outcome(claim_draw=True)
        return f"Draw ({o.termination.name.lower().replace('_', ' ')})." if o else "Game over."

    def _check_goal(self) -> list[Note]:
        g, b = self.goal, self.board
        if b.is_checkmate():
            return self._goal_done(b.turn != self.user, self._result_text())
        if b.is_game_over(claim_draw=True):
            ok = g.kind == "draw" or (g.kind == "hold" and g.start_wp < 60)
            return self._goal_done(ok, self._result_text())
        if b.turn != self.user:   # judge right after your move
            wp = self.hub.user_wp(b, self.user, 14)
            # Shallow evals underrate slow wins (B+N mate reads ~+3), so judge against the start.
            if g.kind == "win" and wp < min(50.0, g.start_wp - 25):
                return self._goal_done(False, f"The win is gone (engine: {wp:.0f}% for you).")
            if g.kind == "draw" and wp < 10:
                return self._goal_done(False, f"That loses (engine: {wp:.0f}% for you).")
            if g.kind == "hold" and wp < g.start_wp - 20:
                return self._goal_done(False, f"You dropped from {g.start_wp:.0f}% to {wp:.0f}%.")
            if g.kind == "draw" and g.hold_moves and self.user_moves >= g.hold_moves:
                return self._goal_done(True, f"Held for {self.user_moves} moves.")
            if self.user_moves >= g.max_moves:
                if g.kind == "hold":
                    return self._goal_done(wp >= g.start_wp - 10, f"After {self.user_moves} moves: {wp:.0f}% "
                                                                  f"(started at {g.start_wp:.0f}%).")
                return self._goal_done(g.kind == "draw", f"Move limit reached ({g.max_moves}).")
        return []

    def _goal_done(self, ok: bool, why: str) -> list[Note]:
        self.success = ok
        self._end(why)
        if self.goal and self.goal.eg_id:
            record_endgame(self.hub.db(), self.goal.eg_id, ok)
        return [Note(("✓ Goal reached. " if ok else "✗ Goal failed. ") + why, "good" if ok else "bad"),
                Note("u = take back and retry, n = restart, esc = back", "info")]

    def _end(self, text: str) -> None:
        self.finished = True
        self.result = text
        if not self.goal:
            self._save()

    def resign(self) -> list[Note]:
        if self.finished:
            return []
        self._end("You resigned.")
        return [Note("You resigned.", "warn")]

    def next(self):
        self.board = self.start.copy()
        self.finished, self.user_moves, self.success, self.game_id = False, 0, None, None
        return [Note("Restarted.", "info")] + self.intro()

    def _save(self) -> None:
        g = chess.pgn.Game()
        g.setup(self.start)
        node = g
        for mv in self.board.move_stack[len(self.start.move_stack):]:
            node = node.add_variation(mv)
        you, them = "You", self.bot.name
        g.headers.update({"Event": "nixchess bot game", "White": you if self.user else them,
                          "Black": them if self.user else you, "Date": datetime.now().strftime("%Y.%m.%d")})
        o = self.board.outcome(claim_draw=True)
        if o:
            res = o.result()
        elif self.result == "You resigned.":
            res = "0-1" if self.user else "1-0"
        else:
            res = "*"
        g.headers["Result"] = res
        con = self.hub.db()
        cur = con.execute(
            """INSERT INTO games (source, ext_id, pgn, white, black, user_color, result, date, time_control)
               VALUES ('bot', ?, ?, ?, ?, ?, ?, ?, '-')""",
            (f"bot:{uuid.uuid4()}", str(g), g.headers["White"], g.headers["Black"],
             "white" if self.user else "black", res, datetime.now().strftime("%Y.%m.%d")))
        con.commit()
        self.game_id = cur.lastrowid

    def review(self) -> list[Note]:
        if self.game_id is None:
            return [Note("Finish the game first.", "warn")]
        con = self.hub.db()
        analyze_game(con, self.game_id, self.hub.sf, None, self.hub.rating(), 14)
        rows = con.execute("SELECT * FROM moves WHERE game_id=? AND is_user=1 AND class IN "
                           "('inaccuracy','mistake','blunder') ORDER BY ply", (self.game_id,)).fetchall()
        acc = con.execute("SELECT AVG(accuracy) FROM moves WHERE game_id=? AND is_user=1",
                          (self.game_id,)).fetchone()[0] or 0
        notes = [Note(f"Review: accuracy {acc:.0f}%, {len(rows)} inaccuracies/mistakes/blunders", "info")]
        mark = {"inaccuracy": "?!", "mistake": "?", "blunder": "??"}
        for m in rows:
            notes.append(Note(f"{_moveno(m['ply'])}{m['san']}{mark[m['class']]}  best {m['best_san']}  "
                              f"(-{m['wp_before'] - m['wp_after']:.0f}%)", "bad" if m["class"] == "blunder" else "warn"))
        notes.append(Note("These positions now appear in Situations > My mistakes.", "info"))
        return notes

    def close(self):
        self.bot.close()


# ── openings from your own games ─────────────────────────────────────────

class OpeningPractice(Mode):
    keys = {"p": "play on vs bot", "n": "new line"}

    def __init__(self, hub: Hub, explorer: Explorer, user: chess.Color, my_moves: int = 10, strict: bool = True,
                 label: str = "", rng: random.Random | None = None):
        super().__init__(hub, user)
        self.explorer, self.my_moves, self.strict = explorer, my_moves, strict
        self.rng = rng or random.Random()
        self.level = hub.rating()
        self.title = f"Openings you face{f': {label}' if label else ''} ({'White' if user else 'Black'})"
        self.done_moves = self.corrections = 0
        self.lines = 0
        self.cid = courses.course_id(hub.db(), "Opening practice", "repeat")
        hub.db().commit()

    def intro(self):
        g = self.explorer.games[self.user]
        return [Note(self.title, "info"),
                Note(f"Built from {g} of your games. Your opponents play what they really played against you "
                     f"(smoothed with Maia {self.level}); Stockfish judges your moves. Bad moves must be retried.",
                     "lesson")]

    def play_opponent(self):
        pool = self.hub.maia
        pol = pool.get(self.level).policy(self.board) if pool else None
        got = self.explorer.opponent_move(self.board, self.user, pol, rng=self.rng)
        if got is None:
            return self._finish("End of the line.")
        mv, c, total = got
        san = self.board.san(mv)
        self.board.push(mv)
        if total:
            return [Note(f"{san}: your opponents played this in {c}/{total} games", "info")]
        return [Note(f"{san} (beyond your games: Maia {MaiaLevel(self.level)} prediction)", "info")]

    def play_user(self, mv):
        if mv not in self.board.legal_moves:
            return [Note("Illegal move.", "bad")]
        self.marks = set()
        drop, best, lines = self.hub.judge(self.board, mv, 16)
        san = self.board.san(mv)
        hist = self.explorer.my_history(self.board, self.user)
        notes: list[Note] = []
        best_san = self.board.san(best.move) if best else "?"
        if self.strict and drop >= 8 and best:
            self.corrections += 1
            alts = [ln.move.uci() for ln in lines[1:] if best.wp - ln.wp <= 2]
            courses.add_card(self.hub.db(), self.cid, f"op:{self.board.fen().rsplit(' ', 2)[0]}", self.board.fen(),
                             [best.move.uci()], "move", f"Opening practice: you tried {san} here", alts=alts,
                             setup=[m.uci() for m in self.board.move_stack], tags=["opening_practice"],
                             weight=drop, note=f"{san} lost {drop:.0f}% win; {best_san} keeps the balance.")
            self.hub.db().commit()
            return [Note(f"✗ {san} loses {drop:.0f}% (engine prefers {best_san}). Try again (? = hint).", "bad")]
        self.board.push(mv)
        self.done_moves += 1
        if drop < 2:
            notes.append(Note(f"✓ {san}", "good"))
        elif drop < 8:
            notes.append(Note(f"?! {san} is a little loose (-{drop:.0f}%), {best_san} was better", "warn"))
        else:
            notes.append(Note(f"✗ {san} (-{drop:.0f}%), best was {best_san}", "bad"))
        total = sum(hist.values())
        if total:
            usual, n = hist.most_common(1)[0]
            if usual == mv:
                notes.append(Note(f"   that's what you usually play ({n}/{total})", "info"))
            else:
                notes.append(Note(f"   in your games you usually played {self._san_before(usual)} here ({n}/{total})",
                                  "info"))
        if self.done_moves >= self.my_moves:
            notes += self._finish("Line complete.")
        return notes

    def _san_before(self, mv: chess.Move) -> str:
        b = self.board.copy()
        b.pop()
        return b.san(mv) if mv in b.legal_moves else mv.uci()

    def _finish(self, why: str) -> list[Note]:
        self.finished = True
        self.lines += 1
        return [Note(f"{why} {self.done_moves} moves, {self.corrections} corrections. "
                     "p = play on vs Maia from here, n = another line.", "warn")]

    def next(self):
        self.board = chess.Board()
        self.start = self.board.copy()
        self.finished = False
        self.done_moves = self.corrections = 0
        return [Note("New line.", "info")]

    def play_on(self) -> BotGame:
        from .bots import MaiaBot
        return BotGame(self.hub, MaiaBot(self.hub, self.level), self.user, self.board.copy(),
                       title=f"Play on vs Maia {self.level}")

    def status(self):
        return f"your moves {self.done_moves}/{self.my_moves}   corrections {self.corrections}   lines {self.lines}"


def MaiaLevel(r: int) -> int:
    from .engines import MaiaPool
    return MaiaPool.nearest(r)


# ── cards & puzzles ──────────────────────────────────────────────────────

class CardDrill(Mode):
    keys = {"n": "next card", "s": "show solution", "p": "play it out"}

    def __init__(self, hub: Hub, cards: list, title: str = "Drill"):
        self.cards = list(cards)
        self.idx = -1
        self.run: CardRun | None = None
        self.title = title
        self.judge = Judge(lambda b, d, m: hub.analyse(b, d, m), 14)
        self.stats = {"done": 0, "correct": 0}
        super().__init__(hub, chess.WHITE)
        self._load_next()

    def _load_next(self) -> bool:
        self.idx += 1
        if self.idx >= len(self.cards):
            self.run = None
            self.finished = True
            return False
        self.run = CardRun(self.cards[self.idx], self.judge)
        self.board = self.run.board
        self.start = self.board.copy(stack=False)
        self.user = self.run.me
        self.finished = False
        return True

    def intro(self):
        if not self.run:
            return [Note("Nothing to drill here right now.", "warn")]
        notes = [Note(f"[{self.idx + 1}/{len(self.cards)}] {self.run.card['prompt']}", "info")]
        if t := self.run.setup_text():
            notes.append(Note(f"Line: {t}", "info"))
        return notes

    def user_turn(self):
        return bool(self.run) and not self.run.done and not self.run.pending_reply

    def opponent_pending(self):
        return bool(self.run) and self.run.pending_reply

    def play_user(self, mv):
        self.marks = set()
        step = self.run.user_move(mv)
        notes = [Note(step.message, "good" if step.ok else "bad" if step.ok is False else "warn")]
        return notes + self._maybe_done()

    def play_opponent(self):
        before = self.board.copy()
        mv = self.run.reply()
        notes = [Note(f"  ...{before.san(mv)}", "info")] if mv else []
        return notes + self._maybe_done()

    def hint(self):
        if not self.run or self.run.done:
            return []
        step = self.run.hint()
        sq = self.run.hint_square()
        self.marks = {sq} if sq is not None else set()
        return [Note(step.message, "warn")]

    def show(self):
        if not self.run or self.run.done:
            return []
        notes: list[Note] = []
        while not self.run.done:   # reveal the whole line
            step = self.run.give_up()
            notes.append(Note(step.message, "bad"))
            if self.run.pending_reply:
                notes += self.play_opponent()
        return notes + self._maybe_done()

    def _maybe_done(self) -> list[Note]:
        if not self.run.done or self.finished:
            return []
        self.finished = True
        grade = self.run.grade()
        self.stats["done"] += 1
        self.stats["correct"] += grade >= 3
        notes = self.on_done(grade)
        if self.run.card["note"]:
            notes.append(Note(self.run.card["note"], "lesson"))
        notes.append(Note("n = next", "info"))
        return notes

    def on_done(self, grade: int) -> list[Note]:
        card = self.run.card
        if card["id"] is not None:
            due = record_card(self.hub.db(), card, grade)
            return [Note(("Solved" if grade >= 3 else "Missed") + f", next review {due.astimezone():%d %b %H:%M}",
                         "good" if grade >= 3 else "bad")]
        return []

    def undo(self):
        return [Note("No takebacks in drills: s shows the solution.", "warn")]

    def next(self):
        if not self._load_next():
            return [Note(f"Done: {self.stats['correct']}/{self.stats['done']} correct.", "warn")]
        return self.intro()

    def status(self):
        return f"card {self.idx + 1}/{len(self.cards)}   correct {self.stats['correct']}/{self.stats['done']}"

    def play_on(self) -> BotGame | None:
        if not self.run:
            return None
        from .bots import StockfishBot
        start = chess.Board(self.run.card["fen"])
        wp = self.hub.user_wp(start, start.turn, 14)
        return BotGame(self.hub, StockfishBot(self.hub, None), start.turn, start,
                       goal=Goal("hold", 12, start_wp=wp), title="Play it out vs Stockfish")


class PuzzleDrill(CardDrill):
    keys = {"n": "next puzzle", "s": "show solution"}

    def __init__(self, hub: Hub, themes: list[str] | None = None, title: str = "Puzzles"):
        self.themes = themes or None
        self.row = None
        self.rating = puzzles.rating(hub.db(), hub.rating())
        self.cid = courses.course_id(hub.db(), "Puzzle mistakes", "motif")
        hub.db().commit()
        super().__init__(hub, [], title)

    def _load_next(self) -> bool:
        row = puzzles.pick(self.hub.db(), self.rating, self.themes)
        if row is None:
            self.run, self.finished = None, True
            return False
        self.row = row
        self.cards = [puzzles.as_card(row)]
        self.idx = -1
        return super()._load_next()

    def intro(self):
        if not self.run:
            return [Note("No puzzles found. Import the lichess puzzle DB first.", "warn")]
        return [Note(f"Puzzle {self.row['id']}  rated {self.row['rating']}  (you: {self.rating:.0f})", "info"),
                Note(f"{'White' if self.user else 'Black'} to move. Find the best move.", "info")]

    def on_done(self, grade):
        ok = grade >= 3 and not self.run.failed
        old = self.rating
        self.rating = puzzles.update(self.hub.db(), self.row["id"], self.row["rating"], ok, self.hub.rating())
        notes = [Note(f"{'Solved' if ok else 'Failed'}  rating {old:.0f} → {self.rating:.0f}",
                      "good" if ok else "bad"),
                 Note("Themes: " + self.row["themes"], "info")]
        notes += [Note(t, "lesson") for t in puzzles.lesson_for(self.row["themes"])[:3]]
        if not ok:
            c = self.run.card
            courses.add_card(self.hub.db(), self.cid, f"lp{self.row['id']}", c["fen"], json.loads(c["line"]),
                             c["kind"], c["prompt"], setup=json.loads(c["setup"]), tags=self.row["themes"].split(),
                             note=c["note"], weight=2)
            self.hub.db().commit()
            notes.append(Note("Added to your 'Puzzle mistakes' review deck.", "info"))
        return notes

    def status(self):
        return f"puzzle rating {self.rating:.0f}   solved {self.stats['correct']}/{self.stats['done']}"

    def play_on(self):
        return None


def endgame_attempt(hub: Hub, eg: Endgame) -> BotGame:
    from .bots import StockfishBot
    board = chess.Board(eg.fen)
    user = chess.WHITE if eg.side == "white" else chess.BLACK
    start_wp = hub.user_wp(board, user, 14)
    return BotGame(hub, StockfishBot(hub, None, 0.4), user, board,
                   goal=Goal(eg.goal, eg.max_moves, eg.hold_moves, start_wp, eg.id),
                   title=f"{eg.category}: {eg.name}", lesson=eg.lesson)


def convert_positions(hub: Hub, limit: int = 30) -> list[Endgame]:
    rows = hub.db().execute(
        """SELECT m.*, g.white, g.black, g.user_color FROM moves m JOIN games g ON g.id = m.game_id
           WHERE m.is_user = 1 AND m.wp_before >= 80 AND m.class IN ('mistake','blunder') AND g.source != 'bot'
           ORDER BY m.wp_before - m.wp_after DESC LIMIT ?""", (limit,)).fetchall()
    out = []
    for m in rows:
        opp = m["black"] if m["user_color"] == "white" else m["white"]
        out.append(Endgame(f"cv{m['game_id']}p{m['ply']}", f"vs {opp}, {_moveno(m['ply'])} (you played {m['san']})",
                           "Convert", m["fen"], m["user_color"], "win",
                           f"You were winning ({m['wp_before']:.0f}%) and played {m['san']}; "
                           f"{m['best_san']} kept it. Convert against full Stockfish.", 60))
    return out

