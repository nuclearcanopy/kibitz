"""nixchess TUI: play, practise, and get coached, all in the terminal."""
from __future__ import annotations

import random
import time
from collections.abc import Callable

import chess
from rich.text import Text
from textual import events
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import Button, Footer, Header, Input, Label, OptionList, ProgressBar, RichLog, Static
from textual.widgets.option_list import Option

from .. import advice as advice_mod
from .. import courses, db, endgames, puzzles, report, sync
from ..bots import MaiaBot, MirrorBot, StockfishBot
from ..engines import MAIA_LEVELS, MaiaPool
from ..explorer import Explorer
from ..modes import (BotGame, CardDrill, Mode, Note, OpeningPractice, PuzzleDrill, convert_positions,
                     endgame_attempt)
from ..openings import PRESETS, Builder, parse_line, to_pgn
from ..service import Hub
from ..train import due_cards, parse_move
from .board import BoardWidget

NOTE_STYLE = {"good": "bold green", "bad": "bold red", "warn": "yellow", "info": "", "lesson": "italic cyan"}
# Single keys that act as commands when the move box is empty. None of them can start a move.
ACTION_KEYS = {"?": "hint", "u": "undo", "n": "next", "s": "show", "p": "play_on", "r": "resign",
               "v": "review", "t": "flip"}


class MoveInput(Input):
    async def _on_key(self, event: events.Key) -> None:
        if not self.value and event.character in ACTION_KEYS:
            event.stop()
            event.prevent_default()
            await self.screen.run_action(ACTION_KEYS[event.character])
            return
        await super()._on_key(event)


# ── generic screens ──────────────────────────────────────────────────────

class Choice(ModalScreen):
    BINDINGS = [Binding("escape", "dismiss_none", "Back")]
    DEFAULT_CSS = """
    Choice { align: center middle; }
    Choice > Vertical { width: 90; max-width: 95%; height: auto; max-height: 90%; border: round $accent;
                        background: $surface; padding: 0 1; }
    Choice .title { text-style: bold; padding: 1 0 0 0; }
    Choice .sub { color: $text-muted; padding: 0 0 1 0; }
    Choice OptionList { height: auto; max-height: 30; }
    """

    def __init__(self, title: str, options: list[tuple[str, str]], subtitle: str = ""):
        super().__init__()
        self.t, self.options, self.sub = title, options, subtitle

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(self.t, classes="title")
            if self.sub:
                yield Label(self.sub, classes="sub")
            yield OptionList(*[Option(label, id=value) for label, value in self.options])

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(event.option.id)

    def action_dismiss_none(self) -> None:
        self.dismiss(None)


class TaskScreen(Screen):
    """Runs a long job in a thread with a log and progress bar."""
    BINDINGS = [Binding("escape", "app.pop_screen", "Back")]

    def __init__(self, title: str, job: Callable[[Callable[[str], None], Callable[[int, int], None]], object],
                 then: Callable[[object], None] | None = None):
        super().__init__()
        self.t, self.job, self.then = title, job, then

    def compose(self) -> ComposeResult:
        yield Header()
        yield Label(self.t, classes="title")
        yield ProgressBar(total=None, id="bar", show_eta=False)
        yield RichLog(id="log", wrap=True, markup=False, min_width=20)
        yield Footer()

    def on_mount(self) -> None:
        self.title = self.t
        log = self.query_one(RichLog)
        bar = self.query_one(ProgressBar)

        def say(msg: str) -> None:
            self.app.call_from_thread(log.write, msg)

        def prog(i: int, n: int) -> None:
            self.app.call_from_thread(bar.update, total=n, progress=i)

        def work():
            try:
                res = self.job(say, prog)
            except Exception as e:  # surface, don't crash the app
                say(f"error: {e}")
                return
            say("done. esc to go back")
            if self.then:
                self.app.call_from_thread(self.then, res)

        self.run_worker(work, thread=True)


