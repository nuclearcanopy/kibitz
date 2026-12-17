//! App state and input handling. Flow: menu -> book -> coached moves -> quiet game vs Maia -> view.
use crate::coach::{self, Grade, Verdict};
use crate::config::Config;
use crate::engine::{Line, Score};
use crate::game::{self, End, Game};
use crate::openings::OPENINGS;
use crate::worker::{Cand, Job, Reply};
use ratatui::crossterm::event::{KeyCode, KeyEvent, KeyModifiers, MouseButton, MouseEvent, MouseEventKind};
use shakmaty::{CastlingMode, Color, File, Move, Position, Rank, Square};
use std::sync::mpsc::Sender;

#[derive(Clone, Copy, PartialEq)]
pub enum Panel {
    Coach,
    Hint,
    Lines,
    Claude,
}

/// How the opponent treats the book line.
#[derive(Clone, Copy, PartialEq)]
pub enum LineMode {
    Book,
    Declined,
    Random,
}

impl LineMode {
    pub fn word(self) -> &'static str {
        match self {
            LineMode::Book => "they follow the book",
            LineMode::Declined => "they decline (deviate at their last book move)",
            LineMode::Random => "random: follow or decline",
        }
    }
    fn next(self) -> LineMode {
        match self {
            LineMode::Book => LineMode::Declined,
            LineMode::Declined => LineMode::Random,
            LineMode::Random => LineMode::Book,
        }
    }
}

#[derive(Clone, Copy)]
pub struct BoardGeom {
    pub x: u16,
    pub y: u16,
    pub cw: u16,
    pub ch: u16,
    pub flipped: bool,
    /// Pixel board: (square px, cell width px, cell height px).
    pub px: Option<(u16, u16, u16)>,
}

pub struct Play {
    pub game: Game,
    pub user: Color,
    pub name: String,
    pub idea: String,
    pub book: Vec<String>,
    pub in_book: bool,
    /// Ply where the coached phase ends and the quiet game starts.
    pub coach_until: usize,
    pub coach_on: bool,
    /// analysis[i]: lines for the position after i moves (side-to-move POV).
    pub analysis: Vec<Option<Vec<Line>>>,
    /// prob[i]: Maia probability of move i (opponent moves).
    pub prob: Vec<Option<f64>>,
    pub book_move: Vec<bool>,
    pub waiting: bool,
    pub lines: Option<Vec<Cand>>,
    pub claude: Option<(usize, String)>,
    pub panel: Panel,
    pub cursor: Square,
    pub selected: Option<Square>,
    /// Shown position index while reviewing a finished game.
    pub view: Option<usize>,
    pub result: Option<String>,
    pub saved: Option<std::path::PathBuf>,
    pub level: u32,
    /// (ply, book move) the opponent declines instead of playing.
    pub avoid: Option<(usize, String)>,
}

pub struct App {
    pub cfg: Config,
    pub menu_sel: usize,
    pub play: Option<Play>,
    pub input: String,
    pub status: String,
    pub help: bool,
    pub quit: bool,
    pub geom: Option<BoardGeom>,
    pub jobs: Sender<Job>,
    pub tx: Sender<Reply>,
    pub downloading: bool,
    pub line_mode: LineMode,
    /// Cell size in pixels when kitty graphics are on.
    pub gfx: Option<(u16, u16)>,
    /// Pixel board to place after this frame (set by ui::draw).
    pub gfx_req: Option<crate::pixel::Request>,
}

pub const FREE_ITEMS: usize = 2;

impl Play {
    pub fn phase(&self) -> &'static str {
        if self.result.is_some() {
            "review"
        } else if self.view.is_some() {
            "history"
        } else if self.in_book {
            "book"
        } else if self.game.ply() < self.coach_until {
            "coached"
        } else {
            "game"
        }
    }

    pub fn coach_visible(&self) -> bool {
        self.result.is_some() || self.coach_on || self.game.ply() < self.coach_until
    }

    pub fn your_turn(&self) -> bool {
        self.game.pos().turn() == self.user
    }

    fn ensure_len(&mut self) {
        let n = self.game.positions.len();
        self.analysis.resize(n, None);
        self.prob.resize(n, None);
        self.book_move.resize(n, false);
    }

    /// Verdict and text for move i (positions i -> i+1), once both analyses are in.
    pub fn note(&self, i: usize) -> Option<(Verdict, Vec<String>)> {
        let before = self.analysis.get(i)?.as_ref()?;
        let after = self.analysis.get(i + 1)?.as_ref()?;
        let uci = &self.game.uci[i];
        let v = coach::verdict(uci, before, after, self.book_move[i]);
        let pos = &self.game.positions[i];
        let text = if pos.turn() == self.user {
            coach::explain_own(pos, &self.game.positions[i + 1], i, uci, &v, before, after)
        } else {
            coach::explain_opp(pos, i, uci, &v, self.prob[i], self.level)
        };
        Some((v, text))
    }

    /// Your win% in the shown position.
    pub fn eval(&self, idx: usize) -> Option<f64> {
        let l = self.analysis.get(idx)?.as_ref()?.first()?;
        let wp = l.score.wp();
        Some(if self.game.positions[idx].turn() == self.user { wp } else { 100.0 - wp })
    }
}

