from __future__ import annotations

import json
import math
import struct
from dataclasses import dataclass
from enum import IntEnum
from typing import Any, Protocol, runtime_checkable

PROTOCOL_MAJOR = 1
PROTOCOL_MINOR = 1
MAX_FRAME_BYTES = 64 * 1024
MAX_MESSAGE_TYPE_LENGTH = 128
MAX_REQUEST_ID_LENGTH = 120
MAX_SEQUENCE = (1 << 53) - 1
_LENGTH_STRUCT = struct.Struct(">I")


class ProtocolViolation(ValueError):
    """Raised when a peer sends data outside the Praxis wire contract."""


class FrameKind(IntEnum):
    CONTROL_JSON = 1
    BLOB_CHUNK = 2


@dataclass(frozen=True, slots=True)
class Frame:
    kind: FrameKind
    payload: bytes


@runtime_checkable
class JsonMessageConnection(Protocol):
    """Small connection surface shared by WebSocket and future transports."""

    async def send_json(self, message: dict[str, Any]) -> None: ...

    async def close(self, code: int = 1000, reason: str | None = None) -> None: ...


def encode_frame(kind: FrameKind, payload: bytes | bytearray | memoryview) -> bytes:
    try:
        frame_kind = FrameKind(kind)
    except ValueError as exc:
        raise ProtocolViolation(f"unknown frame kind: {kind!r}") from exc
    payload_bytes = bytes(payload)
    length = 1 + len(payload_bytes)
    if length > MAX_FRAME_BYTES:
        raise ProtocolViolation(
            f"frame length {length} exceeds the {MAX_FRAME_BYTES} byte limit"
        )
    return _LENGTH_STRUCT.pack(length) + bytes((frame_kind,)) + payload_bytes


def validate_control_message(message: object) -> dict[str, Any]:
    if not isinstance(message, dict):
        raise ProtocolViolation("control message must be a JSON object")
    message_type = message.get("type")
    if (
        not isinstance(message_type, str)
        or not message_type
        or len(message_type) > MAX_MESSAGE_TYPE_LENGTH
    ):
        raise ProtocolViolation("control message requires a bounded non-empty type")
    request_id = message.get("request_id")
    if request_id is not None and (
        not isinstance(request_id, str) or len(request_id) > MAX_REQUEST_ID_LENGTH
    ):
        raise ProtocolViolation("request_id must be a string of at most 120 characters")
    sequence = message.get("seq")
    if sequence is not None and (
        not isinstance(sequence, int)
        or isinstance(sequence, bool)
        or not 0 <= sequence <= MAX_SEQUENCE
    ):
        raise ProtocolViolation(f"seq must be an integer between 0 and {MAX_SEQUENCE}")
    return message


def encode_control_message(message: dict[str, Any]) -> bytes:
    validated = validate_control_message(message)
    try:
        payload = json.dumps(
            validated,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ProtocolViolation(f"control message is not valid JSON: {exc}") from exc
    return encode_frame(FrameKind.CONTROL_JSON, payload)


def _reject_non_finite_json(value: str) -> None:
    raise ProtocolViolation(f"non-finite JSON number is not allowed: {value}")


def _parse_finite_float(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        _reject_non_finite_json(value)
    return number


def _parse_finite_int(value: str) -> int:
    number = int(value)
    try:
        finite = math.isfinite(float(number))
    except OverflowError:
        finite = False
    if not finite:
        _reject_non_finite_json(value)
    return number


def decode_control_message(frame: Frame) -> dict[str, Any]:
    if frame.kind is not FrameKind.CONTROL_JSON:
        raise ProtocolViolation("frame is not a control message")
    try:
        message = json.loads(
            frame.payload.decode("utf-8"),
            parse_constant=_reject_non_finite_json,
            parse_float=_parse_finite_float,
            parse_int=_parse_finite_int,
        )
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProtocolViolation("control payload is not valid UTF-8 JSON") from exc
    return validate_control_message(message)


class FrameDecoder:
    """Incrementally split an RFCOMM/TLS byte stream into bounded frames."""

    def __init__(self, *, max_frame_bytes: int = MAX_FRAME_BYTES) -> None:
        if not 1 <= max_frame_bytes <= MAX_FRAME_BYTES:
            raise ValueError(f"max_frame_bytes must be between 1 and {MAX_FRAME_BYTES}")
        self.max_frame_bytes = max_frame_bytes
        self._buffer = bytearray()

    @property
    def buffered_bytes(self) -> int:
        return len(self._buffer)

    def reset(self) -> None:
        self._buffer.clear()

    def feed(self, data: bytes | bytearray | memoryview) -> list[Frame]:
        if data:
            self._buffer.extend(data)
        frames: list[Frame] = []
        while len(self._buffer) >= _LENGTH_STRUCT.size:
            length = _LENGTH_STRUCT.unpack_from(self._buffer)[0]
            if length < 1:
                self.reset()
                raise ProtocolViolation("frame length must include a kind byte")
            if length > self.max_frame_bytes:
                self.reset()
                raise ProtocolViolation(
                    f"frame length {length} exceeds the {self.max_frame_bytes} byte limit"
                )
            total = _LENGTH_STRUCT.size + length
            if len(self._buffer) < total:
                break
            raw_kind = self._buffer[_LENGTH_STRUCT.size]
            payload = bytes(self._buffer[_LENGTH_STRUCT.size + 1 : total])
            del self._buffer[:total]
            try:
                kind = FrameKind(raw_kind)
            except ValueError as exc:
                self.reset()
                raise ProtocolViolation(f"unknown frame kind: {raw_kind}") from exc
            frames.append(Frame(kind, payload))
        return frames
