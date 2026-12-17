import json
import os
import shutil
from pathlib import Path

import chess
import pytest

from nixchess import courses, db, fetch, report
from nixchess.analyze import analyze_game, classify, move_accuracy
from nixchess.engines import Line, MaiaPool, Stockfish, win_pct
from nixchess.motifs import is_fork, mate_pattern, phase_of, pin_or_skewer, tag_mistake
from nixchess.openings import PRESETS, Builder, parse_line, to_pgn, walk
from nixchess.train import Judge, run_card, sm2

M = chess.Move.from_uci


@pytest.fixture
def con(tmp_path, monkeypatch):
    monkeypatch.setenv("NIXCHESS_HOME", str(tmp_path))
    return db.connect(tmp_path / "k.db")


def test_win_pct_and_classes():
    assert win_pct(0, None) == pytest.approx(50)
    assert win_pct(None, 3) == 100 and win_pct(None, -2) == 0
    assert win_pct(300, None) > 70
    assert move_accuracy(0) == pytest.approx(100, abs=0.1)
    assert classify(20, False) == "blunder"
    assert classify(12, False) == "mistake"
    assert classify(6, False) == "inaccuracy"
    assert classify(1, False) == "good"
    assert classify(50, True) == "best"


def test_fork_pin_backrank():
    b = chess.Board("r3k3/8/8/1N6/8/8/8/4K3 w - - 0 1")
    b.push(M("b5c7"))
    assert is_fork(b, M("b5c7"))
    b = chess.Board("4k3/3n4/8/8/8/3B4/8/4K3 w - - 0 1")
    b.push(M("d3b5"))
    assert pin_or_skewer(b, M("d3b5")) == "pin"
    assert mate_pattern(chess.Board("6k1/5ppp/8/8/8/8/8/R5K1 w - - 0 1"), [M("a1a8")]) == "back_rank"


def test_hanging_piece_tag():
    before = chess.Board("4k3/8/4p3/8/8/8/8/3QK3 w - - 0 1")
    tags = tag_mistake(before, M("d1d5"), [Line(M("d1d2"), 900, None, [M("d1d2")])], [M("e6d5")],
                       None, 99.0, 10.0, "middlegame", low_clock=True)
    assert "hanging_piece" in tags and "conversion" in tags and "time_trouble" in tags


def test_missed_mate_tag():
    before = chess.Board("6k1/5ppp/8/8/8/8/8/R5K1 w - - 0 1")
    tags = tag_mistake(before, M("a1a2"), [Line(M("a1a8"), None, 1, [M("a1a8")])], [], None, 100, 70,
                       "endgame", False)
    assert "missed_mate" in tags and "back_rank" in tags


def test_phase():
    assert phase_of(chess.Board(), 0) == "opening"
    assert phase_of(chess.Board("4k3/pp6/8/8/8/8/PP6/4K2R w - - 0 1"), 60) == "endgame"


def test_sm2_progression():
    ease, iv, reps, lapses, _ = sm2(2.5, 0, 0, 0, 5)
    assert (iv, reps) == (1, 1)
    ease, iv, reps, lapses, _ = sm2(ease, iv, reps, lapses, 5)
    assert iv == 3
    ease, iv2, reps, lapses, _ = sm2(ease, iv, reps, lapses, 4)
    assert iv2 > 3
    _, iv3, reps, lapses, _ = sm2(ease, iv2, reps, lapses, 1)
    assert reps == 0 and lapses == 1 and iv3 < 0.01


PGN = """[Event "t"]
[Site "https://lichess.org/abc"]
[White "me"]
[Black "them"]
[Result "0-1"]
[WhiteElo "1500"]
[BlackElo "1500"]
[TimeControl "180+0"]
[Opening "Bishop's Opening"]

1. e4 { [%clk 0:03:00] } e5 { [%clk 0:03:00] } 2. Bc4 Nc6 3. Qh5 Nf6 4. Qxf7# 1-0
"""


def test_store_and_dedupe(con):
    assert fetch.store(con, "lichess", [PGN], {"me"}) == (1, 0)
    assert fetch.store(con, "lichess", [PGN], {"me"}) == (0, 1)
    g = con.execute("SELECT * FROM games").fetchone()
    assert g["user_color"] == "white" and g["opening"] == "Bishop's Opening"
    assert fetch._chesscom_opening("https://www.chess.com/openings/Kings-Pawn-Opening-Halasz-Gambit-3...exd4") \
        == "Kings Pawn Opening Halasz Gambit"
    assert fetch._chesscom_opening("https://www.chess.com/openings/Modern-Defense-Standard-Line...4.Nf3-d5") \
        == "Modern Defense Standard Line"
    assert fetch._chesscom_opening("https://www.chess.com/openings/Sicilian-Defense-Chekhover-Variation-4...cxd4-5.Qxd4") \
        == "Sicilian Defense Chekhover Variation"


