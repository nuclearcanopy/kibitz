import shutil

import chess
import pytest

from nixchess import config, endgames, fetch, puzzles
from nixchess.bots import Bot
from nixchess.explorer import Explorer
from nixchess.modes import BotGame, CardDrill, Goal, OpeningPractice, PuzzleDrill
from nixchess.service import Hub

needs_sf = pytest.mark.skipif(not shutil.which("stockfish"), reason="stockfish not on PATH")

HALASZ = """[Event "t"]
[Site "https://lichess.org/g{n}"]
[White "me"]
[Black "opp{n}"]
[Result "1-0"]
[WhiteElo "1500"]
[BlackElo "1500"]

1. e4 e5 2. d4 exd4 3. f4 Nc6 4. Nf3 {m} 1-0
"""


class FirstBot(Bot):
    name = "first"

    def move(self, board):
        return min(board.legal_moves, key=lambda m: m.uci()) if not board.is_game_over() else None


@pytest.fixture
def hub(tmp_path, monkeypatch):
    monkeypatch.setenv("NIXCHESS_HOME", str(tmp_path))
    cfg = config.load()
    cfg.lichess_user = "me"
    cfg.threads = 4
    cfg.hash_mb = 64
    h = Hub(cfg)
    fetch.store(h.db(), "lichess", [HALASZ.format(n=i, m=m) for i, m in enumerate(["Bc5", "Bc5", "d6"])], {"me"})
    yield h
    h.close()


def test_endgame_positions_valid():
    assert endgames.validate() == []
    assert len({e.id for e in endgames.CURRICULUM}) == len(endgames.CURRICULUM)


@needs_sf
def test_endgame_goals_match_engine():
    from nixchess.engines import Stockfish
    sf = Stockfish("stockfish", 8, 256)
    try:
        for e in endgames.CURRICULUM:
            b = chess.Board(e.fen)
            user = chess.WHITE if e.side == "white" else chess.BLACK
            ln = sf.analyse(b, depth=22)[0]
            wp = ln.wp if b.turn == user else 100 - ln.wp
            if e.goal == "win":
                assert wp >= 60, (e.id, wp)  # B+N reads only ~+1.5..3 at this depth
            elif e.id != "wrong-bishop":  # engine without tablebases overrates the bishop side
                assert 25 <= wp, (e.id, wp)
    finally:
        sf.close()


def test_explorer_counts(hub):
    ex = Explorer(hub.db())
    assert ex.games[chess.WHITE] == 3
    b = chess.Board()
    for s in "e4 e5 d4 exd4 f4 Nc6 Nf3".split():
        b.push_san(s)
    node = ex.node(b, chess.WHITE)
    assert node.theirs["f8c5"] == 2 and node.theirs["d7d6"] == 1
    mv, c, total = ex.opponent_move(b, chess.WHITE)
    assert total == 3 and mv.uci() in ("f8c5", "d7d6")
    assert ex.my_history(chess.Board(), chess.WHITE)[chess.Move.from_uci("e2e4")] == 3


@needs_sf
def test_opening_practice_rejects_blunder(hub):
    op = OpeningPractice(hub, Explorer(hub.db()), chess.WHITE, my_moves=3)
    notes = op.play_user(chess.Move.from_uci("e2e4"))
    assert any("✓" in n.text for n in notes)
    assert op.opponent_pending()
    op.play_opponent()
    assert op.board.peek().uci() == "e7e5"  # all three opponents played it
    notes = op.play_user(chess.Move.from_uci("d1h5"))  # fine-ish
    assert op.board.turn == chess.BLACK or any("✗" in n.text for n in notes)
    op2 = OpeningPractice(hub, Explorer(hub.db()), chess.WHITE, my_moves=3)
    op2.play_user(chess.Move.from_uci("e2e4"))
    op2.play_opponent()
    notes = op2.play_user(chess.Move.from_uci("f1a6"))  # hangs the bishop
    assert any("Try again" in n.text for n in notes)
    assert op2.board.turn == chess.WHITE  # not played
    n = hub.db().execute("SELECT COUNT(*) FROM cards").fetchone()[0]
    assert n == 1


def test_bot_game_resign_saves(hub):
    g = BotGame(hub, FirstBot(), chess.WHITE)
    g.play_user(chess.Move.from_uci("e2e4"))
    g.play_opponent()
    g.resign()
    row = hub.db().execute("SELECT * FROM games WHERE source='bot'").fetchone()
    assert row["result"] == "0-1" and row["user_color"] == "white" and "e4" in row["pgn"]


@needs_sf
def test_bot_game_draw_goal(hub):
    eg = endgames.BY_ID["rook-pawn"]
    g = BotGame(hub, FirstBot(), chess.BLACK, chess.Board(eg.fen), goal=Goal("draw", 10, 2, eg_id=eg.id))
    g.play_user(chess.Move.from_uci("h8g8"))
    if not g.finished:
        g.play_opponent()
        g.play_user(next(iter(g.board.legal_moves)))
    assert g.finished and g.success is not None
    assert endgames.results(hub.db())


