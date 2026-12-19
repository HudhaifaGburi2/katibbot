"""Minimal HTTP health endpoint for container platforms such as Coolify.

The bot itself has no web server, but platform health checks (Coolify's
default is ``curl http://localhost:3000/`` inside the container) need one.
:class:`HealthServer` answers any path on ``HEALTH_PORT``:

* ``200 {"status": "ok"}`` while the bot is polling Telegram;
* ``503 {"status": "unavailable"}`` while starting up or shutting down.

It runs on the bot's own asyncio loop, so a stuck loop also fails the check.
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Callable, Optional

log = logging.getLogger(__name__)

_READ_TIMEOUT_SECONDS = 5
_MAX_HEADER_LINES = 100


class HealthServer:
    """Serve the bot's health status over plain HTTP."""

    def __init__(
        self,
        port: int,
        is_healthy: Callable[[], bool],
        host: str = "0.0.0.0",
    ) -> None:
        self.port = port
        self.host = host
        self._is_healthy = is_healthy
        self._server: Optional[asyncio.AbstractServer] = None

    async def start(self) -> None:
        """Start listening. A busy port is logged and never stops the bot."""
        try:
            self._server = await asyncio.start_server(
                self._handle, self.host, self.port
            )
        except OSError as exc:
            log.warning(
                "Health endpoint disabled: cannot listen on port %d (%s).",
                self.port,
                exc,
            )
            return
        log.info("Health endpoint listening on port %d.", self.port)

    async def stop(self) -> None:
        """Stop listening."""
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def _handle(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            request_line = await asyncio.wait_for(
                reader.readline(), _READ_TIMEOUT_SECONDS
            )
            # Drain the request headers; the request has no body we care about.
            for _ in range(_MAX_HEADER_LINES):
                line = await asyncio.wait_for(
                    reader.readline(), _READ_TIMEOUT_SECONDS
                )
                if line in (b"\r\n", b"\n", b""):
                    break

            method = request_line.split(b" ", 1)[0].upper()
            if method not in (b"GET", b"HEAD"):
                status, payload = "405 Method Not Allowed", {"status": "method not allowed"}
            elif self._is_healthy():
                status, payload = "200 OK", {"status": "ok"}
            else:
                status, payload = "503 Service Unavailable", {"status": "unavailable"}

            body = json.dumps(payload).encode()
            head = (
                f"HTTP/1.1 {status}\r\n"
                "Content-Type: application/json\r\n"
                f"Content-Length: {len(body)}\r\n"
                "Connection: close\r\n\r\n"
            ).encode()
            writer.write(head if method == b"HEAD" else head + body)
            await writer.drain()
        except (asyncio.TimeoutError, ConnectionError, ValueError) as exc:
            log.debug("Health request dropped: %s", exc)
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except (ConnectionError, OSError):
                pass
