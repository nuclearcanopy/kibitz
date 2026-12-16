# Analysis model

- Win% = lichess logistic on cp (clamped +-1000), mate = 0/100. Classes use lichess thresholds
  converted to win% points: inaccuracy 5, mistake 10, blunder 15. A missed mate-in-<=5 is raised to
  at least "mistake" so it reaches the mates course even when the position stays won.
- Eval after a move = negated eval of the next position (same analysis pass), so each position
  is searched once. User positions get multipv 3 (alternatives for drills, only-move detection).
- Motif tags (motifs.py) are heuristics on the first plies of the best line / refutation, with
  material swing over <=8 plies (even ply count). Non-tactical errors fall back to `positional`
  or `endgame_technique`; expect many of those below ~1800.
- Maia: lc0 with CSSLab maia-1100..1900 weights, `VerboseMoveStats` + `PolicyTemperature 1.0`,
  `go nodes 1`, policy parsed from `info string` lines. Full move history is sent so the net sees
  history planes. Raw UCI subprocess, not python-chess, because python-chess merges info strings.
- Phase: endgame if non-pawn material <= 26 (or queenless and <= 32); opening if ply < 24 and
  non-pawn material >= 56; else middlegame.
