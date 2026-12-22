"""Ephemeral pointer-only Watch capabilities bound to the active phone connection."""
from __future__ import annotations

import asyncio
import base64
import binascii
import json
import math
import os
import secrets
import time
from dataclasses import dataclass, field
from typing import Any

from fastapi import HTTPException

ALLOWED = {'pointer_move', 'pointer_click', 'pointer_down', 'pointer_up', 'scroll', 'diagnostic_echo', 'heartbeat', 'client_metrics'}
INPUT = {'pointer_move', 'pointer_click', 'pointer_down', 'pointer_up', 'scroll'}


def decode_input(raw: bytes, encoded: str | None = None) -> dict:
    """Two encodings of the same bounded, authenticated POST envelope.

    The header experiment avoids split header/body writes for small Watch input.
    It does not move control data into a URL or change replay/order validation.
    """
    if encoded is not None:
        if raw:
            raise HTTPException(400, 'Ambiguous Watch input encoding')
        if len(encoded) > 5464:  # ceil(4096 / 3) * 4
            raise HTTPException(413, 'Request too large')
        try:
            raw = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error):
            raise HTTPException(400, 'Invalid Watch input encoding') from None
    if len(raw) > 4096:
        raise HTTPException(413, 'Request too large')
    try:
        value = json.loads(raw)
        if not isinstance(value, dict):
            raise ValueError()
    except ValueError:
        raise HTTPException(400, 'Invalid request') from None
    return value


def input_window() -> int:
    """Bounded deployment setting used for matched serial/pipelined comparisons."""
    try:
        return max(1, min(3, int(os.environ.get('PRAXIS_WATCH_INPUT_WINDOW', '1'))))
    except ValueError:
        return 1


class WatchInputOrder:
    """A bounded window; a missing/failed input aborts the stream, never replays it."""
    def __init__(self, stream: str):
        self.stream = stream
        self.next = 1
        self.pending: set[int] = set()
        self.failed = False
        self.condition = asyncio.Condition()

    async def close(self):
        async with self.condition:
            self.failed = True
            self.condition.notify_all()

    async def run(self, sequence: int, expiry: float, operation, *, release: bool = False):
        async with self.condition:
            # Three normal requests, plus a reserved release on deactivation.
            if (self.failed or sequence < self.next or sequence in self.pending
                    or sequence > self.next + (3 if release else 2)
                    or len(self.pending) >= (4 if release else 3)):
                raise HTTPException(409, 'Invalid ordered input window')
            self.pending.add(sequence)
            try:
                remaining = expiry - time.time()
                if remaining <= 0:
                    raise TimeoutError()
                await asyncio.wait_for(self.condition.wait_for(
                    lambda: self.failed or sequence == self.next), remaining)
                if self.failed or expiry <= time.time():
                    raise HTTPException(409, 'Ordered input stream stopped')
                result = await operation()
                self.next += 1
                self.condition.notify_all()
                return result
            except BaseException:
                self.failed = True
                self.condition.notify_all()
                raise
            finally:
                self.pending.discard(sequence)


