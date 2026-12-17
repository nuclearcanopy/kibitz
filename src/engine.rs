//! UCI processes: Stockfish (coach / fallback bot) and lc0 running a Maia net (human-like opponent).
use anyhow::{anyhow, Context, Result};
use std::io::{BufRead, BufReader, Write};
use std::process::{Child, ChildStdin, ChildStdout, Command, Stdio};

#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Score {
    Cp(i32),
    /// Moves to mate; positive = side to move mates, 0 = side to move is mated.
    Mate(i32),
}

impl Score {
    /// Lichess win% model, side-to-move POV.
    pub fn wp(self) -> f64 {
        match self {
            Score::Mate(m) => if m > 0 { 100.0 } else { 0.0 },
            Score::Cp(cp) => {
                let cp = cp.clamp(-1000, 1000) as f64;
                50.0 + 50.0 * (2.0 / (1.0 + (-0.00368208 * cp).exp()) - 1.0)
            }
        }
    }
}

#[derive(Clone, Debug)]
pub struct Line {
    pub score: Score,
    /// UCI moves; pv[0] is the move this line starts with.
    pub pv: Vec<String>,
}

impl Line {
    pub fn mv(&self) -> &str {
        self.pv.first().map(String::as_str).unwrap_or("")
    }
}

pub struct Uci {
    child: Child,
    stdin: ChildStdin,
    stdout: BufReader<ChildStdout>,
}

impl Uci {
    pub fn spawn(exe: &str, args: &[String]) -> Result<Uci> {
        let mut child = Command::new(exe)
            .args(args)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .with_context(|| format!("cannot start {exe}"))?;
        let stdin = child.stdin.take().unwrap();
        let stdout = BufReader::new(child.stdout.take().unwrap());
        let mut u = Uci { child, stdin, stdout };
        u.send("uci")?;
        u.wait("uciok")?;
        Ok(u)
    }

    pub fn send(&mut self, cmd: &str) -> Result<()> {
        writeln!(self.stdin, "{cmd}")?;
        self.stdin.flush()?;
        Ok(())
    }

    /// Lines up to and including the first one starting with `token`.
    pub fn wait(&mut self, token: &str) -> Result<Vec<String>> {
        let mut out = Vec::new();
        loop {
            let mut s = String::new();
            if self.stdout.read_line(&mut s)? == 0 {
                return Err(anyhow!("engine exited unexpectedly"));
            }
            let s = s.trim().to_string();
            let done = s.starts_with(token);
            out.push(s);
            if done {
                return Ok(out);
            }
        }
    }

    pub fn option(&mut self, name: &str, value: &str) -> Result<()> {
        self.send(&format!("setoption name {name} value {value}"))
    }

    pub fn ready(&mut self) -> Result<()> {
        self.send("isready")?;
        self.wait("readyok").map(|_| ())
    }

    fn position(&mut self, moves: &[String]) -> Result<()> {
        if moves.is_empty() {
            self.send("position startpos")
        } else {
            self.send(&format!("position startpos moves {}", moves.join(" ")))
        }
    }
}

