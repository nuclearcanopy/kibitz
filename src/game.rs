//! Game record and chess helpers on top of shakmaty.
use shakmaty::fen::Fen;
use shakmaty::san::{San, SanPlus};
use shakmaty::uci::UciMove;
use shakmaty::{CastlingMode, Chess, Color, EnPassantMode, Move, Position, Role};

#[derive(Clone)]
pub struct Game {
    pub moves: Vec<Move>,
    pub uci: Vec<String>,
    pub san: Vec<String>,
    /// positions[i] = position after i moves.
    pub positions: Vec<Chess>,
}

impl Default for Game {
    fn default() -> Self {
        let start = Chess::default();
        Game { moves: vec![], uci: vec![], san: vec![], positions: vec![start] }
    }
}

#[derive(Clone, Debug, PartialEq)]
pub enum End {
    Mate(Color),
    Stalemate,
    Insufficient,
    Repetition,
    FiftyMoves,
}

impl End {
    pub fn text(&self) -> String {
        match self {
            End::Mate(w) => format!("checkmate, {} wins", color_name(*w)),
            End::Stalemate => "stalemate, draw".into(),
            End::Insufficient => "insufficient material, draw".into(),
            End::Repetition => "threefold repetition, draw".into(),
            End::FiftyMoves => "fifty-move rule, draw".into(),
        }
    }
}

pub fn color_name(c: Color) -> &'static str {
    if c.is_white() { "white" } else { "black" }
}

/// FEN without move counters, for repetition checks.
fn key(p: &Chess) -> String {
    let f = Fen::from_position(p.clone(), EnPassantMode::Legal).to_string();
    f.split(' ').take(4).collect::<Vec<_>>().join(" ")
}

impl Game {
    pub fn pos(&self) -> &Chess {
        self.positions.last().unwrap()
    }

    pub fn ply(&self) -> usize {
        self.moves.len()
    }

    pub fn push(&mut self, m: Move) {
        let mut p = self.pos().clone();
        let san = SanPlus::from_move_and_play_unchecked(&mut p, &m).to_string();
        self.uci.push(m.to_uci(CastlingMode::Standard).to_string());
        self.san.push(san);
        self.moves.push(m);
        self.positions.push(p);
    }

    pub fn pop(&mut self) {
        if self.moves.pop().is_some() {
            self.uci.pop();
            self.san.pop();
            self.positions.pop();
        }
    }

    pub fn end(&self) -> Option<End> {
        let p = self.pos();
        if p.is_checkmate() {
            return Some(End::Mate(!p.turn()));
        }
        if p.is_stalemate() {
            return Some(End::Stalemate);
        }
        if p.is_insufficient_material() {
            return Some(End::Insufficient);
        }
        if p.halfmoves() >= 100 {
            return Some(End::FiftyMoves);
        }
        let k = key(p);
        if self.positions.iter().filter(|q| key(q) == k).count() >= 3 {
            return Some(End::Repetition);
        }
        None
    }

    /// "12." or "12..." prefix for the move at `ply`.
    pub fn num(ply: usize) -> String {
        let n = ply / 2 + 1;
        if ply.is_multiple_of(2) { format!("{n}.") } else { format!("{n}...") }
    }

    pub fn pgn(&self, white: &str, black: &str, result: &str) -> String {
        let mut s = format!("[Event \"nixchess\"]\n[White \"{white}\"]\n[Black \"{black}\"]\n[Result \"{result}\"]\n\n");
        for (i, m) in self.san.iter().enumerate() {
            if i % 2 == 0 {
                s += &format!("{}. ", i / 2 + 1);
            }
            s += m;
            s.push(' ');
        }
        s + result + "\n"
    }
}

/// Parse typed input as SAN (case-tolerant piece letter) or UCI.
pub fn parse_move(pos: &Chess, input: &str) -> Option<Move> {
    let t = input.trim().trim_end_matches(['+', '#', '!', '?']);
    if t.is_empty() {
        return None;
    }
    let t = t.replace('0', "O");
    let mut tries = vec![t.clone()];
    let mut c = t.chars();
    if let Some(f) = c.next() {
        if "nbrqk".contains(f) {
            tries.push(f.to_ascii_uppercase().to_string() + c.as_str());
        }
    }
    if t.eq_ignore_ascii_case("o-o") || t.eq_ignore_ascii_case("o-o-o") {
        tries.push(t.to_ascii_uppercase());
    }
    tries.push(t.to_ascii_lowercase());
    for s in &tries {
        if let Ok(san) = San::from_ascii(s.as_bytes()) {
            if let Ok(m) = san.to_move(pos) {
                return Some(m);
            }
        }
    }
    let lower = t.to_ascii_lowercase();
    UciMove::from_ascii(lower.as_bytes()).ok()?.to_move(pos).ok()
}

pub fn uci_to_move(pos: &Chess, uci: &str) -> Option<Move> {
    UciMove::from_ascii(uci.as_bytes()).ok()?.to_move(pos).ok()
}

pub fn san_of(pos: &Chess, uci: &str) -> String {
    uci_to_move(pos, uci).map(|m| SanPlus::from_move(pos.clone(), &m).to_string()).unwrap_or_else(|| uci.to_string())
}

