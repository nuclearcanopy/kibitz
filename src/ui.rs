//! Rendering: plain ASCII, monochrome (terminal default colours, reverse video for light squares).
use crate::app::{summary, App, BoardGeom, Panel, Play, FREE_ITEMS};
use crate::coach;
use crate::game::Game;
use crate::openings::OPENINGS;
use ratatui::layout::{Constraint, Layout, Rect};
use ratatui::style::{Modifier, Style};
use ratatui::symbols::border;
use ratatui::text::{Line, Span};
use ratatui::widgets::{Block, Borders, Clear, Paragraph, Wrap};
use ratatui::Frame;
use shakmaty::{Color, File, Piece, Position, Rank, Role, Square};

const ASCII_BORDER: border::Set = border::Set {
    top_left: "+", top_right: "+", bottom_left: "+", bottom_right: "+",
    vertical_left: "|", vertical_right: "|", horizontal_top: "-", horizontal_bottom: "-",
};

/// 5x3 piece art; '*' is filled with '#' for black and ' ' for white.
fn art(role: Role) -> [&'static str; 3] {
    match role {
        Role::King => [" _+_ ", " (*) ", " /*\\ "],
        Role::Queen => [" \\^/ ", " (*) ", " /*\\ "],
        Role::Rook => [" uuu ", " |*| ", " /*\\ "],
        Role::Bishop => ["  o  ", " (*) ", " /*\\ "],
        Role::Knight => ["  /\\ ", " /*o)", " /*\\ "],
        Role::Pawn => ["     ", "  o  ", " /*\\ "],
    }
}

/// 3x2 art for medium boards.
fn art_small(role: Role) -> [&'static str; 2] {
    match role {
        Role::King => ["_+_", "(*)"],
        Role::Queen => ["\\^/", "(*)"],
        Role::Rook => ["uuu", "|*|"],
        Role::Bishop => [" o ", "(*)"],
        Role::Knight => [" /\\", "/*o"],
        Role::Pawn => [" o ", "/*\\"],
    }
}

#[derive(Clone, Copy, PartialEq)]
pub enum Size {
    Small,
    Medium,
    Big,
}

impl Size {
    fn dims(self) -> (u16, u16) {
        match self {
            Size::Small => (3, 1),
            Size::Medium => (5, 2),
            Size::Big => (7, 3),
        }
    }
}

fn letter(p: Piece) -> char {
    let c = p.role.char();
    if p.color.is_white() { c.to_ascii_uppercase() } else { c }
}

#[derive(Default)]
struct Marks {
    cursor: Option<Square>,
    selected: Option<Square>,
    last: Vec<Square>,
    targets: Vec<Square>,
}

fn sq_at(col: u16, row: u16, flipped: bool) -> Square {
    let (f, r) = if flipped { (7 - col, row) } else { (col, 7 - row) };
    Square::from_coords(File::new(f as u32), Rank::new(r as u32))
}

fn cell(pos: &shakmaty::Chess, sq: Square, size: Size, m: &Marks) -> Vec<String> {
    let piece = pos.board().piece_at(sq);
    let (w, h) = size.dims();
    let (w, h) = (w as usize, h as usize);
    let big = size != Size::Small;
    let mut g = vec![vec![' '; w]; h];
    if let Some(p) = piece {
        let fill = if p.color.is_white() { ' ' } else { '#' };
        let rows: Vec<&str> = match size {
            Size::Big => art(p.role).to_vec(),
            Size::Medium => art_small(p.role).to_vec(),
            Size::Small => vec![],
        };
        if rows.is_empty() {
            g[0][1] = letter(p);
        }
        for (r, row) in rows.iter().enumerate() {
            for (c, ch) in row.chars().enumerate() {
                g[r][c + 1] = if ch == '*' { fill } else { ch };
            }
        }
    }
    let mid = h / 2;
    if m.targets.contains(&sq) {
        if piece.is_some() {
            g[h - 1][0] = 'x';
            g[h - 1][w - 1] = 'x';
        } else {
            g[mid][w / 2] = '.';
        }
    }
    if m.last.contains(&sq) && big {
        g[0][0] = '.';
        g[0][w - 1] = '.';
    }
    if m.selected == Some(sq) {
        g[mid][0] = '[';
        g[mid][w - 1] = ']';
    } else if m.cursor == Some(sq) {
        g[mid][0] = '>';
        g[mid][w - 1] = '<';
    } else if m.last.contains(&sq) && !big {
        g[0][0] = '\'';
    }
    g.into_iter().map(|r| r.into_iter().collect()).collect()
}

