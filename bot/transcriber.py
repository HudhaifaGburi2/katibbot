"""ElevenLabs Scribe API client with retry, caching, and parallel chunking."""
from __future__ import annotations

import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional

import requests

log = logging.getLogger(__name__)

ELEVENLABS_STT_URL = "https://api.elevenlabs.io/v1/speech-to-text"
DEFAULT_MODEL_ID = "scribe_v1"
RETRY_ATTEMPTS = 2  # additional retries after initial attempt → 3 tries total max
RETRY_DELAY_SECONDS = 3
# (connect, read). requests keeps the connect value on the socket until the
# request body is fully sent, so it is also the deadline for uploading a
# ~19 MB chunk: it has to cover slow uplinks, not just the TCP handshake.
REQUEST_TIMEOUT = (900, 600)


class QuotaExceededError(RuntimeError):
    """Raised when ElevenLabs rejects a request for lacking credits.

    Distinct from transient errors so the driver can skip remaining chunks
    instead of burning retries that will all fail identically.
    """


class AuthError(RuntimeError):
    """Raised when ElevenLabs rejects the API key (non-quota auth failure)."""


@dataclass
class ChunkResult:
    """The outcome of transcribing a single chunk."""

    index: int
    text: str
    duration_seconds: float
    success: bool
    error: Optional[str] = None


# Step 1: Single-chunk request with bounded retries.
def _post_chunk(
    api_key: str,
    chunk_path: Path,
    *,
    language: str,
    model_id: str = DEFAULT_MODEL_ID,
) -> Dict:
    """POST a chunk to ElevenLabs Scribe and return the parsed JSON response."""
    headers = {"xi-api-key": api_key}
    data = {"model_id": model_id}
    if language:
        data["language_code"] = language
    with chunk_path.open("rb") as fh:
        files = {"file": (chunk_path.name, fh, "audio/wav")}
        resp = requests.post(
            ELEVENLABS_STT_URL,
            headers=headers,
            data=data,
            files=files,
            timeout=REQUEST_TIMEOUT,
        )
    if resp.status_code >= 400:
        body = resp.text[:500]
        # Classify terminal auth/billing errors so the caller can short-circuit
        # retries (they'll all fail for the same reason).
        if resp.status_code in (401, 402, 403):
            if "quota_exceeded" in body or "insufficient" in body.lower():
                raise QuotaExceededError(f"ElevenLabs quota exceeded: {body}")
            raise AuthError(f"ElevenLabs auth error {resp.status_code}: {body}")
        raise RuntimeError(
            f"ElevenLabs API {resp.status_code}: {body}"
        )
    return resp.json()