impl App {
    pub fn new(cfg: Config, jobs: Sender<Job>, tx: Sender<Reply>) -> App {
        App { cfg, menu_sel: 0, play: None, input: String::new(), status: String::new(), help: false,
              quit: false, geom: None, jobs, tx, downloading: false, line_mode: LineMode::Book,
              gfx: None, gfx_req: None }
    }

    pub fn menu_len() -> usize {
        FREE_ITEMS + OPENINGS.len()
    }

    pub fn start(&mut self, item: usize) {
        let (user, name, idea, book) = match item {
            0 => (Color::White, "Free game".to_string(), "No book: the coach comments from move one.".to_string(), vec![]),
            1 => (Color::Black, "Free game".to_string(), "No book: the coach comments from move one.".to_string(), vec![]),
            i => {
                let o = &OPENINGS[i - FREE_ITEMS];
                let mut g = Game::default();
                let mut book = vec![];
                for t in o.moves.split_whitespace() {
                    let m = game::parse_move(g.pos(), t).expect("preset is legal");
                    g.push(m);
                    book.push(g.uci.last().unwrap().clone());
                }
                (o.color, o.name.to_string(), o.idea.to_string(), book)
            }
        };
        let mut book = book;
        let decline = match self.line_mode {
            LineMode::Book => false,
            LineMode::Declined => true,
            LineMode::Random => std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)
                .map(|d| d.subsec_nanos() % 2 == 0).unwrap_or(false),
        };
        let opp_parity = if user == Color::White { 1 } else { 0 };
        let avoid = (0..book.len()).rev().find(|i| i % 2 == opp_parity).filter(|_| decline)
            .map(|i| (i, book[i].clone()));
        if let Some((i, _)) = &avoid {
            book.truncate(*i);
        }
        let coach_until = (self.cfg.coach_moves * 2).max(book.len() + 8);
        let first = if user == Color::White { Square::E2 } else { Square::E7 };
        self.play = Some(Play {
            game: Game::default(), user, name, idea, in_book: !book.is_empty(), book, coach_until,
            coach_on: false, analysis: vec![None], prob: vec![None], book_move: vec![false], waiting: false,
            lines: None, claude: None, panel: Panel::Coach, cursor: first, selected: None, view: None,
            result: None, saved: None, level: self.cfg.level, avoid,
        });
        self.input.clear();
        self.status.clear();
        self.analyse();
        self.opp_if_due();
    }

    /// Analyse the current position (terminal positions are scored locally).
    fn analyse(&mut self) {
        let Some(p) = self.play.as_mut() else { return };
        p.ensure_len();
        let idx = p.game.ply();
        match p.game.end() {
            Some(End::Mate(_)) => p.analysis[idx] = Some(vec![Line { score: Score::Mate(0), pv: vec![] }]),
            Some(_) => p.analysis[idx] = Some(vec![Line { score: Score::Cp(0), pv: vec![] }]),
            None => {
                let _ = self.jobs.send(Job::Analyse { moves: p.game.uci.clone() });
            }
        }
    }

    fn after_move(&mut self) {
        self.analyse();
        let Some(p) = self.play.as_mut() else { return };
        p.lines = None;
        p.selected = None;
        if p.panel != Panel::Coach {
            p.panel = Panel::Coach;
        }
        if let Some(e) = p.game.end() {
            self.finish(e.text());
            return;
        }
        if p.game.ply() == p.coach_until && !p.in_book {
            self.status = format!("Opening done. Play it out against Maia {}; the coach goes quiet (m unmutes).", p.level);
        }
        self.opp_if_due();
    }

    fn opp_if_due(&mut self) {
        let Some(p) = self.play.as_mut() else { return };
        if p.your_turn() || p.result.is_some() || p.waiting {
            return;
        }
        let ply = p.game.ply();
        if p.in_book && ply < p.book.len() {
            let m = game::uci_to_move(p.game.pos(), &p.book[ply]).unwrap();
            p.game.push(m);
            p.ensure_len();
            p.book_move[ply] = true;
            p.in_book = ply + 1 < p.book.len();
            if !p.in_book {
                self.status = "End of the book line. From here the coach explains every move.".into();
            }
            self.after_move();
        } else {
            p.in_book = false;
            p.waiting = true;
            let explore = ply < p.coach_until;
            let avoid = p.avoid.as_ref().filter(|a| a.0 == ply).map(|a| a.1.clone());
            let _ = self.jobs.send(Job::Opp { moves: p.game.uci.clone(), explore, level: p.level, avoid });
        }
    }

    pub fn user_move(&mut self, m: Move) {
        if let Err(e) = self.can_move() {
            self.status = e;
            return;
        }
        let mut replaced = None;
        if let Some(p) = self.play.as_ref() {
            let shown = Self::shown(p);
            if shown < p.game.ply() {
                replaced = Some(format!("{}{}", Game::num(shown), p.game.san[shown]));
                self.rewind_to(shown);
            }
        }
        if let Some(r) = replaced {
            self.status = format!("Replaced {r}; playing on from here.");
        }
        let Some(p) = self.play.as_mut() else { return };
        let ply = p.game.ply();
        let uci = m.to_uci(CastlingMode::Standard).to_string();
        p.game.push(m);
        p.ensure_len();
        if p.in_book && ply < p.book.len() {
            if p.book[ply] == uci {
                p.book_move[ply] = true;
                p.in_book = ply + 1 < p.book.len();
                if !p.in_book {
                    self.status = "Book line complete. Now the coach takes over.".into();
                }
            } else {
                let book_san = game::san_of(&p.game.positions[ply], &p.book[ply]);
                p.in_book = false;
                self.status = format!("You left the book (book move: {book_san}). u to try again.");
            }
        }
        self.after_move();
    }

    fn finish(&mut self, text: String) {
        let Some(p) = self.play.as_mut() else { return };
        let res = match p.game.end() {
            Some(End::Mate(Color::White)) => "1-0",
            Some(End::Mate(Color::Black)) => "0-1",
            Some(_) => "1/2-1/2",
            None => if p.user == Color::White { "0-1" } else { "1-0" },
        };
        p.result = Some(text);
        p.view = Some(p.game.ply());
        p.panel = Panel::Coach;
        let you = "you".to_string();
        let opp = format!("maia {}", p.level);
        let (w, b) = if p.user == Color::White { (&you, &opp) } else { (&opp, &you) };
        let pgn = p.game.pgn(w, b, res);
        let dir = Config::data_dir().join("games");
        let ts = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0);
        let path = dir.join(format!("{ts}.pgn"));
        if std::fs::create_dir_all(&dir).and_then(|_| std::fs::write(&path, pgn)).is_ok() {
            p.saved = Some(path);
        }
    }

    /// Cut the game back to `target` plies, dropping everything after it.
    fn rewind_to(&mut self, target: usize) {
        let Some(p) = self.play.as_mut() else { return };
        while p.game.ply() > target {
            p.game.pop();
        }
        let n = p.game.positions.len();
        p.analysis.truncate(n);
        p.prob.truncate(n);
        p.book_move.truncate(n);
        p.book_move.resize(n, false);
        let ply = p.game.ply();
        p.in_book = !p.book.is_empty() && ply < p.book.len() && p.game.uci[..] == p.book[..ply];
        p.waiting = false;
        p.result = None;
        p.view = None;
        p.saved = None;
        p.lines = None;
        p.selected = None;
        p.panel = Panel::Coach;
        if p.analysis.get(ply).is_none_or(|a| a.is_none()) {
            self.analyse();
        }
    }

    pub fn undo(&mut self) {
        let Some(p) = self.play.as_ref() else { return };
        let ply = p.game.ply();
        if ply == 0 {
            return;
        }
        let mut target = ply - 1;
        while target > 0 && p.game.positions[target].turn() != p.user {
            target -= 1;
        }
        self.rewind_to(target);
        self.status = "Took back.".into();
        self.opp_if_due();
    }

    /// Position on screen (a past one while stepping through history).
    pub fn shown(p: &Play) -> usize {
        p.view.unwrap_or(p.game.ply())
    }

    /// Whether you may move in the shown position; Err explains why not.
    fn can_move(&self) -> Result<(), String> {
        let Some(p) = self.play.as_ref() else { return Err(String::new()) };
        let shown = Self::shown(p);
        if shown < p.game.ply() {
            if p.game.positions[shown].turn() != p.user {
                return Err("That position has them to move; step left once more to change your move.".into());
            }
            return Ok(());
        }
        if p.result.is_some() {
            return Err("Game over. Step back with left to fix a move, t restarts, Esc for the menu.".into());
        }
        if !p.your_turn() || p.waiting {
            return Err("Wait for the opponent's move.".into());
        }
        Ok(())
    }

    pub fn on_reply(&mut self, r: Reply) {
        match r {
            Reply::Status(s) => {
                if s.starts_with("Maia nets ready") || s.starts_with("download failed") {
                    self.downloading = false;
                }
                self.status = s;
            }
            Reply::Error(e) => {
                self.status = format!("error: {e}");
                if let Some(p) = self.play.as_mut() {
                    p.waiting = false;
                }
            }
            Reply::Analysis { moves, lines } => {
                let Some(p) = self.play.as_mut() else { return };
                if p.game.uci.starts_with(&moves) {
                    p.ensure_len();
                    p.analysis[moves.len()] = Some(lines);
                }
            }
            Reply::Opp { moves, mv, prob } => {
                let Some(p) = self.play.as_mut() else { return };
                if p.game.uci != moves || !p.waiting {
                    return;
                }
                p.waiting = false;
                let Some(m) = game::uci_to_move(p.game.pos(), &mv) else { return };
                let ply = p.game.ply();
                p.game.push(m);
                p.ensure_len();
                p.prob[ply] = prob;
                if let Some((i, book_mv)) = p.avoid.clone().filter(|a| a.0 == ply) {
                    let pos = &p.game.positions[i];
                    self.status = format!("They declined: {}{} instead of the book move {}.",
                        Game::num(i), game::san_of(pos, &p.game.uci[i]), game::san_of(pos, &book_mv));
                }
                self.after_move();
            }
            Reply::Lines { moves, cands } => {
                let Some(p) = self.play.as_mut() else { return };
                if p.game.uci == moves {
                    p.lines = Some(cands);
                }
            }
            Reply::Claude { ply, text } => {
                if let Some(p) = self.play.as_mut() {
                    p.claude = Some((ply, text));
                }
            }
        }
    }

    fn why(&mut self) {
        let Some(p) = self.play.as_mut() else { return };
        let shown = p.view.unwrap_or(p.game.ply());
        if shown == 0 {
            self.status = "No move to explain yet.".into();
            return;
        }
        let i = shown - 1;
        let (Some(Some(before)), Some(Some(after))) = (p.analysis.get(i), p.analysis.get(i + 1)) else {
            self.status = "Still analysing; try again in a moment.".into();
            return;
        };
        let pos = &p.game.positions[i];
        let you = pos.turn() == p.user;
        let v = coach::verdict(&p.game.uci[i], before, after, p.book_move[i]);
        let facts = coach::facts(&p.name, pos, &p.game.positions[i + 1], i, &p.game.uci[i], you, &v, before, after,
                                 p.prob[i], p.level);
        p.claude = Some((i, "Asking Claude...".into()));
        p.panel = Panel::Claude;
        let (tx, model) = (self.tx.clone(), self.cfg.model.clone());
        std::thread::spawn(move || {
            let text = crate::llm::explain(&model, &facts).unwrap_or_else(|e| format!("{e:#}"));
            let _ = tx.send(Reply::Claude { ply: i, text });
        });
    }

    fn click(&mut self, sq: Square) {
        if let Err(e) = self.can_move() {
            if !e.is_empty() {
                self.status = e;
            }
            return;
        }
        let Some(p) = self.play.as_mut() else { return };
        let pos = p.game.positions[Self::shown(p)].clone();
        let own = pos.board().piece_at(sq).is_some_and(|pc| pc.color == p.user);
        match p.selected {
            Some(from) if from == sq => p.selected = None,
            Some(from) => {
                let want = format!("{from}{sq}");
                let mv = pos.legal_moves().into_iter().find(|m| {
                    let u = m.to_uci(CastlingMode::Standard).to_string();
                    u.starts_with(&want) && (u.len() == 4 || u.ends_with('q'))
                });
                match mv {
                    Some(m) => self.user_move(m),
                    None => p.selected = own.then_some(sq),
                }
            }
            None if own => p.selected = Some(sq),
            None => {}
        }
    }

    fn move_cursor(&mut self, df: i32, dr: i32) {
        let Some(p) = self.play.as_mut() else { return };
        let flip = p.user == Color::Black;
        let (df, dr) = if flip { (-df, -dr) } else { (df, dr) };
        let f = (p.cursor.file() as i32 + df).clamp(0, 7) as u32;
        let r = (p.cursor.rank() as i32 + dr).clamp(0, 7) as u32;
        p.cursor = Square::from_coords(File::new(f), Rank::new(r));
    }

    pub fn on_mouse(&mut self, ev: MouseEvent) {
        if !matches!(ev.kind, MouseEventKind::Down(MouseButton::Left)) {
            return;
        }
        let Some(g) = self.geom else { return };
        if ev.column < g.x || ev.row < g.y {
            return;
        }
        let (c, r) = match g.px {
            Some((sq, pw, ph)) => (((ev.column - g.x) * pw + pw / 2) / sq, ((ev.row - g.y) * ph + ph / 2) / sq),
            None => ((ev.column - g.x) / g.cw, (ev.row - g.y) / g.ch),
        };
        if c > 7 || r > 7 {
            return;
        }
        let (f, rk) = if g.flipped { (7 - c, r) } else { (c, 7 - r) };
        let sq = Square::from_coords(File::new(f as u32), Rank::new(rk as u32));
        if let Some(p) = self.play.as_mut() {
            p.cursor = sq;
        }
        self.click(sq);
    }

    pub fn on_key(&mut self, k: KeyEvent) {
        if k.modifiers.contains(KeyModifiers::CONTROL) && k.code == KeyCode::Char('c') {
            self.quit = true;
            return;
        }
        if self.help {
            self.help = false;
            return;
        }
        if self.play.is_none() {
            return self.menu_key(k);
        }
        // Typing a move: anything goes until Enter/Esc.
        if !self.input.is_empty() {
            match k.code {
                KeyCode::Enter => self.submit(),
                KeyCode::Esc => self.input.clear(),
                KeyCode::Backspace => { self.input.pop(); }
                KeyCode::Char(c) if !c.is_whitespace() => self.input.push(c),
                _ => {}
            }
            return;
        }
        let shift = k.modifiers.contains(KeyModifiers::SHIFT);
        match k.code {
            KeyCode::Esc => { self.play = None; self.status.clear(); self.geom = None; }
            KeyCode::Char('?') => self.help = true,
            KeyCode::Char('u') => self.undo(),
            KeyCode::Char('s') => self.set_panel(Panel::Hint),
            KeyCode::Char('l') => {
                if let Some(p) = self.play.as_mut() {
                    if p.lines.is_none() {
                        let _ = self.jobs.send(Job::Lines { moves: p.game.uci.clone() });
                    }
                    p.panel = Panel::Lines;
                }
            }
            KeyCode::Char('w') => self.why(),
            KeyCode::Char('m') => {
                if let Some(p) = self.play.as_mut() {
                    p.coach_on = !p.coach_on;
                    self.status = if p.coach_on { "Coach on.".into() } else { "Coach quiet.".into() };
                }
            }
            KeyCode::Char('t') => {
                let item = self.menu_sel;
                self.start(item);
            }
            KeyCode::Left | KeyCode::Right if !shift => {
                let p = self.play.as_mut().unwrap();
                let n = p.game.ply();
                let cur = p.view.unwrap_or(n);
                let next = if k.code == KeyCode::Left { cur.saturating_sub(1) } else { (cur + 1).min(n) };
                p.view = if next == n && p.result.is_none() { None } else { Some(next) };
                p.selected = None;
                p.lines = None;
                p.panel = Panel::Coach;
            }
            KeyCode::Home => {
                let p = self.play.as_mut().unwrap();
                p.view = Some(0);
                p.selected = None;
            }
            KeyCode::End => {
                let p = self.play.as_mut().unwrap();
                p.view = if p.result.is_none() { None } else { Some(p.game.ply()) };
                p.selected = None;
            }
            KeyCode::Left => self.move_cursor(-1, 0),
            KeyCode::Right => self.move_cursor(1, 0),
            KeyCode::Up => self.move_cursor(0, 1),
            KeyCode::Down => self.move_cursor(0, -1),
            KeyCode::Enter | KeyCode::Char(' ') => {
                if let Some(sq) = self.play.as_ref().map(|p| p.cursor) {
                    self.click(sq);
                }
            }
            KeyCode::Char(c) if c.is_ascii_alphanumeric() => self.input.push(c),
            _ => {}
        }
    }

    fn set_panel(&mut self, panel: Panel) {
        if let Some(p) = self.play.as_mut() {
            p.panel = if p.panel == panel { Panel::Coach } else { panel };
        }
    }

    fn submit(&mut self) {
        let text = std::mem::take(&mut self.input);
        if let Err(e) = self.can_move() {
            self.status = e;
            return;
        }
        let Some(p) = self.play.as_ref() else { return };
        match game::parse_move(&p.game.positions[Self::shown(p)], &text) {
            Some(m) => { self.status.clear(); self.user_move(m) }
            None => self.status = format!("Not a legal move: {text}"),
        }
    }

    fn menu_key(&mut self, k: KeyEvent) {
        let n = Self::menu_len();
        match k.code {
            KeyCode::Char('q') | KeyCode::Esc => self.quit = true,
            KeyCode::Up | KeyCode::Char('k') => self.menu_sel = (self.menu_sel + n - 1) % n,
            KeyCode::Down | KeyCode::Char('j') => self.menu_sel = (self.menu_sel + 1) % n,
            KeyCode::Left | KeyCode::Right | KeyCode::Char('-') | KeyCode::Char('+') => {
                let up = matches!(k.code, KeyCode::Right | KeyCode::Char('+'));
                let lv = crate::worker::nearest_level(self.cfg.level);
                self.cfg.level = if up { (lv + 100).min(1900) } else { lv.saturating_sub(100).max(1100) };
                let _ = self.cfg.save();
            }
            KeyCode::Char('d') if !self.downloading => {
                self.downloading = true;
                self.status = "Downloading Maia nets...".into();
                let tx = self.tx.clone();
                std::thread::spawn(move || {
                    let msg = match crate::download_maia(|s| { let _ = tx.send(Reply::Status(s)); }) {
                        Ok(()) => "Maia nets ready.".to_string(),
                        Err(e) => format!("download failed: {e:#}"),
                    };
                    let _ = tx.send(Reply::Status(msg));
                });
            }
            KeyCode::Tab => self.line_mode = self.line_mode.next(),
            KeyCode::Char('?') => self.help = true,
            KeyCode::Enter | KeyCode::Char(' ') => self.start(self.menu_sel),
            _ => {}
        }
    }
}

