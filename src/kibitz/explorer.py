"""Opening tree of *your* games: what you play and what your opponents throw at you."""
from __future__ import annotations

import io
import random
import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass, field

import chess
import chess.pgn

from .report import opening_family, pos_key, user_score


@dataclass
class Node:
    n: int = 0
    mine: Counter = field(default_factory=Counter)    # your moves (uci) from this position
    theirs: Counter = field(default_factory=Counter)  # opponent moves (uci)
    score: float = 0.0                                # your points from games through here


class Explorer:
    def __init__(self, con: sqlite3.Connection, max_ply: int = 30, family: str | None = None,
                 sources: tuple[str, ...] = ("lichess", "chesscom", "pgn")):
        self.max_ply = max_ply
        self.tree: dict[tuple[bool, str], Node] = defaultdict(Node)
        self.games = Counter()  # color -> games
        self.families: Counter = Counter()
        marks = ",".join("?" * len(sources))
        rows = con.execute(f"SELECT pgn, user_color, result, opening FROM games WHERE user_color IS NOT NULL "
                           f"AND source IN ({marks})", sources).fetchall()
        for r in rows:
            fam = opening_family(r["opening"])
            self.families[(r["user_color"], fam)] += 1
            if family and fam != family:
                continue
            game = chess.pgn.read_game(io.StringIO(r["pgn"]))
            if game is None:
                continue
            me = r["user_color"] == "white"
            s = user_score(r["result"], r["user_color"]) or 0.0
            self.games[me] += 1
            b = game.board()
            for ply, mv in enumerate(game.mainline_moves()):
                if ply >= max_ply:
                    break
                node = self.tree[(me, pos_key(b.fen()))]
                node.n += 1
                node.score += s
                (node.mine if b.turn == me else node.theirs)[mv.uci()] += 1
                b.push(mv)

    def node(self, board: chess.Board, me: chess.Color) -> Node | None:
        return self.tree.get((me, pos_key(board.fen())))

    def opponent_move(self, board: chess.Board, me: chess.Color, maia: dict[chess.Move, float] | None = None,
                      alpha: float = 1.5, rng: random.Random | None = None) -> tuple[chess.Move, int, int] | None:
        """Sample a reply: your opponents' real choices, smoothed with Maia's prediction."""
        rng = rng or random
        node = self.node(board, me)
        counts = {chess.Move.from_uci(u): c for u, c in node.theirs.items()} if node else {}
        total = sum(counts.values())
        weights: dict[chess.Move, float] = {m: float(c) for m, c in counts.items()}
        if maia:
            for m, p in list(maia.items())[:6]:
                weights[m] = weights.get(m, 0.0) + alpha * p
        weights = {m: w for m, w in weights.items() if m in board.legal_moves and w > 0}
        if not weights:
            return None
        moves, ws = zip(*weights.items())
        mv = rng.choices(moves, ws)[0]
        return mv, counts.get(mv, 0), total

    def my_history(self, board: chess.Board, me: chess.Color) -> Counter:
        node = self.node(board, me)
        return Counter({chess.Move.from_uci(u): c for u, c in node.mine.items()}) if node else Counter()

    def top_families(self, color: str | None = None, k: int = 12) -> list[tuple[str, str, int]]:
        items = [(c, f, n) for (c, f), n in self.families.items() if color in (None, c)]
        return sorted(items, key=lambda x: -x[2])[:k]
