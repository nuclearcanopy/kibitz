//! Pixel-art board for terminals with the kitty graphics protocol. Art pixels are drawn at the
//! terminal font's pixel size (GohuFont cells are 6x11 or 8x14 font pixels), nearest-neighbour.
use crate::ui::{sq_at, Marks};
use shakmaty::{Chess, Color, Position, Role};
use std::io::Write;

/// Square size in font pixels.
pub const SQ: usize = 24;
pub const BOARD: usize = SQ * 8;

const PAWN: &[&str] = &[
    "................",
    "......####......",
    ".....#hwws#.....",
    "....#hwwwss#....",
    "....#hwwwss#....",
    ".....#hwss#.....",
    "....##hwss##....",
    "....#hhwwss#....",
    ".....#hwss#.....",
    "....#hwwwss#....",
    "...#hwwwwwss#...",
    "..#hhwwwwwwss#..",
    "..############..",
];

const ROOK: &[&str] = &[
    ".###..####..###.",
    ".#h#..#ws#..#s#.",
    ".#hw###ww###ws#.",
    ".#hwwwwwwwwwss#.",
    "..############..",
    "...#hwwwwwss#...",
    "...#hwwwwwss#...",
    "...#hwwwwwss#...",
    "...#hwwwwwss#...",
    "...#hwwwwwss#...",
    "..##hwwwwwss##..",
    ".#hhwwwwwwwwss#.",
    ".##############.",
];

const KNIGHT: &[&str] = &[
    ".......##.......",
    "......#hw##.....",
    ".....#hwwww##...",
    "....#hwwwwwws#..",
    "...#hw#wwwwwss#.",
    "..#hwwwwwwwwss#.",
    ".#hwwwwwwwwwss#.",
    ".#hww###wwwwss#.",
    "..##...#wwwwss#.",
    "......#hwwwwss#.",
    ".....#hwwwwwss#.",
    "....#hwwwwwwss#.",
    "...#hwwwwwwwwss#",
    "...#############",
];

const BISHOP: &[&str] = &[
    ".......##.......",
    "......#hs#......",
    ".......##.......",
    "......#hws#.....",
    ".....#hwwss#....",
    "....#hww#wss#...",
    "....#hw#wwss#...",
    "....#hwwwwss#...",
    ".....#hwwss#....",
    "......#hws#.....",
    ".....##hws##....",
    "....#hwwwwss#...",
    "...#hwwwwwwss#..",
    "..############..",
];

const QUEEN: &[&str] = &[
    "..#....##....#..",
    ".#h#..#hs#..#s#.",
    "..#w#..##..#s#..",
    "..#hw#.##.#ws#..",
    "..#hww#ww#wss#..",
    "..#hwwwwwwwss#..",
    "...#hwwwwwss#...",
    "...##########...",
    "....#hwwwss#....",
    "....#hwwwss#....",
    "...#hwwwwwss#...",
    "..#hwwwwwwwss#..",
    ".##############.",
];

const KING: &[&str] = &[
    "......####......",
    "......#hs#......",
    "....###hs###....",
    "....#hhwwss#....",
    "....###hs###....",
    "......#hs#......",
    "....########....",
    "...#hwwwwwss#...",
    "...#hwwwwwss#...",
    "....#hwwwss#....",
    "....#hwwwss#....",
    "...#hwwwwwss#...",
    "..#hwwwwwwwss#..",
    ".##############.",
];

fn sprite(r: Role) -> &'static [&'static str] {
    match r {
        Role::Pawn => PAWN,
        Role::Rook => ROOK,
        Role::Knight => KNIGHT,
        Role::Bishop => BISHOP,
        Role::Queen => QUEEN,
        Role::King => KING,
    }
}

type Rgb = [u8; 3];
const LIGHT: Rgb = [0xc4, 0xc4, 0xc4];
const DARK: Rgb = [0x6c, 0x6c, 0x6c];
const LIGHT_LAST: Rgb = [0xe6, 0xe6, 0xe6];
const DARK_LAST: Rgb = [0x8a, 0x8a, 0x8a];
const OUTLINE: Rgb = [0, 0, 0];

fn mul(c: Rgb, f: f32) -> Rgb {
    c.map(|v| (v as f32 * f) as u8)
}

/// (body, highlight, shade) for a piece colour.
fn palette(c: Color) -> (Rgb, Rgb, Rgb) {
    if c.is_white() {
        ([0xee; 3], [0xff; 3], [0xa0; 3])
    } else {
        ([0x2c; 3], [0x50; 3], [0x14; 3])
    }
}

struct Canvas {
    n: usize,
    px: Vec<u8>,
}

impl Canvas {
    fn put(&mut self, x: usize, y: usize, c: Rgb) {
        if x < self.n && y < self.n {
            let i = (y * self.n + x) * 3;
            self.px[i..i + 3].copy_from_slice(&c);
        }
    }
    fn rect(&mut self, x: usize, y: usize, w: usize, h: usize, c: Rgb) {
        for yy in y..y + h {
            for xx in x..x + w {
                self.put(xx, yy, c);
            }
        }
    }
}

