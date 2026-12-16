# kibitz

Terminal chess coach. Pulls your games from lichess / chess.com / PGN, analyses
every move with **Stockfish** and **Maia** (human-move models at 1100-1900),
finds the habits that cost you the most, and turns them into spaced-repetition
courses: your own mistakes, mates, tactical motifs, and opening repertoires
(including niche gambits like the Halász).

Everything is algorithmic. An LLM (Claude) is optional and only used to turn
the computed facts into prose (`coach`, `explain`).

## Install

```sh
nix run github:nuclearcanopy/kibitz -- --help        # or, from a checkout:
nix build .#kibitz && ./result/bin/kibitz --help
nix develop                                   # dev shell: python, stockfish, lc0, pytest
```

`kibitz` ships Stockfish built for `x86-64-bmi2` (about 2x faster than the
nixpkgs default); use `.#kibitz-portable` on pre-Haswell CPUs.

## Quick start

```sh
kibitz setup --lichess-user YOU --chesscom-user YOU --rating 1500   # downloads Maia nets
kibitz import lichess --max 100
kibitz import chesscom --max 100
kibitz analyze --limit 100          # ~10 s/game at depth 18 on 22 workers
kibitz report                       # weakness profile
kibitz course build plan            # builds the courses your report calls for
kibitz opening build halasz         # repertoire course (see `kibitz opening presets`)
kibitz train                        # drill everything due
```

Optional:

```sh
kibitz puzzles import               # lichess puzzle DB, filtered to your rating (+-400)
kibitz review 12                    # one game's mistakes, with Maia likelihoods
ANTHROPIC_API_KEY=... kibitz coach  # written report + 2-week plan from your profile
ANTHROPIC_API_KEY=... kibitz explain 12 37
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
`puzzles import`, `train`, `coach`, `explain`. Run `kibitz <cmd> -h` for options.

Course builders: `mistakes [--phase P] [--min-class C]`, `mates`, `repeat`,
`motif --tag TAG`, `plan`.

## Data

Config `~/.config/kibitz/config.toml`, data (SQLite, Maia nets)
`~/.local/share/kibitz/`. Set `KIBITZ_HOME` to keep both in one directory.

## Tests

```sh
nix develop -c pytest          # KIBITZ_TEST_MAIA=<dir with maia-1500.pb.gz> enables the Maia test
```

## License

AGPL-3.0-or-later. See [LICENSE](LICENSE).