/// Numbered SAN for a UCI line starting at `pos` (which is at game ply `ply`).
pub fn line_san(pos: &Chess, ply: usize, pv: &[String], max: usize) -> String {
    let mut p = pos.clone();
    let mut out = Vec::new();
    for (i, u) in pv.iter().take(max).enumerate() {
        let Some(m) = uci_to_move(&p, u) else { break };
        let san = SanPlus::from_move_and_play_unchecked(&mut p, &m).to_string();
        let pl = ply + i;
        if i == 0 || pl.is_multiple_of(2) {
            out.push(format!("{}{san}", Game::num(pl)));
        } else {
            out.push(san);
        }
    }
    out.join(" ")
}

fn value(r: Role) -> i32 {
    match r {
        Role::Pawn => 1,
        Role::Knight | Role::Bishop => 3,
        Role::Rook => 5,
        Role::Queen => 9,
        Role::King => 0,
    }
}

/// Material of `c` minus the opponent's.
pub fn material(pos: &Chess, c: Color) -> i32 {
    let b = pos.board();
    let mut s = 0;
    for sq in b.occupied() {
        if let Some(p) = b.piece_at(sq) {
            s += if p.color == c { value(p.role) } else { -value(p.role) };
        }
    }
    s
}

/// Material change for `c` after up to `max` plies of `pv`, sampled after the opponent's replies
/// (even plies). If the last two samples differ (mid-exchange), the smaller change is used.
pub fn material_swing(pos: &Chess, c: Color, pv: &[String], max: usize) -> i32 {
    let before = material(pos, c);
    let mut p = pos.clone();
    let mut samples = vec![];
    for (i, u) in pv.iter().take(max).enumerate() {
        let Some(m) = uci_to_move(&p, u) else { break };
        p.play_unchecked(&m);
        if i % 2 == 1 {
            samples.push(material(&p, c) - before);
        }
    }
    settle(&samples)
}

fn settle(samples: &[i32]) -> i32 {
    match *samples {
        [] => 0,
        [x] => x,
        [.., a, b] if a == b => b,
        [.., a, b] => if a.abs() < b.abs() { a } else { b },
    }
}

/// Replay UCI moves from the start position.
pub fn replay(moves: &[String]) -> Chess {
    let mut p = Chess::default();
    for u in moves {
        match uci_to_move(&p, u) {
            Some(m) => p.play_unchecked(&m),
            None => break,
        }
    }
    p
}

/// Standard UCI for a move (turns lc0's king-takes-rook castling into e1g1 style).
pub fn normalize_uci(pos: &Chess, uci: &str) -> String {
    uci_to_move(pos, uci).map(|m| m.to_uci(CastlingMode::Standard).to_string()).unwrap_or_else(|| uci.to_string())
}

pub fn material_words(n: i32) -> &'static str {
    match n.abs() {
        0 => "nothing",
        1 => "a pawn",
        2 => "two pawns (or the exchange)",
        3 | 4 => "a piece",
        5..=7 => "a rook",
        _ => "the queen",
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_typed_moves() {
        let p = Chess::default();
        for s in ["e4", "e2e4", "E4", "e4!"] {
            assert!(parse_move(&p, s).is_some(), "{s}");
        }
        assert!(parse_move(&p, "nf3").is_some());
        assert!(parse_move(&p, "Nf3").is_some());
        assert!(parse_move(&p, "e5").is_none());
        assert!(parse_move(&p, "xyz").is_none());
    }

    #[test]
    fn san_line_and_material() {
        let mut g = Game::default();
        for u in ["e2e4", "d7d5"] {
            let m = uci_to_move(g.pos(), u).unwrap();
            g.push(m);
        }
        assert_eq!(g.san, ["e4", "d5"]);
        let line = line_san(g.pos(), 2, &["e4d5".into(), "d8d5".into(), "b1c3".into()], 8);
        assert_eq!(line, "2.exd5 Qxd5 3.Nc3");
        // exd5 Qxd5: even trade.
        assert_eq!(material_swing(g.pos(), Color::White, &["e4d5".into(), "d8d5".into()], 8), 0);
        // exd5 alone (odd plies ignored after the last even step).
        assert_eq!(material_swing(g.pos(), Color::White, &["e4d5".into(), "g8f6".into()], 8), 1);
        // Mid-exchange at the horizon: the smaller change wins.
        assert_eq!(settle(&[0, 0, -3]), 0);
        assert_eq!(settle(&[1, -3, -3]), -3);
        assert_eq!(settle(&[2]), 2);
        let p = replay(&["e2e4".into(), "e7e5".into(), "g1f3".into(), "b8c6".into(), "f1c4".into(), "g8f6".into()]);
        assert_eq!(normalize_uci(&p, "e1h1"), "e1g1");
    }

    #[test]
    fn detects_mate_and_repetition() {
        let mut g = Game::default();
        for u in ["f2f3", "e7e5", "g2g4", "d8h4"] {
            let m = uci_to_move(g.pos(), u).unwrap();
            g.push(m);
        }
        assert_eq!(g.end(), Some(End::Mate(Color::Black)));
        let mut g = Game::default();
        for u in ["g1f3", "g8f6", "f3g1", "f6g8", "g1f3", "g8f6", "f3g1", "f6g8"] {
            let m = uci_to_move(g.pos(), u).unwrap();
            g.push(m);
        }
        assert_eq!(g.end(), Some(End::Repetition));
    }
}
