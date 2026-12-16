"""SQLite storage: games, per-move analysis, courses, SRS cards."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS games (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,           -- lichess | chesscom | pgn
    ext_id TEXT NOT NULL UNIQUE,    -- site URL or content hash
    pgn TEXT NOT NULL,
    white TEXT, black TEXT,
    white_elo INTEGER, black_elo INTEGER,
    user_color TEXT,                -- 'white' | 'black' | NULL (not the user's game)
    result TEXT,                    -- 1-0 | 0-1 | 1/2-1/2 | *
    date TEXT,
    time_control TEXT,
    eco TEXT, opening TEXT,
    analyzed INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS moves (
    game_id INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
    ply INTEGER NOT NULL,           -- 0-based half-move index
    fen TEXT NOT NULL,              -- position before the move
    san TEXT NOT NULL, uci TEXT NOT NULL,
    is_user INTEGER NOT NULL,
    phase TEXT NOT NULL,            -- opening | middlegame | endgame
    cp_before INTEGER, mate_before INTEGER,   -- mover POV
    cp_after INTEGER, mate_after INTEGER,     -- mover POV
    wp_before REAL, wp_after REAL,            -- win% mover POV
    accuracy REAL,
    class TEXT,                     -- best|good|inaccuracy|mistake|blunder
    best_uci TEXT, best_san TEXT,
    lines TEXT,                     -- json [{uci, san, cp, mate, wp, pv:[uci]}]
    refutation TEXT,                -- json [uci] opponent best line after the move
    maia TEXT,                      -- json {level: prob_of_played}
    maia_top TEXT,                  -- maia (user level) most likely move, uci
    motifs TEXT,                    -- json [tag]
    clock REAL,
    PRIMARY KEY (game_id, ply)
);
CREATE TABLE IF NOT EXISTS courses (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL,             -- mistakes | mates | motif | opening | repeat
    meta TEXT NOT NULL DEFAULT '{}',
    created TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS cards (
    id INTEGER PRIMARY KEY,
    course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    key TEXT NOT NULL,              -- dedupe key within course
    fen TEXT NOT NULL,              -- position the user must solve, user to move
    setup TEXT NOT NULL DEFAULT '[]', -- json [uci] moves leading into fen (shown, not drilled)
    line TEXT NOT NULL,             -- json [uci] solution: user, reply, user, ...
    alts TEXT NOT NULL DEFAULT '[]',  -- json [uci] other accepted first moves
    kind TEXT NOT NULL,             -- move | mate | line
    prompt TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    tags TEXT NOT NULL DEFAULT '[]',
    weight REAL NOT NULL DEFAULT 1, -- ordering for new cards (higher first)
    ease REAL NOT NULL DEFAULT 2.5,
    interval REAL NOT NULL DEFAULT 0,
    reps INTEGER NOT NULL DEFAULT 0,
    lapses INTEGER NOT NULL DEFAULT 0,
    due TEXT,                       -- NULL = new
    UNIQUE (course_id, key)
);
CREATE TABLE IF NOT EXISTS puzzles (
    id TEXT PRIMARY KEY,            -- lichess puzzle id
    fen TEXT NOT NULL,              -- position before the opponent's setup move
    moves TEXT NOT NULL,            -- space-separated uci; first is opponent's
    rating INTEGER NOT NULL,
    popularity INTEGER,
    themes TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS puzzle_attempts (
    id TEXT NOT NULL, ts TEXT NOT NULL DEFAULT (datetime('now')), success INTEGER NOT NULL,
    rating_after REAL
);
CREATE TABLE IF NOT EXISTS evals (       -- persistent Stockfish cache (opening practice etc.)
    key TEXT PRIMARY KEY,               -- fen-key|depth|multipv
    lines TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS endgame_results (
    id TEXT NOT NULL, ts TEXT NOT NULL DEFAULT (datetime('now')), success INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_moves_user ON moves(is_user, class);
CREATE INDEX IF NOT EXISTS idx_cards_due ON cards(course_id, due);
CREATE INDEX IF NOT EXISTS idx_puzzles_rating ON puzzles(rating);
"""


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Workers in the TUI use their own connections (see service.Hub.db); WAL
    # lets them read while another writes.
    con = sqlite3.connect(path, timeout=15, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA journal_mode = WAL")
    con.executescript(SCHEMA)
    return con


def jl(s: str | None, default=None):
    """json.loads tolerant of NULL."""
    return default if s is None else json.loads(s)


def kv_get(con: sqlite3.Connection, key: str, default=None):
    row = con.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
    return json.loads(row[0]) if row else default


def kv_set(con: sqlite3.Connection, key: str, value) -> None:
    con.execute("INSERT INTO kv (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, json.dumps(value)))
    con.commit()
