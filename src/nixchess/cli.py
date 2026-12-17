"""nixchess command line."""
from __future__ import annotations

import argparse
import contextlib
import json
import shutil
import sys
from pathlib import Path

import chess

from . import config as config_mod
from . import courses, db, fetch, report
from .analyze import analyze_game
from .engines import MaiaPool, Stockfish, StockfishPool, download_maia
from .motifs import TAGS
from .openings import PRESETS, Builder, parse_line, to_pgn
from .drill import Judge
from .train import course_stats, session


def _cfg_db():
    cfg = config_mod.load()
    return cfg, db.connect(cfg.db_path)


@contextlib.contextmanager
def _stockfish(cfg, threads=None):
    sf = Stockfish(cfg.stockfish, threads or cfg.threads, cfg.hash_mb)
    try:
        yield sf
    finally:
        sf.close()


@contextlib.contextmanager
def _maia(cfg, enabled=True):
    pool = MaiaPool(cfg.lc0, cfg.maia_dir) if enabled and shutil.which(cfg.lc0) else None
    try:
        yield pool
    finally:
        if pool:
            pool.close()


# ── commands ─────────────────────────────────────────────────────────────

def cmd_setup(a):
    cfg = config_mod.load()
    for k in ("lichess_user", "chesscom_user", "rating", "aliases"):
        v = getattr(a, k)
        if v is not None:
            cfg.set(k, str(v))
    print(f"config: {cfg.save()}")
    for exe in (cfg.stockfish, cfg.lc0):
        print(f"{exe:<10} {shutil.which(exe) or 'NOT FOUND (install it or set the path with `nixchess config`)'}")
    if shutil.which(cfg.stockfish):
        with _stockfish(cfg, 1) as sf:
            print(f"engine: {sf.name}")
    if not a.no_maia:
        download_maia(cfg.maia_dir)
        print(f"maia nets: {', '.join(map(str, MaiaPool(cfg.lc0, cfg.maia_dir).available()))}")


def cmd_config(a):
    cfg = config_mod.load()
    if a.key:
        cfg.set(a.key, a.value)
        cfg.save()
    for k, v in vars(cfg).items():
        print(f"{k} = {v}")
    print(f"# data: {cfg.data_dir}")


def cmd_import(a):
    cfg, con = _cfg_db()
    names = cfg.usernames()
    if a.source == "lichess":
        user = a.user or cfg.lichess_user or sys.exit("no lichess user: pass --user or run `nixchess setup --lichess-user`")
        names.add(user.lower())
        pgns = fetch.lichess_pgns(user, a.max, a.perf)
    elif a.source == "chesscom":
        user = a.user or cfg.chesscom_user or sys.exit("no chess.com user: pass --user or run `nixchess setup --chesscom-user`")
        names.add(user.lower())
        pgns = fetch.chesscom_pgns(user, a.max)
    else:
        if not a.file:
            sys.exit("pgn import needs a file")
        if a.user:
            names.add(a.user.lower())
        pgns = fetch.file_pgns(Path(a.file))
    added, skipped = fetch.store(con, a.source, pgns, names)
    print(f"imported {added} games ({skipped} skipped/duplicates)")
    orphan = con.execute("SELECT COUNT(*) FROM games WHERE user_color IS NULL").fetchone()[0]
    if orphan:
        print(f"note: {orphan} games don't match your usernames ({', '.join(sorted(names)) or 'none set'}); "
              "they are stored but not analysed. Add names with `nixchess config aliases name1,name2`.")


def cmd_analyze(a):
    cfg, con = _cfg_db()
    if a.game:
        ids = [a.game]
    else:
        q = "SELECT id FROM games WHERE user_color IS NOT NULL" + ("" if a.redo else " AND analyzed = 0")
        ids = [r[0] for r in con.execute(q + " ORDER BY date DESC, id DESC LIMIT ?", (a.limit,))]
    if not ids:
        print("nothing to analyse")
        return
    pool = StockfishPool(cfg.stockfish, cfg.threads, cfg.hash_mb)
    with contextlib.closing(pool) as sf, _maia(cfg, not a.no_maia) as maia:
        print(f"{sf.name}: {len(sf.engines)} parallel workers, depth {a.depth or cfg.depth}", file=sys.stderr)
        if maia is not None and not maia.available():
            print("maia nets missing (run `nixchess setup`); continuing with Stockfish only")
            maia = None
        for n, gid in enumerate(ids, 1):
            g = con.execute("SELECT white, black, opening FROM games WHERE id=?", (gid,)).fetchone()
            label = f"[{n}/{len(ids)}] game {gid}: {g['white']} - {g['black']} ({g['opening'] or '?'})"

            def prog(i, total, label=label):
                if i % 10 == 0 or i == total:
                    print(f"\r{label}  {i}/{total}", end="", file=sys.stderr, flush=True)

            plies = analyze_game(con, gid, sf, maia, cfg.rating, a.depth or cfg.depth, prog)
            print(f"\r{label}  {plies} plies done", file=sys.stderr)