class TextScreen(Screen):
    BINDINGS = [Binding("escape", "app.pop_screen", "Back")]

    def __init__(self, title: str, stream: Callable[[Callable[[str], None]], None]):
        super().__init__()
        self.t, self.stream = title, stream

    def compose(self) -> ComposeResult:
        yield Header()
        yield RichLog(id="log", wrap=True, markup=False, min_width=20)
        yield Footer()

    def on_mount(self) -> None:
        self.title = self.t
        log = self.query_one(RichLog)
        buf = {"line": ""}

        class Out:
            def write(_, s: str):
                buf["line"] += s
                while "\n" in buf["line"]:
                    line, buf["line"] = buf["line"].split("\n", 1)
                    self.app.call_from_thread(log.write, line)

            def flush(_):
                pass

        def work():
            try:
                self.stream(Out())
            except SystemExit as e:
                self.app.call_from_thread(log.write, str(e))
            except Exception as e:
                self.app.call_from_thread(log.write, f"error: {e}")
            if buf["line"]:
                self.app.call_from_thread(log.write, buf["line"])

        self.run_worker(work, thread=True)


# ── the board screen ─────────────────────────────────────────────────────

class PlayScreen(Screen):
    BINDINGS = [
        Binding("question_mark", "hint", "Hint ?"),
        Binding("u", "undo", "Take back"),
        Binding("n", "next", "Next"),
        Binding("s", "show", "Solution"),
        Binding("p", "play_on", "Play on"),
        Binding("r", "resign", "Resign"),
        Binding("v", "review", "Review"),
        Binding("t", "flip", "Flip"),
        Binding("escape", "app.pop_screen", "Back"),
    ]
    DEFAULT_CSS = """
    PlayScreen #main { height: 1fr; }
    PlayScreen BoardWidget { width: 61; max-width: 60%; }
    PlayScreen #side { width: 2fr; min-width: 34; padding: 0 1; }
    PlayScreen #title { text-style: bold; }
    PlayScreen #status { color: $text-muted; }
    PlayScreen #moves { height: auto; max-height: 6; color: $text-muted; }
    PlayScreen RichLog { height: 1fr; border: round $panel; }
    """

    def __init__(self, mode: Mode):
        super().__init__()
        self.mode = mode
        self.busy = False
        self.flipped = False

    def compose(self) -> ComposeResult:
        yield Header()
        with Horizontal(id="main"):
            yield BoardWidget(id="board")
            with Vertical(id="side"):
                yield Static(id="title")
                yield Static(id="status")
                yield Static(id="keys")
                yield RichLog(id="log", wrap=True, markup=False, min_width=20)
                yield Static(id="moves")
        yield MoveInput(placeholder="type a move (e4, Nf3, e7e8q) or click the board; ? = hint", id="move")
        yield Footer()

    def on_mount(self) -> None:
        self.title = "nixchess"
        self._apply(self.mode.intro())
        self.query_one(MoveInput).focus()
        self._run(lambda: [])

    def on_unmount(self) -> None:
        self.mode.close()

    # rendering
    def _orientation(self) -> chess.Color:
        return (not self.mode.user) if self.flipped else self.mode.user

    def _apply(self, notes: list[Note]) -> None:
        log = self.query_one(RichLog)
        for n in notes:
            log.write(Text(n.text, style=NOTE_STYLE.get(n.kind, "")))
        self._refresh()

    def _refresh(self) -> None:
        m = self.mode
        self.query_one(BoardWidget).show(m.board, self._orientation(), m.marks, m.user_turn() and not self.busy)
        self.query_one("#title", Static).update(m.title)
        turn = "thinking…" if self.busy else ("your move" if m.user_turn() else "finished" if m.finished else "")
        self.query_one("#status", Static).update(f"{turn}   {m.status()}")
        keys = "  ".join(f"[b]{k}[/b] {v}" for k, v in m.keys.items())
        self.query_one("#keys", Static).update(f"{keys}  [b]?[/b] hint  [b]u[/b] undo  [b]t[/b] flip")
        self.query_one("#moves", Static).update(m.san_moves())

    def _run(self, fn: Callable[[], list[Note] | None]) -> None:
        if self.busy:
            return
        self.busy = True
        self._refresh()

        def work():
            try:
                notes = fn() or []
                self.app.call_from_thread(self._apply, notes)
                while self.mode.opponent_pending():
                    time.sleep(0.3)
                    self.app.call_from_thread(self._apply, self.mode.play_opponent() or [])
            except Exception as e:
                self.app.call_from_thread(self._apply, [Note(f"error: {e!r}", "bad")])
            finally:
                self.app.call_from_thread(self._idle)

        self.run_worker(work, thread=True, group="engine")

    def _idle(self) -> None:
        self.busy = False
        self._refresh()

    # input
    def on_board_widget_moved(self, msg: BoardWidget.Moved) -> None:
        self._submit(msg.move)
        self.query_one(MoveInput).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        text = event.value.strip()
        event.input.value = ""
        if not text:
            return
        mv = parse_move(self.mode.board, text)
        if mv is None:
            self._apply([Note(f"'{text}' isn't a legal move here.", "bad")])
            return
        self._submit(mv)

    def _submit(self, mv: chess.Move) -> None:
        if self.busy or not self.mode.user_turn():
            return
        self._run(lambda: self.mode.play_user(mv))

    # actions
    def action_hint(self) -> None:
        if self.mode.user_turn():
            self._run(self.mode.hint)

    def action_undo(self) -> None:
        if not self.busy:
            self._apply(self.mode.undo())

    def action_flip(self) -> None:
        self.flipped = not self.flipped
        self._refresh()

    def action_next(self) -> None:
        if self.busy:
            return
        notes = self.mode.next()
        if notes is None:
            return
        self.query_one(RichLog).clear()
        self._run(lambda: notes)

    def action_show(self) -> None:
        if hasattr(self.mode, "show") and not self.busy:
            self._run(self.mode.show)

    def action_resign(self) -> None:
        if isinstance(self.mode, BotGame):
            self._apply(self.mode.resign())

    def action_review(self) -> None:
        if isinstance(self.mode, BotGame) and self.mode.finished:
            self._apply([Note("Analysing…", "info")])
            self._run(self.mode.review)

    def action_play_on(self) -> None:
        if self.busy or not hasattr(self.mode, "play_on"):
            return

        def make():
            new = self.mode.play_on()
            if new:
                self.app.call_from_thread(self.app.push_screen, PlayScreen(new))
            return []

        self._run(make)


