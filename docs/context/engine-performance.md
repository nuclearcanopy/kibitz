# Engine performance

Measured 2026-12-16 on a Ryzen 9 5900X (24 threads), Stockfish 19, depth 14, startpos+3 moves:

- nixpkgs `stockfish` is built `ARCH=x86-64` (SSE2): ~530k nps single thread.
  `ARCH=x86-64-bmi2` (flake output `stockfish`): ~1.05M nps. Zen3 has fast PEXT, so bmi2 beats avx2 there.
- One engine with 22 threads at depth 14 searched 1.02M nodes vs 52k single-threaded for the
  same result: Lazy SMP mostly duplicates work at review depths.
- Game review with one 22-thread engine: ~3.7 min/game (d14). With `StockfishPool`
  (22 x 1-thread engines, positions in parallel): ~8 s/game d14, ~10 s/game d18 incl. 9 Maia nets.

Rules:
- Game analysis: `StockfishPool` (workers = `threads` config). Hash is split across workers.
- Sequential deep work (opening builder, trainer judge): single multi-threaded `Stockfish`.
- lc0/Maia is not a bottleneck: `go nodes 1` ~5 ms; idle lc0 processes use no CPU.
- Opening builder (halasz, 6 own moves, d18, multipv 3): ~3.5 min, 196 positions. Candidate for
  parallelising sibling branches if it gets annoying.
