"""Merge per-chunk transcription results into the final TXT output."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import List

from .transcriber import ChunkResult

log = logging.getLogger(__name__)

# Final transcript filename (Arabic for "transcription").
TRANSCRIPT_FILENAME = "تفريغ.txt"


@dataclass
class MergedTranscript:
    """Final merged artifact and stats."""

    txt_path: Path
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
    """Write ``تفريغ.txt`` from chunk results (no JSON)."""
    output_dir.mkdir(parents=True, exist_ok=True)

    ordered = sorted(results, key=lambda r: r.index)

    # Step 2: Plain-text output: chunks joined with a blank line.
    txt_parts = [r.text.strip() for r in ordered if r.text.strip()]
    txt_blob = "\n\n".join(txt_parts)
    txt_path = output_dir / TRANSCRIPT_FILENAME
    txt_path.write_text(txt_blob, encoding="utf-8")

    word_count = sum(len(p.split()) for p in txt_parts)
    successful = sum(1 for r in ordered if r.success)
    total_duration = sum(r.duration_seconds or 0.0 for r in ordered)

    log.info(
        "Merged %d/%d chunks (%d words) → %s",
        successful,
        len(ordered),
        word_count,
        txt_path,
    )

    return MergedTranscript(
        txt_path=txt_path,
        word_count=word_count,
        total_duration_seconds=total_duration,
        successful_chunks=successful,
        total_chunks=len(ordered),
    )
