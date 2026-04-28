FROM python:3.11-slim

# Install ffmpeg (required by pydub) and minimal build tooling.
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg ca-certificates \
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

# Pure bot process — no HTTP port to expose.
CMD ["python", "-m", "bot.main"]