def cmd_games(a):
    _, con = _cfg_db()
    rows = con.execute("SELECT * FROM games ORDER BY date DESC, id DESC LIMIT ?", (a.limit,)).fetchall()
    for g in rows:
        mark = "✓" if g["analyzed"] else " "
        print(f"{g['id']:>5} {mark} {g['date'] or '':<10} {g['white'][:18]:<18} {g['black'][:18]:<18} "
              f"{g['result']:<7} {g['time_control'] or '':<8} {(g['opening'] or '')[:40]}")


def cmd_review(a):
    _, con = _cfg_db()
    g = con.execute("SELECT * FROM games WHERE id=?", (a.game,)).fetchone()
    if not g:
        sys.exit("no such game")
    moves = con.execute("SELECT * FROM moves WHERE game_id=? ORDER BY ply", (a.game,)).fetchall()
    if not moves:
        sys.exit("game not analysed yet: run `nixchess analyze --game N`")
    print(f"{g['white']} - {g['black']}  {g['result']}  {g['opening'] or ''}")
    sym = {"inaccuracy": "?!", "mistake": "?", "blunder": "??"}
    for m in moves:
        if not a.all and not (m["is_user"] and m["class"] in sym):
            continue
        no = report._moveno(m["ply"])
        maia = db.jl(m["maia"], {})
        mp = ""
        if maia:
            elo = g["white_elo"] if g["user_color"] == "white" else g["black_elo"]
            lv = MaiaPool.nearest(elo or config_mod.load().rating)
            mp = f"  maia{lv}: {100 * maia.get(str(lv), 0):.0f}%"
        print(f"{m['ply']:>4} {no}{m['san']}{sym.get(m['class'], ''):<3} {m['wp_before']:>5.1f}% → {m['wp_after']:>5.1f}%"
              f"  best {m['best_san']:<7}{mp}  {', '.join(db.jl(m['motifs'], []))}")


def cmd_report(a):
    _, con = _cfg_db()
    rep = report.build(con, a.last)
    print(json.dumps(rep, indent=1) if a.json else report.render(rep))


def cmd_opening(a):
    cfg, con = _cfg_db()
    if a.action == "presets":
        for k, (color, line) in PRESETS.items():
            print(f"{k:<16} {color:<6} {line}")
        return
    if a.action == "export":
        row = con.execute("SELECT meta FROM courses WHERE name=? AND kind='opening'", (a.name,)).fetchone()
        if not row:
            sys.exit("no such opening course")
        print(json.loads(row["meta"]).get("pgn", ""))
        return
    key = a.name.lower()
    if a.moves:
        line, color = a.moves, a.color or "white"
    elif key in PRESETS:
        color, line = PRESETS[key]
        color = a.color or color
    else:
        sys.exit(f"unknown preset {a.name!r}; pass --moves 'e4 e5 ...' or see `nixchess opening presets`")
    start = parse_line(line)
    level = a.level or cfg.rating
    side = chess.WHITE if color == "white" else chess.BLACK
    with _stockfish(cfg) as sf, _maia(cfg) as pool:
        if pool is None or not pool.available():
            sys.exit("opening builder needs lc0 + Maia nets (run `nixchess setup`)")
        b = Builder(sf, pool.get(level), side, depth=a.depth, my_moves=a.my_moves, coverage=a.coverage,
                    max_branch=a.branch, style=a.style, log=print if a.verbose else None)
        print(f"building {a.name} as {color}, opponents modelled by Maia-{MaiaPool.nearest(level)} ...")
        tree = b.build(start)
    name = f"Opening: {a.name}"
    pgn = to_pgn(tree, name)
    courses.build_opening(con, name, tree, {"start": line, "color": color, "level": level, "pgn": pgn})
    n = con.execute("SELECT COUNT(*) FROM cards k JOIN courses c ON c.id = k.course_id WHERE c.name = ?",
                    (name,)).fetchone()[0]
    print(f"{name}: {tree.positions} positions, {n} cards (transpositions merged)")
    if a.pgn:
        Path(a.pgn).write_text(pgn)
        print(f"wrote {a.pgn} (importable into a lichess study)")