fn board(f: &mut Frame, area: Rect, pos: &shakmaty::Chess, flipped: bool, size: Size, m: &Marks) -> BoardGeom {
    let (cw, ch) = size.dims();
    let mut lines: Vec<Line> = Vec::new();
    for row in 0..8u16 {
        let cells: Vec<(Vec<String>, bool)> = (0..8u16)
            .map(|col| {
                let sq = sq_at(col, row, flipped);
                let light = (sq.file() as u32 + sq.rank() as u32) % 2 == 1;
                (cell(pos, sq, size, m), light)
            })
            .collect();
        for sub in 0..ch as usize {
            let rank = sq_at(0, row, flipped).rank().char();
            let label = if sub == ch as usize / 2 { format!("{rank} ") } else { "  ".into() };
            let mut spans = vec![Span::raw(label)];
            for (c, light) in &cells {
                let st = if *light { Style::default().add_modifier(Modifier::REVERSED) } else { Style::default() };
                spans.push(Span::styled(c[sub].clone(), st));
            }
            lines.push(Line::from(spans));
        }
    }
    let mut files = String::from("  ");
    for col in 0..8u16 {
        let fc = sq_at(col, 0, flipped).file().char();
        let pad = (cw as usize - 1) / 2;
        files += &format!("{}{fc}{}", " ".repeat(pad), " ".repeat(cw as usize - 1 - pad));
    }
    lines.push(Line::raw(files));
    f.render_widget(Paragraph::new(lines), area);
    BoardGeom { x: area.x + 2, y: area.y, cw, ch, flipped }
}

pub fn draw(f: &mut Frame, app: &mut App) {
    if app.play.is_some() {
        draw_play(f, app);
    } else {
        draw_menu(f, app);
    }
    if app.help {
        draw_help(f);
    }
}

fn bold(s: impl Into<String>) -> Span<'static> {
    Span::styled(s.into(), Style::default().add_modifier(Modifier::BOLD))
}

fn draw_menu(f: &mut Frame, app: &App) {
    let area = f.area().inner(ratatui::layout::Margin { horizontal: 2, vertical: 1 });
    let [head, body, foot, status] = Layout::vertical([
        Constraint::Length(3), Constraint::Min(5), Constraint::Length(2), Constraint::Length(1),
    ]).areas(area);
    f.render_widget(Paragraph::new(vec![
        Line::from(bold("nixchess")),
        Line::raw("pick an opening, learn it with the coach, then play it out"),
    ]), head);
    let [list, info] = Layout::horizontal([Constraint::Length(34), Constraint::Min(20)]).areas(body);
    let mut items: Vec<String> = vec!["free game as white".into(), "free game as black".into()];
    items.extend(OPENINGS.iter().map(|o| format!("{} ({})", o.name, if o.color.is_white() { "w" } else { "b" })));
    let h = list.height as usize;
    let top = app.menu_sel.saturating_sub(h.saturating_sub(1));
    let lines: Vec<Line> = items.iter().enumerate().skip(top).take(h).map(|(i, s)| {
        if i == app.menu_sel {
            Line::from(Span::styled(format!("> {s}"), Style::default().add_modifier(Modifier::REVERSED)))
        } else {
            Line::raw(format!("  {s}"))
        }
    }).collect();
    f.render_widget(Paragraph::new(lines), list);
    let mut desc = vec![];
    if app.menu_sel >= FREE_ITEMS {
        let o = &OPENINGS[app.menu_sel - FREE_ITEMS];
        desc.push(Line::from(bold(o.name)));
        desc.push(Line::raw(format!("you play {}", if o.color.is_white() { "white" } else { "black" })));
        desc.push(Line::raw(""));
        desc.push(Line::raw(numbered(o.moves)));
        desc.push(Line::raw(""));
        desc.push(Line::raw(o.idea));
        desc.push(Line::raw(""));
        desc.push(Line::raw(format!("line: {}  (tab)", app.line_mode.word())));
    } else {
        desc.push(Line::from(bold("free game")));
        desc.push(Line::raw(""));
        desc.push(Line::raw("No book line. The coach explains every move for the first moves, then you play on."));
    }
    desc.push(Line::raw(""));
    desc.push(Line::raw(format!("opponent: maia {}", crate::worker::nearest_level(app.cfg.level))));
    let nets = crate::worker::maia_weights(crate::worker::nearest_level(app.cfg.level)).exists();
    if !nets {
        desc.push(Line::raw("maia net missing: press d to download (otherwise Stockfish plays at that Elo)"));
    }
    f.render_widget(Paragraph::new(desc).wrap(Wrap { trim: false }), info);
    f.render_widget(Paragraph::new("enter play   up/down choose   tab book/declined   left/right rating   d download maia   ? help   q quit"), foot);
    f.render_widget(Paragraph::new(app.status.clone()), status);
}

