from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

from .protocol import JsonMessageConnection


@dataclass(frozen=True, slots=True)
class ConnectionLease:
    """Identity token used to keep stale connection cleanup harmless."""

    generation: int
    device_id: str
    connection: JsonMessageConnection
    metadata: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ConnectionClaim:
    lease: ConnectionLease
    replaced: JsonMessageConnection | None


class PeerConnectionRegistry:
    """Own the single active mobile connection independently of its transport."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._send_lock = asyncio.Lock()
        self._generation = 0
        self._current: ConnectionLease | None = None

    @property
    def connection(self) -> JsonMessageConnection | None:
        return self._current.connection if self._current else None

    @property
    def device_id(self) -> str | None:
        return self._current.device_id if self._current else None

    @property
    def metadata(self) -> dict[str, Any] | None:
        return dict(self._current.metadata) if self._current else None

    async def claim(
        self,
        device_id: str,
        connection: JsonMessageConnection,
        metadata: dict[str, Any],
    ) -> ConnectionClaim | None:
        async with self._lock:
            current = self._current
            if current and current.device_id != device_id:
                return None
            self._generation += 1
            lease = ConnectionLease(
                generation=self._generation,
                device_id=device_id,
                connection=connection,
                metadata=dict(metadata),
            )
            self._current = lease
            return ConnectionClaim(
                lease=lease,
                replaced=current.connection if current else None,
            )

    async def release(self, lease: ConnectionLease) -> bool:
        async with self._lock:
            current = self._current
            if current is None or current.generation != lease.generation:
                return False
            self._current = None
            return True

    async def detach(self) -> ConnectionLease | None:
        async with self._lock:
            current = self._current
            self._current = None
            return current

    async def send(self, message: dict[str, Any]) -> bool:
        async with self._send_lock:
            connection = self.connection
            if connection is None:
                return False
            await connection.send_json(message)
            return True