def test_presets_are_legal():
    for name, (color, line) in PRESETS.items():
        assert parse_line(line), name
        assert color in ("white", "black")


class FakeSF:
    """Prefers the first legal move in sorted UCI order; eval 0."""

    def analyse(self, board, depth=0, multipv=1):
        if board.is_game_over():
            return []
        ms = sorted(board.legal_moves, key=lambda m: m.uci())[:multipv]
        return [Line(m, 0, None, [m]) for m in ms]


class FakeMaia:
    def policy(self, board):
        ms = sorted(board.legal_moves, key=lambda m: m.uci())
        return {ms[0]: 0.6, ms[1]: 0.3, ms[2]: 0.1} if len(ms) >= 3 else {m: 1 / len(ms) for m in ms}


def test_opening_builder_and_cards(con):
    start = parse_line(PRESETS["halasz"][1])
    tree = Builder(FakeSF(), FakeMaia(), chess.WHITE, my_moves=3, coverage=0.85, min_reach=0.05).build(start)
    nodes = list(walk(tree))
    ours = [n for _, n, _ in nodes if n.ours]
    theirs = [n for _, n, _ in nodes if not n.ours]
    assert ours and theirs
    assert all(n.reach <= 1 for n in theirs)
    pgn = to_pgn(tree, "Halasz")
    assert "f4" in pgn
    n = courses.build_opening(con, "Opening: halasz", tree, {"pgn": pgn})
    assert n >= len({b.fen() for b, nd, _ in nodes if nd.ours}) + 3 - 1


def _card(fen, line, kind="move", alts=(), tags=()):
    return {"fen": fen, "setup": "[]", "line": json.dumps(line), "alts": json.dumps(list(alts)), "kind": kind,
            "prompt": "p", "note": "", "tags": json.dumps(list(tags))}


def test_run_card_grades():
    fen = "6k1/5ppp/8/8/8/8/8/R5K1 w - - 0 1"
    out = []
    answers = iter(["Ra8#"])
    assert run_card(_card(fen, ["a1a8"], "mate"), Judge(None), lambda _: next(answers), out.append, False) == 5
    answers = iter(["Ra2"])
    assert run_card(_card(fen, ["a1a8"], "mate"), Judge(None), lambda _: next(answers), out.append, False) == 1
    answers = iter(["h", "a1a8"])
    assert run_card(_card(fen, ["a1a8"]), Judge(None), lambda _: next(answers), out.append, False) == 3
    answers = iter(["Kf1"])
    assert run_card(_card(fen, ["a1a8"], alts=["g1f1"]), Judge(None), lambda _: next(answers), out.append, False) == 4


def test_multi_move_line_card():
    out = []
    answers = iter(["e4", "Nf3"])
    card = _card(chess.STARTING_FEN, ["e2e4", "e7e5", "g1f3"], "line")
    assert run_card(card, Judge(None), lambda _: next(answers), out.append, False) == 5
    assert any("...e5" in o for o in out)


needs_engines = pytest.mark.skipif(not shutil.which("stockfish"), reason="stockfish not on PATH")


@needs_engines
def test_real_analysis_pipeline(con):
    fetch.store(con, "lichess", [PGN.replace('[White "me"]', '[White "them2"]').replace('[Black "them"]', '[Black "me"]')], {"me"})
    sf = Stockfish("stockfish", 2, 64)
    maia = MaiaPool("lc0", Path(os.environ.get("NIXCHESS_TEST_MAIA", "/nonexistent")))
    try:
        plies = analyze_game(con, 1, sf, maia if maia.available() and shutil.which("lc0") else None, 1500, 10)
    finally:
        sf.close()
        maia.close()
    assert plies == 7
    nf6 = con.execute("SELECT * FROM moves WHERE ply = 5").fetchone()
    assert nf6["san"] == "Nf6" and nf6["is_user"] == 1
    assert nf6["class"] == "blunder"
    assert "allowed_mate" in json.loads(nf6["motifs"])
    rep = report.build(con)
    assert rep["games"] == 1 and rep["motifs"]
    assert courses.build_mistakes(con) >= 1
    assert courses.build_mates(con, puzzles=0) >= 1  # the "defend" card
    if os.environ.get("NIXCHESS_TEST_MAIA"):
        assert json.loads(nf6["maia"])  # per-level probabilities recorded


@pytest.mark.skipif(not (shutil.which("lc0") and os.environ.get("NIXCHESS_TEST_MAIA")), reason="needs lc0 + maia nets")
def test_maia_policy():
    pool = MaiaPool("lc0", Path(os.environ["NIXCHESS_TEST_MAIA"]))
    try:
        b = chess.Board()
        b.push_san("e4")
        pol = pool.get(1500).policy(b)
    finally:
        pool.close()
    assert sum(pol.values()) == pytest.approx(1, abs=1e-6)
    assert next(iter(pol)) in (M("e7e5"), M("c7c5"))
