"""Shared engines + storage for the TUI (thread-safe, lazily started)."""
from __future__ import annotations

import json
import shutil
import sqlite3
import statistics
import threading

import chess

from . import config as config_mod
from . import db
from .engines import Line, MaiaPool, Stockfish, win_pct
from .report import pos_key

HUMAN_SOURCES = ("lichess", "chesscom", "pgn")


class Hub:
    def __init__(self, cfg: config_mod.Config | None = None):
        self.cfg = cfg or config_mod.load()
        self._local = threading.local()
        self._lock = threading.Lock()
        self._sf: Stockfish | None = None
        self._maia: MaiaPool | None = None
        self._bots: list[Stockfish] = []
        self._mem: dict[str, list[Line]] = {}
        self.db()  # create schema up front

    # ── storage ──────────────────────────────────────────────────────────
    def db(self) -> sqlite3.Connection:
        con = getattr(self._local, "con", None)
        if con is None:
            con = self._local.con = db.connect(self.cfg.db_path)
        return con

    # ── engines ──────────────────────────────────────────────────────────
    @property
    def has_stockfish(self) -> bool:
        return bool(shutil.which(self.cfg.stockfish))

    @property
    def sf(self) -> Stockfish:
        with self._lock:
            if self._sf is None:
                self._sf = Stockfish(self.cfg.stockfish, max(1, self.cfg.threads // 2), self.cfg.hash_mb)
            return self._sf

    @property
    def maia(self) -> MaiaPool | None:
        with self._lock:
            if self._maia is None and shutil.which(self.cfg.lc0):
                self._maia = MaiaPool(self.cfg.lc0, self.cfg.maia_dir)
            return self._maia if self._maia and self._maia.available() else None

    def new_bot_engine(self) -> Stockfish:
        e = Stockfish(self.cfg.stockfish, 1, 64)
        with self._lock:
            self._bots.append(e)
        return e

    def analyse(self, board: chess.Board, depth: int = 16, multipv: int = 1, persist: bool = False) -> list[Line]:
        """Cached Stockfish lines (side-to-move POV)."""
        key = f"{pos_key(board.fen())}|{depth}|{multipv}"
        if key in self._mem:
            return self._mem[key]
        if persist:
            row = self.db().execute("SELECT lines FROM evals WHERE key = ?", (key,)).fetchone()
            if row:
                lines = [_line_from(board, d) for d in json.loads(row[0])]
                lines = [ln for ln in lines if ln]
                self._mem[key] = lines
                return lines
        lines = self.sf.analyse(board, depth=depth, multipv=multipv)
        self._mem[key] = lines
        if persist and lines:
            con = self.db()
            con.execute("INSERT OR REPLACE INTO evals VALUES (?, ?)", (key, json.dumps([
                {"pv": [m.uci() for m in ln.pv[:10]], "cp": ln.cp, "mate": ln.mate} for ln in lines])))
            con.commit()
        return lines

    def judge(self, board: chess.Board, move: chess.Move, depth: int = 16, persist: bool = True):
        """(win% lost by `move`, best line, all lines), mover POV."""
        lines = self.analyse(board, depth, 3, persist)
        if not lines:
            return 0.0, None, []
        best = lines[0]
        for ln in lines:
            if ln.move == move:
                return max(0.0, best.wp - ln.wp), best, lines
        after = board.copy()
        after.push(move)
        if after.is_checkmate():
            return 0.0, best, lines
        if after.is_game_over():
            return max(0.0, best.wp - 50.0), best, lines
        nxt = self.analyse(after, depth, 1, persist)
        wp_after = 100 - nxt[0].wp if nxt else 50.0
        return max(0.0, best.wp - wp_after), best, lines

    def user_wp(self, board: chess.Board, user: chess.Color, depth: int = 14) -> float:
        lines = self.analyse(board, depth)
        if not lines:
            if board.is_checkmate():
                return 0.0 if board.turn == user else 100.0
            return 50.0
        wp = lines[0].wp
        return wp if board.turn == user else 100 - wp

    # ── profile ──────────────────────────────────────────────────────────
    def rating(self) -> int:
        """Your rating: kv override, else median of your last 30 rated games, else config."""
        override = db.kv_get(self.db(), "rating_override")
        if override:
            return int(override)
        rows = self.db().execute(
            f"""SELECT CASE user_color WHEN 'white' THEN white_elo ELSE black_elo END AS elo
                FROM games WHERE user_color IS NOT NULL AND source IN {HUMAN_SOURCES}
                ORDER BY date DESC, id DESC LIMIT 30""").fetchall()
        elos = [r[0] for r in rows if r[0]]
        return int(statistics.median(elos)) if elos else self.cfg.rating

    def close(self) -> None:
        for e in [self._sf, *self._bots]:
            if e:
                e.close()
        if self._maia:
            self._maia.close()


def _line_from(board: chess.Board, d: dict) -> Line | None:
    try:
        pv = [chess.Move.from_uci(u) for u in d["pv"]]
    except (ValueError, KeyError):
        return None
    if not pv or pv[0] not in board.legal_moves:
        return None
    return Line(pv[0], d.get("cp"), d.get("mate"), pv)


__all__ = ["Hub", "HUMAN_SOURCES", "win_pct"]
