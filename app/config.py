"""Settings, read once from environment variables. Nothing secret has a default."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


class SettingsError(RuntimeError):
    """A required setting is missing or malformed."""


def _int(name: str, default: int, minimum: int = 1) -> int:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    try:
        value = int(raw)
    except ValueError:
        raise SettingsError(f"{name} must be a whole number, got {raw!r}") from None
    if value < minimum:
        raise SettingsError(f"{name} must be at least {minimum}, got {value}")
    return value


@dataclass(frozen=True)
class Settings:
    database_url: str
    tenants_file: Path
    host: str
    port: int
    log_level: str
    build_workers: int
    db_pool_size: int
    # Replaced clean tables are dropped only after this long, so a reader that has just
    # looked up the old table can still finish reading it.
    retired_build_grace_seconds: int

    @classmethod
    def from_env(cls) -> Settings:
        database_url = os.environ.get("DATABASE_URL", "")
        if not database_url:
            raise SettingsError(
                "DATABASE_URL is not set. Export it, or copy .env.example to .env and run through make."
            )
        tenants_file = Path(os.environ.get("TENANTS_FILE") or REPO_ROOT / "seed" / "tenants.json")
        return cls(
            database_url=database_url,
            tenants_file=tenants_file,
            host=os.environ.get("HOST") or "127.0.0.1",
            port=_int("PORT", 8000),
            log_level=(os.environ.get("LOG_LEVEL") or "INFO").upper(),
            build_workers=_int("BUILD_WORKERS", 2),
            db_pool_size=_int("DB_POOL_SIZE", 10, minimum=2),
            retired_build_grace_seconds=_int("RETIRED_BUILD_GRACE_SECONDS", 300, minimum=0),
        )
