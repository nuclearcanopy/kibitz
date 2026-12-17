# Analysis model

- Win% = lichess logistic on cp (clamped +-1000), mate = 0/100. Grades use lichess thresholds
  converted to win% points lost: inaccuracy 5, mistake 10, blunder 15; <1 point or the engine's top
  move = best. Missing a mate-in-<=5 is raised to at least "mistake".
- Eval after a move = 100 - win% of the next position (same analysis pass), so each position is
  searched once (`coach::verdict` takes before/after lines).
- Reasons are material-based: `game::material_swing` plays up to 8 plies (even count, so the
  recapture is included) of the refutation or best line. No motif tagger in the Rust rewrite.
- Maia: lc0 with CSSLab maia-1100..1900 weights, `VerboseMoveStats` + `PolicyTemperature 1.0`,
  `go nodes 1`, policy parsed from `info string ... (P: x%)` lines. Full move history is sent
  (`position startpos moves ...`) so the net sees history planes.
- Opponent move choice: coached phase samples moves with p >= 8% (shows you different lines);
  quiet game phase samples among moves within half of the top probability.
