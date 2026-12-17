# Engine performance

Measured 2026-12-16 on a Ryzen 9 5900X (24 threads), Stockfish 19, depth 14, startpos+3 moves:

- nixpkgs `stockfish` is built `ARCH=x86-64` (SSE2): ~530k nps single thread.
  `ARCH=x86-64-bmi2` (flake output `stockfish`): ~1.05M nps. Zen3 has fast PEXT, so bmi2 beats avx2 there.
- lc0/Maia is not a bottleneck: `go nodes 1` ~5 ms; idle lc0 processes use no CPU.

Rules (Rust app, 2026-12-17):
- One coach Stockfish (threads = cpus - 2) analyses each new position once, multipv 3, depth 16
  by default. Positions are short-lived in a trainer, so no eval cache.
- Fallback bot (no Maia net or lc0): a separate 1-thread Stockfish with UCI_LimitStrength, so the
  coach never toggles strength options mid-session.
