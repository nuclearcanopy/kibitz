"""Import new games from your accounts and analyse them (CLI `sync` + TUI)."""
from __future__ import annotations

from collections.abc import Callable

from . import fetch
from .analyze import analyze_game
from .engines import MaiaPool, StockfishPool
from .service import Hub

Log = Callable[[str], None]
Progress = Callable[[int, int], None]


def import_new(hub: Hub, max_games: int = 100, log: Log = print) -> int:
    cfg, con = hub.cfg, hub.db()
    names = cfg.usernames()
    added = 0
    for src, user, get in (("lichess", cfg.lichess_user, fetch.lichess_pgns),
                           ("chesscom", cfg.chesscom_user, fetch.chesscom_pgns)):
        if not user:
            continue
        try:
            a, _ = fetch.store(con, src, get(user, max_games), names)
        except OSError as e:
            log(f"{src}: download failed ({e})")
            continue
        log(f"{src} ({user}): {a} new games")
        added += a
    return added


def analyse_pending(hub: Hub, limit: int = 200, depth: int | None = None, log: Log = print,
                    progress: Progress | None = None, workers: int | None = None) -> int:
    con, cfg = hub.db(), hub.cfg
    ids = [r[0] for r in con.execute(
        "SELECT id FROM games WHERE user_color IS NOT NULL AND analyzed = 0 ORDER BY date DESC, id DESC LIMIT ?",
        (limit,))]
    if not ids:
        log("everything is analysed")
        return 0
    pool = StockfishPool(cfg.stockfish, workers or cfg.threads, cfg.hash_mb)
    maia = MaiaPool(cfg.lc0, cfg.maia_dir)
    try:
        for n, gid in enumerate(ids, 1):
            analyze_game(con, gid, pool, maia if maia.available() else None, hub.rating(), depth or cfg.depth)
            if progress:
                progress(n, len(ids))
        log(f"analysed {len(ids)} games")
    finally:
        pool.close()
        maia.close()
    return len(ids)