def _transcribe_one(
    api_key: str,
    chunk_path: Path,
    index: int,
    *,
    language: str,
    output_dir: Path,
    should_cancel: Optional[Callable[[], bool]] = None,
) -> ChunkResult:
    """Transcribe a single chunk with retry + on-disk caching."""
    cache_path = output_dir / f"chunk_{index}.json"

    # Step 2: Reuse cached result if present (idempotent reruns).
    if cache_path.exists():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            log.info("Chunk %d: using cached result.", index)
            return ChunkResult(
                index=index,
                text=cached.get("text", ""),
                duration_seconds=float(cached.get("duration_seconds", 0.0)),
                success=True,
            )
        except (OSError, json.JSONDecodeError) as exc:
            log.warning(
                "Chunk %d: cache unreadable (%s); re-requesting.", index, exc
            )

    # Step 3: Attempt the request, retrying up to RETRY_ATTEMPTS extra times.
    last_error: Optional[str] = None
    started = time.time()
    for attempt in range(RETRY_ATTEMPTS + 1):
        if should_cancel is not None and should_cancel():
            log.info("Chunk %d: skipped, job cancelled.", index)
            return ChunkResult(
                index=index,
                text="",
                duration_seconds=0.0,
                success=False,
                error="cancelled",
            )
        try:
            log.info(
                "Chunk %d: sending to Scribe (attempt %d).", index, attempt + 1
            )
            payload = _post_chunk(
                api_key, chunk_path, language=language
            )
            text = (payload.get("text") or "").strip()
            duration = float(payload.get("duration") or 0.0)
            result = {
                "chunk": index,
                "text": text,
                "duration_seconds": duration,
                "language": payload.get("language_code") or language,
            }
            output_dir.mkdir(parents=True, exist_ok=True)
            cache_path.write_text(
                json.dumps(result, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            log.info(
                "Chunk %d: ok (%.1fs, %d chars).",
                index,
                time.time() - started,
                len(text),
            )
            return ChunkResult(
                index=index,
                text=text,
                duration_seconds=duration,
                success=True,
            )
        except (QuotaExceededError, AuthError) as exc:
            # Terminal errors: retrying will not help — same key, same quota.
            log.error("Chunk %d: terminal error (no retry): %s", index, exc)
            return ChunkResult(
                index=index,
                text="",
                duration_seconds=0.0,
                success=False,
                error=str(exc),
            )
        except Exception as exc:  # noqa: BLE001 — log all and decide retry
            last_error = str(exc)
            log.warning(
                "Chunk %d: attempt %d failed: %s", index, attempt + 1, exc
            )
            if attempt < RETRY_ATTEMPTS:
                time.sleep(RETRY_DELAY_SECONDS)

    log.error("Chunk %d: all %d attempts failed.", index, RETRY_ATTEMPTS + 1)
    return ChunkResult(
        index=index,
        text="",
        duration_seconds=0.0,
        success=False,
        error=last_error,
    )


# Step 4: Concurrent driver.
def transcribe_chunks(
    chunks: List[Path],
    *,
    api_key: str,
    output_dir: Path,
    max_workers: int = 3,
    language: str = "ar",
    on_progress: Optional[Callable[[int, int, ChunkResult], None]] = None,
    should_cancel: Optional[Callable[[], bool]] = None,
) -> List[ChunkResult]:
    """Transcribe all chunks in parallel and return results sorted by index.

    Parameters
    ----------
    chunks : ordered list of chunk paths (chunk_1.wav, chunk_2.wav, ...).
    on_progress : callable invoked as ``(completed, total, result)`` after each
        chunk finishes. Useful for live Telegram progress updates.
    should_cancel : polled before each request; once it returns True, chunks
        not yet sent are skipped (requests already in flight still finish).
    """
    if not chunks:
        return []
    output_dir.mkdir(parents=True, exist_ok=True)

    workers = max(1, min(max_workers, len(chunks)))
    log.info(
        "Transcribing %d chunk(s) with %d worker(s).", len(chunks), workers
    )

    results: List[ChunkResult] = []
    completed = 0
    terminal_reason: Optional[str] = None
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {
            pool.submit(
                _transcribe_one,
                api_key,
                path,
                idx,
                language=language,
                output_dir=output_dir,
                should_cancel=should_cancel,
            ): idx
            for idx, path in enumerate(chunks, start=1)
        }
        for fut in as_completed(futures):
            res = fut.result()
            results.append(res)
            completed += 1
            # If a chunk failed with a quota/auth error, every other chunk
            # will fail the same way — cancel the rest to save time/logs.
            if not res.success and res.error and (
                "quota_exceeded" in res.error or "auth error" in res.error.lower()
            ):
                terminal_reason = res.error
                for pending in futures:
                    pending.cancel()
                log.error(
                    "Aborting remaining chunks due to terminal error: %s",
                    res.error.split("\n", 1)[0],
                )
            if on_progress is not None:
                try:
                    on_progress(completed, len(chunks), res)
                except Exception as exc:  # noqa: BLE001 — never fail the pipeline
                    log.warning("on_progress callback raised: %s", exc)
            if terminal_reason is not None:
                break

    # Mark any chunks we never got to as failed with the same terminal reason
    # so the merger / UI can report accurately.
    seen = {r.index for r in results}
    if terminal_reason is not None:
        for idx, _ in enumerate(chunks, start=1):
            if idx not in seen:
                results.append(ChunkResult(
                    index=idx,
                    text="",
                    duration_seconds=0.0,
                    success=False,
                    error=terminal_reason,
                ))

    results.sort(key=lambda r: r.index)
    return results