fn numbered(moves: &str) -> String {
    moves.split_whitespace().enumerate().map(|(i, m)| {
        if i % 2 == 0 { format!("{}.{m}", i / 2 + 1) } else { m.to_string() }
    }).collect::<Vec<_>>().join(" ")
}

fn draw_play(f: &mut Frame, app: &mut App) {
    let area = f.area();
    let p = app.play.as_ref().unwrap();
    let size = if area.height >= 30 && area.width >= 92 {
        Size::Big
    } else if area.height >= 21 && area.width >= 74 {
        Size::Medium
    } else {
        Size::Small
    };
    let (cw, ch) = size.dims();
    let (bw, bh) = (2 + 8 * cw, 8 * ch + 1);
    let [head, mid, status, input] = Layout::vertical([
        Constraint::Length(2), Constraint::Min(bh), Constraint::Length(1), Constraint::Length(1),
    ]).areas(area);
    let [left, right] = Layout::horizontal([Constraint::Length(bw + 3), Constraint::Min(20)]).areas(mid);

    // Header.
    let shown = p.review.unwrap_or(p.game.ply());
    let mut h = format!(" nixchess | {} | you: {} | vs maia {} | {}", p.name,
        if p.user.is_white() { "white" } else { "black" }, p.level, p.phase());
    if p.coach_visible() {
        if let Some(e) = p.eval(shown) {
            h += &format!(" | you {e:.0}%");
        }
    }
    if p.waiting {
        h += " | thinking";
    }
    f.render_widget(Paragraph::new(Line::from(bold(h))), head);

    // Board.
    let pos = &p.game.positions[shown];
    let mut marks = Marks::default();
    if shown > 0 {
        let uci = &p.game.uci[shown - 1];
        marks.last = [&uci[0..2], &uci[2..4]].iter().filter_map(|s| s.parse().ok()).collect();
    }
    if p.review.is_none() {
        marks.cursor = Some(p.cursor);
        marks.selected = p.selected;
        if let Some(from) = p.selected {
            marks.targets = pos.legal_moves().iter()
                .map(|m| m.to_uci(shakmaty::CastlingMode::Standard).to_string())
                .filter(|u| u.starts_with(&from.to_string()))
                .filter_map(|u| u[2..4].parse().ok())
                .collect();
        }
    }
    let barea = Rect { x: left.x + 1, y: left.y, width: bw.min(left.width), height: bh.min(left.height) };
    let geom = board(f, barea, pos, p.user == Color::Black, size, &marks);

    // Panel: coach text on top, moves below.
    let [notes, moves] = Layout::vertical([Constraint::Min(4), Constraint::Length(5)]).areas(right);
    let text = panel_text(p);
    f.render_widget(Paragraph::new(text.into_iter().map(Line::raw).collect::<Vec<_>>()).wrap(Wrap { trim: false }), notes);
    f.render_widget(Paragraph::new(move_list(&p.game, shown)).wrap(Wrap { trim: false }), moves);

    f.render_widget(Paragraph::new(format!(" {}", app.status)), status);
    let prompt = if p.result.is_some() {
        " left/right review   u take back   t again   Esc menu".to_string()
    } else if p.your_turn() && !p.waiting {
        format!(" move> {}_", app.input)
    } else {
        " ...".to_string()
    };
    let [pl, pr] = Layout::horizontal([Constraint::Min(10), Constraint::Length(8)]).areas(input);
    f.render_widget(Paragraph::new(prompt), pl);
    f.render_widget(Paragraph::new("? help"), pr);
    app.geom = Some(geom);
}

