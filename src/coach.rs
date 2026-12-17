//! Turns engine numbers into short verdicts and plain-language reasons.
use crate::engine::{Line, Score};
use crate::game::{line_san, material_swing, material_words, san_of};
use crate::worker::Cand;
use shakmaty::{Chess, Color, Position};

#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub enum Grade {
    Book,
    Best,
    Good,
    Inaccuracy,
    Mistake,
    Blunder,
}

impl Grade {
    pub fn word(self) -> &'static str {
        match self {
            Grade::Book => "book",
            Grade::Best => "best",
            Grade::Good => "good",
            Grade::Inaccuracy => "inaccuracy",
            Grade::Mistake => "mistake",
            Grade::Blunder => "blunder",
        }
    }
    pub fn mark(self) -> &'static str {
        match self {
            Grade::Inaccuracy => "?!",
            Grade::Mistake => "?",
            Grade::Blunder => "??",
            _ => "",
        }
    }
    pub fn bad(self) -> bool {
        self >= Grade::Inaccuracy
    }
}

pub fn grade_for(loss: f64) -> Grade {
    if loss < 5.0 {
        Grade::Good
    } else if loss < 10.0 {
        Grade::Inaccuracy
    } else if loss < 15.0 {
        Grade::Mistake
    } else {
        Grade::Blunder
    }
}

#[derive(Clone, Debug)]
pub struct Verdict {
    pub grade: Grade,
    /// Win% thrown away, mover POV.
    pub loss: f64,
    /// Mover's win% after the move.
    pub wp: f64,
    pub best_wp: f64,
}

/// `before`: lines for the position the move was played in (mover POV).
/// `after`: lines for the resulting position (opponent POV), at least one entry.
pub fn verdict(played: &str, before: &[Line], after: &[Line], book: bool) -> Verdict {
    let wp = 100.0 - after.first().map(|l| l.score.wp()).unwrap_or(50.0);
    let best_wp = before.first().map(|l| l.score.wp()).unwrap_or(wp);
    let loss = (best_wp - wp).max(0.0);
    let top = before.first().map(|l| l.mv() == played).unwrap_or(false);
    let mut grade = if top || loss < 1.0 { Grade::Best } else { grade_for(loss) };
    // Missing a forced mate is at least a mistake even if the position stays won.
    if let Some(Score::Mate(n)) = before.first().map(|l| l.score) {
        if n > 0 && n <= 5 && !top && !matches!(after.first().map(|l| l.score), Some(Score::Mate(m)) if m < 0) {
            grade = grade.max(Grade::Mistake);
        }
    }
    if book && !grade.bad() {
        grade = Grade::Book;
    }
    Verdict { grade, loss, wp, best_wp }
}

fn pct(x: f64) -> String {
    format!("{x:.0}%")
}

/// Why the reply is strong: mate, material, or just the line.
fn threat(pos_after: &Chess, ply: usize, reply: &Line, victim: Color) -> String {
    let line = line_san(pos_after, ply, &reply.pv, 6);
    if let Score::Mate(n) = reply.score {
        if n > 0 {
            return format!("It allows mate in {n}: {line}");
        }
    }
    let swing = material_swing(pos_after, victim, &reply.pv, 8);
    if swing < 0 {
        format!("Their answer wins {}: {line}", material_words(swing))
    } else {
        format!("Their best answer: {line}")
    }
}

/// Why the engine move is better.
fn gain(pos: &Chess, ply: usize, best: &Line) -> String {
    let line = line_san(pos, ply, &best.pv, 6);
    if let Score::Mate(n) = best.score {
        if n > 0 {
            return format!("You had mate in {n}: {line}");
        }
    }
    let swing = material_swing(pos, pos.turn(), &best.pv, 8);
    if swing > 0 {
        format!("It wins {}: {line}", material_words(swing))
    } else {
        format!("Idea: {line}")
    }
}

