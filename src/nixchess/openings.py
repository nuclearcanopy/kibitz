"""Repertoire builder: Stockfish picks your moves, Maia predicts what opponents
at your level actually play. No opening book or network needed."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

import chess
import chess.pgn

from .engines import Line, Maia, Stockfish

# name -> (color you play, SAN moves that define the line)
PRESETS: dict[str, tuple[str, str]] = {
    "halasz": ("white", "e4 e5 d4 exd4 f4"),
    "danish": ("white", "e4 e5 d4 exd4 c3"),
    "kings-gambit": ("white", "e4 e5 f4"),
    "vienna-gambit": ("white", "e4 e5 Nc3 Nf6 f4"),
    "evans": ("white", "e4 e5 Nf3 Nc6 Bc4 Bc5 b4"),
    "jerome": ("white", "e4 e5 Nf3 Nc6 Bc4 Bc5 Bxf7+"),
    "fried-liver": ("white", "e4 e5 Nf3 Nc6 Bc4 Nf6 Ng5 d5 exd5 Nxd5 Nxf7"),
    "halloween": ("white", "e4 e5 Nf3 Nc6 Nc3 Nf6 Nxe5"),
    "smith-morra": ("white", "e4 c5 d4 cxd4 c3"),
    "blackmar-diemer": ("white", "d4 d5 e4 dxe4 Nc3 Nf6 f3"),
    "englund": ("black", "d4 e5"),
    "elephant": ("black", "e4 e5 Nf3 d5"),
    "latvian": ("black", "e4 e5 Nf3 f5"),
    "stafford": ("black", "e4 e5 Nf3 Nf6 Nxe5 Nc6"),
    "traxler": ("black", "e4 e5 Nf3 Nc6 Bc4 Nf6 Ng5 Bc5"),
    "schliemann": ("black", "e4 e5 Nf3 Nc6 Bb5 f5"),
    "budapest": ("black", "d4 Nf6 c4 e5"),
    "albin": ("black", "d4 d5 c4 e5"),
    "benko": ("black", "d4 Nf6 c4 c5 d5 b5"),
    "froms": ("black", "f4 e5"),
    "icelandic": ("black", "e4 d5 exd5 Nf6 c4 e6"),
}


@dataclass
class Node:
    move: chess.Move
    san: str
    ours: bool
    prob: float = 1.0          # Maia probability (opponent moves)
    reach: float = 1.0         # probability a game reaches this node
    wp: float | None = None    # our win% after the move
    critical: bool = False     # engine's best defence
    comment: str = ""
    children: list["Node"] = field(default_factory=list)


@dataclass
class Tree:
    color: chess.Color
    start: list[chess.Move]
    roots: list[Node]
    positions: int = 0


def parse_line(san: str) -> list[chess.Move]:
    b = chess.Board()
    out = []
    for tok in san.replace(".", " ").split():
        if tok[0].isdigit():
            continue
        mv = b.parse_san(tok)
        out.append(mv)
        b.push(mv)
    return out


class Builder:
    def __init__(self, sf: Stockfish, maia: Maia, color: chess.Color, *, depth: int = 16, my_moves: int = 8,
                 coverage: float = 0.8, min_prob: float = 0.07, max_branch: int = 4, min_reach: float = 0.01,
                 style: str = "best", tolerance: float = 3.0, log: Callable[[str], None] | None = None):
        self.sf, self.maia, self.color = sf, maia, color
        self.depth, self.my_moves, self.coverage = depth, my_moves, coverage
        self.min_prob, self.max_branch, self.min_reach = min_prob, max_branch, min_reach
        self.style, self.tolerance = style, tolerance
        self.log = log or (lambda s: None)
        self._cache: dict[tuple[str, int, int], list[Line]] = {}
        self.positions = 0

    def _analyse(self, b: chess.Board, multipv: int = 1, depth: int | None = None) -> list[Line]:
        d = depth or self.depth
        key = (b.fen(), multipv, d)
        if key not in self._cache:
            self._cache[key] = self.sf.analyse(b, depth=d, multipv=multipv)
        return self._cache[key]

    def build(self, start: list[chess.Move]) -> Tree:
        b = chess.Board()
        for mv in start:
            b.push(mv)
        tree = Tree(self.color, start, self._expand(b, reach=1.0, left=self.my_moves))
        tree.positions = self.positions
        return tree

    def _expand(self, b: chess.Board, reach: float, left: int) -> list[Node]:
        if left <= 0 or b.is_game_over():
            return []
        self.positions += 1
        if b.turn == self.color:
            mv, wp = self._choose(b)
            node = Node(mv, b.san(mv), True, reach=reach, wp=wp, comment=f"engine: {wp:.0f}% win for you")
            b.push(mv)
            node.children = self._expand(b, reach, left - 1)
            b.pop()
            return [node]
        pol = self.maia.policy(b)
        best = self._analyse(b)
        crit = best[0].move if best else None
        picks: list[tuple[chess.Move, float]] = []
        cum = 0.0
        for mv, p in pol.items():
            if len(picks) >= self.max_branch or (cum >= self.coverage and p < self.min_prob):
                break
            picks.append((mv, p))
            cum += p
        if crit and crit not in [m for m, _ in picks]:
            picks.append((crit, pol.get(crit, 0.0)))
        nodes = []
        for mv, p in picks:
            r = reach * p
            is_crit = mv == crit
            if r < self.min_reach and not is_crit:
                continue
            tag = f"Maia: {p:.0%} of players"
            if is_crit:
                tag += ", engine's best defence"
            node = Node(mv, b.san(mv), False, prob=p, reach=r, critical=is_crit, comment=tag)
            self.log(f"{'  ' * (self.my_moves - left)}{b.fullmove_number}{'.' if b.turn else '...'}{node.san} ({p:.0%})")
            b.push(mv)
            # Rare non-critical lines get explored; rare critical lines only shallowly.
            node.children = self._expand(b, r, left if r >= self.min_reach else min(left, 2))
            b.pop()
            nodes.append(node)
        return nodes

    def _choose(self, b: chess.Board) -> tuple[chess.Move, float]:
        lines = self._analyse(b, multipv=3)
        top = lines[0]
        cands = [ln for ln in lines if top.wp - ln.wp <= self.tolerance]
        if self.style != "practical" or len(cands) == 1:
            return top.move, top.wp
        best_mv, best_score = top.move, -1.0
        for ln in cands:
            b.push(ln.move)
            pol = self.maia.policy(b)
            exp = tot = 0.0
            for reply, p in list(pol.items())[:5]:
                b.push(reply)
                after = self._analyse(b, depth=max(10, self.depth - 4))
                b.pop()
                if after:
                    exp += p * after[0].wp
                    tot += p
            b.pop()
            score = exp / tot if tot else ln.wp
            if score > best_score:
                best_mv, best_score = ln.move, score
        wp = next(ln.wp for ln in lines if ln.move == best_mv)
        return best_mv, wp


def walk(tree: Tree):
    """Yield (board_before, node, setup_moves) for every node, depth first."""
    b = chess.Board()
    for mv in tree.start:
        b.push(mv)

    def rec(nodes: list[Node]):
        for n in nodes:
            yield b.copy(), n, list(b.move_stack)
            b.push(n.move)
            yield from rec(n.children)
            b.pop()

    yield from rec(tree.roots)


def to_pgn(tree: Tree, title: str) -> str:
    game = chess.pgn.Game()
    game.headers["Event"] = title
    game.headers["Site"] = "nixchess"
    node = game
    for mv in tree.start:
        node = node.add_variation(mv)

    def rec(parent: chess.pgn.GameNode, nodes: list[Node]):
        for i, n in enumerate(sorted(nodes, key=lambda x: -x.reach)):
            child = parent.add_variation(n.move, comment=n.comment)
            if i == 0:
                parent.promote_to_main(n.move)
            rec(child, n.children)

    rec(node, tree.roots)
    return str(game)