# ── home ─────────────────────────────────────────────────────────────────

MENU = [
    ("play", "♞  Play a bot"),
    ("openings", "♝  Practise the openings you face"),
    ("gambit", "♜  Learn an opening (Halász & other gambits)"),
    ("puzzles", "♛  Puzzles"),
    ("endgames", "♚  Endgames"),
    ("situations", "♟  Situations from your games"),
    ("review", "↻  Review due cards"),
    ("advice", "★  Personal advice"),
    ("sync", "⇅  Sync & analyse your games"),
    ("settings", "⚙  Settings"),
    ("quit", "   Quit"),
]


class HomeScreen(Screen):
    BINDINGS = [Binding("q", "app.quit", "Quit"), Binding("y", "sync", "Sync")]
    DEFAULT_CSS = """
    HomeScreen #menu { width: 52; border: round $accent; }
    HomeScreen #right { padding: 0 2; }
    HomeScreen #profile { padding: 1 0; }
    """

    def compose(self) -> ComposeResult:
        yield Header()
        with Horizontal():
            yield OptionList(*[Option(label, id=key) for key, label in MENU], id="menu")
            with VerticalScroll(id="right"):
                yield Static("loading…", id="profile")
                yield Static(id="advice")
        yield Footer()

    def on_mount(self) -> None:
        self.title = "nixchess"
        self.sub_title = "chess coach"
        self.query_one("#menu").focus()
        self.load()

    def on_screen_resume(self) -> None:
        self.load()

    def load(self) -> None:
        hub: Hub = self.app.hub

        def work():
            con = hub.db()
            games = con.execute("SELECT COUNT(*), SUM(analyzed) FROM games WHERE user_color IS NOT NULL "
                                "AND source != 'bot'").fetchone()
            due = len(due_cards(con, [r[0] for r in con.execute("SELECT id FROM courses")] or [-1], 0, 10_000))
            pz = puzzles.count(con)
            rep = report.build(con, 200)
            adv = advice_mod.build(rep)
            self.app.call_from_thread(self._show, hub.rating(), games, due, pz, puzzles.rating(con, hub.rating()),
                                      adv, rep)

        self.run_worker(work, thread=True, group="home", exclusive=True)

    def _show(self, rating, games, due, pz, prating, adv, rep) -> None:
        cfg = self.app.hub.cfg
        accts = " / ".join(x for x in (cfg.lichess_user and f"lichess {cfg.lichess_user}",
                                      cfg.chesscom_user and f"chess.com {cfg.chesscom_user}") if x) or "no accounts set"
        lines = [f"[b]{accts}[/b]",
                 f"rating ~{rating}   games {games[0] or 0} ({games[1] or 0} analysed)",
                 f"cards due {due}   puzzles {'%d' % pz if pz else 'not imported'}   puzzle rating {prating:.0f}"]
        mp = rep.get("maia", {})
        if "all" in mp:
            per = "  ".join(f"{p} ~{mp[p]['style_rating']}" for p in ("opening", "middlegame", "endgame") if p in mp)
            lines.append(f"plays like (Maia): {per}")
        self.query_one("#profile", Static).update("\n".join(lines))
        txt = "[b]Today's advice[/b]\n\n" + "\n\n".join(f"[b]• {a.title}[/b]\n  {a.detail}" for a in adv[:4])
        self.query_one("#advice", Static).update(txt)

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.app.route(event.option.id)

    def action_sync(self) -> None:
        self.app.route("sync")


