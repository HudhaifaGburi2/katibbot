"""CallbackQueryHandler logic — handles every inline-button tap."""
from __future__ import annotations

import logging

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from . import keyboards as kb
from . import messages_ar as M
from .handlers import _get_job, _get_settings, _set_job
from .utils import safe_rmtree

log = logging.getLogger(__name__)

UPLOAD_PROMPT = (
    "🎙 أرسل ملفك الصوتي الآن (WAV أو MP3، حتى 100MB)."
)
SUPPORT_MSG = (
    "🆘 الدعم الفني\n\n"
    "للتواصل: gburi.dev\n"
    "أرسل وصفاً موجزاً للمشكلة ورقم الطلب إن وُجد."
)


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Single dispatcher for all inline-button presses."""
    query = update.callback_query
    if query is None or query.data is None:
        return
    await query.answer()  # ack the tap to clear the loading spinner

    data = query.data
    chat = query.message.chat if query.message else update.effective_chat

    # Step 1: Static screens.
    if data == "menu":
        await query.edit_message_text(
            M.MAIN_MENU_MSG,
            reply_markup=kb.main_menu_keyboard(),
            parse_mode=ParseMode.HTML,
        )
        return
    if data == "help":
        await query.edit_message_text(
            M.HELP_MSG,
            reply_markup=kb.back_to_menu_keyboard(),
            parse_mode=ParseMode.HTML,
        )
        return
    if data == "support":
        await query.edit_message_text(
            SUPPORT_MSG, reply_markup=kb.back_to_menu_keyboard()
        )
        return
    if data == "upload":
        await chat.send_message(UPLOAD_PROMPT)
        return
    if data == "history":
        from .handlers import cmd_history  # local import to avoid cycle at import-time
        await cmd_history(update, context)
        return
    if data == "settings":
        s = _get_settings(context)
        await query.edit_message_text(
            M.SETTINGS_MSG.format(
                language=M.LANG_AR if s.transcribe_language == "ar" else s.transcribe_language,
                silence=M.ENABLED,
                output_format="TXT + JSON",
                retention=s.output_retention_hours,
            ),
            reply_markup=kb.settings_keyboard(),
            parse_mode=ParseMode.HTML,
        )
        return

    # Step 2: Settings sub-actions are read-only placeholders for now.
    if data.startswith("set:"):
        await query.answer(text="سيتم دعم هذا الخيار قريباً.", show_alert=True)
        return

    # Step 3: Cancel an active job (soft-cancel: result is discarded after the
    # in-flight chunk completes).
    if data == "cancel":
        job = _get_job(context)
        if not job:
            await chat.send_message(M.ERR_NO_ACTIVE_JOB)
            return
        job.cancelled = True
        await chat.send_message(M.CANCELLED_MSG)
        return

    # Step 4: Re-download buttons after a successful job: dl:txt:<id> / dl:json:<id>.
    if data.startswith("dl:"):
        try:
            _, kind, job_id = data.split(":", 2)
        except ValueError:
            return
        settings = _get_settings(context)
        user_id = update.effective_user.id if update.effective_user else 0
        out_dir = settings.output_dir / f"user_{user_id}" / job_id
        path = out_dir / ("transcript.txt" if kind == "txt" else "transcript.json")
        if not path.exists():
            await chat.send_message(
                "⚠️ لم يعد الملف متاحاً. ربما انتهت مدة الاحتفاظ."
            )
            return
        with path.open("rb") as fh:
            await chat.send_document(
                document=fh,
                filename=f"{path.stem}_{job_id}{path.suffix}",
            )
        return

    log.debug("Unhandled callback data: %s", data)