@dataclass
class WatchGrant:
    device_id: str
    connection: Any
    epoch: str
    expires_at: float
    credential_hash: str | None = None
    preset_ids: tuple[str, ...] = ()
    seen: list[str] = field(default_factory=list)
    release_task: asyncio.Task | None = None
    dragging: bool = False
    order: WatchInputOrder | None = None
    retired_streams: list[str] = field(default_factory=list)
    last_input_at: float | None = None

    async def execute(self, body: dict, operation):
        metadata = body.get('order')
        kind = body['message']['type']
        if metadata is None:
            if self.order is not None and kind in INPUT | {'heartbeat'}:
                raise HTTPException(409, 'Ordered input metadata required')
            return await operation()
        if not isinstance(metadata, dict):
            raise HTTPException(400, 'Invalid input order')
        stream, sequence = metadata.get('stream'), metadata.get('sequence')
        if (not isinstance(stream, str) or not 1 <= len(stream) <= 80
                or isinstance(sequence, bool) or not isinstance(sequence, int)
                or not 0 <= sequence <= 2**53 - 1):
            raise HTTPException(400, 'Invalid input order')
        if sequence == 0:
            if kind != 'heartbeat' or stream in self.retired_streams or (self.order and self.order.stream == stream):
                raise HTTPException(409, 'Cannot restart an input stream')
            if len(self.retired_streams) >= 32:
                raise HTTPException(409, 'Reconnect phone to renew input streams')
            if self.order:
                old = self.order
                await old.close()
                # Concurrent activations cannot replace an already changed stream.
                if self.order is not old:
                    raise HTTPException(409, 'Input stream changed')
                self.retired_streams.append(old.stream)
            self.order = WatchInputOrder(stream)
            return await operation()
        if self.order is None or self.order.stream != stream:
            raise HTTPException(409, 'Inactive input stream')
        try:
            return await self.order.run(sequence, body['expires_at'], operation, release=kind == 'pointer_up')
        except TimeoutError:
            raise HTTPException(408, 'Ordered input expired') from None

    def validate(self, body: dict, connection: Any) -> dict:
        if self.expires_at < time.time() or (self.credential_hash is None and (connection is None or connection is not self.connection)):
            raise HTTPException(401, 'Phone connection expired')
        identifier, expiry = body.get('id'), body.get('expires_at')
        if body.get('epoch') != self.epoch or not isinstance(identifier, str) or not 1 <= len(identifier) <= 80:
            raise HTTPException(400, 'Invalid input identity')
        if isinstance(expiry, bool) or not isinstance(expiry, (int, float)) or not math.isfinite(expiry) or not 0 <= expiry - time.time() <= 5:
            raise HTTPException(408, 'Input expired')
        message = body.get('message')
        allowed = ALLOWED | ({'action'} if self.credential_hash else set())
        if not isinstance(message, dict) or not isinstance(message.get('type'), str) or message['type'] not in allowed:
            raise HTTPException(403, 'Watch capability is pointer-only')
        if message['type'] == 'action' and message.get('preset_id') not in self.preset_ids:
            raise HTTPException(403, 'Shortcut not assigned to Watch')
        if message['type'] in {'pointer_down', 'pointer_up'} and message.get('button') != 'left':
            raise HTTPException(403, 'Watch dragging uses only the left button')
        if identifier in self.seen:
            raise HTTPException(409, 'Input is never replayed')
        self.seen.append(identifier)
        self.seen[:] = self.seen[-256:]
        return message

    def renew_drag(self, kind: str, backend: Any) -> None:
        if kind == 'pointer_down':
            self.dragging = True
        if kind == 'pointer_up':
            self.dragging = False
        if self.release_task:
            self.release_task.cancel()
            self.release_task = None
        if self.dragging:
            async def release() -> None:
                await asyncio.sleep(2)
                self.dragging = False
                backend.button_up('left')
            self.release_task = asyncio.create_task(release())


class WatchGrants:
    def __init__(self) -> None:
        self.values: dict[str, WatchGrant] = {}

    def revoke_connection(self, connection: Any) -> None:
        for key, grant in list(self.values.items()):
            if grant.credential_hash is None and grant.connection is connection:
                if grant.release_task:
                    grant.release_task.cancel()
                self.values.pop(key)

    def issue(self, device_id: str, connection: Any, epoch: str, *, credential_hash: str | None = None,
              preset_ids: tuple[str, ...] = ()) -> tuple[str, WatchGrant]:
        # At most 32 capabilities; old grants expire and are tied to a connection lease.
        for key in list(self.values):
            if self.values[key].expires_at < time.time():
                self.values.pop(key)
        if len(self.values) >= 32:
            raise HTTPException(429, 'Too many Watch sessions')
        if connection is None and credential_hash is None:
            raise HTTPException(409, "Phone connection unavailable")
        token = secrets.token_urlsafe(40)
        grant = WatchGrant(device_id, connection, epoch, time.time() + 900,
                           credential_hash=credential_hash, preset_ids=preset_ids)
        self.values[token] = grant
        return token, grant


class WatchReplyCollector:
    def __init__(self) -> None:
        self.messages: list[dict] = []
        self.closed = False

    async def send_json(self, message: dict) -> None:
        self.messages.append(message)

    async def close(self, code: int = 1000, reason: str | None = None) -> None:
        self.closed = True