class SettingsScreen(Screen):
    BINDINGS = [Binding("escape", "app.pop_screen", "Back")]

    def compose(self) -> ComposeResult:
        cfg = self.app.hub.cfg
        override = db.kv_get(self.app.hub.db(), "rating_override") or ""
        yield Header()
        with VerticalScroll():
            for key, label, val in (("lichess_user", "lichess username", cfg.lichess_user),
                                    ("chesscom_user", "chess.com username", cfg.chesscom_user),
                                    ("rating", "rating override (blank = from your games)", str(override)),
                                    ("threads", "engine threads", str(cfg.threads))):
                yield Label(label)
                yield Input(val, id=key)
            yield Button("Save", id="save", variant="primary")
        yield Footer()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        hub = self.app.hub
        cfg = hub.cfg
        cfg.set("lichess_user", self.query_one("#lichess_user", Input).value.strip())
        cfg.set("chesscom_user", self.query_one("#chesscom_user", Input).value.strip())
        th = self.query_one("#threads", Input).value.strip()
        if th.isdigit():
            cfg.set("threads", th)
        cfg.save()
        r = self.query_one("#rating", Input).value.strip()
        db.kv_set(hub.db(), "rating_override", int(r) if r.isdigit() else None)
        self.app.notify("Saved")
        self.app.pop_screen()


class AdviceScreen(Screen):
    BINDINGS = [Binding("escape", "app.pop_screen", "Back")]

    def __init__(self, items: list[advice_mod.Advice]):
        super().__init__()
        self.items = items

    def compose(self) -> ComposeResult:
        yield Header()
        opts = [Option(Text.assemble((a.title, "bold"), "\n", (a.detail, "")), id=f"{i}")
                for i, a in enumerate(self.items)]
        opts.append(Option(Text("Ask the AI coach for a written plan (uses ANTHROPIC_API_KEY)", style="italic"),
                           id="llm"))
        yield OptionList(*opts)
        yield Footer()

    def on_mount(self) -> None:
        self.title = "Personal advice: pick one to train it"

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if event.option.id == "llm":
            self.app.route("coach")
            return
        a = self.items[int(event.option.id)]
        if a.action:
            self.app.route(a.action)


# ── app ──────────────────────────────────────────────────────────────────

