# spine/config.py
from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from spine.normalizer import NORMALIZERS


class ConfigError(Exception):
    """Raised on a missing or malformed spine.toml."""


@dataclass(frozen=True)
class KnowledgeEntry:
    path: str
    format: str


@dataclass(frozen=True)
class SinkConfig:
    provider: str | None = None
    base_url: str | None = None
    bank: str | None = None
    api_key: str | None = None
    async_sources: tuple[str, ...] = ()   # source names projected async (e.g. ("claude-code",))
    timeout: float | None = None          # per-upsert HTTP timeout in seconds (default 120)


@dataclass(frozen=True)
class Config:
    db: str | None = None
    knowledge: list[KnowledgeEntry] = field(default_factory=list)
    sink: SinkConfig | None = None


def load_config(path) -> Config:
    """Parse + validate a spine.toml. Raises ConfigError on a missing file, malformed TOML,
    an incomplete [[knowledge]] entry, or an unknown format. No CLI/IO side effects beyond
    reading the file. Empty/absent sections are legal: db, [sink], and [[knowledge]] are all
    optional here (the CLI decides what a given command actually requires)."""
    p = Path(path)
    if not p.is_file():
        raise ConfigError(f"config file not found: {p}")
    try:
        data = tomllib.loads(p.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"invalid TOML in {p}: {exc}") from exc

    db = data.get("db")
    if db is not None:
        if not isinstance(db, str):
            raise ConfigError("`db` must be a string")
        # The SSOT is state that belongs next to its config: resolve a relative `db`
        # against the config file's directory (~ expanded, absolute kept) so spine.toml
        # is cwd-independent. ([[knowledge]] paths stay as-given — see spine.toml.example.)
        q = Path(db).expanduser()
        db = str(q if q.is_absolute() else p.resolve().parent / q)

    knowledge: list[KnowledgeEntry] = []
    for i, entry in enumerate(data.get("knowledge", []), start=1):
        if not isinstance(entry, dict) or "path" not in entry or "format" not in entry:
            raise ConfigError(f"[[knowledge]] #{i} needs both `path` and `format`")
        fmt = entry["format"]
        if fmt not in NORMALIZERS:
            raise ConfigError(
                f"[[knowledge]] #{i} unknown format {fmt!r}; "
                f"valid: {', '.join(sorted(NORMALIZERS))}")
        knowledge.append(KnowledgeEntry(path=entry["path"], format=fmt))

    sink = None
    if "sink" in data:
        s = data["sink"]
        if not isinstance(s, dict):
            raise ConfigError("[sink] must be a table")
        async_sources = s.get("async_sources", [])
        if not isinstance(async_sources, list) or not all(isinstance(x, str) for x in async_sources):
            raise ConfigError("[sink] async_sources must be a list of source names")
        for src in async_sources:
            if src not in NORMALIZERS:
                raise ConfigError(
                    f"[sink] async_sources: unknown source {src!r}; "
                    f"valid: {', '.join(sorted(NORMALIZERS))}")
        timeout = s.get("timeout")
        if timeout is not None and (isinstance(timeout, bool)
                                    or not isinstance(timeout, (int, float)) or timeout <= 0):
            raise ConfigError("[sink] timeout must be a positive number (seconds)")
        sink = SinkConfig(provider=s.get("provider"), base_url=s.get("base_url"),
                          bank=s.get("bank"), api_key=s.get("api_key"),
                          async_sources=tuple(async_sources),
                          timeout=float(timeout) if timeout is not None else None)

    return Config(db=db, knowledge=knowledge, sink=sink)