MATE_PUZZLE = ("pz1", "6k1/5ppp/8/8/8/8/5PPP/R5K1 b - - 0 1", "g8h8 a1a8", 1500, 90, "mateIn1 mate backRankMate")


def test_puzzle_drill_rating_and_lesson(hub):
    con = hub.db()
    con.execute("INSERT INTO puzzles VALUES (?,?,?,?,?,?)", MATE_PUZZLE)
    con.commit()
    d = PuzzleDrill(hub, ["mateIn1"])
    assert d.user_turn() and d.board.turn == chess.WHITE
    notes = d.play_user(chess.Move.from_uci("a1a8"))
    assert d.finished
    assert any("Solved" in n.text for n in notes)
    assert any("Back-rank" in n.text for n in notes)
    assert puzzles.rating(con, 1500) > 1500
    assert d.next() is not None and not d.run  # no unseen puzzles left


def test_card_drill_line(hub):
    card = {"id": None, "fen": chess.STARTING_FEN, "setup": "[]", "line": '["e2e4", "e7e5", "g1f3"]', "alts": "[]",
            "kind": "line", "prompt": "p", "note": "n", "tags": "[]"}
    d = CardDrill(hub, [card])
    d.play_user(chess.Move.from_uci("e2e4"))
    assert d.opponent_pending()
    d.play_opponent()
    d.play_user(chess.Move.from_uci("g1f3"))
    assert d.finished and d.stats == {"done": 1, "correct": 1}


# ── TUI (headless) ───────────────────────────────────────────────────────

async def test_tui_home_and_bot_game(hub):
    from nixchess.tui.app import NixchessApp, PlayScreen
    from nixchess.tui.board import BoardWidget

    app = NixchessApp(hub)
    async with app.run_test(size=(140, 45)) as pilot:
        await pilot.pause()
        assert app.screen.__class__.__name__ == "HomeScreen"
        game = BotGame(hub, FirstBot(), chess.WHITE)
        app.push_screen(PlayScreen(game))
        await pilot.pause()
        await pilot.press("e", "4", "enter")
        for _ in range(30):
            await pilot.pause(0.1)
            if len(game.board.move_stack) == 2:
                break
        assert [m.uci() for m in game.board.move_stack][0] == "e2e4"
        assert len(game.board.move_stack) == 2  # bot replied
        # click g1 then f3
        board = app.screen.query_one(BoardWidget)
        cw, ch = board.cell()

        def at(sq):
            f, r = chess.square_file(sq), chess.square_rank(sq)
            return (3 + f * cw + cw // 2, (7 - r) * ch + ch // 2)

        await pilot.click(BoardWidget, offset=at(chess.G1))
        await pilot.click(BoardWidget, offset=at(chess.F3))
        for _ in range(30):
            await pilot.pause(0.1)
            if len(game.board.move_stack) == 4:
                break
        assert game.board.move_stack[2].uci() == "g1f3"
        await pilot.press("u")  # take back (input empty -> action)
        await pilot.pause()
        assert len(game.board.move_stack) == 2
        await pilot.press("escape")
        await pilot.pause()
        assert app.screen.__class__.__name__ == "HomeScreen"


def test_show_reveals_whole_line(hub):
    card = {"id": None, "fen": chess.STARTING_FEN, "setup": "[]", "line": '["e2e4", "e7e5", "g1f3"]', "alts": "[]",
            "kind": "line", "prompt": "p", "note": "", "tags": "[]"}
    d = CardDrill(hub, [card])
    d.show()
    assert d.finished and [m.uci() for m in d.board.move_stack] == ["e2e4", "e7e5", "g1f3"]
    assert d.stats == {"done": 1, "correct": 0}


@pytest.mark.skipif(not (shutil.which("lc0") and shutil.which("stockfish") and __import__("os").environ.get(
    "NIXCHESS_TEST_MAIA")), reason="needs engines + maia nets")
async def test_tui_learn_opening_flow(hub, monkeypatch):
    import os
    from nixchess.tui import app as appmod
    hub.cfg.maia_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy(os.path.join(os.environ["NIXCHESS_TEST_MAIA"], "maia-1500.pb.gz"), hub.cfg.maia_dir)
    real = appmod.Builder
    monkeypatch.setattr(appmod, "Builder", lambda *a, **k: real(*a, **{**k, "my_moves": 2, "depth": 8}))
    app = appmod.NixchessApp(hub)
    async with app.run_test(size=(140, 45)) as pilot:
        await pilot.pause()
        app._gambit("halasz")
        for _ in range(100):
            await pilot.pause(0.2)
            if type(app.screen).__name__ == "PlayScreen":
                break
        assert type(app.screen).__name__ == "PlayScreen"
        mode = app.screen.mode
        assert mode.run.board.fen() == chess.STARTING_FEN or mode.cards
        assert hub.db().execute("SELECT COUNT(*) FROM cards").fetchone()[0] >= 3
