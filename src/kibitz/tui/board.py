"""Clickable chess board widget. Scales its squares to the space it gets."""
from __future__ import annotations

import chess
from rich.style import Style
from rich.text import Text
from textual import events
from textual.message import Message
from textual.widget import Widget

GLYPH = {chess.KING: "♚", chess.QUEEN: "♛", chess.ROOK: "♜", chess.BISHOP: "♝", chess.KNIGHT: "♞", chess.PAWN: "♟"}
LIGHT, DARK = "#d8b98c", "#a77b55"
LAST_L, LAST_D = "#cdd26a", "#aaa23a"
SEL = "#6f9fd8"
HINT = "#7fbf7f"
CHECK = "#e05a5a"
WHITE_PIECE, BLACK_PIECE = "#ffffff", "#101010"
SIZES = ((7, 3), (5, 2), (3, 1))
GUTTER = 3  # rank labels


class BoardWidget(Widget, can_focus=False):
    DEFAULT_CSS = """
    BoardWidget { width: 1fr; height: 1fr; min-width: 27; min-height: 9; }
    """

    class Moved(Message):
        def __init__(self, move: chess.Move) -> None:
            self.move = move
            super().__init__()

    def __init__(self, **kw) -> None:
        super().__init__(**kw)
        self.board = chess.Board()
        self.orientation = chess.WHITE
        self.selected: chess.Square | None = None
        self.marks: set[chess.Square] = set()
        self.interactive = True

    def show(self, board: chess.Board, orientation: chess.Color, marks: set[chess.Square] | None = None,
             interactive: bool = True) -> None:
        self.board = board.copy()
        self.orientation = orientation
        self.marks = marks or set()
        self.interactive = interactive
        if self.selected is not None:
            p = self.board.piece_at(self.selected)
            if not p or p.color != self.board.turn:
                self.selected = None
        self.refresh()

    def cell(self) -> tuple[int, int]:
        w, h = self.size.width - GUTTER, self.size.height - 1
        for cw, ch in SIZES:
            if cw * 8 <= w and ch * 8 <= h:
                return cw, ch
        return SIZES[-1]

    def _order(self):
        ranks = list(range(7, -1, -1)) if self.orientation == chess.WHITE else list(range(8))
        files = list(range(8)) if self.orientation == chess.WHITE else list(range(7, -1, -1))
        return ranks, files

    def render(self) -> Text:
        cw, ch = self.cell()
        ranks, files = self._order()
        b = self.board
        last = b.move_stack[-1] if b.move_stack else None
        lastsq = {last.from_square, last.to_square} if last else set()
        targets = {m.to_square for m in b.legal_moves if m.from_square == self.selected} if self.selected is not None else set()
        check = b.king(b.turn) if b.is_check() else None
        out = Text()
        for r in ranks:
            for sub in range(ch):
                mid = sub == ch // 2
                out.append(f"{r + 1:>2} " if mid else " " * GUTTER, Style(dim=True))
                for f in files:
                    sq = chess.square(f, r)
                    light = (f + r) % 2 == 1
                    bg = LIGHT if light else DARK
                    if sq in lastsq:
                        bg = LAST_L if light else LAST_D
                    if sq in self.marks:
                        bg = HINT
                    if sq == check:
                        bg = CHECK
                    if sq == self.selected:
                        bg = SEL
                    p = b.piece_at(sq)
                    if mid and p:
                        fg = WHITE_PIECE if p.color == chess.WHITE else BLACK_PIECE
                        content = GLYPH[p.piece_type].center(cw)
                        out.append(content, Style(color=fg, bgcolor=bg, bold=True))
                    elif mid and sq in targets:
                        out.append("•".center(cw), Style(color=SEL, bgcolor=bg, bold=True))
                    else:
                        out.append(" " * cw, Style(bgcolor=bg))
                out.append("\n")
        out.append(" " * GUTTER)
        for f in files:
            out.append("abcdefgh"[f].center(cw), Style(dim=True))
        return out

    def square_at(self, x: int, y: int) -> chess.Square | None:
        cw, ch = self.cell()
        col, row = (x - GUTTER) // cw, y // ch
        if x < GUTTER or not (0 <= col < 8 and 0 <= row < 8):
            return None
        ranks, files = self._order()
        return chess.square(files[col], ranks[row])

    def on_click(self, event: events.Click) -> None:
        off = event.get_content_offset(self)
        if off is None or not self.interactive:
            return
        sq = self.square_at(off.x, off.y)
        if sq is None:
            self.selected = None
            self.refresh()
            return
        self.click_square(sq)

    def click_square(self, sq: chess.Square) -> None:
        b = self.board
        if self.selected is not None and sq != self.selected:
            cands = [m for m in b.legal_moves if m.from_square == self.selected and m.to_square == sq]
            if cands:
                mv = next((m for m in cands if m.promotion in (None, chess.QUEEN)), cands[0])
                self.selected = None
                self.refresh()
                self.post_message(self.Moved(mv))
                return
        p = b.piece_at(sq)
        self.selected = sq if p and p.color == b.turn and sq != self.selected else None
        self.refresh()
