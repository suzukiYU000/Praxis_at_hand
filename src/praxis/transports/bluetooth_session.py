from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass
from typing import Any

from ..protocol import (
    PROTOCOL_MAJOR,
    PROTOCOL_MINOR,
    Frame,
    FrameDecoder,
    FrameKind,
    JsonMessageConnection,
    ProtocolViolation,
    decode_control_message,
    encode_control_message,
    encode_frame,
)
from ..security import PairToken
from .bluetooth import IncomingRfcommConnection
from .secure_channel import HostTlsIdentity, MemoryBioTlsStream, SecureChannelError


class BluetoothAuthenticationError(RuntimeError):
    """Raised when a TLS-protected Bluetooth client cannot be authenticated."""


@dataclass(frozen=True, slots=True)
class BluetoothHello:
    tls_version: str
    client_platform: str
    client_version: str
    client_name: str


class BluetoothJsonConnection(JsonMessageConnection):
    """Framed JSON messages over an authenticated TLS/RFCOMM byte stream."""

    def __init__(self, stream: MemoryBioTlsStream) -> None:
        self.stream = stream
        self.decoder = FrameDecoder()
        self.pending: deque[Frame] = deque()
        self._send_lock = asyncio.Lock()
        self._closed = False

    @property
    def tls_version(self) -> str:
        return self.stream.version or ""

    async def receive_json(self) -> dict[str, Any]:
        return decode_control_message(await self.receive_frame())

    async def receive_frame(self) -> Frame:
        while not self.pending:
            try:
                data = await self.stream.read()
            except SecureChannelError as exc:
                raise EOFError("Bluetooth peer closed the TLS stream") from exc
            if not data:
                raise EOFError("Bluetooth peer closed the TLS stream")
            self.pending.extend(self.decoder.feed(data))
        return self.pending.popleft()

    async def send_json(self, message: dict[str, Any]) -> None:
        wire = encode_control_message(message)
        await self._send_wire(wire)

    async def send_blob(self, payload: bytes) -> None:
        await self._send_wire(encode_frame(FrameKind.BLOB_CHUNK, payload))

    async def _send_wire(self, wire: bytes) -> None:
        async with self._send_lock:
            if self._closed:
                raise ConnectionError("Bluetooth connection is closed")
            try:
                await self.stream.write(wire)
            except SecureChannelError as exc:
                raise EOFError("Bluetooth peer closed the TLS stream") from exc

    async def close(self, code: int = 1000, reason: str | None = None) -> None:
        del code, reason
        if self._closed:
            return
        self._closed = True
        await self.stream.close()


def build_bluetooth_pairing_payload(
    *,
    host_id: str,
    host_name: str,
    service_uuid: str,
    adapter_address: str,
    identity: HostTlsIdentity,
    token: PairToken,
) -> dict[str, Any]:
    return {
        "kind": "praxis-pair",
        "version": 1,
        "transport": "rfcomm",
        "host_id": host_id,
        "host_name": host_name,
        "service_uuid": service_uuid,
        "address_hint": adapter_address,
        "server_key_sha256": identity.spki_sha256,
        "pair_token": token.value,
        "expires_at": token.expires_at.isoformat().replace("+00:00", "Z"),
    }


def bounded_text(value: object, *, field: str, maximum: int) -> str:
    if not isinstance(value, str) or not value or len(value) > maximum:
        raise ProtocolViolation(f"{field} must be a bounded non-empty string")
    return value


async def send_bluetooth_error(
    connection: JsonMessageConnection,
    code: str,
    message: str,
) -> None:
    await connection.send_json(
        {
            "type": "error",
            "code": code,
            "message": message,
        }
    )


async def accept_bluetooth_connection(
    connection: IncomingRfcommConnection,
    *,
    identity: HostTlsIdentity,
    host_id: str,
) -> tuple[BluetoothJsonConnection, BluetoothHello]:
    """Negotiate pinned TLS and the versioned, credential-free hello."""

    stream = MemoryBioTlsStream(connection.socket, identity.create_server_context())
    secure = BluetoothJsonConnection(stream)
    try:
        await stream.handshake()
        if stream.version != "TLSv1.3":
            raise BluetoothAuthenticationError("TLS 1.3以外の接続は受け付けません。")
        hello = await secure.receive_json()
        if hello.get("type") != "hello":
            raise ProtocolViolation("first Bluetooth message must be hello")
        protocol = hello.get("protocol")
        if not isinstance(protocol, dict) or protocol.get("major") != PROTOCOL_MAJOR:
            await send_bluetooth_error(
                secure,
                "protocol_version",
                "対応していないプロトコルです。アプリを更新してください。",
            )
            raise BluetoothAuthenticationError("Bluetooth protocol major version mismatch")
        client = hello.get("client")
        if not isinstance(client, dict):
            raise ProtocolViolation("hello.client must be an object")
        result = BluetoothHello(
            tls_version=stream.version,
            client_platform=bounded_text(
                client.get("platform"), field="client.platform", maximum=40
            ),
            client_version=bounded_text(
                client.get("version"), field="client.version", maximum=80
            ),
            client_name=bounded_text(client.get("name"), field="client.name", maximum=80),
        )
        await secure.send_json(
            {
                "type": "hello_ack",
                "protocol": {"major": PROTOCOL_MAJOR, "minor": PROTOCOL_MINOR},
                "host_id": host_id,
                "tls_version": stream.version,
            }
        )
        return secure, result
    except Exception:
        await secure.close()
        raise
