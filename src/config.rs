//! Config (~/.config/nixchess/config.toml) and data paths. NIXCHESS_HOME puts both in one dir.
use serde::{Deserialize, Serialize};
use std::path::PathBuf;

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(default)]
pub struct Config {
    pub stockfish: String,
    pub lc0: String,
    /// Coach search depth.
    pub depth: u32,
    pub threads: usize,
    pub hash_mb: usize,
    /// Maia opponent rating (1100..1900).
    pub level: u32,
    /// Full moves the coach talks through before the game goes quiet.
    pub coach_moves: usize,
    /// Claude model for `w` (why) explanations.
    pub model: String,
    /// Board rendering: "auto" (kitty graphics when available), "kitty", or "ascii".
    pub graphics: String,
    /// Screen pixels per art pixel; 0 = match the font (GohuFont cell grid).
    pub pixel_scale: usize,
}

impl Default for Config {
    fn default() -> Self {
        let cpus = std::thread::available_parallelism().map(|n| n.get()).unwrap_or(2);
        Config {
            stockfish: "stockfish".into(),
            lc0: "lc0".into(),
            depth: 16,
            threads: cpus.saturating_sub(2).max(1),
            hash_mb: 256,
            level: 1500,
            coach_moves: 12,
            model: "claude-opus-5-5".into(),
            graphics: "auto".into(),
            pixel_scale: 0,
        }
    }
}

fn dirs() -> (PathBuf, PathBuf) {
    if let Some(root) = std::env::var_os("NIXCHESS_HOME") {
        return (root.clone().into(), root.into());
    }
    let home = PathBuf::from(std::env::var_os("HOME").unwrap_or_default());
    let env = |k: &str, d: &str| std::env::var_os(k).map(PathBuf::from).unwrap_or_else(|| home.join(d));
    (env("XDG_CONFIG_HOME", ".config").join("nixchess"), env("XDG_DATA_HOME", ".local/share").join("nixchess"))
}

impl Config {
    pub fn path() -> PathBuf {
        dirs().0.join("config.toml")
    }

    pub fn data_dir() -> PathBuf {
        dirs().1
    }

    pub fn maia_dir() -> PathBuf {
        Self::data_dir().join("maia")
    }

    pub fn load() -> Config {
        std::fs::read_to_string(Self::path())
            .ok()
            .and_then(|s| toml::from_str(&s).ok())
            .unwrap_or_default()
    }

    pub fn save(&self) -> std::io::Result<()> {
        let p = Self::path();
        std::fs::create_dir_all(p.parent().unwrap())?;
        std::fs::write(p, toml::to_string(self).unwrap())
    }
}
