# 🎙 Audio Transcription Telegram Bot

Production-ready Python Telegram bot that transcribes long audio files
(`.wav`, `.mp3`, voice notes) using **ElevenLabs Scribe**, with a polished
Arabic-first (RTL) UX and one-click deployment on **Railway**.

## ✨ Features

- Accepts WAV / MP3 (up to 50 MB via Telegram bot API) and voice notes.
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
| `MAX_WORKERS` | `3` | Parallel transcription workers (2–3 recommended). |
| `CHUNK_DURATION_MS` | `600000` | Chunk length in milliseconds (10 min). |
| `SILENCE_THRESH_DBFS` | `-40` | Silence threshold for trimming. |
| `MIN_SILENCE_MS` | `2000` | Minimum silence length to remove. |
| `OUTPUT_RETENTION_HOURS` | `24` | How long to keep merged transcripts. |
| `TRANSCRIBE_LANGUAGE` | `ar` | ISO-639-1 hint passed to Scribe. |
| `INPUT_DIR` / `CHUNKS_DIR` / `OUTPUT_DIR` | `input` / `chunks` / `output` | Working directories. |
| `LOG_LEVEL` | `INFO` | Python logging level. |

## 🛡 Error handling

| Scenario | User sees |
|---|---|
| Unsupported format | ❌ صيغة الملف غير مدعومة |
| File > 50 MB | ⚠️ حجم الملف كبير جداً |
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
