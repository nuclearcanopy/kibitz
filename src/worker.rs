//! Background engine thread. All engine I/O happens here; the UI never blocks.
use crate::config::Config;
use crate::engine::{Line, Maia, Stockfish};
use std::sync::mpsc::{Receiver, Sender};

pub enum Job {
    /// Coach analysis of the position after `moves`.
    Analyse { moves: Vec<String> },
    /// Opponent move. `explore`: sample popular human moves (shows you different lines).
    /// `avoid`: a move the opponent must not play (declining the book line).
    Opp { moves: Vec<String>, explore: bool, level: u32, avoid: Option<String> },
    /// Candidate moves with evals for the line explorer.
    Lines { moves: Vec<String> },
}

#[derive(Clone)]
pub struct Cand {
    pub line: Line,
    pub maia: Option<f64>,
}

pub enum Reply {
    Analysis { moves: Vec<String>, lines: Vec<Line> },
    Opp { moves: Vec<String>, mv: String, prob: Option<f64> },
    Lines { moves: Vec<String>, cands: Vec<Cand> },
    Claude { ply: usize, text: String },
    Status(String),
    Error(String),
}

struct Rng(u64);
impl Rng {
    fn next(&mut self) -> f64 {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        (self.0 >> 11) as f64 / (1u64 << 53) as f64
    }
}

/// Pick a move from a policy. explore: weighted among moves >= 8%; else among moves within
/// half of the top probability (realistic, a little varied).
pub fn pick(policy: &[(String, f64)], explore: bool, r: f64) -> Option<(String, f64)> {
    let top = policy.first()?.1;
    let cut = if explore { 0.08f64.min(top) } else { top * 0.5 };
    let pool: Vec<&(String, f64)> = policy.iter().filter(|x| x.1 >= cut).collect();
    let total: f64 = pool.iter().map(|x| x.1).sum();
    let mut acc = 0.0;
    for x in &pool {
        acc += x.1 / total;
        if r < acc {
            return Some((x.0.clone(), x.1));
        }
    }
    pool.last().map(|x| (x.0.clone(), x.1))
}

fn normalized(policy: Vec<(String, f64)>, moves: &[String]) -> Vec<(String, f64)> {
    let pos = crate::game::replay(moves);
    policy.into_iter().map(|(u, p)| (crate::game::normalize_uci(&pos, &u), p)).collect()
}

pub fn maia_weights(level: u32) -> std::path::PathBuf {
    Config::maia_dir().join(format!("maia-{level}.pb.gz"))
}

pub fn nearest_level(r: u32) -> u32 {
    ((r.clamp(1100, 1900) + 50) / 100) * 100
}

pub fn run(cfg: Config, jobs: Receiver<Job>, tx: Sender<Reply>) {
    let mut sf = match Stockfish::new(&cfg.stockfish, cfg.threads, cfg.hash_mb) {
        Ok(s) => s,
        Err(e) => {
            let _ = tx.send(Reply::Error(format!("{e:#}: install Stockfish or set `stockfish` in {}", Config::path().display())));
            return;
        }
    };
    let mut maia: Option<(u32, Maia)> = None;
    let mut warned = false;
    let mut bot: Option<Stockfish> = None;
    let seed = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_nanos() as u64).unwrap_or(1);
    let mut rng = Rng(seed | 1);
    let d = cfg.depth;

    while let Ok(job) = jobs.recv() {
        let res: anyhow::Result<Reply> = (|| match job {
            Job::Analyse { moves } => {
                let lines = sf.analyse(&moves, d, 3)?;
                Ok(Reply::Analysis { moves, lines })
            }
            Job::Opp { moves, explore, level, avoid } => {
                let level = nearest_level(level);
                if maia.as_ref().map(|m| m.0) != Some(level) {
                    maia = None;
                    let w = maia_weights(level);
                    match w.exists().then(|| Maia::new(&cfg.lc0, &w)) {
                        Some(Ok(m)) => maia = Some((level, m)),
                        _ if !warned => {
                            warned = true;
                            let _ = tx.send(Reply::Status(format!(
                                "Maia {level} unavailable (lc0 or net missing; d in the menu downloads nets). Opponent: Stockfish at {level} Elo.")));
                        }
                        _ => {}
                    }
                }
                if let Some((_, m)) = maia.as_mut() {
                    let mut policy = normalized(m.policy(&moves)?, &moves);
                    policy.retain(|x| Some(&x.0) != avoid.as_ref());
                    if let Some((mv, p)) = pick(&policy, explore, rng.next()) {
                        return Ok(Reply::Opp { moves, mv, prob: Some(p) });
                    }
                }
                if bot.is_none() {
                    bot = Some(Stockfish::new(&cfg.stockfish, 1, 16)?);
                }
                let mut mv = bot.as_mut().unwrap().play_elo(&moves, level)?;
                if Some(&mv) == avoid.as_ref() {
                    let alt = sf.analyse(&moves, 10, 3)?;
                    if let Some(l) = alt.iter().find(|l| Some(&l.pv[0]) != avoid.as_ref()) {
                        mv = l.pv[0].clone();
                    }
                }
                Ok(Reply::Opp { moves, mv, prob: None })
            }
            Job::Lines { moves } => {
                let mut lines = sf.analyse(&moves, d, 4)?;
                let policy = match maia.as_mut() {
                    Some((_, m)) => normalized(m.policy(&moves).unwrap_or_default(), &moves),
                    None => vec![],
                };
                for (mv, p) in policy.iter().take(4) {
                    if *p >= 0.05 && !lines.iter().any(|l| l.mv() == mv) {
                        if let Some(l) = sf.analyse_move(&moves, mv, d.saturating_sub(2).max(8))? {
                            lines.push(l);
                        }
                    }
                }
                let cands = lines
                    .into_iter()
                    .map(|line| {
                        let maia = policy.iter().find(|x| x.0 == line.mv()).map(|x| x.1);
                        Cand { line, maia }
                    })
                    .collect();
                Ok(Reply::Lines { moves, cands })
            }
        })();
        let msg = res.unwrap_or_else(|e| Reply::Error(format!("{e:#}")));
        if tx.send(msg).is_err() {
            break;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn picks_from_policy() {
        let p = vec![("e2e4".to_string(), 0.6), ("d2d4".to_string(), 0.3), ("a2a3".to_string(), 0.1)];
        assert_eq!(pick(&p, false, 0.5).unwrap().0, "e2e4");
        assert_eq!(pick(&p, false, 0.99).unwrap().0, "d2d4");
        assert_eq!(pick(&p, true, 0.99).unwrap().0, "a2a3");
        assert_eq!(pick(&p, true, 0.0).unwrap().0, "e2e4");
        assert_eq!(nearest_level(1549), 1500);
        assert_eq!(nearest_level(800), 1100);
    }
}