class NixchessApp(App):
    TITLE = "nixchess"
    CSS = ".title { text-style: bold; padding: 1 1 0 1; }"

    def __init__(self, hub: Hub | None = None):
        super().__init__()
        self.hub = hub or Hub()
        self._explorer: Explorer | None = None

    def on_mount(self) -> None:
        self.push_screen(HomeScreen())

    def on_unmount(self) -> None:
        self.hub.close()

    def explorer(self, family: str | None = None) -> Explorer:
        if family:
            return Explorer(self.hub.db(), family=family)
        if self._explorer is None:
            self._explorer = Explorer(self.hub.db())
        return self._explorer

    def ask(self, title: str, options: list[tuple[str, str]], then: Callable[[str], None], sub: str = "") -> None:
        self.push_screen(Choice(title, options, sub), lambda v: v is not None and then(v))

    def play(self, mode: Mode) -> None:
        self.push_screen(PlayScreen(mode))

    # routing ---------------------------------------------------------------
    def route(self, action: str) -> None:
        key, _, arg = action.partition(":")
        handler = getattr(self, f"r_{key}", None)
        if handler:
            handler(arg)

    def r_quit(self, _):
        self.exit()

    def r_settings(self, _):
        self.push_screen(SettingsScreen())

    def r_sync(self, _):
        hub = self.hub

        def job(say, prog):
            if not (hub.cfg.lichess_user or hub.cfg.chesscom_user):
                say("Set your usernames in Settings first.")
                return
            say("downloading new games…")
            sync.import_new(hub, 100, say)
            say("analysing (Stockfish + Maia)…")
            sync.analyse_pending(hub, 300, log=say, progress=prog)
            self._explorer = None

        self.push_screen(TaskScreen("Sync & analyse", job))

    def r_advice(self, _):
        rep = report.build(self.hub.db(), 200)
        self.push_screen(AdviceScreen(advice_mod.build(rep)))

    def r_coach(self, _):
        from .. import llm
        rep = report.build(self.hub.db(), 100)
        self.push_screen(TextScreen("AI coach", lambda out: llm.stream(llm.coach_prompt(rep), self.hub.cfg.llm_model,
                                                                       out=out)))

    # bots
    def r_play(self, _):
        hub = self.hub
        r = hub.rating()
        rec = _bot_records(hub)
        maia = [(f"Maia {lv}  (human-like){'  ← your level' if lv == MaiaPool.nearest(r) else ''}{rec.get(f'Maia {lv}', '')}",
                 f"maia:{lv}") for lv in MAIA_LEVELS]
        sf = [(f"Stockfish {e}{rec.get(f'Stockfish {e}', '')}", f"sf:{e}") for e in (1320, 1500, 1700, 1900, 2100, 2400, 2800)]
        opts = [(f"Like your opponents: their openings, then Maia {MaiaPool.nearest(r)}", "mirror"),
                *maia, *sf, ("Stockfish full strength" + rec.get("Stockfish (full)", ""), "sf:max")]
        self.ask("Choose an opponent", opts, self._pick_color)

    def _pick_color(self, spec: str):
        self.ask("Play as", [("White", "w"), ("Black", "b"), ("Random", "r")],
                 lambda c: self._pick_start(spec, c))

    def _pick_start(self, spec: str, c: str):
        user = random.choice([chess.WHITE, chess.BLACK]) if c == "r" else c == "w"
        self.ask("Start from", [("The normal starting position", "std"),
                                ("A position from your openings (~8 moves in)", "mine")],
                 lambda s: self._start_bot(spec, user, s))

    def _start_bot(self, spec: str, user: chess.Color, start: str):
        hub = self.hub
        board = chess.Board()
        if start == "mine":
            board = _sample_line(self.explorer(), user, 16)
        if spec == "mirror":
            bot = MirrorBot(hub, self.explorer(), user)
        elif spec.startswith("maia"):
            bot = MaiaBot(hub, int(spec.split(":")[1]))
        else:
            arg = spec.split(":")[1]
            bot = StockfishBot(hub, None if arg == "max" else int(arg))
        self.play(BotGame(hub, bot, user, board))

    # openings from your games
    def r_openings(self, family: str):
        ex = self.explorer()
        if not (ex.games[True] or ex.games[False]):
            self.notify("No games yet: sync first.", severity="warning")
            return
        if family:
            fams = [(c, f, n) for c, f, n in ex.top_families() if f == family]
            color = fams[0][0] if fams else "white"
            self._start_openings(f"{color}|{family}")
            return
        opts = [(f"Random line from your White games ({ex.games[True]})", "white|"),
                (f"Random line from your Black games ({ex.games[False]})", "black|")]
        opts += [(f"{f} as {c} ({n} games)", f"{c}|{f}") for c, f, n in ex.top_families(k=14)]
        self.ask("Which openings?", opts, self._start_openings,
                 "Opponents play what your real opponents played; your moves are checked by Stockfish.")

    def _start_openings(self, v: str):
        color, fam = v.split("|", 1)
        ex = self.explorer(fam or None)
        self.play(OpeningPractice(self.hub, ex, color == "white", label=fam))

    # repertoire courses
    def r_gambit(self, _):
        con = self.hub.db()
        have = {r["name"]: r["id"] for r in con.execute("SELECT id, name FROM courses WHERE kind='opening'")}
        opts = [(f"{'✓ ' if f'Opening: {k}' in have else '  '}{k:<16} {c:<6} {line}", k) for k, (c, line) in PRESETS.items()]
        self.ask("Learn an opening (repertoire built from Stockfish + Maia at your rating)", opts, self._gambit)

    def _gambit(self, key: str):
        hub, con = self.hub, self.hub.db()
        name = f"Opening: {key}"
        row = con.execute("SELECT id FROM courses WHERE name=?", (name,)).fetchone()
        if row:
            self._drill_course(row["id"], name)
            return
        color, line = PRESETS[key]
        level = hub.rating()

        def job(say, prog):
            pool = hub.maia
            if pool is None:
                say("Maia nets missing: run `nixchess setup`.")
                return None
            say(f"Building {key} as {color}: Stockfish picks your moves, Maia {MaiaPool.nearest(level)} predicts "
                "your opponents. This takes a few minutes the first time.")
            b = Builder(hub.sf, pool.get(level), chess.WHITE if color == "white" else chess.BLACK, depth=16,
                        my_moves=6, log=say)
            tree = b.build(parse_line(line))
            courses.build_opening(hub.db(), name, tree, {"start": line, "color": color, "level": level,
                                                         "pgn": to_pgn(tree, name)})
            return hub.db().execute("SELECT id FROM courses WHERE name=?", (name,)).fetchone()["id"]

        def then(cid):
            if cid:
                self.pop_screen()
                self._drill_course(cid, name)

        self.push_screen(TaskScreen(f"Building {name}", job, then))

    def _drill_course(self, cid: int, name: str, new: int = 15):
        cards = due_cards(self.hub.db(), [cid], new)
        if not cards:
            self.notify(f"{name}: nothing due right now. Come back later.")
            return
        self.play(CardDrill(self.hub, cards, name))

    # puzzles
    def r_puzzles(self, themes: str):
        con = self.hub.db()
        if not puzzles.count(con):
            self.ask("The lichess puzzle database isn't imported yet",
                     [("Import it now (~300 MB download, a few minutes)", "yes"), ("Not now", "no")],
                     lambda v: v == "yes" and self._import_puzzles(themes))
            return
        if themes:
            self.play(PuzzleDrill(self.hub, themes.split(), f"Puzzles: {themes}"))
            return
        weak = puzzles.weak_themes(report.build(con, 200))
        opts = [("Adaptive mix", ""), (f"Your weak spots: {' '.join(weak) or '(sync games first)'}", " ".join(weak)),
                ("Mates (mate in 1-3)", "mateIn1 mateIn2 mateIn3"), ("Endgame tactics", "endgame"),
                ("Learn a theme…", "?")]
        self.ask("Puzzles", opts, self._puzzle_mode)

    def _puzzle_mode(self, v: str):
        if v == "?":
            self.ask("Learn a theme: read the idea, then solve", [(f"{k}: {t}", k) for k, t in puzzles.LESSONS.items()],
                     lambda k: self.play(PuzzleDrill(self.hub, [k], f"Learn: {k}")))
            return
        self.play(PuzzleDrill(self.hub, v.split() if v else None, "Puzzles" + (f": {v}" if v else "")))

    def _import_puzzles(self, themes: str):
        hub = self.hub
        r = hub.rating()

        def job(say, prog):
            return courses.import_puzzles(hub.db(), None, r - 500, r + 500, log=say)

        self.push_screen(TaskScreen("Import lichess puzzles", job,
                                    lambda n: (self.pop_screen(), self.r_puzzles(themes))))

    # endgames
    def r_endgames(self, _):
        con = self.hub.db()
        res = endgames.results(con)
        own = endgames.own_endgames(con)
        opts = []
        for e in endgames.CURRICULUM:
            ok, tries = res.get(e.id, (0, 0))
            mark = "✓" if ok else ("✗" if tries else " ")
            opts.append((f"{mark} {e.category:<14} {e.name}  ({'win' if e.goal == 'win' else 'hold the draw'} as {e.side})",
                         e.id))
        if own:
            opts.append((f"  From your games: {len(own)} endgames you went wrong in", "own"))
        self.ask("Endgames: play them against full-strength Stockfish", opts, self._endgame)

    def _endgame(self, v: str):
        if v == "own":
            own = endgames.own_endgames(self.hub.db())
            self.ask("Endgames from your games", [(f"{e.name}  ({e.goal})", e.id) for e in own],
                     lambda i: self._attempt(next(e for e in own if e.id == i)))
            return
        self._attempt(endgames.BY_ID[v])

    def _attempt(self, eg):
        self.play(endgame_attempt(self.hub, eg))

    # situations
    def r_situations(self, kind: str):
        if kind:
            return self._situation(kind)
        self.ask("Situations from your games", [
            ("Your mistakes: find the move you missed (spaced repetition)", "mistakes"),
            ("Repeat offenders: positions where you erred more than once", "repeat"),
            ("Convert winning positions you threw away (vs Stockfish)", "convert"),
            ("Opening practice corrections", "opening_practice"),
            ("Puzzle mistakes", "puzzle_mistakes")], self._situation)

    def _situation(self, kind: str):
        con = self.hub.db()
        if kind == "mistakes":
            courses.build_mistakes(con)
            self._drill_named("My mistakes")
        elif kind == "repeat":
            courses.build_repeated(con)
            self._drill_named("Repeat offenders")
        elif kind == "opening_practice":
            self._drill_named("Opening practice")
        elif kind == "puzzle_mistakes":
            self._drill_named("Puzzle mistakes")
        elif kind == "convert":
            pos = convert_positions(self.hub)
            if not pos:
                self.notify("No thrown wins found (sync more games?)")
                return
            self.ask("Convert these", [(e.name, e.id) for e in pos],
                     lambda i: self._attempt(next(e for e in pos if e.id == i)))

    def _drill_named(self, name: str):
        row = self.hub.db().execute("SELECT id FROM courses WHERE name=?", (name,)).fetchone()
        if not row:
            self.notify(f"{name}: no cards yet.")
            return
        self._drill_course(row["id"], name, 20)

    def r_review(self, _):
        con = self.hub.db()
        ids = [r[0] for r in con.execute("SELECT id FROM courses")]
        cards = due_cards(con, ids, 10) if ids else []
        if not cards:
            self.notify("Nothing due. Nice.")
            return
        self.play(CardDrill(self.hub, cards, "Due reviews"))


def _bot_records(hub: Hub) -> dict[str, str]:
    rows = hub.db().execute("SELECT white, black, user_color, result FROM games WHERE source='bot'").fetchall()
    agg: dict[str, list[float]] = {}
    for r in rows:
        opp = r["black"] if r["user_color"] == "white" else r["white"]
        s = report.user_score(r["result"], r["user_color"])
        if s is not None:
            agg.setdefault(opp, []).append(s)
    return {k: f"   you: {sum(v):g}/{len(v)}" for k, v in agg.items()}


def _sample_line(ex: Explorer, me: chess.Color, plies: int, rng=random) -> chess.Board:
    b = chess.Board()
    for _ in range(plies):
        node = ex.node(b, me)
        if not node:
            break
        counts = node.mine if b.turn == me else node.theirs
        if not counts:
            break
        moves, ws = zip(*counts.items())
        mv = chess.Move.from_uci(rng.choices(moves, ws)[0])
        if mv not in b.legal_moves:
            break
        b.push(mv)
    if b.turn != me and b.move_stack:  # hand the move to you
        b.pop()
    return b


def run() -> None:
    NixchessApp().run()
