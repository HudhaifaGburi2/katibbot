"""Bot entry point: build the application, register handlers, and start polling."""
from __future__ import annotations

import logging
import os
import signal
import sys
import time

from telegram import BotCommand
from telegram.error import Conflict
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from .callbacks import on_callback
from .health import HealthServer
from .mtproto import shutdown_client as shutdown_mtproto
from .handlers import (
    cmd_cancel,
    cmd_help,
    cmd_history,
    cmd_menu,
    cmd_settings,
    cmd_start,
    cmd_status,
    handle_audio,
)
from .utils import (
    ensure_dirs,
    load_settings,
    purge_old_outputs,
    setup_logging,
)

log = logging.getLogger(__name__)

# Exit only when polling conflicts last this long; a conflict-free gap of
# CONFLICT_RESET_GAP_SECONDS ends the current conflict.
CONFLICT_EXIT_AFTER_SECONDS = 120
CONFLICT_RESET_GAP_SECONDS = 60


# Step 1: Localized slash-command list registered with BotFather on startup.
BOT_COMMANDS = [
    BotCommand("start", "ابدأ استخدام البوت ورسالة الترحيب"),
    BotCommand("menu", "القائمة الرئيسية"),
    BotCommand("help", "المساعدة وكيفية الاستخدام"),
    BotCommand("settings", "الإعدادات الشخصية"),
    BotCommand("history", "ملفاتي المعالجة السابقة"),
    BotCommand("cancel", "إلغاء العملية الجارية"),
    BotCommand("status", "حالة الطلب الحالي"),
]


async def _on_startup(app: Application) -> None:
    """Register slash commands, clear any stale webhook, and run startup chores."""
    # Step A: Ensure no other poller/webhook is attached to this token.
    # If a previous deploy left a webhook set, long-polling would fight it.
    try:
        await app.bot.delete_webhook(drop_pending_updates=True)
        log.info("Cleared any existing webhook and pending updates.")
    except Exception as exc:  # noqa: BLE001
        log.warning("delete_webhook failed (non-fatal): %s", exc)

    await app.bot.set_my_commands(BOT_COMMANDS)
    settings = app.bot_data["settings"]
    purge_old_outputs(settings.output_dir, settings.output_retention_hours)
    log.info("Bot started. Commands registered. Output retention=%dh",
             settings.output_retention_hours)
    if settings.telegram_api_id and settings.telegram_api_hash:
        log.info("MTProto fallback is configured (files up to 2 GB supported).")
    else:
        log.warning(
            "MTProto not configured: TELEGRAM_API_ID/TELEGRAM_API_HASH are "
            "missing. Files larger than 20 MB will be rejected."
        )

    # Step B: Health endpoint for platform health checks (e.g. Coolify).
    if settings.health_port > 0:
        health = HealthServer(settings.health_port, lambda: _is_polling(app))
        await health.start()
        app.bot_data["health_server"] = health


def _is_polling(app: Application) -> bool:
    """True once the bot is started and fetching updates from Telegram."""
    return bool(app.running and app.updater is not None and app.updater.running)


async def _on_shutdown(app: Application) -> None:
    """Graceful cleanup — stop the health endpoint and MTProto client."""
    health = app.bot_data.pop("health_server", None)
    if health is not None:
        await health.stop()
    await shutdown_mtproto()


async def _error_handler(
    update: object, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Global error handler — exits on persistent polling conflicts.

    ``telegram.error.Conflict`` means another process is polling the same
    bot token (e.g. a local dev run while the deploy is live, or two
    replicas). Short overlaps are normal during rolling deploys (old and new
    container poll together for a few seconds), so we only exit once
    conflicts have persisted for CONFLICT_EXIT_AFTER_SECONDS. The platform
    then surfaces a clear failure instead of silently restart-looping.
    """
    err = context.error
    if isinstance(err, Conflict):
        data = context.application.bot_data
        now = time.monotonic()
        last = data.get("conflict_last")
        # Polling retries back off to at most 30s, so a longer gap means the
        # previous conflict ended and this is a new one.
        if last is None or now - last > CONFLICT_RESET_GAP_SECONDS:
            data["conflict_since"] = now
        data["conflict_last"] = now
        persisted = now - data["conflict_since"]
        log.error(
            "Polling conflict (ongoing for %.0fs): another instance is using "
            "this TELEGRAM_BOT_TOKEN. Stop all other bot processes / webhooks.",
            persisted,
        )
        if persisted >= CONFLICT_EXIT_AFTER_SECONDS:
            log.critical(
                "Exiting due to persistent getUpdates Conflict. Ensure only "
                "one bot instance is running with this token."
            )
            os.kill(os.getpid(), signal.SIGTERM)
        return
    log.exception("Unhandled error while processing update %r: %s", update, err)


async def _periodic_cleanup(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Hourly job: delete output folders older than the retention window."""
    settings = context.application.bot_data["settings"]
    purge_old_outputs(settings.output_dir, settings.output_retention_hours)


def build_application() -> Application:
    """Construct the Telegram Application with all handlers wired up."""
    settings = load_settings()
    setup_logging(settings.log_level)

    if not settings.telegram_token:
        log.error("TELEGRAM_BOT_TOKEN is not set. Aborting.")
        sys.exit(1)
    if not settings.elevenlabs_api_key:
        log.error("ELEVENLABS_API_KEY is not set. Aborting.")
        sys.exit(1)

    # Step 2: Make sure all working directories exist before serving traffic.
    ensure_dirs(settings.input_dir, settings.chunks_dir, settings.output_dir)

    app = (
        ApplicationBuilder()
        .token(settings.telegram_token)
        .post_init(_on_startup)
        .post_shutdown(_on_shutdown)
        .build()
    )
    app.bot_data["settings"] = settings

    # Step 3: Slash commands.
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("menu", cmd_menu))
    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(CommandHandler("settings", cmd_settings))
    app.add_handler(CommandHandler("history", cmd_history))
    app.add_handler(CommandHandler("status", cmd_status))
    app.add_handler(CommandHandler("cancel", cmd_cancel))

    # Step 4: Audio inputs — audio messages, voice notes, and audio documents.
    audio_filter = (
        filters.AUDIO
        | filters.VOICE
        | filters.Document.MimeType("audio/wav")
        | filters.Document.MimeType("audio/x-wav")
        | filters.Document.MimeType("audio/mpeg")
        | filters.Document.MimeType("audio/mp3")
        | filters.Document.FileExtension("wav")
        | filters.Document.FileExtension("mp3")
    )
    # Non-blocking: a job takes minutes, and a blocking handler would hold up
    # every other update (commands, the Cancel button) until it finished.
    app.add_handler(MessageHandler(audio_filter, handle_audio, block=False))

    # Step 5: Inline button callbacks.
    app.add_handler(CallbackQueryHandler(on_callback))

    # Step 5b: Global error handler (graceful Conflict handling).
    app.add_error_handler(_error_handler)

    # Step 6: Hourly cleanup job. JobQueue requires the optional extra; if the
    # extra isn't installed we silently skip and rely on startup-time purge.
    if app.job_queue is not None:
        app.job_queue.run_repeating(
            _periodic_cleanup, interval=3600, first=3600
        )
    else:
        log.warning(
            "JobQueue is unavailable; skipping periodic retention cleanup."
        )

    return app


def main() -> None:
    """Run the bot in long-polling mode."""
    app = build_application()
    log.info("Starting polling…")
    app.run_polling(allowed_updates=None, drop_pending_updates=True)


if __name__ == "__main__":
    main()
