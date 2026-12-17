"""Import games from lichess, chess.com, or PGN files."""
from __future__ import annotations

import hashlib
import io
import json
import re
import sqlite3
import urllib.parse
import urllib.request
from collections.abc import Iterable, Iterator
from pathlib import Path

import chess.pgn

UA = {"User-Agent": "nixchess-chess-coach"}


def _get(url: str, accept: str) -> bytes:
    req = urllib.request.Request(url, headers={**UA, "Accept": accept})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


def split_pgn(text: str) -> Iterator[str]:
    stream = io.StringIO(text)
    while True:
        game = chess.pgn.read_game(stream)
        if game is None:
            return
        yield str(game)


def lichess_pgns(user: str, max_games: int, perf: str | None = None) -> Iterator[str]:
    q = {"max": max_games, "clocks": "true", "opening": "true", "evals": "false"}
    if perf:
        q["perfType"] = perf
    url = f"https://lichess.org/api/games/user/{urllib.parse.quote(user)}?{urllib.parse.urlencode(q)}"
    yield from split_pgn(_get(url, "application/x-chess-pgn").decode())


def chesscom_pgns(user: str, max_games: int) -> Iterator[str]:
    base = f"https://api.chess.com/pub/player/{urllib.parse.quote(user.lower())}/games/archives"
    archives = json.loads(_get(base, "application/json"))["archives"]
    n = 0
    for month in reversed(archives):
        games = json.loads(_get(month, "application/json")).get("games", [])
        for g in reversed(games):
            if g.get("rules", "chess") != "chess" or "pgn" not in g:
                continue
            yield g["pgn"]
            n += 1
            if n >= max_games:
                return


def file_pgns(path: Path) -> Iterator[str]:
    yield from split_pgn(path.read_text(errors="replace"))


def _int(s: str | None) -> int | None:
    try:
        return int(s) if s else None
    except ValueError:
        return None


def store(con: sqlite3.Connection, source: str, pgns: Iterable[str], usernames: set[str]) -> tuple[int, int]:
    """Insert games; returns (added, skipped)."""
    added = skipped = 0
    for text in pgns:
        game = chess.pgn.read_game(io.StringIO(text))
        if game is None or game.headers.get("Variant", "Standard") not in ("Standard", "Chess", ""):
            skipped += 1
            continue
        if "FEN" in game.headers and game.headers.get("SetUp") == "1":
            skipped += 1  # odds/variant starts confuse phase + opening stats
            continue
        h = game.headers
        ext = h.get("Link") or h.get("Site", "")
        if not ext.startswith("http"):
            ext = "sha1:" + hashlib.sha1(text.encode()).hexdigest()
        white, black = h.get("White", "?"), h.get("Black", "?")
        color = "white" if white.lower() in usernames else "black" if black.lower() in usernames else None
        opening = h.get("Opening") or _chesscom_opening(h.get("ECOUrl", ""))
        cur = con.execute(
            """INSERT OR IGNORE INTO games
               (source, ext_id, pgn, white, black, white_elo, black_elo, user_color,
                result, date, time_control, eco, opening)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (source, ext, text, white, black, _int(h.get("WhiteElo")), _int(h.get("BlackElo")),
             color, h.get("Result", "*"), h.get("UTCDate") or h.get("Date"),
             h.get("TimeControl"), h.get("ECO"), opening),
        )
        if cur.rowcount:
            added += 1
        else:
            skipped += 1
    con.commit()
    return added, skipped


def _chesscom_opening(url: str) -> str | None:
    """'.../Kings-Pawn-Opening-Halasz-Gambit-3...exd4' -> 'Kings Pawn Opening Halasz Gambit'."""
    if not url:
        return None
    slug = url.rstrip("/").rsplit("/", 1)[-1]
    name = re.split(r"\.\.\.|-\d|\d\.", slug)[0]
    return name.replace("-", " ").strip() or None
