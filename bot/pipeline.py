"""Audio preprocessing pipeline: convert, trim silence, and chunk."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import List

from pydub import AudioSegment
from pydub.silence import split_on_silence

log = logging.getLogger(__name__)

SUPPORTED_EXTENSIONS = {"wav", "mp3"}
TARGET_SAMPLE_RATE = 16_000
TARGET_CHANNELS = 1


@dataclass
class PreparedAudio:
    """Result of preprocessing: list of chunk file paths and total duration."""

    chunks: List[Path]
    total_duration_ms: int
    chunk_dir: Path


# Step 1: Load audio from disk in a format-agnostic way.
def _load_audio(input_path: Path) -> AudioSegment:
    """Load audio using pydub. The format is inferred from the file extension."""
    ext = input_path.suffix.lower().lstrip(".")
    if ext not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"Unsupported audio extension: .{ext}")
    log.info("Loading audio: %s (%s)", input_path.name, ext)
    return AudioSegment.from_file(str(input_path), format=ext)


# Step 2: Normalize sample rate & channel layout for Scribe.
def _normalize(audio: AudioSegment) -> AudioSegment:
    """Down-mix to mono and resample to 16 kHz for optimal STT throughput."""
    if audio.channels != TARGET_CHANNELS:
        audio = audio.set_channels(TARGET_CHANNELS)
    if audio.frame_rate != TARGET_SAMPLE_RATE:
        audio = audio.set_frame_rate(TARGET_SAMPLE_RATE)
    return audio


# Step 3: Strip long silences to reduce API cost while preserving speech.
def _trim_silence(
    audio: AudioSegment,
    min_silence_ms: int,
    silence_thresh_dbfs: int,
) -> AudioSegment:
    """Remove silences longer than `min_silence_ms` below `silence_thresh_dbfs`.

    Falls back to the original audio if splitting yields nothing (e.g.
    the entire file is below threshold or extremely short).
    """
    log.info(
        "Trimming silence > %d ms below %d dBFS",
        min_silence_ms,
        silence_thresh_dbfs,
    )
    segments = split_on_silence(
        audio,
        min_silence_len=min_silence_ms,
        silence_thresh=silence_thresh_dbfs,
        keep_silence=200,  # tiny pad so words don't clip together
        seek_step=10,
    )
    if not segments:
        log.warning("Silence split produced no segments; using original audio.")
        return audio
    # Stitch with a short 100ms gap so the merged audio remains natural.
    gap = AudioSegment.silent(duration=100)
    merged = segments[0]
    for seg in segments[1:]:
        merged += gap + seg
    return merged


# Step 4: Cut the normalized audio into ~chunk_duration_ms slices.
def _chunk_audio(audio: AudioSegment, chunk_duration_ms: int) -> List[AudioSegment]:
    """Split the audio into non-overlapping chunks of a fixed duration."""
    if chunk_duration_ms <= 0:
        raise ValueError("chunk_duration_ms must be positive")
    chunks: List[AudioSegment] = []
    total = len(audio)
    for start in range(0, total, chunk_duration_ms):
        chunks.append(audio[start : start + chunk_duration_ms])
    return chunks


# Step 5: Write each chunk to disk as a 16 kHz mono WAV.
def _export_chunks(chunks: List[AudioSegment], chunk_dir: Path) -> List[Path]:
    """Persist each chunk to ``chunk_dir`` as ``chunk_N.wav`` (1-indexed)."""
    chunk_dir.mkdir(parents=True, exist_ok=True)
    paths: List[Path] = []
    for i, chunk in enumerate(chunks, start=1):
        out_path = chunk_dir / f"chunk_{i}.wav"
        chunk.export(out_path, format="wav")
        paths.append(out_path)
    return paths


def prepare_audio(
    input_path: Path,
    chunk_dir: Path,
    *,
    chunk_duration_ms: int,
    min_silence_ms: int,
    silence_thresh_dbfs: int,
) -> PreparedAudio:
    """Run the full preprocessing pipeline and return chunk paths."""
    # Step 1+2: load & normalize.
    audio = _normalize(_load_audio(input_path))

    # Step 3: silence trim.
    trimmed = _trim_silence(
        audio,
        min_silence_ms=min_silence_ms,
        silence_thresh_dbfs=silence_thresh_dbfs,
    )

    # Step 4: split into chunks.
    chunks = _chunk_audio(trimmed, chunk_duration_ms)
    log.info(
        "Prepared %d chunk(s) from a %.1fs source.",
        len(chunks),
        len(trimmed) / 1000.0,
    )

    # Step 5: export.
    paths = _export_chunks(chunks, chunk_dir)
    return PreparedAudio(
        chunks=paths,
        total_duration_ms=len(trimmed),
        chunk_dir=chunk_dir,
    )
