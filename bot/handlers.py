"""Telegram message and command handlers — orchestrates the full pipeline."""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from telegram import Message, Update
from telegram.constants import ChatAction, ParseMode
from telegram.ext import ContextTypes

from . import keyboards as kb
from . import messages_ar as M
from .merger import merge_results
from .mtproto import (
    BOT_API_DOWNLOAD_LIMIT_BYTES,
    MTProtoUnavailable,
    download_large_media,
)
from .pipeline import SUPPORTED_EXTENSIONS, prepare_audio
from .transcriber import ChunkResult, transcribe_chunks
from .utils import (
    Settings,
    estimate_duration_seconds,
    file_extension,
    format_duration,
    human_size_mb,
    new_job_id,
    safe_rmtree,
)

log = logging.getLogger(__name__)

# Jobs run one at a time, in arrival order: decoding an hour of audio takes
# over 1 GB of RAM, so concurrent jobs would multiply that.
_job_slot = asyncio.Lock()


def _max_upload_bytes() -> int:
    """Configurable max upload size (MB). Default 2000 MB (MTProto ceiling)."""
    import os
    try:
        return int(os.getenv("MAX_FILE_SIZE_MB", "2000")) * 1024 * 1024
    except ValueError:
        return 2000 * 1024 * 1024

# ---------------------------------------------------------------------------
# Per-chat job state (kept in-memory; bot is single-process).
# ---------------------------------------------------------------------------
@dataclass
class JobState:
    """Tracks an in-flight transcription job for a single chat."""

    job_id: str
    filename: str
    started_at: float
    total_chunks: int = 0
    completed_chunks: int = 0
    progress_message_id: Optional[int] = None
    cancelled: bool = False
    output_dir: Optional[Path] = None
    txt_path: Optional[Path] = None
    extras: dict = field(default_factory=dict)


def _get_settings(context: ContextTypes.DEFAULT_TYPE) -> Settings:
    """Fetch the loaded Settings object from the bot data store."""
    return context.application.bot_data["settings"]


def _set_job(context: ContextTypes.DEFAULT_TYPE, job: Optional[JobState]) -> None:
    """Persist (or clear) the active job for this chat."""
    if job is None:
        context.user_data.pop("job", None)
    else:
        context.user_data["job"] = job


def _get_job(context: ContextTypes.DEFAULT_TYPE) -> Optional[JobState]:
    """Return the active job for this chat (or None)."""
    return context.user_data.get("job")


# ---------------------------------------------------------------------------
# Slash commands
# ---------------------------------------------------------------------------
async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/start`` — welcome screen."""
    await update.effective_chat.send_message(
        M.WELCOME_MSG,
        reply_markup=kb.welcome_keyboard(),
        parse_mode=ParseMode.HTML,
    )


async def cmd_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/menu`` — main menu."""
    await update.effective_chat.send_message(
        M.MAIN_MENU_MSG,
        reply_markup=kb.main_menu_keyboard(),
        parse_mode=ParseMode.HTML,
    )


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/help`` — help and usage instructions."""
    await update.effective_chat.send_message(
        M.HELP_MSG,
        reply_markup=kb.back_to_menu_keyboard(),
        parse_mode=ParseMode.HTML,
    )


async def cmd_settings(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/settings`` — read-only settings view (toggle hooks are wired in callbacks)."""
    s = _get_settings(context)
    await update.effective_chat.send_message(
        M.SETTINGS_MSG.format(
            language=M.LANG_AR if s.transcribe_language == "ar" else s.transcribe_language,
            silence=M.ENABLED,
            output_format="TXT",
            retention=s.output_retention_hours,
        ),
        reply_markup=kb.settings_keyboard(),
        parse_mode=ParseMode.HTML,
    )