/// Feedback on your move. `pos` is the position before it, `ply` its index.
pub fn explain_own(pos: &Chess, after_pos: &Chess, ply: usize, played: &str, v: &Verdict,
                   before: &[Line], after: &[Line]) -> Vec<String> {
    let san = san_of(pos, played);
    let num = crate::game::Game::num(ply);
    let mut out = vec![format!("{num}{san}{}  {}  ({})", v.grade.mark(), v.grade.word(), pct(v.wp))];
    let best = before.first();
    match v.grade {
        Grade::Book => out.push("Book move.".into()),
        Grade::Best => out.push("Engine's top choice.".into()),
        Grade::Good => {
            if let Some(b) = best {
                out.push(format!("Fine. {} was a little better ({}).", san_of(pos, b.mv()), pct(v.best_wp)));
            }
        }
        _ => {
            if let Some(b) = best {
                out.push(format!("Better was {} ({} instead of {}).", san_of(pos, b.mv()), pct(v.best_wp), pct(v.wp)));
            }
            if let Some(r) = after.first().filter(|r| !r.pv.is_empty()) {
                out.push(threat(after_pos, ply + 1, r, pos.turn()));
            }
            if let Some(b) = best {
                out.push(gain(pos, ply, b));
            }
            out.push("u takes it back.".into());
        }
    }
    out
}

/// Commentary on the opponent's move; doesn't give the punishment away (s does).
pub fn explain_opp(pos: &Chess, ply: usize, played: &str, v: &Verdict, prob: Option<f64>, level: u32) -> Vec<String> {
    let san = san_of(pos, played);
    let num = crate::game::Game::num(ply);
    let mut head = format!("{num}{san}");
    if let Some(p) = prob {
        head += &format!("  ({:.0}% of {level}s play this)", p * 100.0);
    }
    let mut out = vec![head];
    out.push(match v.grade {
        Grade::Book => "Book reply.".into(),
        Grade::Best | Grade::Good => "Good reply; the position stays balanced for them.".into(),
        Grade::Inaccuracy => format!("Inaccurate: you can get an edge (now {} for you). s shows how.", pct(100.0 - v.wp)),
        _ => format!("A mistake! There is a way to punish it ({} for you). Find it, or press s.", pct(100.0 - v.wp)),
    });
    out
}

/// Best move in the current position, with the reason.
pub fn hint(pos: &Chess, ply: usize, lines: &[Line]) -> Vec<String> {
    let Some(b) = lines.first().filter(|l| !l.pv.is_empty()) else { return vec!["No moves.".into()] };
    vec![format!("Best: {} ({})", san_of(pos, b.mv()), pct(b.score.wp())), gain(pos, ply, b)]
}

/// Candidate moves, best first, each with a verdict and a reason.
pub fn lines_text(pos: &Chess, ply: usize, cands: &[Cand], level: u32) -> Vec<String> {
    let mut c: Vec<&Cand> = cands.iter().filter(|c| !c.line.pv.is_empty()).collect();
    c.sort_by(|a, b| b.line.score.wp().total_cmp(&a.line.score.wp()));
    let Some(top) = c.first().map(|c| c.line.score.wp()) else { return vec!["No moves.".into()] };
    let mut out = vec![format!("Candidate moves (win% for you, how often {level}s play it):"), String::new()];
    for cand in c {
        let wp = cand.line.score.wp();
        let g = if top - wp < 1.0 { Grade::Best } else { grade_for(top - wp) };
        let maia = cand.maia.map(|p| format!("{:>3.0}%", p * 100.0)).unwrap_or_else(|| "   -".into());
        out.push(format!("{:<8}{:>4}  {maia}  {}", san_of(pos, cand.line.mv()), pct(wp), g.word()));
        let reply = &cand.line.pv[1..];
        let why = if let Score::Mate(n) = cand.line.score {
            if n > 0 { format!("mates in {n}") } else { format!("gets mated in {}", -n) }
        } else {
            let swing = material_swing(pos, pos.turn(), &cand.line.pv, 8);
            let line = line_san(pos, ply, &cand.line.pv, 5);
            match swing {
                s if s < 0 && g.bad() => format!("drops {}: {line}", material_words(s)),
                s if s > 0 && !g.bad() => format!("wins {}: {line}", material_words(s)),
                _ if reply.is_empty() => String::new(),
                _ => line,
            }
        };
        if !why.is_empty() {
            out.push(format!("  {why}"));
        }
    }
    out
}

