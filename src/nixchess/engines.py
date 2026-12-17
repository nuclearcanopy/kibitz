"""Stockfish (via python-chess UCI) and Maia (lc0 policy head, raw UCI)."""
from __future__ import annotations

import gzip
import math
import queue
import re
import shutil
import subprocess
import threading
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path

import chess
import chess.engine

MAIA_LEVELS = list(range(1100, 2000, 100))
MAIA_URL = "https://github.com/CSSLab/maia-chess/releases/download/v1.0/maia-{level}.pb.gz"
MATE_CP = 10_000


def win_pct(cp: int | None, mate: int | None) -> float:
    """Lichess win% model, side-to-move POV."""
    if mate is not None:
        return 100.0 if mate > 0 else 0.0
    cp = max(-1000, min(1000, cp or 0))
    return 50 + 50 * (2 / (1 + math.exp(-0.00368208 * cp)) - 1)


def score_key(cp: int | None, mate: int | None) -> int:
    """Total order for scores (mover POV), mates beyond any cp."""
    if mate is not None:
        return MATE_CP - mate if mate > 0 else -MATE_CP - mate
    return cp or 0


@dataclass
class Line:
    move: chess.Move
    cp: int | None
    mate: int | None
    pv: list[chess.Move] = field(default_factory=list)

    @property
    def wp(self) -> float:
        return win_pct(self.cp, self.mate)


class Stockfish:
    def __init__(self, path: str = "stockfish", threads: int = 4, hash_mb: int = 512):
        exe = shutil.which(path) or path
        self.engine = chess.engine.SimpleEngine.popen_uci(exe)
        self.engine.configure({"Threads": threads, "Hash": hash_mb})
        self.name = self.engine.id.get("name", "Stockfish")
        self._lock = threading.RLock()

    def limit_strength(self, elo: int | None) -> int | None:
        """Play at roughly `elo` (clamped to the engine's range); None = full strength."""
        opt = self.engine.options.get("UCI_Elo")
        with self._lock:
            if elo is None or opt is None:
                self.engine.configure({"UCI_LimitStrength": False})
                return None
            elo = max(opt.min, min(opt.max, elo))
            self.engine.configure({"UCI_LimitStrength": True, "UCI_Elo": elo})
            return elo

    def elo_range(self) -> tuple[int, int]:
        opt = self.engine.options.get("UCI_Elo")
        return (opt.min, opt.max) if opt else (1320, 3190)

    def play(self, board: chess.Board, seconds: float = 0.3) -> chess.Move | None:
        if board.is_game_over():
            return None
        with self._lock:
            return self.engine.play(board, chess.engine.Limit(time=seconds)).move

    def analyse(self, board: chess.Board, depth: int = 18, multipv: int = 1) -> list[Line]:
        """Top lines from the side to move's POV. Empty if game is over."""
        if board.is_game_over():
            return []
        with self._lock:
            infos = self.engine.analyse(board, chess.engine.Limit(depth=depth), multipv=multipv)
        out = []
        for info in infos:
            pv = info.get("pv") or []
            if not pv:
                continue
            s = info["score"].pov(board.turn)
            out.append(Line(pv[0], s.score(), s.mate(), list(pv)))
        return out

    def close(self) -> None:
        try:
            self.engine.quit()
        except Exception:
            pass


