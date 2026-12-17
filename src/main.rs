mod app;
mod coach;
mod config;
mod engine;
mod game;
mod llm;
mod openings;
mod pixel;
mod ui;
mod worker;

use anyhow::{anyhow, Result};
use config::Config;
use ratatui::crossterm::event::{self, DisableMouseCapture, EnableMouseCapture, Event, KeyEventKind};
use ratatui::crossterm::execute;
use std::io::Read;
use std::sync::mpsc;
use std::time::Duration;

const MAIA_URL: &str = "https://github.com/CSSLab/maia-chess/releases/download/v1.0/maia-{level}.pb.gz";

/// Download missing Maia nets (1100..1900) into the data dir.
pub fn download_maia(log: impl Fn(String)) -> Result<()> {
    let dir = Config::maia_dir();
    std::fs::create_dir_all(&dir)?;
    for level in (1100..=1900).step_by(100) {
        let dest = worker::maia_weights(level);
        if dest.exists() {
            continue;
        }
        log(format!("downloading maia-{level}"));
        let resp = ureq::get(&MAIA_URL.replace("{level}", &level.to_string()))
            .set("User-Agent", "nixchess")
            .timeout(Duration::from_secs(120))
            .call()?;
        let mut data = Vec::new();
        resp.into_reader().take(64 << 20).read_to_end(&mut data)?;
        if !data.starts_with(&[0x1f, 0x8b]) {
            return Err(anyhow!("maia-{level}: not a gzip file"));
        }
        let tmp = dest.with_extension("tmp");
        std::fs::write(&tmp, &data)?;
        std::fs::rename(&tmp, &dest)?;
    }
    Ok(())
}

fn which(exe: &str) -> Option<std::path::PathBuf> {
    if exe.contains('/') {
        return Some(exe.into()).filter(|p: &std::path::PathBuf| p.exists());
    }
    std::env::split_paths(&std::env::var_os("PATH")?).map(|d| d.join(exe)).find(|p| p.exists())
}

fn check(cfg: &Config) {
    let show = |name: &str, exe: &str| match which(exe) {
        Some(p) => println!("{name:<10} {}", p.display()),
        None => println!("{name:<10} NOT FOUND ({exe}); set it in {}", Config::path().display()),
    };
    show("stockfish", &cfg.stockfish);
    show("lc0", &cfg.lc0);
    for level in (1100..=1900).step_by(100) {
        let w = worker::maia_weights(level);
        println!("maia-{level}  {}", if w.exists() { "ok" } else { "missing (nixchess setup)" });
    }
    println!("config     {}", Config::path().display());
}

fn tui(cfg: Config) -> Result<()> {
    let (job_tx, job_rx) = mpsc::channel();
    let (tx, rx) = mpsc::channel();
    {
        let (cfg, tx) = (cfg.clone(), tx.clone());
        std::thread::spawn(move || worker::run(cfg, job_rx, tx));
    }
    let graphics = pixel::enabled(&cfg.graphics);
    let mut app = app::App::new(cfg, job_tx, tx);
    let mut term = ratatui::init();
    execute!(std::io::stdout(), EnableMouseCapture)?;
    let mut kitty = pixel::Kitty::default();
    let res = (|| -> Result<()> {
        while !app.quit {
            app.gfx = if graphics { pixel::cell_px() } else { None };
            term.draw(|f| ui::draw(f, &mut app))?;
            let mut out = std::io::stdout();
            match &app.gfx_req {
                Some(r) => kitty.show(&mut out, r)?,
                None => kitty.hide(&mut out)?,
            }
            if event::poll(Duration::from_millis(40))? {
                match event::read()? {
                    Event::Key(k) if k.kind == KeyEventKind::Press => app.on_key(k),
                    Event::Mouse(m) => app.on_mouse(m),
                    Event::Resize(..) => kitty.invalidate(),
                    _ => {}
                }
            }
            while let Ok(r) = rx.try_recv() {
                app.on_reply(r);
            }
        }
        Ok(())
    })();
    let _ = kitty.hide(&mut std::io::stdout());
    let _ = execute!(std::io::stdout(), DisableMouseCapture);
    ratatui::restore();
    res
}

fn main() -> Result<()> {
    let cfg = Config::load();
    match std::env::args().nth(1).as_deref() {
        None => tui(cfg),
        Some("setup") => download_maia(|s| println!("{s}")).map(|_| println!("Maia nets in {}", Config::maia_dir().display())),
        Some("check") => {
            check(&cfg);
            Ok(())
        }
        Some(_) => {
            println!("nixchess          the trainer\nnixchess setup    download Maia nets\nnixchess check    show engine paths");
            Ok(())
        }
    }
}
