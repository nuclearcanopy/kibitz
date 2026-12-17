"""User config (TOML) and data paths."""
from __future__ import annotations

import os
import tomllib
from dataclasses import asdict, dataclass, fields
from pathlib import Path


def _home() -> tuple[Path, Path]:
    if root := os.environ.get("NIXCHESS_HOME"):
        return Path(root), Path(root)
    cfg = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "nixchess"
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "nixchess"
    return cfg, data


@dataclass
class Config:
    lichess_user: str = ""
    chesscom_user: str = ""
    # Extra names you play under (PGN imports, OTB).
    aliases: str = ""
    rating: int = 1500
    stockfish: str = "stockfish"
    lc0: str = "lc0"
    depth: int = 18
    threads: int = max(1, (os.cpu_count() or 2) - 2)
    hash_mb: int = 512
    llm_model: str = "claude-opus-5-5"

    @property
    def config_dir(self) -> Path:
        return _home()[0]

    @property
    def data_dir(self) -> Path:
        return _home()[1]

    @property
    def db_path(self) -> Path:
        return self.data_dir / "nixchess.db"

    @property
    def maia_dir(self) -> Path:
        return self.data_dir / "maia"

    def usernames(self) -> set[str]:
        names = {self.lichess_user, self.chesscom_user, *self.aliases.split(",")}
        return {n.strip().lower() for n in names if n.strip()}

    def save(self) -> Path:
        path = self.config_dir / "config.toml"
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = []
        for k, v in asdict(self).items():
            lines.append(f"{k} = {v}" if isinstance(v, int) else f'{k} = "{_esc(v)}"')
        path.write_text("\n".join(lines) + "\n")
        return path

    def set(self, key: str, value: str) -> None:
        types = {f.name: f.type for f in fields(self)}
        if key not in types:
            raise KeyError(f"unknown config key {key!r}; valid: {', '.join(types)}")
        setattr(self, key, int(value) if types[key] in (int, "int") else value)


def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


def load() -> Config:
    cfg = Config()
    path = cfg.config_dir / "config.toml"
    if path.exists():
        known = {f.name for f in fields(Config)}
        for k, v in tomllib.loads(path.read_text()).items():
            if k in known:
                setattr(cfg, k, v)
    return cfg
