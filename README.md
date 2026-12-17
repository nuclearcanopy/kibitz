# nixchess

Terminal chess trainer. Run `nixchess` and you get a full-screen app where you:

- **Play bots**: Maia 1100-1900 (human-like, trained on lichess games), Stockfish at a chosen Elo, or a bot
  that opens exactly like *your* real opponents did, then continues as Maia at your level.
- **Practise the openings you actually face**: random lines sampled from your own lichess/chess.com games.
  Opponents play what your opponents really played (smoothed with Maia); Stockfish judges each of your moves
  and makes you retry the bad ones, which go into a review deck.
- **Learn an opening**: Halász, Danish, Englund, Stafford and 17 other gambits/presets, built as a repertoire
  (Stockfish for your moves, Maia for theirs) and drilled with spaced repetition.
- **Solve puzzles**: the lichess puzzle DB, adaptive rating, your weakest themes first, a short lesson per theme.
- **Train endgames**: 19 textbook positions (basic mates, opposition, Lucena, Philidor, Q vs P...) played
  against full Stockfish with a win/draw goal, plus endgames and thrown wins from your own games.
- **Drill situations from your games**: every mistake becomes a "find the move" card; repeat offenders;
  "play it out from here" against Stockfish.
- **Get personal advice**: rule-based, from Stockfish + Maia analysis of your games (what costs you the most,
  which tactics you miss, which openings you score badly in). An LLM write-up is optional.

Everything is algorithmic; Claude is only used if you ask the coach for prose.

## Install

```sh
nix run github:nuclearcanopy/nixchess -- --help        # or, from a checkout:
nix build .#nixchess && ./result/bin/nixchess --help
nix develop                                   # dev shell: python, stockfish, lc0, pytest
```

`nixchess` ships Stockfish built for `x86-64-bmi2` (about 2x faster than the
nixpkgs default); use `.#nixchess-portable` on pre-Haswell CPUs.

## Quick start

```sh
nixchess setup --lichess-user YOU --chesscom-user YOU   # downloads Maia nets
nixchess sync                         # fetch + analyse your games (also in the app)
nixchess                              # the app
```

In the app: type moves (`e4`, `Nf3`, `e7e8q`) or click squares. With the move box empty, single keys are
commands: `?` hint, `u` take back, `n` next, `s` show solution, `p` play on from here, `r` resign,
`v` review a finished game, `t` flip, `esc` back.

### CLI

```sh
nixchess import lichess --max 100
nixchess import chesscom --max 100
nixchess analyze --limit 100          # ~10 s/game at depth 18 on 22 workers
nixchess report                       # weakness profile
nixchess course build plan            # builds the courses your report calls for
nixchess opening build halasz         # repertoire course (see `nixchess opening presets`)
nixchess train                        # drill everything due
```

Optional:

```sh
nixchess puzzles import               # lichess puzzle DB, filtered to your rating (+-400)
nixchess review 12                    # one game's mistakes, with Maia likelihoods
ANTHROPIC_API_KEY=... nixchess coach  # written report + 2-week plan from your profile
ANTHROPIC_API_KEY=... nixchess explain 12 37
```

## How it works

| Piece | Method |
|---|---|
| Move quality | Stockfish eval before/after every move, lichess win% model; inaccuracy/mistake/blunder at 5/10/15 win% lost |
| Motifs | Rule-based tagger on the engine's best line and refutation: hanging piece, fork, pin, skewer, discovered attack, promotion, missed/allowed mate, back-rank and smothered patterns, only-move, spoiled win, time trouble |
| Style rating | Log-likelihood of your moves under each Maia net, per game phase ("your endgame plays like 1300") |
| Typical vs oversight | Maia probability of your blunder: common human error at your level vs. a one-off |
| Repeat offenders | Same position, same mistake across games |
| Opening repertoire | Your moves: Stockfish (or `--style practical`: among near-equal moves, the one Maia-level opponents score worst against). Their moves: Maia's predicted distribution at your rating, covering ~80% of games plus the engine's critical defence. Exportable as PGN for a lichess study |
| Drills | SM-2 spaced repetition; alternative moves accepted when Stockfish agrees they're as good (repertoire cards insist on your repertoire move) |

## Commands

`setup`, `config`, `import {lichess,chesscom,pgn}`, `analyze`, `games`, `review`,
`report [--json]`, `opening {build,presets,export}`, `course {list,build,delete,motifs}`,
`puzzles import`, `train`, `coach`, `explain`. Run `nixchess <cmd> -h` for options.

Course builders: `mistakes [--phase P] [--min-class C]`, `mates`, `repeat`,
`motif --tag TAG`, `plan`.

## Data

Config `~/.config/nixchess/config.toml`, data (SQLite, Maia nets)
`~/.local/share/nixchess/`. Set `NIXCHESS_HOME` to keep both in one directory.

## Tests

```sh
nix develop -c pytest          # NIXCHESS_TEST_MAIA=<dir with maia-1500.pb.gz> enables the Maia test
```

## License

AGPL-3.0-or-later. See [LICENSE](LICENSE).
