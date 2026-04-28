"""MTProto fallback via Telethon for large-file downloads.

The public Telegram **Bot API** (HTTPS) limits bots to downloading files up
to ~20 MB. Telegram's native **MTProto** protocol has no such cap — bots
that authenticate via MTProto can download media up to 2 GB per file.

This module lazily creates a Telethon :class:`TelegramClient` signed in
with our existing BotFather token and exposes a single coroutine,
:func:`download_large_media`, which fetches the audio payload of a given
chat/message pair straight to disk.

Requirements (set in the environment):
    TELEGRAM_BOT_TOKEN   — same token used by python-telegram-bot.
    TELEGRAM_API_ID      — from https://my.telegram.org.
    TELEGRAM_API_HASH    — from https://my.telegram.org.

If either `TELEGRAM_API_ID` or `TELEGRAM_API_HASH` is missing, any call
into this module raises :class:`MTProtoUnavailable` so callers can fall
back to a graceful user-facing error message.
"""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Callable, Optional

from telethon import TelegramClient

from .utils import Settings

log = logging.getLogger(__name__)

# 20 MiB — cloud Bot API hard cap for the `getFile`/download endpoint.
BOT_API_DOWNLOAD_LIMIT_BYTES = 20 * 1024 * 1024


class MTProtoUnavailable(RuntimeError):
    """Raised when MTProto credentials are not configured."""


# Module-level singleton: Telethon is cheap to keep connected, and one
# persistent client avoids repeated auth round-trips with Telegram DCs.
_client: Optional[TelegramClient] = None
_lock = asyncio.Lock()


async def get_client(settings: Settings) -> TelegramClient:
    """Return a started Telethon client authenticated as our bot."""
    global _client
    if not settings.telegram_api_id or not settings.telegram_api_hash:
        raise MTProtoUnavailable(
            "TELEGRAM_API_ID / TELEGRAM_API_HASH are not set. "
            "Get them from https://my.telegram.org and add them to .env."
        )

    async with _lock:
        if _client is not None and _client.is_connected():
            return _client

        # Make sure the session directory exists (persists on Railway volume).
        settings.mtproto_session_path.parent.mkdir(parents=True, exist_ok=True)

        log.info(
            "Starting Telethon MTProto client (session=%s)",
            settings.mtproto_session_path,
        )
        client = TelegramClient(
            str(settings.mtproto_session_path),
            settings.telegram_api_id,
            settings.telegram_api_hash,
        )
        # Bot login — same BotFather token that python-telegram-bot uses.
        await client.start(bot_token=settings.telegram_token)
        _client = client
        me = await client.get_me()
        log.info(
            "Telethon client ready as @%s (id=%s, dc=%s)",
            getattr(me, "username", "?"),
            getattr(me, "id", "?"),
            client.session.dc_id,
        )
        return _client


async def shutdown_client() -> None:
    """Disconnect the Telethon client on application shutdown."""
    global _client
    if _client is not None:
        try:
            await _client.disconnect()
        except Exception as exc:  # noqa: BLE001
            log.warning("Telethon disconnect failed: %s", exc)
        _client = None


async def download_large_media(
    settings: Settings,
    chat_id: int,
    message_id: int,
    dest_path: Path,
    *,
    on_progress: Optional[Callable[[int, int], None]] = None,
) -> Path:
    """Download the media attached to a specific message over MTProto.

    Parameters
    ----------
    chat_id, message_id : identify the Telegram message carrying the audio.
    dest_path : destination file path on disk.
    on_progress : optional callback ``(current_bytes, total_bytes)``.

    Returns
    -------
    Path to the downloaded file (== ``dest_path``).

    Raises
    ------
    MTProtoUnavailable : credentials are not configured.
    RuntimeError       : the message has no downloadable media.
    """
    client = await get_client(settings)

    # Resolve the message via MTProto. Telethon accepts the same numeric
    # chat id that python-telegram-bot exposes on ``update.effective_chat.id``.
    message = await client.get_messages(chat_id, ids=message_id)
    if message is None or not getattr(message, "media", None):
        raise RuntimeError(
            f"No media on message {message_id} in chat {chat_id}"
        )

    dest_path.parent.mkdir(parents=True, exist_ok=True)
    log.info(
        "MTProto: downloading message %s from chat %s → %s",
        message_id,
        chat_id,
        dest_path,
    )
    await client.download_media(
        message,
        file=str(dest_path),
        progress_callback=on_progress,
    )
    log.info("MTProto: download complete (%d bytes).", dest_path.stat().st_size)
    return dest_path