def cmd_course(a):
    cfg, con = _cfg_db()
    if a.action == "list":
        for c in course_stats(con):
            print(f"{c['id']:>3} {c['name'][:44]:<44} {c['kind']:<9} cards {c['cards']:>4}  new {c['new'] or 0:>4}"
                  f"  due {c['due'] or 0:>4}  learned {c['learned'] or 0:>4}")
        return
    if a.action == "delete":
        con.execute("DELETE FROM courses WHERE name=?", (a.arg,))
        con.commit()
        return
    if a.action == "motifs":
        for t, (d, themes) in TAGS.items():
            print(f"{t:<20} {d:<46} {' '.join(themes)}")
        return
    what = a.arg
    r = a.rating or cfg.rating
    if what == "mistakes":
        n = courses.build_mistakes(con, phase=a.phase, min_class=a.min_class,
                                   name="My mistakes" + (f" ({a.phase})" if a.phase else ""))
    elif what == "mates":
        n = courses.build_mates(con, rating=r, puzzles=a.puzzles)
    elif what == "repeat":
        n = courses.build_repeated(con)
    elif what == "motif":
        if not a.tag:
            sys.exit("motif course needs --tag (see `nixchess course motifs`)")
        n = courses.build_motif(con, a.tag, r, a.puzzles)
    elif what == "plan":
        return _plan(con, cfg, r, a.puzzles)
    else:
        sys.exit("build what? mistakes | mates | repeat | motif | plan")
    print(f"{n} cards added/updated")


SKIP_PLAN = {"positional", "time_trouble", "conversion", "endgame_technique", "only_move"}


def _plan(con, cfg, rating, puzzles):
    rep = report.build(con, 200)
    if not rep.get("games"):
        sys.exit("no analysed games yet")
    print(f"mistakes: {courses.build_mistakes(con)} cards")
    print(f"mates: {courses.build_mates(con, rating=rating, puzzles=puzzles)} cards")
    print(f"repeat offenders: {courses.build_repeated(con)} cards")
    tactical = [m for m in rep["motifs"] if m["tag"] not in SKIP_PLAN][:3]
    for m in tactical:
        print(f"motif {m['tag']}: {courses.build_motif(con, m['tag'], rating, puzzles)} cards "
              f"({m['count']} times, {m['winpct_lost']} win% lost)")
    if not con.execute("SELECT 1 FROM puzzles LIMIT 1").fetchone():
        print("tip: `nixchess puzzles import` adds lichess puzzles to motif/mate courses")
    bad = [o for o in rep["openings"] if o["games"] >= 3 and (o["score_pct"] < 45 or o["opening_errors"] >= o["games"])]
    if bad:
        print("\nOpenings worth a repertoire course (`nixchess opening build NAME --moves '...'`):")
        for o in bad[:5]:
            print(f"  {o['name']}: {o['games']} games, {o['score_pct']}% score, {o['opening_errors']} opening errors")
    for ph, d in rep["phases"].items():
        if d["per100"]["blunder"] >= 3:
            print(f"phase {ph}: {d['per100']['blunder']} blunders/100 moves, try `nixchess course build mistakes --phase {ph}`")


def cmd_puzzles(a):
    cfg, con = _cfg_db()
    r = a.rating or cfg.rating
    n = courses.import_puzzles(con, a.file, r - a.band, r + a.band)
    print(f"kept {n} puzzles rated {r - a.band}-{r + a.band}")


