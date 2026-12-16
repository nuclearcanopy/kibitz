"""Algorithmic tactical motif tagging for mistakes (no LLM).

Each mistake gets tags describing what went wrong, derived from the engine's
best line (what you missed) and the refutation line (how you got punished).
Tag names mirror lichess puzzle themes where possible so the puzzle DB can be
used to drill them.
"""
from __future__ import annotations

import chess

from .engines import Line

VALUE = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9, chess.KING: 0}
SLIDERS = (chess.BISHOP, chess.ROOK, chess.QUEEN)
DIRS = {
    chess.BISHOP: [(1, 1), (1, -1), (-1, 1), (-1, -1)],
    chess.ROOK: [(1, 0), (-1, 0), (0, 1), (0, -1)],
}
DIRS[chess.QUEEN] = DIRS[chess.BISHOP] + DIRS[chess.ROOK]

# Tag -> (description, lichess puzzle themes for drilling)
TAGS: dict[str, tuple[str, list[str]]] = {
    "missed_mate": ("Missed a forced mate", ["mate"]),
    "allowed_mate": ("Allowed a forced mate", ["mate"]),
    "back_rank": ("Back-rank mate pattern", ["backRankMate"]),
    "smothered": ("Smothered mate pattern", ["smotheredMate"]),
    "hanging_piece": ("Left a piece hanging", ["hangingPiece"]),
    "missed_capture": ("Missed winning free material", ["hangingPiece"]),
    "allowed_fork": ("Walked into a fork", ["fork"]),
    "missed_fork": ("Missed a fork", ["fork"]),
    "allowed_pin": ("Walked into a pin", ["pin"]),
    "missed_pin": ("Missed a pin", ["pin"]),
    "allowed_skewer": ("Walked into a skewer", ["skewer"]),
    "missed_skewer": ("Missed a skewer", ["skewer"]),
    "allowed_discovered": ("Allowed a discovered attack", ["discoveredAttack"]),
    "missed_discovered": ("Missed a discovered attack", ["discoveredAttack"]),
    "allowed_promotion": ("Allowed a pawn to promote", ["promotion", "advancedPawn"]),
    "missed_promotion": ("Missed a promotion tactic", ["promotion", "advancedPawn"]),
    "only_move": ("Missed the only good move", ["defensiveMove"]),
    "conversion": ("Spoiled a winning position", ["crushing"]),
    "positional": ("Positional/strategic error (no direct tactic)", []),
    "endgame_technique": ("Endgame technique", ["endgame"]),
    "time_trouble": ("Mistake under time pressure", []),
}


def material(board: chess.Board, color: chess.Color) -> int:
    total = 0
    for pt, v in VALUE.items():
        total += v * (len(board.pieces(pt, color)) - len(board.pieces(pt, not color)))
    return total


def swing(board: chess.Board, pv: list[chess.Move], plies: int = 8) -> int:
    """Material change for board.turn after the PV settles (even ply count)."""
    me = board.turn
    n = min(len(pv), plies)
    if n >= 2 and n % 2:
        n -= 1
    b = board.copy(stack=False)
    start = material(b, me)
    for mv in pv[:n]:
        if mv not in b.legal_moves:
            break
        b.push(mv)
    return material(b, me) - start


def _valuable_targets(board: chess.Board, sq: chess.Square) -> list[chess.Square]:
    """Enemy pieces attacked from sq that are worth hitting: king, higher value, or undefended."""
    piece = board.piece_at(sq)
    if not piece:
        return []
    out = []
    for t in board.attacks(sq):
        tp = board.piece_at(t)
        if not tp or tp.color == piece.color:
            continue
        if tp.piece_type == chess.KING:
            out.append(t)
        elif VALUE[tp.piece_type] >= 3 and (
            VALUE[tp.piece_type] > VALUE[piece.piece_type] or not board.is_attacked_by(tp.color, t)
        ):
            out.append(t)
    return out


def is_fork(after: chess.Board, move: chess.Move) -> bool:
    return len(_valuable_targets(after, move.to_square)) >= 2


def pin_or_skewer(after: chess.Board, move: chess.Move) -> str | None:
    piece = after.piece_at(move.to_square)
    if not piece or piece.piece_type not in SLIDERS:
        return None
    f0, r0 = chess.square_file(move.to_square), chess.square_rank(move.to_square)
    for df, dr in DIRS[piece.piece_type]:
        seen: list[chess.Piece] = []
        f, r = f0 + df, r0 + dr
        while 0 <= f < 8 and 0 <= r < 8 and len(seen) < 2:
            p = after.piece_at(chess.square(f, r))
            if p:
                if p.color == piece.color:
                    break
                seen.append(p)
            f, r = f + df, r + dr
        if len(seen) < 2:
            continue
        front, back = seen
        fv = 100 if front.piece_type == chess.KING else VALUE[front.piece_type]
        bv = 100 if back.piece_type == chess.KING else VALUE[back.piece_type]
        if bv > fv and bv > VALUE[piece.piece_type] and front.piece_type != chess.PAWN:
            return "pin"
        if fv > bv and front.piece_type in (chess.KING, chess.QUEEN) and bv >= 3:
            return "skewer"
    return None


