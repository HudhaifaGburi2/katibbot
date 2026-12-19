# 🎙 Audio Transcription Telegram Bot

Production-ready Python Telegram bot that transcribes long audio files
(`.wav`, `.mp3`, voice notes) using **ElevenLabs Scribe**, with a polished
Arabic-first (RTL) UX and one-click deployment on **Railway**.

## ✨ Features

- Accepts WAV / MP3 (up to 100 MB via Telegram bot API) and voice notes.
- Audio preprocessing pipeline (powered by `pydub` + `ffmpeg`):
  - Down-mixes to **16 kHz mono WAV**.
  - Strips silences longer than 2 s to cut API costs.
  - Splits into ~10-minute chunks named `chunk_1.wav`, `chunk_2.wav`, …
- Parallel transcription via `ThreadPoolExecutor` (default: 3 workers) with
  bounded retries (×2) and per-chunk on-disk caching → safe to resume.
- Live, in-place progress bar in Arabic, with a cancel button.
- Final delivery: `transcript.txt` + structured `transcript.json` with
  per-chunk timestamps and metadata.
- Automatic 24-hour retention cleanup for finished jobs.
- Inline keyboards for menu, settings, history, support, and re-download.

## 🧱 Architecture

```
User (Telegram) → Bot Handler → Audio Pipeline → Chunk Manager → ElevenLabs Scribe
                                                                       ↓
User (Telegram) ← Bot Response ← Transcript Merger ←─────────────────┘
```

```
project/
├── bot/
│   ├── main.py            # Entry point: app builder + handler registration
│   ├── handlers.py        # Command + audio message handlers (pipeline driver)
│   ├── callbacks.py       # Inline button (CallbackQuery) dispatcher
│   ├── pipeline.py        # Convert → trim silence → chunk
│   ├── transcriber.py     # ElevenLabs Scribe client (retry + cache + threads)
│   ├── merger.py          # Merge chunk results → TXT + JSON
│   ├── messages_ar.py     # All Arabic UI strings
│   ├── keyboards.py       # InlineKeyboardMarkup factories
│   └── utils.py           # Settings, logging, filesystem helpers
├── input/   chunks/   output/   # Created at runtime
├── Dockerfile
├── railway.toml
├── requirements.txt
├── .env.example
└── README.md
```

## 🚀 Local setup

Requirements: Python 3.11+, **ffmpeg** installed and on `PATH`.

```bash
# 1. Clone and enter
git clone <your-repo-url> bot && cd bot

# 2. Install ffmpeg (Linux: apt; macOS: brew)
sudo apt-get install -y ffmpeg     # or: brew install ffmpeg

# 3. Python deps
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 4. Configure secrets
cp .env.example .env
$EDITOR .env   # fill in TELEGRAM_BOT_TOKEN and ELEVENLABS_API_KEY

# 5. Run
python -m bot.main
```

Send any `.wav` / `.mp3` file (or voice note) to your bot and watch the
progress bar update live.

## ⚠️ Only **one** bot instance at a time

Telegram rejects concurrent `getUpdates` callers with:

```
telegram.error.Conflict: terminated by other getUpdates request; make sure that only one bot instance is running
```

If you see this:

- Stop any local `python -m bot.main` process while your Railway deploy is live.
- Make sure Railway has only **one replica** of the service.
- Don't set both a webhook and polling at the same time. (The bot auto-runs `deleteWebhook` on startup to prevent this.)
- If a previous deploy crashed, wait ~60 s for Telegram to release the poller lease.

The bot installs a global error handler that exits cleanly once conflicts have persisted for about 2 minutes, so the platform can restart it once the duplicate is gone. Brief overlaps during rolling deploys are tolerated.

## 🛤 Railway deployment