async def cmd_history(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/history`` — list recent output folders for this user (best-effort)."""
    s = _get_settings(context)
    user_id = update.effective_user.id if update.effective_user else 0
    user_root = s.output_dir / f"user_{user_id}"
    if not user_root.exists():
        await update.effective_chat.send_message(
            M.HISTORY_EMPTY_MSG, reply_markup=kb.back_to_menu_keyboard()
        )
        return
    entries = sorted(
        (p for p in user_root.iterdir() if p.is_dir()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )[:10]
    if not entries:
        await update.effective_chat.send_message(
            M.HISTORY_EMPTY_MSG, reply_markup=kb.back_to_menu_keyboard()
        )
        return
    lines = [M.HISTORY_HEADER_MSG.format(n=len(entries))]
    for p in entries:
        lines.append(f"• {p.name}")
    await update.effective_chat.send_message(
        "\n".join(lines), reply_markup=kb.back_to_menu_keyboard()
    )


async def cmd_status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/status`` — show progress of the active job, if any."""
    job = _get_job(context)
    if not job:
        await update.effective_chat.send_message(M.STATUS_NO_JOB_MSG)
        return
    elapsed = int(time.time() - job.started_at)
    mins, secs = format_duration(elapsed)
    await update.effective_chat.send_message(
        M.STATUS_ACTIVE_MSG.format(
            job_id=job.job_id,
            filename=job.filename,
            current=job.completed_chunks,
            total=job.total_chunks or "?",
            elapsed=f"{mins}د {secs}ث",
        )
    )


async def cmd_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """``/cancel`` — request cancellation of the active job."""
    job = _get_job(context)
    if not job:
        await update.effective_chat.send_message(M.ERR_NO_ACTIVE_JOB)
        return
    job.cancelled = True
    await update.effective_chat.send_message(M.CANCELLED_MSG)


# ---------------------------------------------------------------------------
# Audio handler (the main pipeline driver)
# ---------------------------------------------------------------------------
async def handle_audio(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Receive an audio/voice message and run it through the pipeline.

    Registered as a non-blocking handler, so commands and button presses
    (including Cancel) are served while a job is running.
    """
    async with _job_slot:
        await _run_job(update, context)


async def _run_job(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Validate, download, preprocess, transcribe, and deliver one audio file."""
    msg = update.effective_message
    if msg is None:
        return
    chat = update.effective_chat
    user = update.effective_user
    settings = _get_settings(context)

    # Step 1: Identify the file source (audio vs voice vs document).
    media = msg.audio or msg.voice or msg.document
    if media is None:
        return

    filename = getattr(media, "file_name", None) or f"voice.{('ogg' if msg.voice else 'mp3')}"
    file_size = getattr(media, "file_size", 0) or 0
    ext = file_extension(filename)

    # Voice notes arrive as .ogg but the user likely meant a real recording.
    # We still support them by transcoding via ffmpeg (pydub).
    if msg.voice and not ext:
        ext = "ogg"
        filename = "voice.ogg"

    # Step 2: Validate format & size BEFORE downloading anything.
    if ext not in SUPPORTED_EXTENSIONS and not msg.voice:
        await chat.send_message(
            M.ERR_UNSUPPORTED_FORMAT.format(ext=ext or "?"),
            reply_markup=kb.error_keyboard(),
        )
        return
    max_bytes = _max_upload_bytes()
    if file_size and file_size > max_bytes:
        await chat.send_message(
            M.ERR_FILE_TOO_LARGE.format(
                size_mb=human_size_mb(file_size),
                limit_mb=int(max_bytes / (1024 * 1024)),
            ),
            reply_markup=kb.error_keyboard(),
        )
        return

    # Step 3: Set up per-job working directories.
    job_id = new_job_id()
    user_id = user.id if user else 0
    user_input_dir = settings.input_dir / f"user_{user_id}" / job_id
    user_chunk_dir = settings.chunks_dir / f"user_{user_id}" / job_id
    user_output_dir = settings.output_dir / f"user_{user_id}" / job_id
    user_input_dir.mkdir(parents=True, exist_ok=True)
    user_output_dir.mkdir(parents=True, exist_ok=True)

    # Effective extension we'll actually load with pydub:
    download_ext = ext if ext in SUPPORTED_EXTENSIONS else ext or "ogg"
    input_path = user_input_dir / f"input.{download_ext}"

    job = JobState(
        job_id=job_id,
        filename=filename,
        started_at=time.time(),
        output_dir=user_output_dir,
    )
    _set_job(context, job)

    # Step 4: Acknowledge receipt immediately.
    estimated_seconds = estimate_duration_seconds(file_size)
    e_min, e_sec = format_duration(estimated_seconds)
    ack = await chat.send_message(
        M.FILE_RECEIVED_MSG.format(
            filename=filename,
            size_mb=human_size_mb(file_size) if file_size else "?",
            estimated_duration=f"{e_min}د {e_sec}ث" if estimated_seconds else "?",
        ),
        parse_mode=ParseMode.HTML,
    )

    # Step 5: Download the file from Telegram to local disk.
    # The cloud Bot API caps downloads at ~20 MB. For anything larger we
    # transparently fall back to MTProto via Telethon, which lets bots
    # fetch files up to 2 GB.
    try:
        await chat.send_chat_action(ChatAction.TYPING)
        if file_size and file_size > BOT_API_DOWNLOAD_LIMIT_BYTES:
            log.info(
                "Job %s: file %s bytes exceeds Bot API limit; using MTProto.",
                job_id,
                file_size,
            )
            await download_large_media(
                settings,
                chat_id=chat.id,
                message_id=msg.message_id,
                dest_path=input_path,
            )
        else:
            tg_file = await context.bot.get_file(media.file_id)
            await tg_file.download_to_drive(custom_path=str(input_path))
        log.info(
            "Job %s: downloaded %s (%s bytes) for user %s",
            job_id,
            input_path.name,
            file_size,
            user_id,
        )
    except MTProtoUnavailable as exc:
        log.error("MTProto fallback unavailable: %s", exc)
        await chat.send_message(
            "⚠️ هذا الملف يتجاوز حد Telegram Bot API (20MB).\n\n"
            "لتفعيل تحميل الملفات الكبيرة، يجب على المسؤول إضافة "
            "<code>TELEGRAM_API_ID</code> و <code>TELEGRAM_API_HASH</code> "
            "من https://my.telegram.org إلى متغيرات البيئة.",
            reply_markup=kb.error_keyboard(),
            parse_mode=ParseMode.HTML,
        )
        _set_job(context, None)
        return
    except Exception as exc:  # noqa: BLE001
        log.exception("Download failed: %s", exc)
        await chat.send_message(M.ERR_GENERAL, reply_markup=kb.error_keyboard())
        _set_job(context, None)
        return

    # Cancelled during the download (via /cancel): stop before the heavy
    # preprocessing step. The user was already told when they cancelled.
    if job.cancelled:
        _cleanup_job_dirs(job, settings, keep_output=False)
        _set_job(context, None)
        return

    # Step 6: Run the blocking preprocessing pipeline in a worker thread.
    progress_msg: Message = await chat.send_message(
        M.PREPARING_MSG, reply_markup=kb.cancel_keyboard()
    )
    job.progress_message_id = progress_msg.message_id

    try:
        prepared = await asyncio.to_thread(
            prepare_audio,
            input_path,
            user_chunk_dir,
            chunk_duration_ms=settings.chunk_duration_ms,
            min_silence_ms=settings.min_silence_ms,
            silence_thresh_dbfs=settings.silence_thresh_dbfs,
        )
    except FileNotFoundError as exc:
        # Most often: ffmpeg missing.
        log.exception("ffmpeg/audio backend missing: %s", exc)
        await progress_msg.edit_text(
            M.ERR_FFMPEG_MISSING, reply_markup=kb.error_keyboard()
        )
        _cleanup_job_dirs(job, settings, keep_output=False)
        _set_job(context, None)
        return
    except Exception as exc:  # noqa: BLE001
        log.exception("Preprocessing failed: %s", exc)
        await progress_msg.edit_text(
            M.ERR_GENERAL, reply_markup=kb.error_keyboard()
        )
        _cleanup_job_dirs(job, settings, keep_output=False)
        _set_job(context, None)
        return

    job.total_chunks = len(prepared.chunks)
    log.info("Job %s: %d chunk(s) ready.", job_id, job.total_chunks)

    if job.total_chunks == 0:
        await progress_msg.edit_text(
            M.ERR_NO_SPEECH, reply_markup=kb.error_keyboard()
        )
        _cleanup_job_dirs(job, settings, keep_output=False)
        _set_job(context, None)
        return

    await progress_msg.edit_text(
        M.PROCESSING_MSG.format(
            current=0,
            total=job.total_chunks,
            bar=M.make_progress_bar(0, job.total_chunks),
            percent=0,
            status=M.STATUS_SENDING.format(current=1),
        ),
        reply_markup=kb.cancel_keyboard(),
    )

    # Step 7: Run transcription in a thread pool with progress updates.
    loop = asyncio.get_running_loop()

    def on_progress(completed: int, total: int, _result: ChunkResult) -> None:
        """Thread-safe progress reporter that schedules a Telegram edit."""
        if job.cancelled:
            return  # the cancelled notice replaces the progress bar
        job.completed_chunks = completed
        next_idx = min(completed + 1, total)
        text = M.PROCESSING_MSG.format(
            current=completed,
            total=total,
            bar=M.make_progress_bar(completed, total),
            percent=M.percent(completed, total),
            status=(
                M.STATUS_DONE.format(current=completed)
                if completed == total
                else M.STATUS_SENDING.format(current=next_idx)
            ),
        )
        asyncio.run_coroutine_threadsafe(
            _safe_edit(progress_msg, text, kb.cancel_keyboard()),
            loop,
        )

    try:
        results = await asyncio.to_thread(
            transcribe_chunks,
            prepared.chunks,
            api_key=settings.elevenlabs_api_key,
            output_dir=user_output_dir,
            max_workers=settings.max_workers,
            language=settings.transcribe_language,
            on_progress=on_progress,
            should_cancel=lambda: job.cancelled,
        )
    except Exception as exc:  # noqa: BLE001
        log.exception("Transcription driver failed: %s", exc)
        await _safe_edit(progress_msg, M.ERR_GENERAL, kb.error_keyboard())
        _cleanup_job_dirs(job, settings, keep_output=True)
        _set_job(context, None)
        return

    if job.cancelled:
        await _safe_edit(progress_msg, M.CANCELLED_MSG, kb.back_to_menu_keyboard())
        _cleanup_job_dirs(job, settings, keep_output=False)
        _set_job(context, None)
        return

    # Step 8: Detect terminal (quota / auth) failures once, and otherwise
    # notify per failed chunk (non-fatal).
    failed = [r for r in results if not r.success]
    quota_hit = any(
        r.error and "quota_exceeded" in r.error for r in failed
    )
    auth_hit = any(
        r.error and "auth error" in r.error.lower() for r in failed
    )
    if quota_hit:
        await _safe_edit(progress_msg, M.ERR_QUOTA_EXCEEDED, kb.error_keyboard())
        _cleanup_job_dirs(job, settings, keep_output=False)
        _set_job(context, None)
        return
    if auth_hit:
        await _safe_edit(progress_msg, M.ERR_AUTH, kb.error_keyboard())
        _cleanup_job_dirs(job, settings, keep_output=False)
        _set_job(context, None)
        return
    for r in failed:
        await chat.send_message(M.ERR_API_CHUNK.format(chunk_n=r.index))

    # Step 9: Merge results into the final TXT file.
    try:
        merged = await asyncio.to_thread(
            merge_results,
            results,
            output_dir=user_output_dir,
            original_filename=filename,
            language=settings.transcribe_language,
        )
    except Exception as exc:  # noqa: BLE001
        log.exception("Merge failed: %s", exc)
        await _safe_edit(progress_msg, M.ERR_GENERAL, kb.error_keyboard())
        _cleanup_job_dirs(job, settings, keep_output=True)
        _set_job(context, None)
        return

    job.txt_path = merged.txt_path

    if merged.word_count == 0:
        await _safe_edit(progress_msg, M.ERR_NO_SPEECH, kb.error_keyboard())
        _cleanup_job_dirs(job, settings, keep_output=True)
        _set_job(context, None)
        return

    # Step 10: Final success message + file uploads.
    elapsed = int(time.time() - job.started_at)
    mins, secs = format_duration(elapsed)
    await _safe_edit(
        progress_msg,
        M.DONE_MSG.format(
            original_filename=filename,
            processed=merged.successful_chunks,
            total=merged.total_chunks,
            duration_min=mins,
            duration_sec=secs,
            word_count=merged.word_count,
            retention_hours=settings.output_retention_hours,
        ),
        kb.completion_keyboard(job_id),
    )

    try:
        with merged.txt_path.open("rb") as fh:
            await chat.send_document(
                document=fh,
                filename="تفريغ.txt",
                caption="📄 تفريغ",
            )
    except Exception as exc:  # noqa: BLE001
        log.warning("Failed to send transcript file: %s", exc)

    # Step 11: Cleanup chunk + input directories; keep output for retention.
    _cleanup_job_dirs(job, settings, keep_output=True)
    _set_job(context, None)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
async def _safe_edit(message: Message, text: str, reply_markup=None) -> None:
    """Edit a message; swallow Telegram's "message is not modified" errors."""
    try:
        await message.edit_text(
            text,
            reply_markup=reply_markup,
            parse_mode=ParseMode.HTML,
        )
    except Exception as exc:  # noqa: BLE001
        # Common: BadRequest "message is not modified" — safe to ignore.
        log.debug("edit_text suppressed: %s", exc)


def _cleanup_job_dirs(job: JobState, settings: Settings, *, keep_output: bool) -> None:
    """Remove input/chunk directories for a finished job."""
    user_input_root = settings.input_dir
    user_chunk_root = settings.chunks_dir
    # Walk to the per-job dirs; the actual nested user_<id>/<job_id> path is
    # easy to reconstruct because we stored job_id and the job's output dir.
    if job.output_dir is not None:
        # output_dir = .../output/user_<id>/<job_id>
        user_segment = job.output_dir.parent.name  # "user_<id>"
        safe_rmtree(user_input_root / user_segment / job.job_id)
        safe_rmtree(user_chunk_root / user_segment / job.job_id)
    if not keep_output and job.output_dir is not None:
        safe_rmtree(job.output_dir)