def cmd_train(a):
    cfg, con = _cfg_db()
    stats = course_stats(con)
    if not stats:
        sys.exit("no courses yet: `nixchess course build plan` or `nixchess opening build halasz`")
    if a.courses:
        ids = []
        for c in a.courses:
            match = [s["id"] for s in stats if str(s["id"]) == c or c.lower() in s["name"].lower()]
            if not match:
                sys.exit(f"no course matching {c!r}")
            ids += match
    else:
        ids = [s["id"] for s in stats]
    sf_ctx = _stockfish(cfg, max(1, cfg.threads // 2)) if not a.no_engine and shutil.which(cfg.stockfish) \
        else contextlib.nullcontext(None)
    with sf_ctx as sf:
        session(con, ids, Judge(sf.analyse if sf else None, a.depth), new_limit=a.new)


def cmd_coach(a):
    from . import llm
    cfg, con = _cfg_db()
    rep = report.build(con, a.last)
    if not rep.get("games"):
        sys.exit("no analysed games yet")
    llm.stream(llm.coach_prompt(rep, a.focus), a.model or cfg.llm_model)


def cmd_explain(a):
    from . import llm
    cfg, con = _cfg_db()
    m = con.execute("SELECT * FROM moves WHERE game_id=? AND ply=?", (a.game, a.ply)).fetchone()
    if not m:
        sys.exit("no such analysed move")
    b = chess.Board(m["fen"])
    lines = db.jl(m["lines"], [])

    def san_line(board, ucis):
        try:
            return board.variation_san([chess.Move.from_uci(u) for u in ucis])
        except ValueError:
            return ""

    after = b.copy()
    after.push_uci(m["uci"])
    facts = {
        "board_before": str(b), "fen": m["fen"], "side": "White" if b.turn else "Black", "phase": m["phase"],
        "played": report._moveno(m["ply"]) + m["san"], "classification": m["class"],
        "win_pct_before": m["wp_before"], "win_pct_after": m["wp_after"],
        "engine_lines": [{"move": ln["san"], "win_pct": ln["wp"], "mate": ln["mate"], "line": san_line(b, ln["pv"][:8])}
                         for ln in lines],
        "opponent_punishment": san_line(after, db.jl(m["refutation"], [])[:8]),
        "motifs": [TAGS.get(t, (t,))[0] for t in db.jl(m["motifs"], [])],
        "maia_prob_of_played_by_rating": db.jl(m["maia"], {}),
    }
    llm.stream(llm.explain_prompt(facts), a.model or cfg.llm_model, effort="medium")


# ── parser ───────────────────────────────────────────────────────────────

def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="nixchess", description="Chess coach: Stockfish + Maia analysis and drills")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("tui", help="interactive app (default when run without arguments)")
    s.set_defaults(fn=cmd_tui)

    s = sub.add_parser("sync", help="download new games from your accounts and analyse them")
    s.add_argument("--max", type=int, default=100, help="games to fetch per account")
    s.add_argument("--limit", type=int, default=300, help="max games to analyse")
    s.add_argument("--depth", type=int)
    s.set_defaults(fn=cmd_sync)

    s = sub.add_parser("setup", help="save usernames/rating, check engines, download Maia nets")
    s.add_argument("--lichess-user", dest="lichess_user")
    s.add_argument("--chesscom-user", dest="chesscom_user")
    s.add_argument("--aliases", help="comma-separated extra names you play under")
    s.add_argument("--rating", type=int)
    s.add_argument("--no-maia", action="store_true")
    s.set_defaults(fn=cmd_setup)

    s = sub.add_parser("config", help="show or set config values")
    s.add_argument("key", nargs="?")
    s.add_argument("value", nargs="?")
    s.set_defaults(fn=cmd_config)

    s = sub.add_parser("import", help="import games")
    s.add_argument("source", choices=["lichess", "chesscom", "pgn"])
    s.add_argument("file", nargs="?")
    s.add_argument("--user", help="username (or your name in a PGN)")
    s.add_argument("--max", type=int, default=50)
    s.add_argument("--perf", help="lichess perf type: bullet, blitz, rapid, classical, correspondence")
    s.set_defaults(fn=cmd_import)

    s = sub.add_parser("analyze", help="run Stockfish + Maia over your games")
    s.add_argument("--limit", type=int, default=20)
    s.add_argument("--game", type=int)
    s.add_argument("--depth", type=int)
    s.add_argument("--redo", action="store_true", help="re-analyse already analysed games")
    s.add_argument("--no-maia", action="store_true")
    s.set_defaults(fn=cmd_analyze)

    s = sub.add_parser("games", help="list games")
    s.add_argument("--limit", type=int, default=30)
    s.set_defaults(fn=cmd_games)

    s = sub.add_parser("review", help="show a game's mistakes (or every move with --all)")
    s.add_argument("game", type=int)
    s.add_argument("--all", action="store_true")
    s.set_defaults(fn=cmd_review)

    s = sub.add_parser("report", help="weakness profile across analysed games")
    s.add_argument("--last", type=int)
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_report)

    s = sub.add_parser("opening", help="build repertoire courses (Stockfish for you, Maia for them)")
    s.add_argument("action", choices=["build", "presets", "export"])
    s.add_argument("name", nargs="?", default="")
    s.add_argument("--moves", help="defining line in SAN, e.g. 'e4 e5 d4 exd4 f4'")
    s.add_argument("--color", choices=["white", "black"])
    s.add_argument("--level", type=int, help="opponent rating for Maia (default: your rating)")
    s.add_argument("--my-moves", dest="my_moves", type=int, default=8, help="how many of your moves deep")
    s.add_argument("--depth", type=int, default=18, help="Stockfish depth")
    s.add_argument("--coverage", type=float, default=0.8, help="share of opponent replies to cover per node")
    s.add_argument("--branch", type=int, default=4, help="max opponent replies per node")
    s.add_argument("--style", choices=["best", "practical"], default="best",
                   help="practical: among near-equal moves pick the one Maia-level opponents score worst against")
    s.add_argument("--pgn", help="also write the repertoire as PGN")
    s.add_argument("-v", "--verbose", action="store_true")
    s.set_defaults(fn=cmd_opening)

    s = sub.add_parser("course", help="list/build/delete courses")
    s.add_argument("action", choices=["list", "build", "delete", "motifs"])
    s.add_argument("arg", nargs="?", help="build: mistakes|mates|repeat|motif|plan; delete: course name")
    s.add_argument("--tag", help="motif tag for `build motif`")
    s.add_argument("--phase", choices=["opening", "middlegame", "endgame"])
    s.add_argument("--min-class", dest="min_class", choices=["inaccuracy", "mistake", "blunder"], default="mistake")
    s.add_argument("--rating", type=int)
    s.add_argument("--puzzles", type=int, default=100, help="lichess puzzles to add per course")
    s.set_defaults(fn=cmd_course)

    s = sub.add_parser("puzzles", help="import the lichess puzzle DB (filtered to your rating band)")
    s.add_argument("action", choices=["import"])
    s.add_argument("--file", help="local lichess_db_puzzle.csv(.zst); default: stream from lichess")
    s.add_argument("--rating", type=int)
    s.add_argument("--band", type=int, default=400)
    s.set_defaults(fn=cmd_puzzles)

    s = sub.add_parser("train", help="spaced-repetition drill session")
    s.add_argument("courses", nargs="*", help="course ids or name fragments (default: all)")
    s.add_argument("--new", type=int, default=20, help="max new cards this session")
    s.add_argument("--depth", type=int, default=14, help="engine depth for judging alternative moves")
    s.add_argument("--no-engine", action="store_true")
    s.set_defaults(fn=cmd_train)

    s = sub.add_parser("coach", help="[LLM] written coaching report from your profile")
    s.add_argument("--last", type=int, default=100)
    s.add_argument("--focus")
    s.add_argument("--model")
    s.set_defaults(fn=cmd_coach)

    s = sub.add_parser("explain", help="[LLM] explain one analysed move in words")
    s.add_argument("game", type=int)
    s.add_argument("ply", type=int)
    s.add_argument("--model")
    s.set_defaults(fn=cmd_explain)
    return p


def cmd_tui(a):
    from .tui.app import run
    run()


def cmd_sync(a):
    from . import sync
    from .service import Hub
    hub = Hub()
    try:
        sync.import_new(hub, a.max)
        sync.analyse_pending(hub, a.limit, a.depth,
                             progress=lambda i, n: print(f"\ranalysed {i}/{n}", end="", file=sys.stderr, flush=True))
        print(file=sys.stderr)
    finally:
        hub.close()


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        argv = ["tui"]
    a = parser().parse_args(argv)
    try:
        a.fn(a)
    except KeyboardInterrupt:
        print()
        sys.exit(130)


if __name__ == "__main__":
    main()
