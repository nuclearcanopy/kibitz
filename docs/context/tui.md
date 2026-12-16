# TUI

- `modes.py` holds all training logic (BotGame, OpeningPractice, CardDrill, PuzzleDrill), UI-free and
  blocking; `tui/app.py` screens call them from `run_worker(thread=True)` and apply results with
  `call_from_thread`. Tests drive modes directly and the app via Textual's pilot.
- `service.Hub` owns engines (one shared multi-thread Stockfish with an RLock, lazy MaiaPool, per-bot
  1-thread Stockfish for UCI_Elo) and a thread-local SQLite connection per worker (WAL, check_same_thread off).
- Eval cache: `Hub.analyse(persist=True)` stores lines in table `evals` keyed `fen|depth|multipv`; opening
  practice uses it so repeated lines are instant.
- Keys: the move Input is always focused. `MoveInput._on_key` turns single keys into actions only when the
  box is empty; action keys (`? u n s p r v t`) never start a SAN/UCI move. Board widget is can_focus=False.
- Endgame "win" goals fail only on a draw/loss result or wp < min(50, start - 25): shallow evals read
  B+N mate as ~+3 (68%), so a fixed 60% threshold falsely failed correct play (caught by
  tests/test_tui.py::test_endgame_goals_match_engine).
- Endgame curriculum goals were checked with Stockfish 19 at depth 30 (2026-12-16). "wrong-bishop" is a
  theoretical draw the engine overrates (+1.5) without tablebases.
- Opening families: chess.com names have no ':'; `report.opening_family` cuts after the first
  Opening/Game/Defense/Gambit/Attack word and drops apostrophes so both sites group together.
- Textual RichLog defaults to min_width=78 (no wrapping in a narrow sidebar); set min_width=20.
- Bot games are stored with source='bot': included in mistake decks, excluded from report/explorer stats.
