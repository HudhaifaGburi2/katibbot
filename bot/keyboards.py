"""Inline keyboard factory functions for all bot screens."""
from __future__ import annotations

from telegram import InlineKeyboardButton, InlineKeyboardMarkup


def welcome_keyboard() -> InlineKeyboardMarkup:
    """Welcome screen keyboard (2 columns)."""
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🎙 رفع ملف صوتي", callback_data="upload"),
            InlineKeyboardButton("ℹ️ كيف يعمل؟", callback_data="help"),
        ],
        [
            InlineKeyboardButton("📊 إحصائياتي", callback_data="history"),
            InlineKeyboardButton("🆘 الدعم الفني", callback_data="support"),
        ],
    ])


def main_menu_keyboard() -> InlineKeyboardMarkup:
    """Primary menu keyboard (single column)."""
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🎵 رفع ملف صوتي جديد", callback_data="upload")],
        [InlineKeyboardButton("📂 ملفاتي ونتائجي السابقة", callback_data="history")],
        [InlineKeyboardButton("⚙️ الإعدادات", callback_data="settings")],
        [InlineKeyboardButton("❓ المساعدة والدعم", callback_data="help")],
    ])


def cancel_keyboard() -> InlineKeyboardMarkup:
    """Single cancel button shown during processing."""
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🚫 إلغاء", callback_data="cancel")],
    ])


def completion_keyboard(job_id: str) -> InlineKeyboardMarkup:
    """Buttons shown when transcription is complete."""
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📥 تحميل النص (TXT)", callback_data=f"dl:txt:{job_id}"),
            InlineKeyboardButton("📥 تحميل JSON", callback_data=f"dl:json:{job_id}"),
        ],
        [InlineKeyboardButton("🎵 رفع ملف صوتي جديد", callback_data="upload")],
    ])


def error_keyboard() -> InlineKeyboardMarkup:
    """Buttons shown on error screens."""
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🔁 إعادة المحاولة", callback_data="upload"),
            InlineKeyboardButton("🆘 الدعم الفني", callback_data="support"),
        ],
    ])


def settings_keyboard() -> InlineKeyboardMarkup:
    """Settings screen keyboard."""
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🌐 تغيير لغة النسخ", callback_data="set:lang"),
            InlineKeyboardButton("🧹 تبديل حذف الصمت", callback_data="set:silence"),
        ],
        [
            InlineKeyboardButton("📁 صيغة الإخراج", callback_data="set:format"),
            InlineKeyboardButton("🔙 القائمة الرئيسية", callback_data="menu"),
        ],
    ])


def back_to_menu_keyboard() -> InlineKeyboardMarkup:
    """A single back-to-menu button used on info screens."""
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔙 القائمة الرئيسية", callback_data="menu")],
    ])