/// Facts for the Claude explanation of the move at `ply`.
#[allow(clippy::too_many_arguments)]
pub fn facts(opening: &str, pos: &Chess, after_pos: &Chess, ply: usize, played: &str, you: bool,
             v: &Verdict, before: &[Line], after: &[Line], prob: Option<f64>, level: u32) -> String {
    let fen = shakmaty::fen::Fen::from_position(pos.clone(), shakmaty::EnPassantMode::Legal);
    let who = if you { "I" } else { "My opponent" };
    let mut s = format!("Opening: {opening}\nPosition (FEN) before the move: {fen}\n{who} played {}{} ({}).\n",
        crate::game::Game::num(ply), san_of(pos, played), v.grade.word());
    let pov = if you { "my" } else { "their" };
    s += &format!("Win% for the mover: best available {:.0}%, after the move {:.0}%.\n", v.best_wp, v.wp);
    for (i, l) in before.iter().enumerate() {
        s += &format!("Engine line {} ({pov} view {:.0}%): {}\n", i + 1, l.score.wp(), line_san(pos, ply, &l.pv, 8));
    }
    if let Some(r) = after.first().filter(|r| !r.pv.is_empty()) {
        s += &format!("Best answer to the played move: {}\n", line_san(after_pos, ply + 1, &r.pv, 8));
    }
    if let Some(p) = prob {
        s += &format!("Maia: {:.0}% of {level}-rated players play this move.\n", p * 100.0);
    }
    s + if you { "Explain why my move is good or bad and what to remember." } else { "Explain what this move by my opponent does and how I should react." }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn line(score: Score, pv: &[&str]) -> Line {
        Line { score, pv: pv.iter().map(|s| s.to_string()).collect() }
    }

    #[test]
    fn grades_by_win_loss() {
        let before = [line(Score::Cp(30), &["e2e4"])];
        assert_eq!(verdict("e2e4", &before, &[line(Score::Cp(-30), &["e7e5"])], false).grade, Grade::Best);
        assert_eq!(verdict("e2e4", &before, &[line(Score::Cp(-30), &["e7e5"])], true).grade, Grade::Book);
        let v = verdict("f2f3", &before, &[line(Score::Cp(400), &["e7e5"])], true);
        assert_eq!(v.grade, Grade::Blunder);
        assert!(v.loss > 15.0);
        assert_eq!(grade_for(7.0), Grade::Inaccuracy);
    }

    #[test]
    fn explains_hanging_piece() {
        // 1.e4 d5 2.Qg4?? Bxg4 hangs the queen.
        let mut g = crate::game::Game::default();
        for u in ["e2e4", "d7d5"] {
            let m = crate::game::uci_to_move(g.pos(), u).unwrap();
            g.push(m);
        }
        let pos = g.pos().clone();
        let m = crate::game::uci_to_move(&pos, "d1g4").unwrap();
        g.push(m);
        let before = [line(Score::Cp(0), &["e4d5", "d8d5"])];
        let after = [line(Score::Cp(900), &["c8g4", "f1e2"])];
        let v = verdict("d1g4", &before, &after, false);
        let text = explain_own(&pos, g.pos(), 2, "d1g4", &v, &before, &after).join("\n");
        assert!(text.contains("blunder"), "{text}");
        assert!(text.contains("wins the queen"), "{text}");
        assert!(text.contains("Better was exd5"), "{text}");
    }
}