def is_discovered(before: chess.Board, move: chess.Move) -> bool:
    me = before.turn
    after = before.copy(stack=False)
    after.push(move)
    for sq in chess.SquareSet(before.occupied_co[me]):
        p = before.piece_at(sq)
        if sq == move.from_square or not p or p.piece_type not in SLIDERS:
            continue
        gained = after.attacks(sq) & ~before.attacks(sq)
        for t in gained:
            tp = after.piece_at(t)
            if tp and tp.color != me and (
                tp.piece_type == chess.KING or VALUE[tp.piece_type] > VALUE[p.piece_type]
                or (VALUE[tp.piece_type] >= 3 and not after.is_attacked_by(tp.color, t))
            ):
                return True
    return False


def mate_pattern(board: chess.Board, pv: list[chess.Move]) -> str | None:
    b = board.copy(stack=False)
    for mv in pv:
        if mv not in b.legal_moves:
            return None
        b.push(mv)
    if not b.is_checkmate():
        return None
    last = pv[-1]
    mater = b.piece_at(last.to_square)
    ksq = b.king(b.turn)
    if mater is None or ksq is None:
        return None
    back = 0 if b.turn == chess.WHITE else 7
    if mater.piece_type in (chess.ROOK, chess.QUEEN) and chess.square_rank(ksq) == back == chess.square_rank(last.to_square):
        return "back_rank"
    if mater.piece_type == chess.KNIGHT and all(
        (p := b.piece_at(s)) and p.color == b.turn for s in chess.SquareSet(chess.BB_KING_ATTACKS[ksq])
    ):
        return "smothered"
    return None


def _tactic_tags(board: chess.Board, line: list[chess.Move], prefix: str) -> set[str]:
    """Tags for the tactic that starts with line[0] played from board."""
    tags: set[str] = set()
    if not line or line[0] not in board.legal_moves:
        return tags
    mv = line[0]
    after = board.copy(stack=False)
    after.push(mv)
    if is_fork(after, mv):
        tags.add(f"{prefix}_fork")
    if ps := pin_or_skewer(after, mv):
        tags.add(f"{prefix}_{ps}")
    if is_discovered(board, mv):
        tags.add(f"{prefix}_discovered")
    b = board.copy(stack=False)
    for m in line[:4]:
        if m not in b.legal_moves:
            break
        if m.promotion and b.turn == board.turn:
            tags.add(f"{prefix}_promotion")
        b.push(m)
    return tags


def tag_mistake(
    before: chess.Board,
    played: chess.Move,
    lines: list[Line],
    refutation: list[chess.Move],
    mate_after: int | None,
    wp_before: float,
    wp_after: float,
    phase: str,
    low_clock: bool,
) -> list[str]:
    tags: set[str] = set()
    best = lines[0] if lines else None
    after = before.copy(stack=False)
    after.push(played)

    if best and best.mate is not None and best.mate > 0 and not (mate_after is not None and mate_after > 0):
        tags.add("missed_mate")
        if p := mate_pattern(before, best.pv):
            tags.add(p)
    if mate_after is not None and mate_after < 0 and not (best and best.mate is not None and best.mate < 0):
        tags.add("allowed_mate")
        if p := mate_pattern(after, refutation):
            tags.add(p)

    # Punishment: what the opponent does to you.
    if refutation:
        lost = swing(after, refutation)  # opponent POV gain
        if lost >= 2:
            opp = refutation[0]
            victim = after.piece_at(opp.to_square)
            attacker = after.piece_at(opp.from_square)
            if victim and attacker and victim.color == before.turn and (
                not after.is_attacked_by(before.turn, opp.to_square)
                or VALUE[attacker.piece_type] < VALUE[victim.piece_type]
            ):
                tags.add("hanging_piece")
            tags |= _tactic_tags(after, refutation, "allowed")

    # Opportunity: what you could have done.
    if best and best.move != played:
        gain = swing(before, best.pv)
        if gain >= 2 or "missed_mate" in tags:
            if before.is_capture(best.move):
                victim = before.piece_at(best.move.to_square)
                if victim and (
                    not before.is_attacked_by(victim.color, best.move.to_square)
                    or VALUE[before.piece_type_at(best.move.from_square) or chess.KING] < VALUE[victim.piece_type]
                ):
                    tags.add("missed_capture")
            tags |= _tactic_tags(before, best.pv, "missed")
        if len(lines) >= 2 and lines[0].wp - lines[1].wp >= 25:
            tags.add("only_move")

    if wp_before >= 80 and wp_after < 60:
        tags.add("conversion")
    if not tags & {t for t in TAGS if t not in ("conversion", "only_move", "time_trouble")}:
        tags.add("endgame_technique" if phase == "endgame" else "positional")
    if low_clock:
        tags.add("time_trouble")
    return sorted(tags)


def phase_of(board: chess.Board, ply: int) -> str:
    non_pawn = sum(
        VALUE[pt] * len(board.pieces(pt, c))
        for pt in (chess.KNIGHT, chess.BISHOP, chess.ROOK, chess.QUEEN)
        for c in chess.COLORS
    )
    if non_pawn <= 26 or (not board.pieces(chess.QUEEN, chess.WHITE) and not board.pieces(chess.QUEEN, chess.BLACK) and non_pawn <= 32):
        return "endgame"
    if ply < 24 and non_pawn >= 56:
        return "opening"
    return "middlegame"
