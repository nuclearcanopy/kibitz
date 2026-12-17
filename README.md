# nixchess

A minimal terminal opening trainer. Monochrome, keyboard first. In kitty (or WezTerm, Ghostty) the
board is grey pixel art with shaded pieces and drop shadows, drawn at your font's pixel size
(GohuFont's 6x11 / 8x14 cell grid); elsewhere it falls back to ASCII pieces.

1. Pick an opening (Italian, Ruy Lopez, London, Najdorf, Caro-Kann, a pile of gambits) or a free game.
2. Play the book line; the opponent follows it.
3. The coach (Stockfish) then explains every move for a while: which of your moves are good or bad and
   why (the refutation, material lost, the better move), how often players at your level choose each
   reply (Maia), and when the opponent blunders it tells you there is a punishment to find.
4. The coach goes quiet and you play the game to the end against Maia, a human-like engine at 1100-1900.
5. Review the finished game move by move with comments.

```
   ~uuu~  /\ ~~o~~ \^/ ~_+_~  o  ~~/\~ uuu   Italian Game: Quick development,
 8 ~|#|~ /#o ~(#)~ (#) ~(#)~ (#) ~/#o~ |#|   bishop aims at f7, castle early,
     o  ~~o~~  o  ~~o~~.   .~~o~~  o  ~~o~~  then c3 and d4.
 7  /#\ ~/#\~ /#\ ~/#\~     ~/#\~ /#\ ~/#\~  Book move here: Nf3
```
(`~` marks reverse-video light squares; black pieces are filled with `#`.)

## Install

```sh
nix run github:nuclearcanopy/nixchess          # or, from a checkout:
nix build && ./result/bin/nixchess
nixchess setup                                  # download the Maia nets (~1 MB each)
```

The Nix package puts Stockfish (built for `x86-64-bmi2`) and lc0 on PATH; use
`.#nixchess-portable` on pre-Haswell CPUs. Without Nix: `cargo build --release` with `stockfish`
and `lc0` installed. Without Maia nets or lc0, the opponent is Stockfish limited to the chosen Elo.

## Keys

| key | |
|---|---|
| type + Enter | a move in SAN or UCI: `e4`, `nf3`, `exd5`, `O-O`, `e7e8q` |
| click | a piece, then its square (shift+arrows + space do the same) |
| left / right | step through the game; play a move in a past position to replace yours (time travel) |
| `u` | take back |
| `s` | best move here, and why |
| `l` | candidate moves: which are good, which are bad, and why |
| `w` | Claude explains the last move in prose (needs `ant auth login` or `ANTHROPIC_API_KEY`) |
| `m` | mute / unmute the coach |
| `t` | restart the opening |
| Esc / `?` | menu / help |

In the menu, left/right sets the opponent rating, `d` downloads the Maia nets, and Tab picks
whether the opponent follows the book, declines it (a human alternative at their last book move,
e.g. Halasz Gambit declined: anything but 2...exd4), or randomly does either.

## Config

`~/.config/nixchess/config.toml` (all optional):

```toml
stockfish = "stockfish"
lc0 = "lc0"
depth = 16          # coach search depth
threads = 22
hash_mb = 256
level = 1500        # Maia rating, 1100..1900
coach_moves = 12    # full moves the coach talks through before the game goes quiet
model = "claude-opus-5-5"
graphics = "auto"  # "kitty" forces pixel art, "ascii" disables it
pixel_scale = 0     # screen pixels per art pixel; 0 = match the font
```

Data (Maia nets, finished games as PGN) lives in `~/.local/share/nixchess/`. Set `NIXCHESS_HOME`
to keep config and data in one directory. `nixchess check` shows what was found.

## Develop

```sh
nix develop -c cargo test     # the app test drives a real Stockfish when it is on PATH
```

The Python version (game import, reports, courses, puzzles, endgames) is in git history before
the Rust rewrite.

## License

AGPL-3.0-or-later.
