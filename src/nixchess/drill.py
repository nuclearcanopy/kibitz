"""Card solving as a step-by-step state machine (shared by the TUI and CLI)."""
from __future__ import annotations

from dataclasses import dataclass

import chess

from .db import jl


@dataclass
class Step:
    ok: bool | None          # True accepted, False wrong, None not a move (illegal/hint)
    message: str
    done: bool = False


class CardRun:
    """Solve one card: user moves are checked, opponent replies come from the line
    (or the engine, after an accepted deviation in a mate card)."""

    def __init__(self, card, judge):
        self.card, self.judge = card, judge
        self.board = chess.Board(card["fen"])
        self.me = self.board.turn
        self.setup = [chess.Move.from_uci(u) for u in jl(card["setup"], [])]
        self.line = [chess.Move.from_uci(u) for u in jl(card["line"], [])]
        self.alts = {chess.Move.from_uci(u) for u in jl(card["alts"], [])}
        self.tags = jl(card["tags"], [])
        self.kind = card["kind"]
        self.i = 0
        self.engine_mode = self.done = self.failed = self.hint_used = self.alt_used = False
        self.last: chess.Move | None = self.setup[-1] if self.setup else None
        self.plies_left = len(self.line) + 8
        self.pending_reply = False

    @property
    def opening(self) -> bool:
        return "opening" in self.tags

    def expected(self) -> chess.Move | None:
        return self.line[self.i] if self.i < len(self.line) and not self.engine_mode else None

    def hint(self) -> Step:
        self.hint_used = True
        exp = self.expected() or self.judge.reply(self.board)
        if not exp:
            return Step(None, "No hint available.")
        p = self.board.piece_at(exp.from_square)
        return Step(None, f"Hint: move your {chess.piece_name(p.piece_type) if p else 'piece'} on "
                          f"{chess.square_name(exp.from_square)}")

    def hint_square(self) -> chess.Square | None:
        exp = self.expected()
        return exp.from_square if exp else None

    def give_up(self) -> Step:
        self.failed = True
        mv = self.expected() or self.judge.reply(self.board)
        if mv is None:
            return self._finish("")
        san = self.board.san(mv)
        self._push(mv)
        return Step(False, f"Solution: {san}", self.done)

    def user_move(self, mv: chess.Move) -> Step:
        if self.done or mv not in self.board.legal_moves:
            return Step(None, "Not a legal move here.")
        exp = self.expected()
        san = self.board.san(mv)
        ok = finish = False
        if exp is not None and mv == exp:
            ok = True
        elif self.kind == "mate":
            ok = self.judge.keeps_mate(self.board, mv)
            self.engine_mode = self.engine_mode or ok
        elif self.i == 0 and mv in self.alts:
            ok = self.alt_used = finish = True
        elif not self.opening and self.judge.close_enough(self.board, mv):
            ok = self.alt_used = finish = True
        if not ok:
            self.failed = True
            right = exp or self.judge.reply(self.board)
            msg = f"✗ {san} is not it." + (f" Correct: {self.board.san(right)}" if right else "")
            if right is None:
                return self._finish(msg)
            self._push(right)
            return Step(False, msg, self.done)
        msg = f"✓ {san}" + ("  (also good)" if self.alt_used else "")
        if self.alt_used and self.opening and exp:
            msg = f"✓ {san} is playable, but your repertoire move is {self.board.san(exp)}"
        self._push(mv)
        if finish:
            return self._finish(msg)
        return Step(True, msg, self.done)

    def _push(self, mv: chess.Move) -> None:
        self.board.push(mv)
        self.last = mv
        self.i += 1
        self.plies_left -= 1
        if self.board.is_game_over() or self.plies_left <= 0:
            self.done = True
            return
        more = self.i < len(self.line) or (self.engine_mode and not self.board.is_checkmate())
        if not more:
            self.done = True
        else:
            self.pending_reply = True

    def reply(self) -> chess.Move | None:
        """Play the opponent's answer (call when pending_reply)."""
        self.pending_reply = False
        mv = self.line[self.i] if self.i < len(self.line) and not self.engine_mode else \
            (self.judge.reply(self.board) if self.engine_mode else None)
        if mv is None or mv not in self.board.legal_moves:
            self.done = True
            return None
        self.board.push(mv)
        self.last = mv
        self.i += 1
        self.plies_left -= 1
        if self.board.is_game_over() or self.plies_left <= 0 or (self.i >= len(self.line) and not self.engine_mode):
            self.done = True
        return mv

    def _finish(self, msg: str) -> Step:
        self.done = True
        return Step(not self.failed, msg, True)

    def grade(self) -> int:
        if self.failed:
            return 1
        if self.hint_used:
            return 3
        return 4 if self.alt_used else 5

    def setup_text(self) -> str:
        b = chess.Board()
        for mv in self.setup:
            if mv not in b.legal_moves:
                return ""
            b.push(mv)
        if b.board_fen() != chess.Board(self.card["fen"]).board_fen():
            return ""
        return chess.Board().variation_san(self.setup)


class Judge:
    """Decides whether a move that differs from the stored line is also acceptable."""

    def __init__(self, analyse=None, depth: int = 14):
        # analyse(board, depth, multipv) -> list[Line]; None disables engine checks
        self.analyse, self.depth = analyse, depth

    def _lines(self, b):
        return self.analyse(b, self.depth, 1) if self.analyse else []

    def keeps_mate(self, board: chess.Board, mv: chess.Move) -> bool:
        b = board.copy()
        b.push(mv)
        if b.is_checkmate():
            return True
        lines = self._lines(b)
        return bool(lines) and lines[0].mate is not None and lines[0].mate < 0

    def close_enough(self, board: chess.Board, mv: chess.Move, tol: float = 2.0) -> bool:
        if not self.analyse:
            return False
        before = self._lines(board)
        b = board.copy()
        b.push(mv)
        if b.is_checkmate():
            return True
        after = self._lines(b)
        if not before or not after:
            return False
        return before[0].wp - (100 - after[0].wp) <= tol

    def reply(self, board: chess.Board) -> chess.Move | None:
        lines = self._lines(board)
        return lines[0].move if lines else None
