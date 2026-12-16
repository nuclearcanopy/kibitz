"""Sparring partners: human-like Maia, rating-limited Stockfish, and a bot that
opens like your real opponents."""
from __future__ import annotations

import random

import chess

from .explorer import Explorer
from .service import Hub


class Bot:
    name = "bot"

    def move(self, board: chess.Board) -> chess.Move | None:
        raise NotImplementedError

    def close(self) -> None:
        pass


class MaiaBot(Bot):
    """Samples Maia's policy (sharpened) so it plays like a human of that rating, with variety."""

    def __init__(self, hub: Hub, level: int, temperature: float = 0.5, rng: random.Random | None = None):
        self.hub, self.level, self.t = hub, level, temperature
        self.rng = rng or random.Random()
        self.name = f"Maia {level}"

    def move(self, board):
        if board.is_game_over():
            return None
        pool = self.hub.maia
        pol = pool.get(self.level).policy(board) if pool else {}
        if not pol:
            lines = self.hub.analyse(board, 10)
            return lines[0].move if lines else next(iter(board.legal_moves))
        moves, ps = zip(*pol.items())
        ws = [p ** (1 / self.t) for p in ps]
        return self.rng.choices(moves, ws)[0]


class StockfishBot(Bot):
    def __init__(self, hub: Hub, elo: int | None, seconds: float = 0.3):
        self.engine = hub.new_bot_engine()
        self.elo = self.engine.limit_strength(elo)
        self.seconds = seconds
        self.name = f"Stockfish {self.elo}" if self.elo else "Stockfish (full)"

    def move(self, board):
        return self.engine.play(board, self.seconds)

    def close(self):
        self.engine.close()


class MirrorBot(Bot):
    """Opens the way your real opponents did, then continues as Maia at your rating."""

    def __init__(self, hub: Hub, explorer: Explorer, me: chess.Color, rng: random.Random | None = None):
        self.hub, self.explorer, self.me = hub, explorer, me
        self.rng = rng or random.Random()
        self.maia = MaiaBot(hub, hub.rating(), rng=self.rng)
        self.name = f"Your opponents (then Maia {self.maia.level})"
        self.last_book: tuple[int, int] | None = None

    def move(self, board):
        node = self.explorer.node(board, self.me)
        if node and node.theirs:
            got = self.explorer.opponent_move(board, self.me, rng=self.rng)
            if got:
                mv, c, total = got
                self.last_book = (c, total)
                return mv
        self.last_book = None
        return self.maia.move(board)


def make_bot(hub: Hub, spec: str, me: chess.Color = chess.WHITE) -> Bot:
    """spec: 'maia:1500' | 'sf:1800' | 'sf:max' | 'mirror'."""
    kind, _, arg = spec.partition(":")
    if kind == "maia":
        return MaiaBot(hub, int(arg))
    if kind == "sf":
        return StockfishBot(hub, None if arg == "max" else int(arg))
    if kind == "mirror":
        return MirrorBot(hub, Explorer(hub.db()), me)
    raise ValueError(spec)
