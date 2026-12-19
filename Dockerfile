FROM python:3.11-slim

# Install ffmpeg (required by pydub) and curl (used by platform health
# checks such as Coolify's to probe the health endpoint).
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg ca-certificates curl \
 && rm -rf /var/lib/apt/lists/*

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Install Python dependencies first to leverage Docker layer caching.
COPY requirements.txt ./
RUN pip install -r requirements.txt

# Copy application source.
COPY bot ./bot

# Default working directories. Mount /app/output as a Railway volume to
# persist transcripts across restarts.
RUN mkdir -p /app/input /app/chunks /app/output
ENV INPUT_DIR=/app/input \
    CHUNKS_DIR=/app/chunks \
    OUTPUT_DIR=/app/output

# Health endpoint (bot/health.py): 200 while polling Telegram, 503 otherwise.
# Set HEALTH_PORT to change the port, or to 0 to disable it.
EXPOSE 3000

CMD ["python", "-m", "bot.main"]