/// Board image at 1x font pixels, scaled by `scale`. Returns (width, height, RGB).
pub fn render(pos: &Chess, flipped: bool, m: &Marks, scale: usize) -> (usize, usize, Vec<u8>) {
    let mut cv = Canvas { n: BOARD, px: vec![0; BOARD * BOARD * 3] };
    // Squares first, then shadows, then pieces, so shadows never cover a neighbour's piece.
    let mut squares = vec![];
    for row in 0..8u16 {
        for col in 0..8u16 {
            let sq = sq_at(col, row, flipped);
            let light = (sq.file() as u32 + sq.rank() as u32) % 2 == 1;
            let last = m.last.contains(&sq);
            let base = match (light, last) {
                (true, false) => LIGHT,
                (true, true) => LIGHT_LAST,
                (false, false) => DARK,
                (false, true) => DARK_LAST,
            };
            let (x0, y0) = (col as usize * SQ, row as usize * SQ);
            cv.rect(x0, y0, SQ, SQ, base);
            squares.push((sq, x0, y0, base, light));
        }
    }
    let place = |art: &[&str], x0: usize, y0: usize| {
        let h = art.len();
        (x0 + (SQ - art[0].len()) / 2, y0 + SQ - 4 - h)
    };
    for &(sq, x0, y0, base, _) in &squares {
        if let Some(p) = pos.board().piece_at(sq) {
            let art = sprite(p.role);
            let (ox, oy) = place(art, x0, y0);
            let shadow = mul(base, 0.62);
            for (y, row) in art.iter().enumerate() {
                for (x, ch) in row.bytes().enumerate() {
                    if ch != b'.' {
                        cv.put(ox + x + 2, oy + y + 2, shadow);
                    }
                }
            }
        }
    }
    for &(sq, x0, y0, base, light) in &squares {
        if let Some(p) = pos.board().piece_at(sq) {
            let art = sprite(p.role);
            let (ox, oy) = place(art, x0, y0);
            let (body, hi, sh) = palette(p.color);
            for (y, row) in art.iter().enumerate() {
                for (x, ch) in row.bytes().enumerate() {
                    let c = match ch {
                        b'#' => OUTLINE,
                        b'w' => body,
                        b'h' => hi,
                        b's' => sh,
                        _ => continue,
                    };
                    cv.put(ox + x, oy + y, c);
                }
            }
        }
        let ink = if light { [0x10; 3] } else { [0xf0; 3] };
        if m.targets.contains(&sq) {
            if pos.board().piece_at(sq).is_some() {
                for i in 0..5 {
                    for j in 0..5 - i {
                        cv.put(x0 + i, y0 + j, ink);
                        cv.put(x0 + SQ - 1 - i, y0 + j, ink);
                        cv.put(x0 + i, y0 + SQ - 1 - j, ink);
                        cv.put(x0 + SQ - 1 - i, y0 + SQ - 1 - j, ink);
                    }
                }
            } else {
                cv.rect(x0 + SQ / 2 - 2, y0 + SQ / 2 - 2, 4, 4, mul(base, 0.55));
            }
        }
        if m.selected == Some(sq) {
            cv.rect(x0, y0, SQ, 2, ink);
            cv.rect(x0, y0 + SQ - 2, SQ, 2, ink);
            cv.rect(x0, y0, 2, SQ, ink);
            cv.rect(x0 + SQ - 2, y0, 2, SQ, ink);
        } else if m.cursor == Some(sq) {
            for (cx, cy) in [(0, 0), (SQ - 6, 0), (0, SQ - 2), (SQ - 6, SQ - 2)] {
                cv.rect(x0 + cx, y0 + cy, 6, 2, ink);
            }
            for (cx, cy) in [(0, 0), (SQ - 2, 0), (0, SQ - 6), (SQ - 2, SQ - 6)] {
                cv.rect(x0 + cx, y0 + cy, 2, 6, ink);
            }
        }
    }
    let n = BOARD * scale;
    if scale == 1 {
        return (n, n, cv.px);
    }
    let mut out = vec![0u8; n * n * 3];
    for y in 0..n {
        for x in 0..n {
            let s = ((y / scale) * BOARD + x / scale) * 3;
            let d = (y * n + x) * 3;
            out[d..d + 3].copy_from_slice(&cv.px[s..s + 3]);
        }
    }
    (n, n, out)
}

/// Integer font-pixel size for a terminal cell, assuming a GohuFont-like bitmap font
/// (6x11 or 8x14 font pixels per cell). Falls back to cell height / 11.
pub fn font_scale(cw: u16, ch: u16) -> usize {
    for (bw, bh) in [(6u16, 11u16), (8, 14), (7, 14), (6, 12), (8, 16)] {
        if cw >= bw && cw.is_multiple_of(bw) && ch.is_multiple_of(bh) && cw / bw == ch / bh {
            return (cw / bw) as usize;
        }
    }
    ((ch as f32 / 11.0).round() as usize).max(1)
}