fn move_list(g: &Game, shown: usize) -> Vec<Line<'static>> {
    let mut spans = vec![];
    for (i, s) in g.san.iter().enumerate() {
        let t = if i % 2 == 0 { format!("{}.{s}", i / 2 + 1) } else { s.clone() };
        let st = if i + 1 == shown { Style::default().add_modifier(Modifier::REVERSED) } else { Style::default() };
        spans.push(Span::styled(t, st));
        spans.push(Span::raw(" "));
    }
    vec![Line::from(spans)]
}

fn panel_text(p: &Play) -> Vec<String> {
    let shown = p.review.unwrap_or(p.game.ply());
    let pos = &p.game.positions[shown];
    match p.panel {
        Panel::Hint => match p.analysis.get(shown).and_then(|a| a.as_ref()) {
            Some(l) => coach::hint(pos, shown, l),
            None => vec!["Analysing...".into()],
        },
        Panel::Lines => match &p.lines {
            Some(c) => coach::lines_text(pos, shown, c, p.level),
            None => vec!["Looking at the candidate moves...".into()],
        },
        Panel::Claude => match &p.claude {
            Some((i, t)) => vec![format!("Claude on {}{}:", Game::num(*i), p.game.san.get(*i).cloned().unwrap_or_default()), String::new(), t.clone()],
            None => vec![],
        },
        Panel::Coach => coach_text(p, shown),
    }
}

fn coach_text(p: &Play, shown: usize) -> Vec<String> {
    let mut out = vec![];
    if let Some(r) = &p.result {
        out.push(format!("Game over: {r}."));
        out.extend(summary(p));
        if let Some(s) = &p.saved {
            out.push(format!("Saved {}", s.display()));
        }
        out.push(String::new());
        if shown > 0 {
            match p.note(shown - 1) {
                Some((_, t)) => out.extend(t),
                None => out.push("Analysing...".into()),
            }
        }
        return out;
    }
    if !p.coach_visible() {
        out.push(format!("Playing it out against maia {}.", p.level));
        out.push("The coach is quiet so it feels like a real game; m unmutes, s shows the best move.".into());
        out.push("When the game ends you get a review of every move.".into());
        return out;
    }
    if p.in_book || p.game.ply() <= p.book.len() {
        out.push(format!("{}: {}", p.name, p.idea));
        if p.in_book && p.your_turn() {
            let next = crate::game::san_of(p.game.pos(), &p.book[p.game.ply()]);
            out.push(format!("Book move here: {next}"));
        }
        out.push(String::new());
    }
    // Last two moves, oldest first.
    let n = p.game.ply();
    for i in n.saturating_sub(2)..n {
        match p.note(i) {
            Some((_, t)) => out.extend(t),
            None => out.push(format!("{}{}  analysing...", Game::num(i), p.game.san[i])),
        }
        out.push(String::new());
    }
    if n == 0 && p.your_turn() {
        out.push("Your move. Type it (e4, Nf3, O-O) and press Enter, or click a piece and then its square.".into());
    }
    out
}

fn draw_help(f: &mut Frame) {
    let text = "\
moves     type SAN or UCI and Enter (e4, Nf3, exd5, O-O, e7e8q)
          or click a piece, then its square (arrows + space work too)
u         take back your last move
s         best move here, and why
l         candidate moves: which are good, which are bad, and why
w         ask Claude to explain the last move (needs `ant auth login`
          or ANTHROPIC_API_KEY)
m         mute / unmute the coach
t         restart this opening
Esc       back to the menu        Ctrl-C quit

In the menu, tab picks whether the opponent follows the book or
declines it (plays a human alternative at their last book move).

Flow: you play the book line (the opponent follows it), then the coach
explains each move for a while: your mistakes with the refutation, the
opponent's popular replies and whether they are good. After that the
coach goes quiet and you finish the game against Maia. At the end,
left/right steps through the game with comments on every move.

any key closes this";
    let a = f.area();
    let w = 76.min(a.width);
    let h = 25.min(a.height);
    let r = Rect { x: a.x + (a.width - w) / 2, y: a.y + (a.height - h) / 2, width: w, height: h };
    f.render_widget(Clear, r);
    f.render_widget(
        Paragraph::new(text).block(Block::default().borders(Borders::ALL).border_set(ASCII_BORDER).title(" help ")),
        r,
    );
}
