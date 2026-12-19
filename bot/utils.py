"""Shared utilities: logging, configuration, filesystem helpers, and cleanup."""
from __future__ import annotations

import logging
import os
import shutil
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv

# Step 1: Load environment variables once at import time.
load_dotenv()


# Step 2: Strongly-typed configuration container assembled from env vars.
@dataclass(frozen=True)
class Settings:
    """Runtime configuration for the bot, loaded from environment variables."""

    telegram_token: str
    elevenlabs_api_key: str
    telegram_api_id: int
    telegram_api_hash: str
    mtproto_session_path: Path
    max_workers: int
    chunk_duration_ms: int
    silence_thresh_dbfs: int
    min_silence_ms: int
    output_retention_hours: int
    transcribe_language: str
    input_dir: Path
    chunks_dir: Path
    output_dir: Path
    log_level: str
    health_port: int


def _get_int(name: str, default: int) -> int:
    """Read an int env var with a fallback."""
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def load_settings() -> Settings:
    """Load and validate runtime settings from the environment."""
    default_output = Path(os.getenv("OUTPUT_DIR", "output")).resolve()
    settings = Settings(
        telegram_token=os.getenv("TELEGRAM_BOT_TOKEN", ""),
        elevenlabs_api_key=os.getenv("ELEVENLABS_API_KEY", ""),
        telegram_api_id=_get_int("TELEGRAM_API_ID", 0),
        telegram_api_hash=os.getenv("TELEGRAM_API_HASH", ""),
        mtproto_session_path=Path(
            os.getenv("MTPROTO_SESSION_PATH", str(default_output / "bot.session"))
        ).resolve(),
        max_workers=_get_int("MAX_WORKERS", 3),
        chunk_duration_ms=_get_int("CHUNK_DURATION_MS", 600_000),
        silence_thresh_dbfs=_get_int("SILENCE_THRESH_DBFS", -40),
        min_silence_ms=_get_int("MIN_SILENCE_MS", 2000),
        output_retention_hours=_get_int("OUTPUT_RETENTION_HOURS", 24),
        transcribe_language=os.getenv("TRANSCRIBE_LANGUAGE", "ar"),
        input_dir=Path(os.getenv("INPUT_DIR", "input")).resolve(),
        chunks_dir=Path(os.getenv("CHUNKS_DIR", "chunks")).resolve(),
        output_dir=Path(os.getenv("OUTPUT_DIR", "output")).resolve(),
        log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
        health_port=_get_int("HEALTH_PORT", 3000),
    )
    return settings


def setup_logging(level: str = "INFO") -> None:
    """Configure root logging with a consistent format for the whole bot."""
    logging.basicConfig(
        level=getattr(logging, level, logging.INFO),
        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    # Quiet down chatty third-party loggers.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("telegram").setLevel(logging.INFO)
    logging.getLogger("urllib3").setLevel(logging.WARNING)


def ensure_dirs(*paths: Path) -> None:
    """Create directories (recursively) if they do not exist."""
    for p in paths:
        p.mkdir(parents=True, exist_ok=True)


def new_job_id() -> str:
    """Return a short, filesystem-safe unique job identifier."""
    return uuid.uuid4().hex[:12]


def human_size_mb(num_bytes: int) -> str:
    """Format a byte count as megabytes with one decimal place."""
    return f"{num_bytes / (1024 * 1024):.1f}"


def safe_rmtree(path: Path) -> None:
    """Delete a directory tree, ignoring errors. Logs failures."""
    log = logging.getLogger(__name__)
    try:
        if path.exists():
            shutil.rmtree(path)
            log.info("Removed directory: %s", path)
    except OSError as exc:
        log.warning("Failed to remove %s: %s", path, exc)


def purge_old_outputs(root: Path, retention_hours: int) -> int:
    """Delete output job folders older than `retention_hours`. Returns count removed."""
    log = logging.getLogger(__name__)
    if not root.exists():
        return 0
    cutoff = time.time() - retention_hours * 3600
    removed = 0
    for child in root.iterdir():
        if not child.is_dir():
            continue
        try:
            mtime = child.stat().st_mtime
        except OSError:
            continue
        if mtime < cutoff:
            safe_rmtree(child)
            removed += 1
    if removed:
        log.info("Purged %d expired job folders from %s", removed, root)
    return removed


def estimate_duration_seconds(file_size_bytes: int, kbps: int = 128) -> int:
    """Crude size→duration estimate (seconds) for early UX feedback."""
    if file_size_bytes <= 0:
        return 0
    return int(file_size_bytes * 8 / (kbps * 1000))


def format_duration(seconds: float) -> tuple[int, int]:
    """Split a seconds value into (minutes, remaining_seconds)."""
    seconds = int(seconds)
    return seconds // 60, seconds % 60


def file_extension(filename: Optional[str]) -> str:
    """Return the lowercase extension (without dot) of a filename, or ''."""
    if not filename:
        return ""
    return Path(filename).suffix.lower().lstrip(".")