/// Terminal cell size in pixels, if the terminal reports it.
pub fn cell_px() -> Option<(u16, u16)> {
    let ws = ratatui::crossterm::terminal::window_size().ok()?;
    if ws.width == 0 || ws.height == 0 || ws.columns == 0 || ws.rows == 0 {
        return None;
    }
    Some((ws.width / ws.columns, ws.height / ws.rows))
}

/// Whether to use kitty graphics: config "kitty" forces it, "ascii" disables, "auto" detects.
pub fn enabled(mode: &str) -> bool {
    match mode {
        "kitty" => true,
        "ascii" => false,
        _ => {
            let env = |k: &str| std::env::var(k).unwrap_or_default();
            std::env::var_os("TMUX").is_none()
                && (env("TERM").contains("kitty")
                    || std::env::var_os("KITTY_WINDOW_ID").is_some()
                    || matches!(env("TERM_PROGRAM").as_str(), "WezTerm" | "ghostty"))
        }
    }
}

fn base64(data: &[u8]) -> String {
    const T: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut s = String::with_capacity(data.len().div_ceil(3) * 4);
    for c in data.chunks(3) {
        let n = (c[0] as u32) << 16 | (*c.get(1).unwrap_or(&0) as u32) << 8 | *c.get(2).unwrap_or(&0) as u32;
        for i in 0..4 {
            if i <= c.len() {
                s.push(T[(n >> (18 - 6 * i) & 63) as usize] as char);
            } else {
                s.push('=');
            }
        }
    }
    s
}

/// One kitty image (id 1) re-sent only when its content or place changes.
#[derive(Default)]
pub struct Kitty {
    last: Option<u64>,
}

pub struct Request {
    pub col: u16,
    pub row: u16,
    pub pos: Chess,
    pub flipped: bool,
    pub marks: Marks,
    pub scale: usize,
}

impl Kitty {
    pub fn show(&mut self, out: &mut impl Write, r: &Request) -> std::io::Result<()> {
        use std::hash::{Hash, Hasher};
        let mut h = std::collections::hash_map::DefaultHasher::new();
        let fen = shakmaty::fen::Fen::from_position(r.pos.clone(), shakmaty::EnPassantMode::Legal).to_string();
        (r.col, r.row, fen, r.flipped, &r.marks, r.scale).hash(&mut h);
        let key = h.finish();
        if self.last == Some(key) {
            return Ok(());
        }
        let (w, hgt, rgb) = render(&r.pos, r.flipped, &r.marks, r.scale);
        let mut z = flate2::write::ZlibEncoder::new(Vec::new(), flate2::Compression::fast());
        z.write_all(&rgb)?;
        let data = base64(&z.finish()?);
        let mut buf = format!("\x1b7\x1b[{};{}H", r.row + 1, r.col + 1);
        let chunks: Vec<&[u8]> = data.as_bytes().chunks(4096).collect();
        for (i, c) in chunks.iter().enumerate() {
            let more = (i + 1 < chunks.len()) as u8;
            let c = std::str::from_utf8(c).unwrap();
            if i == 0 {
                buf += &format!("\x1b_Ga=T,f=24,s={w},v={hgt},i=1,p=1,q=2,C=1,o=z,m={more};{c}\x1b\\");
            } else {
                buf += &format!("\x1b_Gm={more};{c}\x1b\\");
            }
        }
        buf += "\x1b8";
        out.write_all(buf.as_bytes())?;
        out.flush()?;
        self.last = Some(key);
        Ok(())
    }

    /// Force a re-send (after a resize clears the screen).
    pub fn invalidate(&mut self) {
        self.last = None;
    }

    pub fn hide(&mut self, out: &mut impl Write) -> std::io::Result<()> {
        if self.last.take().is_some() {
            out.write_all(b"\x1b_Ga=d,d=I,i=1,q=2\x1b\\")?;
            out.flush()?;
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sprites_are_rectangular_and_fit() {
        for r in [Role::Pawn, Role::Knight, Role::Bishop, Role::Rook, Role::Queen, Role::King] {
            let a = sprite(r);
            assert!(a.iter().all(|row| row.len() == a[0].len()), "{r:?}");
            assert!(a[0].len() + 2 <= SQ && a.len() + 4 <= SQ, "{r:?}");
        }
    }

    #[test]
    fn renders_monochrome_and_scales() {
        let (w, h, px) = render(&Chess::default(), false, &Marks::default(), 2);
        assert_eq!((w, h), (BOARD * 2, BOARD * 2));
        assert!(px.chunks(3).all(|c| c[0] == c[1] && c[1] == c[2]), "grey only");
        // a8 (top-left) is light, b8 dark: compare corner pixels.
        assert_eq!(&px[0..3], &LIGHT);
    }

    #[test]
    fn gohufont_scale() {
        assert_eq!(font_scale(12, 22), 2);
        assert_eq!(font_scale(6, 11), 1);
        assert_eq!(font_scale(16, 28), 2);
        assert_eq!(font_scale(10, 21), 2);
        assert_eq!(base64(b"Man"), "TWFu");
        assert_eq!(base64(b"Ma"), "TWE=");
    }
}
