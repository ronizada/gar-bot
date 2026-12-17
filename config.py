from __future__ import annotations

import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()

DEFAULT_ACCENT_HEX = "#FFFFFF"
DEFAULT_ACCENT_INT = 0xFFFFFF
DEFAULT_DASHBOARD_URL = "https://seu-painel.discloud.dev"


def normalize_database_url(url: str) -> str:
    """Normaliza URLs PostgreSQL comuns para o driver assíncrono asyncpg."""
    cleaned = url.strip()
    if cleaned.startswith("postgres://"):
        return "postgresql+asyncpg://" + cleaned[len("postgres://") :]
    if cleaned.startswith("postgresql://") and "+asyncpg" not in cleaned:
        return "postgresql+asyncpg://" + cleaned[len("postgresql://") :]
    return cleaned


def parse_hex_color(hex_str: str | None, fallback: int = DEFAULT_ACCENT_INT) -> int:
    if not hex_str:
        return fallback
    raw = hex_str.strip().lstrip("#")
    if len(raw) != 6:
        return fallback
    try:
        return int(raw, 16)
    except ValueError:
        return fallback


@dataclass(frozen=True)
class Settings:
    discord_token: str
    database_url: str
    dev_guild_id: int | None
    log_level: str
    dashboard_url: str = DEFAULT_DASHBOARD_URL


def load_settings() -> Settings:
    token = os.getenv("DISCORD_TOKEN", "").strip()
    db_url = normalize_database_url(
        os.getenv("DATABASE_URL", "sqlite+aiosqlite:///./gar_bot.db")
    )
    raw_guild = os.getenv("DEV_GUILD_ID", "").strip()
    dev_guild_id = int(raw_guild) if raw_guild.isdigit() else None
    log_level = os.getenv("LOG_LEVEL", "INFO").strip().upper()
    dashboard_url = (
        os.getenv("DASHBOARD_URL", DEFAULT_DASHBOARD_URL).strip().rstrip("/")
        or DEFAULT_DASHBOARD_URL
    )
    return Settings(
        discord_token=token,
        database_url=db_url,
        dev_guild_id=dev_guild_id,
        log_level=log_level,
        dashboard_url=dashboard_url,
    )