class StockfishPool:
    """N single-threaded engines analysing independent positions in parallel.

    Far better throughput than one many-threaded engine at game-review depths,
    where Lazy SMP mostly duplicates work.
    """

    def __init__(self, path: str = "stockfish", workers: int = 4, hash_mb: int = 512):
        workers = max(1, workers)
        self.engines = [Stockfish(path, 1, max(16, hash_mb // workers)) for _ in range(workers)]
        self.name = self.engines[0].name
        self._free: queue.Queue[Stockfish] = queue.Queue()
        for e in self.engines:
            self._free.put(e)
        self._ex = ThreadPoolExecutor(workers)

    def analyse(self, board: chess.Board, depth: int = 18, multipv: int = 1) -> list[Line]:
        eng = self._free.get()
        try:
            return eng.analyse(board, depth, multipv)
        finally:
            self._free.put(eng)

    def analyse_many(self, jobs: list[tuple[chess.Board, int]], depth: int, progress=None) -> list[list[Line]]:
        futs = {self._ex.submit(self.analyse, b, depth, mpv): i for i, (b, mpv) in enumerate(jobs)}
        out: list[list[Line]] = [[] for _ in jobs]
        for done, fut in enumerate(as_completed(futs), 1):
            out[futs[fut]] = fut.result()
            if progress:
                progress(done, len(jobs))
        return out

    def close(self) -> None:
        self._ex.shutdown(wait=False, cancel_futures=True)
        for e in self.engines:
            e.close()


def terminal_eval(board: chess.Board) -> tuple[int | None, int | None]:
    """Eval of a finished game, side to move POV."""
    if board.is_checkmate():
        return None, 0  # side to move is mated
    return 0, None


_STAT = re.compile(r"^(\S+)\s+\(\s*\d+\s*\).*?\(P:\s*([\d.]+)%\)")


class Maia:
    """One lc0 process running a Maia net. Returns the human move distribution."""

    def __init__(self, lc0: str, weights: Path):
        exe = shutil.which(lc0) or lc0
        self.proc = subprocess.Popen(
            [exe, f"--weights={weights}"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, bufsize=1,
        )
        self._send("uci")
        self._wait("uciok")
        self._send("setoption name VerboseMoveStats value true")
        self._send("setoption name PolicyTemperature value 1.0")
        self._send("isready")
        self._wait("readyok")
        self._lock = threading.Lock()

    def _send(self, cmd: str) -> None:
        assert self.proc.stdin
        self.proc.stdin.write(cmd + "\n")
        self.proc.stdin.flush()

    def _wait(self, token: str) -> list[str]:
        assert self.proc.stdout
        lines = []
        while True:
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError("lc0 exited unexpectedly")
            line = line.strip()
            lines.append(line)
            if line.startswith(token):
                return lines

    def policy(self, board: chess.Board) -> dict[chess.Move, float]:
        """P(move) for each legal move, using the board's move history."""
        if board.is_game_over():
            return {}
        root = board.root()
        moves = " ".join(m.uci() for m in board.move_stack)
        pos = "startpos" if root.fen() == chess.STARTING_FEN else f"fen {root.fen()}"
        with self._lock:
            self._send(f"position {pos}" + (f" moves {moves}" if moves else ""))
            self._send("go nodes 1")
            reply = self._wait("bestmove")
        out: dict[chess.Move, float] = {}
        for line in reply:
            if not line.startswith("info string "):
                continue
            m = _STAT.match(line[len("info string "):])
            if not m or m.group(1) == "node":
                continue
            try:
                mv = board.parse_uci(m.group(1))
            except ValueError:
                continue
            out[mv] = float(m.group(2)) / 100
        total = sum(out.values()) or 1.0
        return {k: v / total for k, v in sorted(out.items(), key=lambda kv: -kv[1])}

    def close(self) -> None:
        try:
            self._send("quit")
            self.proc.wait(timeout=5)
        except Exception:
            self.proc.kill()


class MaiaPool:
    """Lazily started Maia nets by rating level."""

    def __init__(self, lc0: str, maia_dir: Path):
        self.lc0 = lc0
        self.dir = maia_dir
        self._nets: dict[int, Maia] = {}
        self._lock = threading.Lock()

    @staticmethod
    def nearest(rating: int) -> int:
        return min(MAIA_LEVELS, key=lambda lv: abs(lv - rating))

    def available(self) -> list[int]:
        return [lv for lv in MAIA_LEVELS if (self.dir / f"maia-{lv}.pb.gz").exists()]

    def get(self, level: int) -> Maia:
        level = self.nearest(level)
        with self._lock:
            if level not in self._nets:
                w = self.dir / f"maia-{level}.pb.gz"
                if not w.exists():
                    raise FileNotFoundError(f"{w} missing; run `nixchess setup`")
                self._nets[level] = Maia(self.lc0, w)
            return self._nets[level]

    def close(self) -> None:
        for m in self._nets.values():
            m.close()
        self._nets.clear()


def download_maia(maia_dir: Path, levels=MAIA_LEVELS, log=print) -> None:
    maia_dir.mkdir(parents=True, exist_ok=True)
    for lv in levels:
        dest = maia_dir / f"maia-{lv}.pb.gz"
        if dest.exists():
            continue
        log(f"downloading maia-{lv}")
        req = urllib.request.Request(MAIA_URL.format(level=lv), headers={"User-Agent": "nixchess"})
        with urllib.request.urlopen(req, timeout=60) as r:
            data = r.read()
        gzip.decompress(data)  # validate before writing
        tmp = dest.with_suffix(".tmp")
        tmp.write_bytes(data)
        tmp.rename(dest)
