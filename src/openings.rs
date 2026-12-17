//! Opening presets: the book line you practise, then the coach takes over.
use shakmaty::Color;

pub struct Opening {
    pub name: &'static str,
    pub color: Color,
    pub moves: &'static str,
    pub idea: &'static str,
}

const fn w(name: &'static str, moves: &'static str, idea: &'static str) -> Opening {
    Opening { name, color: Color::White, moves, idea }
}
const fn b(name: &'static str, moves: &'static str, idea: &'static str) -> Opening {
    Opening { name, color: Color::Black, moves, idea }
}

pub const OPENINGS: &[Opening] = &[
    w("Italian Game", "e4 e5 Nf3 Nc6 Bc4", "Quick development, bishop aims at f7, castle early, then c3 and d4."),
    w("Ruy Lopez", "e4 e5 Nf3 Nc6 Bb5", "Pressure the knight that defends e5; long-term squeeze on the centre."),
    w("Scotch Game", "e4 e5 Nf3 Nc6 d4", "Open the centre at once and get free piece play."),
    w("Queen's Gambit", "d4 d5 c4", "Offer the c-pawn to pull Black's d-pawn away from the centre."),
    w("London System", "d4 d5 Bf4", "Same setup every game: Bf4, e3, Nf3, c3, Bd3, Nbd2. Solid and simple."),
    w("Vienna Gambit", "e4 e5 Nc3 Nf6 f4", "Knight first, then f4 to blow open the f-file."),
    w("King's Gambit", "e4 e5 f4", "Give a pawn for fast development and attack on f7."),
    w("Evans Gambit", "e4 e5 Nf3 Nc6 Bc4 Bc5 b4", "Pawn sac to gain time on the bishop and build c3 + d4."),
    w("Fried Liver", "e4 e5 Nf3 Nc6 Bc4 Nf6 Ng5 d5 exd5 Nxd5 Nxf7", "Knight sac on f7 drags the king out; Qf3+ follows."),
    w("Danish Gambit", "e4 e5 d4 exd4 c3", "Up to two pawns for two bishops raking the kingside."),
    w("Smith-Morra Gambit", "e4 c5 d4 cxd4 c3", "Pawn for open c- and d-files against the Sicilian."),
    w("Blackmar-Diemer Gambit", "d4 d5 e4 dxe4 Nc3 Nf6 f3", "Open the f-file and attack; sharp and double-edged."),
    b("Sicilian Najdorf", "e4 c5 Nf3 d6 d4 cxd4 Nxd4 Nf6 Nc3 a6", "a6 controls b5 and prepares ...e5 or ...b5; Black fights for the win."),
    b("French Defence", "e4 e6", "Solid pawn chain; strike back with ...c5 and ...f6 later."),
    b("Caro-Kann", "e4 c6", "Support ...d5 with the c-pawn and develop the light bishop before ...e6."),
    b("Scandinavian", "e4 d5", "Hit e4 immediately; after exd5 Qxd5 the queen comes out early but safely."),
    b("Queen's Gambit Declined", "d4 d5 c4 e6", "Keep the d5 point with ...e6; free your game later with ...c5 or ...e5."),
    b("King's Indian", "d4 Nf6 c4 g6", "Let White take the centre, then attack it with ...e5 or ...c5."),
    b("Stafford Gambit", "e4 e5 Nf3 Nf6 Nxe5 Nc6", "Trappy pawn sac: fast development and tricks on f2 and the king."),
    b("Englund Gambit", "d4 e5", "Offbeat pawn sac with early ...Qe7 traps."),
    b("Budapest Gambit", "d4 Nf6 c4 e5", "Pawn sac that usually wins e5 back with ...Ng4 and ...Nc6."),
];

#[cfg(test)]
mod tests {
    use super::*;
    use crate::game::{parse_move, Game};

    #[test]
    fn presets_are_legal() {
        for o in OPENINGS {
            let mut g = Game::default();
            for t in o.moves.split_whitespace() {
                let m = parse_move(g.pos(), t).unwrap_or_else(|| panic!("{}: {t}", o.name));
                g.push(m);
            }
        }
    }
}
