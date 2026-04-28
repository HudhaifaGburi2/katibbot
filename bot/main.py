"""Bot entry point: build the application, register handlers, and start polling."""
from __future__ import annotations

import logging
import sys

from telegram import BotCommand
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
    """Register slash commands and run startup chores."""
    await app.bot.set_my_commands(BOT_COMMANDS)
    settings = app.bot_data["settings"]
    purge_old_outputs(settings.output_dir, settings.output_retention_hours)
    log.info("Bot started. Commands registered. Output retention=%dh",
             settings.output_retention_hours)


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
    app.add_handler(MessageHandler(audio_filter, handle_audio))

    # Step 5: Inline button callbacks.
    app.add_handler(CallbackQueryHandler(on_callback))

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