/// Summary of your moves for the view panel.
pub fn summary(p: &Play) -> Vec<String> {
    let mut counts = [0usize; 3];
    let mut worst: Vec<(f64, String)> = vec![];
    for i in 0..p.game.ply() {
        if p.game.positions[i].turn() != p.user {
            continue;
        }
        if let Some((v, _)) = p.note(i) {
            match v.grade {
                Grade::Inaccuracy => counts[0] += 1,
                Grade::Mistake => counts[1] += 1,
                Grade::Blunder => counts[2] += 1,
                _ => {}
            }
            if v.grade.bad() {
                let san = game::san_of(&p.game.positions[i], &p.game.uci[i]);
                worst.push((v.loss, format!("{}{san}{}  -{:.0}%", Game::num(i), v.grade.mark(), v.loss)));
            }
        }
    }
    worst.sort_by(|a, b| b.0.total_cmp(&a.0));
    let mut out = vec![
        format!("Your moves: {} inaccuracies, {} mistakes, {} blunders.", counts[0], counts[1], counts[2]),
    ];
    if !worst.is_empty() {
        out.push("Costliest:".into());
        out.extend(worst.into_iter().take(5).map(|w| format!("  {}", w.1)));
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use ratatui::crossterm::event::{KeyEvent, KeyCode};
    use std::sync::mpsc;
    use std::time::{Duration, Instant};

    fn have(exe: &str) -> bool {
        std::process::Command::new(exe).stdin(std::process::Stdio::null()).stdout(std::process::Stdio::null())
            .spawn().map(|mut c| { let _ = c.kill(); }).is_ok()
    }

    fn app() -> (App, mpsc::Receiver<Reply>) {
        let cfg = Config { depth: 8, threads: 2, ..Config::default() };
        let (jt, jr) = mpsc::channel();
        let (tx, rx) = mpsc::channel();
        let (c, t) = (cfg.clone(), tx.clone());
        std::thread::spawn(move || crate::worker::run(c, jr, t));
        (App::new(cfg, jt, tx), rx)
    }

    /// Pump replies until the opponent has moved and every position is analysed.
    fn settle(a: &mut App, rx: &mpsc::Receiver<Reply>) {
        let t = Instant::now();
        while t.elapsed() < Duration::from_secs(60) {
            if let Ok(r) = rx.recv_timeout(Duration::from_millis(50)) {
                a.on_reply(r);
            }
            let p = a.play.as_ref().unwrap();
            if !p.waiting && p.analysis.iter().all(|x| x.is_some()) && p.analysis.len() == p.game.positions.len() {
                return;
            }
        }
        panic!("timed out: {}", a.status);
    }

    fn typed(a: &mut App, s: &str) {
        for c in s.chars() {
            a.on_key(KeyEvent::from(KeyCode::Char(c)));
        }
        a.on_key(KeyEvent::from(KeyCode::Enter));
    }

    fn render(a: &mut App, w: u16, h: u16) -> ratatui::buffer::Buffer {
        let mut t = ratatui::Terminal::new(ratatui::backend::TestBackend::new(w, h)).unwrap();
        t.draw(|f| crate::ui::draw(f, a)).unwrap();
        t.backend().buffer().clone()
    }

    #[test]
    fn opening_flow_with_stockfish() {
        if !have("stockfish") {
            eprintln!("stockfish not on PATH, skipping");
            return;
        }
        let (mut a, rx) = app();
        let italian = FREE_ITEMS + OPENINGS.iter().position(|o| o.name == "Italian Game").unwrap();
        a.menu_sel = italian;
        a.start(italian);
        typed(&mut a, "e4");
        settle(&mut a, &rx);
        {
            let p = a.play.as_ref().unwrap();
            assert_eq!(p.game.san, ["e4", "e5"], "opponent follows the book");
            assert!(p.in_book);
            assert_eq!(p.note(0).unwrap().0.grade, Grade::Book);
        }
        typed(&mut a, "nf3");
        settle(&mut a, &rx);
        typed(&mut a, "Bc4");
        settle(&mut a, &rx);
        {
            let p = a.play.as_ref().unwrap();
            assert!(!p.in_book, "book is over after 3.Bc4");
            assert_eq!(p.game.ply(), 6, "coached opponent replied: {:?} {}", p.game.san, a.status);
            if have("lc0") && crate::worker::maia_weights(1500).exists() {
                assert!(p.prob[5].is_some(), "Maia picked the reply: {}", a.status);
            }
        }
        // A blunder gets a verdict, a reason and a take-back.
        let before = a.play.as_ref().unwrap().game.ply();
        let blunder = {
            let p = a.play.as_ref().unwrap();
            // Any legal queen move to a square the opponent attacks would do; use the coach to find a bad one.
            let lines = p.analysis[before].as_ref().unwrap();
            let pos = p.game.pos();
            pos.legal_moves().iter().map(|m| m.to_uci(CastlingMode::Standard).to_string())
                .find(|u| !lines.iter().any(|l| l.mv() == u) && u.starts_with("c4") && (u.ends_with("f7")))
                .unwrap_or_else(|| lines.last().unwrap().mv().to_string())
        };
        typed(&mut a, &blunder);
        settle(&mut a, &rx);
        let text = a.play.as_ref().unwrap().note(before).unwrap().1.join("\n");
        assert!(text.contains('%'), "{text}");
        a.on_key(KeyEvent::from(KeyCode::Char('u')));
        settle(&mut a, &rx);
        assert_eq!(a.play.as_ref().unwrap().game.ply(), before, "undo returns to your move");

        // Candidate lines and hint.
        a.on_key(KeyEvent::from(KeyCode::Char('l')));
        let t = Instant::now();
        while a.play.as_ref().unwrap().lines.is_none() && t.elapsed() < Duration::from_secs(60) {
            if let Ok(r) = rx.recv_timeout(Duration::from_millis(50)) { a.on_reply(r); }
        }
        let p = a.play.as_ref().unwrap();
        let lt = coach::lines_text(p.game.pos(), p.game.ply(), p.lines.as_ref().unwrap(), p.level).join("\n");
        assert!(lt.contains("best"), "{lt}");

        // Render big and small; nothing but default colours.
        for (w, h) in [(120, 40), (80, 24)] {
            let buf = render(&mut a, w, h);
            for c in buf.content() {
                assert_eq!(c.fg, ratatui::style::Color::Reset);
                assert_eq!(c.bg, ratatui::style::Color::Reset);
            }
            let s: String = buf.content().iter().map(|c| c.symbol()).collect();
            assert!(s.contains("nixchess"));
        }
    }

    #[test]
    fn halasz_declined() {
        if !have("stockfish") {
            return;
        }
        let (mut a, rx) = app();
        let halasz = FREE_ITEMS + OPENINGS.iter().position(|o| o.name == "Halasz Gambit").unwrap();
        a.menu_sel = halasz;
        a.line_mode = LineMode::Declined;
        a.start(halasz);
        typed(&mut a, "e4");
        settle(&mut a, &rx);
        assert_eq!(a.play.as_ref().unwrap().game.san[1], "e5", "book until the decline point");
        typed(&mut a, "d4");
        settle(&mut a, &rx);
        let p = a.play.as_ref().unwrap();
        assert_eq!(p.game.ply(), 4);
        assert_ne!(p.game.uci[3], "e5d4", "opponent declined the gambit");
        assert!(a.status.contains("declined"), "{}", a.status);
        assert!(!p.in_book);
    }

    #[test]
    fn time_travel_replaces_a_move() {
        if !have("stockfish") {
            return;
        }
        let (mut a, rx) = app();
        a.start(0);
        typed(&mut a, "e4");
        settle(&mut a, &rx);
        typed(&mut a, "a3");
        settle(&mut a, &rx);
        assert_eq!(a.play.as_ref().unwrap().game.ply(), 4);
        for _ in 0..3 {
            a.on_key(KeyEvent::from(KeyCode::Left));
        }
        assert_eq!(a.play.as_ref().unwrap().view, Some(1));
        typed(&mut a, "d4");
        assert!(a.status.contains("them to move"), "{}", a.status);
        a.on_key(KeyEvent::from(KeyCode::Right));
        assert_eq!(a.play.as_ref().unwrap().view, Some(2));
        typed(&mut a, "Nf3");
        settle(&mut a, &rx);
        let p = a.play.as_ref().unwrap();
        assert_eq!(p.game.san[2], "Nf3", "2.a3 replaced");
        assert_eq!(p.game.ply(), 4, "opponent answered the new move");
        assert_eq!(p.view, None, "back to live play");
        assert!(p.analysis.iter().all(|x| x.is_some()));
    }

    #[test]
    fn pixel_board_layout() {
        let (jt, _jr) = mpsc::channel();
        let (tx, _rx) = mpsc::channel();
        let mut a = App::new(Config::default(), jt, tx);
        a.start(0);
        a.gfx = Some((12, 22)); // GohuFont 11 at 2x
        render(&mut a, 160, 50);
        let r = a.gfx_req.as_ref().expect("pixel board requested");
        assert_eq!(r.scale, 2);
        let g = a.geom.unwrap();
        // Click the centre of e2, then e4, in pixel coordinates.
        let at = |file: u16, rank: u16| {
            let sq = (crate::pixel::SQ * 2) as u16;
            let (x, y) = (file * sq + sq / 2, (7 - rank) * sq + sq / 2);
            MouseEvent { kind: MouseEventKind::Down(MouseButton::Left), column: g.x + x / 12, row: g.y + y / 22,
                         modifiers: KeyModifiers::NONE }
        };
        a.on_mouse(at(4, 1));
        a.on_mouse(at(4, 3));
        assert_eq!(a.play.as_ref().unwrap().game.san, ["e4"]);
        // Too small for the panel at any scale: ASCII fallback.
        render(&mut a, 60, 20);
        assert!(a.gfx_req.is_none());
    }

    #[test]
    fn click_to_move_and_menu_renders() {
        let (jt, _jr) = mpsc::channel();
        let (tx, _rx) = mpsc::channel();
        let mut a = App::new(Config::default(), jt, tx);
        let buf = render(&mut a, 100, 30);
        let s: String = buf.content().iter().map(|c| c.symbol()).collect();
        assert!(s.contains("Italian Game"));
        a.start(0);
        render(&mut a, 120, 40);
        let g = a.geom.unwrap();
        let click = |a: &mut App, file: u16, rank: u16| {
            a.on_mouse(MouseEvent {
                kind: MouseEventKind::Down(MouseButton::Left),
                column: g.x + file * g.cw + 1,
                row: g.y + (7 - rank) * g.ch + 1,
                modifiers: KeyModifiers::NONE,
            });
        };
        click(&mut a, 4, 1); // e2
        assert_eq!(a.play.as_ref().unwrap().selected, Some(Square::E2));
        click(&mut a, 4, 3); // e4
        assert_eq!(a.play.as_ref().unwrap().game.san, ["e4"]);
    }
}
