"""Merge per-chunk transcription results into final TXT and JSON outputs."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import List

from .transcriber import ChunkResult

log = logging.getLogger(__name__)


@dataclass
class MergedTranscript:
    """Final merged artifacts and stats."""

    txt_path: Path
    json_path: Path
    word_count: int
    total_duration_seconds: float
    successful_chunks: int
    total_chunks: int


# Step 1: Sort and merge chunk texts in strict ascending index order.
def merge_results(
    results: List[ChunkResult],
    *,
    output_dir: Path,
    original_filename: str,
    language: str = "ar",
) -> MergedTranscript:
    """Write ``transcript.txt`` and ``transcript.json`` from chunk results."""
    output_dir.mkdir(parents=True, exist_ok=True)

    ordered = sorted(results, key=lambda r: r.index)

    # Step 2: Plain-text output: chunks joined with a blank line.
    txt_parts = [r.text.strip() for r in ordered if r.text.strip()]
    txt_blob = "\n\n".join(txt_parts)
    txt_path = output_dir / "transcript.txt"
    txt_path.write_text(txt_blob, encoding="utf-8")

    # Step 3: Structured JSON with per-chunk metadata + cumulative timestamps.
    structured_chunks = []
    cursor = 0.0
    for r in ordered:
        start = cursor
        end = cursor + (r.duration_seconds or 0.0)
        structured_chunks.append({
            "chunk": r.index,
            "text": r.text,
            "duration_seconds": round(r.duration_seconds, 3),
            "start_seconds": round(start, 3),
            "end_seconds": round(end, 3),
            "success": r.success,
            "error": r.error,
        })
        cursor = end

    word_count = sum(len(p.split()) for p in txt_parts)
    successful = sum(1 for r in ordered if r.success)

    json_blob = {
        "original_filename": original_filename,
        "language": language,
        "total_chunks": len(ordered),
        "successful_chunks": successful,
        "total_duration_seconds": round(cursor, 3),
        "word_count": word_count,
        "text": txt_blob,
        "chunks": structured_chunks,
    }
    json_path = output_dir / "transcript.json"
    json_path.write_text(
        json.dumps(json_blob, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    log.info(
        "Merged %d/%d chunks (%d words) → %s",
        successful,
        len(ordered),
        word_count,
        output_dir,
    )

    return MergedTranscript(
        txt_path=txt_path,
        json_path=json_path,
        word_count=word_count,
        total_duration_seconds=cursor,
        successful_chunks=successful,
        total_chunks=len(ordered),
    )
