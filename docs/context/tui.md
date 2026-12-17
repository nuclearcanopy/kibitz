# TUI (Rust, ratatui)

- Rewritten from Python/Textual on 2026-12-17 after feedback: colour, tiny pieces, drag-and-drop
  and an unclear "learning mode" made it unusable. Keep it monochrome (only REVERSED/BOLD
  modifiers, no colours; a test asserts every cell is Color::Reset), ASCII only, no drag.
- Flow (app.rs): menu -> book (opponent follows the preset, or with Tab=declined avoids its
  last book move via `Job::Opp.avoid`) -> coached plies until
  max(2 * coach_moves, book + 8) -> quiet game vs Maia -> review with left/right.
- All engine I/O is on the worker thread (worker.rs); the UI sends `Job`s and applies `Reply`s.
  Replies carry the move list they were computed for; anything not matching the current game
  (after undo) is dropped, so undo never needs to cancel jobs.
- Command keys only fire with an empty input box and must never start a move: avoid a-h,
  n b r q k o x. Current set: u s l w m t ? Esc.
- Pixel board (pixel.rs, kitty graphics, 2026-12-17 request): 24px squares, 16px sprites with
  highlight/shade and a 2px drop shadow, greys only. One art pixel = one font pixel: scale is
  cell px / GohuFont cell (6x11 or 8x14); never downscaled, ASCII fallback if it doesn't fit.
  Image id 1 is re-sent only when a hash of position+marks+place changes; hidden for menu/help.
  Disabled under tmux (no passthrough). Mouse maps cells to pixels via BoardGeom.px.
- ASCII sizes: big 7x3 art (>= 92x30), medium 5x2 art (>= 74x21), else letters. Light squares
  are reverse video; black pieces are '#'-filled, white hollow.
- Time travel: Left/Right set Play.view; a move in a past position (your turn) calls
  rewind_to(view), dropping later moves and their analysis. Cursor moves need Shift+arrows.
- Opponent moves never spoil the punishment: the coach says "mistake, find it" and `s` shows it.