1. **Push** this repo to GitHub.
2. Go to [Railway](https://railway.app) → **New Project → Deploy from GitHub repo**.
3. Railway detects `railway.toml` + `Dockerfile` and builds the image
   automatically (`ffmpeg` is installed inside the container).
4. In the project's **Variables** tab, set:
   - `TELEGRAM_BOT_TOKEN` — from `@BotFather`
   - `ELEVENLABS_API_KEY` — from your ElevenLabs dashboard
   - *(optional)* `MAX_WORKERS`, `CHUNK_DURATION_MS`, `SILENCE_THRESH_DBFS`,
     `MIN_SILENCE_MS`, `OUTPUT_RETENTION_HOURS`, `TRANSCRIBE_LANGUAGE`
5. **Volumes** tab → **New Volume** → mount path **`/app/output`** so finished
   transcripts survive restarts.
6. Railway will keep the bot alive in **polling mode** — no public URL or
   webhook needed.

## 🤖 Slash commands (paste into BotFather → Edit Commands)

```
start     - ابدأ استخدام البوت ورسالة الترحيب
menu      - القائمة الرئيسية
help      - المساعدة وكيفية الاستخدام
settings  - الإعدادات الشخصية
history   - ملفاتي المعالجة السابقة
cancel    - إلغاء العملية الجارية
status    - حالة الطلب الحالي
```

The bot also calls `setMyCommands` automatically on startup, so the menu
appears in clients even without manual BotFather configuration.

## ⚙️ Configuration reference

| Variable | Default | Description |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | — | **Required.** From `@BotFather`. |
| `ELEVENLABS_API_KEY` | — | **Required.** From ElevenLabs dashboard. |
| `MAX_FILE_SIZE_MB` | `2000` | Max accepted upload size in MB (cap). |
| `TELEGRAM_API_ID` | — | MTProto app id from `my.telegram.org`. Required for files > 20 MB. |
| `TELEGRAM_API_HASH` | — | MTProto app hash. Required for files > 20 MB. |
| `MTPROTO_SESSION_PATH` | `output/bot.session` | Telethon session file (put on Railway volume). |
| `MAX_WORKERS` | `3` | Parallel transcription workers (2–3 recommended). |
| `CHUNK_DURATION_MS` | `600000` | Chunk length in milliseconds (10 min). |
| `SILENCE_THRESH_DBFS` | `-40` | Silence threshold for trimming. |
| `MIN_SILENCE_MS` | `2000` | Minimum silence length to remove. |
| `OUTPUT_RETENTION_HOURS` | `24` | How long to keep merged transcripts. |
| `TRANSCRIBE_LANGUAGE` | `ar` | ISO-639-1 hint passed to Scribe. |
| `INPUT_DIR` / `CHUNKS_DIR` / `OUTPUT_DIR` | `input` / `chunks` / `output` | Working directories. |
| `LOG_LEVEL` | `INFO` | Python logging level. |
| `HEALTH_PORT` | `3000` | Port of the HTTP health endpoint: `200` while polling Telegram, `503` otherwise (any path). `0` disables it. |

## 📦 Large-file support via MTProto (up to 2 GB)

The cloud **Bot API** caps downloads at ~20 MB. To handle bigger audio
files we use Telegram's native [MTProto protocol](https://core.telegram.org/mtproto)
through [Telethon](https://docs.telethon.dev). Bots authenticated over
MTProto can download files up to **2 GB** with no Bot-API restrictions.

### How it works

- python-telegram-bot keeps handling commands, inline keyboards, and the
  full Arabic UX exactly as before.
- When an incoming file is **≤ 20 MB**, it's downloaded over the regular
  HTTPS Bot API.
- When a file is **> 20 MB**, the handler transparently calls
  `bot/mtproto.py` → `download_large_media()`, which uses Telethon
  (signed in with the **same BotFather token**) to fetch the message's
  media via MTProto.
- All other interactions (sending the transcript files, progress edits,
  etc.) stay on the Bot API — they're well under the 100 MB upload cap.

### One-time setup

1. Visit **https://my.telegram.org → API development tools** with any
   personal Telegram account.
2. Create an app — Telegram will give you a numeric **`api_id`** and a
   string **`api_hash`**. These identify *your application*, not a user;
   the bot itself still authenticates with its BotFather token.
3. Add to your environment (locally and on Railway):
   ```
   TELEGRAM_API_ID=123456
   TELEGRAM_API_HASH=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
   MTPROTO_SESSION_PATH=/app/output/bot.session   # on Railway volume
   ```
4. The first run creates the Telethon session file at the path above.
   Mount that path on Railway's persistent volume so subsequent restarts
   skip the auth round-trip.

If `TELEGRAM_API_ID`/`TELEGRAM_API_HASH` are missing, the bot still works
for files ≤ 20 MB and shows a clear Arabic message for larger ones.

## 🛡 Error handling

| Scenario | User sees |
|---|---|
| Unsupported format | ❌ صيغة الملف غير مدعومة |
| File > 100 MB | ⚠️ حجم الملف كبير جداً |
| API failure after retries | 🔄 خطأ في معالجة الجزء N |
| Empty transcript | 🔇 لم يتم اكتشاف أي كلام |
| ffmpeg missing on host | ⚠️ خطأ في إعدادات الخادم |
| Other unexpected error | ⚠️ حدث خطأ غير متوقع |

## 🧪 Project layout details

- **Caching:** Each chunk's API response is written to
  `output/<user_id>/<job_id>/chunk_N.json`. If the job is restarted, those
  chunks are skipped — useful when iterating on the pipeline.
- **Cleanup:** `input/` and `chunks/` for the job are deleted right after
  delivery; `output/` is purged hourly past the retention window.
- **RTL:** Arabic strings render right-to-left automatically in Telegram on
  iOS, Android, Desktop, and Web.

## 📩 Support

Open an issue or contact `gburi.dev`.
