"""Terminal board rendering (truecolor, falls back to ASCII with NO_COLOR)."""
from __future__ import annotations

import os

import chess

GLYPH = {chess.KING: "♚", chess.QUEEN: "♛", chess.ROOK: "♜", chess.BISHOP: "♝", chess.KNIGHT: "♞", chess.PAWN: "♟"}
LIGHT, DARK = (240, 217, 181), (181, 136, 99)
HL_LIGHT, HL_DARK = (205, 210, 106), (170, 162, 58)


def _bg(rgb):
    return f"\x1b[48;2;{rgb[0]};{rgb[1]};{rgb[2]}m"


def _fg(rgb):
    return f"\x1b[38;2;{rgb[0]};{rgb[1]};{rgb[2]}m"


def render(board: chess.Board, orientation: chess.Color = chess.WHITE, last: chess.Move | None = None,
           color: bool | None = None) -> str:
    if color is None:
        color = not os.environ.get("NO_COLOR")
    ranks = range(7, -1, -1) if orientation == chess.WHITE else range(8)
    files = range(8) if orientation == chess.WHITE else range(7, -1, -1)
    hl = {last.from_square, last.to_square} if last else set()
    rows = []
    for r in ranks:
        cells = [f"{r + 1} "]
        for f in files:
            sq = chess.square(f, r)
            p = board.piece_at(sq)
            if not color:
                ch = p.symbol() if p else ("." if (f + r) % 2 else ":")
                cells.append(f" {ch}")
                continue
            light = (f + r) % 2 == 1
            bg = (HL_LIGHT if light else HL_DARK) if sq in hl else (LIGHT if light else DARK)
            if p:
                fg = (255, 255, 255) if p.color == chess.WHITE else (0, 0, 0)
                cells.append(f"{_bg(bg)}{_fg(fg)} {GLYPH[p.piece_type]} ")
            else:
                cells.append(f"{_bg(bg)}   ")
        rows.append("".join(cells) + ("\x1b[0m" if color else ""))
    names = "abcdefgh" if orientation == chess.WHITE else "hgfedcba"
    rows.append("   " + ("  ".join(names) if color else " ".join(names)))
    return "\n".join(rows)