impl Drop for Uci {
    fn drop(&mut self) {
        let _ = self.send("quit");
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

/// Parse final `info ... multipv k score ... pv ...` lines into ranked lines.
pub fn parse_info(lines: &[String]) -> Vec<Line> {
    let mut best: Vec<Option<Line>> = Vec::new();
    for l in lines {
        if !l.starts_with("info ") || l.contains(" string ") || l.contains("bound") {
            continue;
        }
        let t: Vec<&str> = l.split_whitespace().collect();
        let (mut k, mut score, mut pv) = (1usize, None, Vec::new());
        let mut i = 1;
        while i < t.len() {
            match t[i] {
                "multipv" => { k = t.get(i + 1).and_then(|v| v.parse().ok()).unwrap_or(1); i += 1; }
                "score" => {
                    let v: i32 = t.get(i + 2).and_then(|v| v.parse().ok()).unwrap_or(0);
                    score = match t.get(i + 1) {
                        Some(&"cp") => Some(Score::Cp(v)),
                        Some(&"mate") => Some(Score::Mate(v)),
                        _ => None,
                    };
                    i += 2;
                }
                "pv" => { pv = t[i + 1..].iter().map(|s| s.to_string()).collect(); break; }
                _ => {}
            }
            i += 1;
        }
        if let (Some(score), false) = (score, pv.is_empty()) {
            if best.len() < k {
                best.resize(k, None);
            }
            best[k - 1] = Some(Line { score, pv });
        }
    }
    best.into_iter().flatten().collect()
}

pub struct Stockfish(Uci);

impl Stockfish {
    pub fn new(exe: &str, threads: usize, hash_mb: usize) -> Result<Stockfish> {
        let mut u = Uci::spawn(exe, &[])?;
        u.option("Threads", &threads.to_string())?;
        u.option("Hash", &hash_mb.to_string())?;
        u.ready()?;
        Ok(Stockfish(u))
    }

    pub fn analyse(&mut self, moves: &[String], depth: u32, multipv: usize) -> Result<Vec<Line>> {
        self.0.option("MultiPV", &multipv.to_string())?;
        self.0.position(moves)?;
        self.0.send(&format!("go depth {depth}"))?;
        Ok(parse_info(&self.0.wait("bestmove")?))
    }

    /// Eval of one specific move (line starts with it).
    pub fn analyse_move(&mut self, moves: &[String], mv: &str, depth: u32) -> Result<Option<Line>> {
        self.0.option("MultiPV", "1")?;
        self.0.position(moves)?;
        self.0.send(&format!("go depth {depth} searchmoves {mv}"))?;
        Ok(parse_info(&self.0.wait("bestmove")?).into_iter().next())
    }

    /// Reduced-strength move (fallback opponent when Maia is unavailable).
    pub fn play_elo(&mut self, moves: &[String], elo: u32) -> Result<String> {
        self.0.option("MultiPV", "1")?;
        self.0.option("UCI_LimitStrength", "true")?;
        self.0.option("UCI_Elo", &elo.clamp(1320, 3190).to_string())?;
        self.0.position(moves)?;
        self.0.send("go movetime 300")?;
        let out = self.0.wait("bestmove")?;
        out.last()
            .and_then(|l| l.split_whitespace().nth(1))
            .map(str::to_string)
            .ok_or_else(|| anyhow!("no bestmove"))
    }
}

/// One lc0 process with a Maia net: returns the human move distribution.
pub struct Maia(Uci);

impl Maia {
    pub fn new(lc0: &str, weights: &std::path::Path) -> Result<Maia> {
        let mut u = Uci::spawn(lc0, &[format!("--weights={}", weights.display())])?;
        u.option("VerboseMoveStats", "true")?;
        u.option("PolicyTemperature", "1.0")?;
        u.ready()?;
        Ok(Maia(u))
    }

    /// (uci move, probability) sorted descending.
    pub fn policy(&mut self, moves: &[String]) -> Result<Vec<(String, f64)>> {
        self.0.position(moves)?;
        self.0.send("go nodes 1")?;
        Ok(parse_policy(&self.0.wait("bestmove")?))
    }
}

pub fn parse_policy(lines: &[String]) -> Vec<(String, f64)> {
    let mut out: Vec<(String, f64)> = lines
        .iter()
        .filter_map(|l| l.strip_prefix("info string "))
        .filter_map(|s| {
            let mv = s.split_whitespace().next()?;
            if mv == "node" {
                return None;
            }
            let p = s.split("(P:").nth(1)?.split('%').next()?.trim().parse::<f64>().ok()?;
            Some((mv.to_string(), p / 100.0))
        })
        .collect();
    let total: f64 = out.iter().map(|x| x.1).sum::<f64>().max(1e-9);
    for x in &mut out {
        x.1 /= total;
    }
    out.sort_by(|a, b| b.1.total_cmp(&a.1));
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_multipv_info() {
        let l: Vec<String> = [
            "info depth 10 multipv 1 score cp 30 nodes 5 pv e2e4 e7e5",
            "info depth 10 multipv 2 score cp 10 lowerbound pv d2d4",
            "info depth 11 multipv 2 score mate -3 nodes 9 pv d2d4 d7d5",
            "info depth 11 multipv 1 score cp 35 pv e2e4 c7c5 g1f3",
            "bestmove e2e4",
        ]
        .iter()
        .map(|s| s.to_string())
        .collect();
        let r = parse_info(&l);
        assert_eq!(r.len(), 2);
        assert_eq!(r[0].score, Score::Cp(35));
        assert_eq!(r[0].pv, ["e2e4", "c7c5", "g1f3"]);
        assert_eq!(r[1].score, Score::Mate(-3));
    }

    #[test]
    fn parses_maia_policy() {
        let l: Vec<String> = [
            "info string d2d4  (293 ) N:       0 (+ 0) (P: 30.00%) (WL:  -.-----)",
            "info string e2e4  (322 ) N:       0 (+ 0) (P: 50.00%) (WL:  -.-----)",
            "info string node  (  0 ) N:       1 (+ 0) (P: 100.00%)",
            "bestmove e2e4",
        ]
        .iter()
        .map(|s| s.to_string())
        .collect();
        let p = parse_policy(&l);
        assert_eq!(p[0].0, "e2e4");
        assert!((p[0].1 - 0.625).abs() < 1e-9);
    }

    #[test]
    fn win_pct_model() {
        assert!((Score::Cp(0).wp() - 50.0).abs() < 1e-9);
        assert!(Score::Cp(300).wp() > 70.0);
        assert_eq!(Score::Mate(0).wp(), 0.0);
    }
}
