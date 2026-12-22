from __future__ import annotations

import asyncio
import hashlib
import os
import re
import shutil
import struct
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, BinaryIO

from .protocol import MAX_FRAME_BYTES, ProtocolViolation
from .security import path_is_within

BLOB_CHUNK_BYTES = 16 * 1024
BLOB_HEADER = struct.Struct(">16sI")
MAX_LISTED_FILES = 200
DOWNLOAD_ACK_TIMEOUT_SECONDS = 10
DOWNLOAD_ACK_WINDOW_CHUNKS = 2
UPLOAD_ACK_WINDOW_CHUNKS = 2
MAX_ACK_WINDOW_CHUNKS = 8
SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._()\-\u3000-\u9fff]+")
SHA256_RE = re.compile(r"[0-9a-f]{64}")
TEMPORARY_UPLOAD_RE = re.compile(
    r"\.praxis-upload-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-"
    r"[0-9a-f]{4}-[0-9a-f]{12}\.part"
)


def safe_transfer_filename(filename: str) -> str:
    cleaned = SAFE_FILENAME_RE.sub("_", Path(filename).name).strip("._ ")
    return cleaned[:180] or f"upload_{uuid.uuid4().hex[:8]}"


def remove_stale_bluetooth_uploads(directory: Path) -> int:
    """Remove only Praxis upload temporaries before accepting new clients."""
    removed = 0
    for path in directory.iterdir():
        if TEMPORARY_UPLOAD_RE.fullmatch(path.name) is None:
            continue
        try:
            path.unlink(missing_ok=True)
        except OSError:
            continue
        removed += 1
    return removed


def encode_blob_chunk(transfer_id: str, sequence: int, data: bytes) -> bytes:
    if not 0 <= sequence <= 0xFFFF_FFFF:
        raise ProtocolViolation("blob sequence is outside the unsigned 32-bit range")
    if len(data) > BLOB_CHUNK_BYTES:
        raise ProtocolViolation("blob chunk exceeds the negotiated chunk size")
    try:
        transfer_bytes = uuid.UUID(transfer_id).bytes
    except ValueError as exc:
        raise ProtocolViolation("blob transfer id is not a UUID") from exc
    payload = BLOB_HEADER.pack(transfer_bytes, sequence) + data
    if len(payload) + 1 > MAX_FRAME_BYTES:
        raise ProtocolViolation("blob payload exceeds the frame limit")
    return payload


def decode_blob_chunk(payload: bytes) -> tuple[str, int, bytes]:
    if len(payload) < BLOB_HEADER.size:
        raise ProtocolViolation("blob payload is missing its transfer header")
    transfer_bytes, sequence = BLOB_HEADER.unpack_from(payload)
    data = payload[BLOB_HEADER.size :]
    if len(data) > BLOB_CHUNK_BYTES:
        raise ProtocolViolation("blob chunk exceeds the negotiated chunk size")
    return str(uuid.UUID(bytes=transfer_bytes)), sequence, data


class _IncomingUpload:
    def __init__(
        self,
        transfer_id: str,
        request_id: str,
        filename: str,
        expected_size: int,
        temporary_path: Path,
        output: BinaryIO,
        ack_window: int,
    ) -> None:
        self.transfer_id = transfer_id
        self.request_id = request_id
        self.filename = filename
        self.expected_size = expected_size
        self.temporary_path = temporary_path
        self.output = output
        self.ack_window = ack_window
        self.received = 0
        self.sequence = 0
        self.digest = hashlib.sha256()

    def close(self) -> None:
        if not self.output.closed:
            self.output.close()


class BluetoothFileTransferSession:
    def __init__(
        self,
        *,
        directory: Path,
        maximum_upload_bytes: int,
        send_json: Callable[[dict[str, Any]], Awaitable[None]],
        send_blob: Callable[[bytes], Awaitable[None]],
        allow_upload: Callable[[], bool],
        allow_download: Callable[[], bool],
        available_upload_bytes: Callable[[], int] | None = None,
    ) -> None:
        self.directory = directory
        self.maximum_upload_bytes = maximum_upload_bytes
        self.send_json = send_json
        self.send_blob = send_blob
        self.allow_upload = allow_upload
        self.allow_download = allow_download
        self.available_upload_bytes = available_upload_bytes or (
            lambda: shutil.disk_usage(self.directory).free
        )
        self.upload: _IncomingUpload | None = None
        self.download_tasks: dict[str, asyncio.Task[None]] = {}
        self.download_acknowledgements: dict[str, asyncio.Queue[int]] = {}

    async def handle_control(self, message: dict[str, Any]) -> bool:
        kind = message.get("type")
        if kind == "file_list":
            await self._list_files(message)
        elif kind == "file_upload_start":
            await self._start_upload(message)
        elif kind == "file_upload_finish":
            await self._finish_upload(message)
        elif kind == "file_download_start":
            await self._start_download(message)
        elif kind == "file_download_ack":
            self._ack_download(message)
        elif kind == "file_transfer_cancel":
            await self._cancel(message)
        else:
            return False
        return True

    async def handle_blob(self, payload: bytes) -> None:
        transfer_id, sequence, data = decode_blob_chunk(payload)
        upload = self.upload
        if upload is None or upload.transfer_id != transfer_id:
            raise ProtocolViolation("blob chunk does not belong to an active upload")
        if not self.allow_upload():
            await self._fail_upload("Upload permission revoked.")
            return
        if sequence != upload.sequence:
            raise ProtocolViolation("blob chunk sequence is not contiguous")
        if upload.received + len(data) > upload.expected_size:
            raise ProtocolViolation("blob upload exceeds its declared size")
        try:
            upload.output.write(data)
        except OSError:
            await self._fail_upload(
                "Check PC storage and folder permissions."
            )
            return
        upload.digest.update(data)
        upload.received += len(data)
        upload.sequence += 1
        if upload.ack_window and (
            upload.sequence % upload.ack_window == 0
            or upload.received == upload.expected_size
        ):
            await self.send_json(
                {
                    "type": "file_upload_ack",
                    "transfer_id": transfer_id,
                    "sequence": sequence,
                }
            )

    async def close(self) -> None:
        self._discard_upload()
        tasks = list(self.download_tasks.values())
        self.download_tasks.clear()
        self.download_acknowledgements.clear()
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _list_files(self, message: dict[str, Any]) -> None:
        request_id = self._request_id(message)
        if not self.allow_download():
            await self._error(request_id, "Download permission required.")
            return
        files: list[dict[str, Any]] = []
        for path in sorted(self.directory.iterdir(), key=lambda item: item.name.casefold()):
            if path.name.startswith(".") or path.is_symlink() or not path.is_file():
                continue
            stat = path.stat()
            files.append({"name": path.name, "size": stat.st_size, "modified": stat.st_mtime})
            if len(files) >= MAX_LISTED_FILES:
                break
        await self.send_json({"type": "file_list", "request_id": request_id, "files": files})

    async def _start_upload(self, message: dict[str, Any]) -> None:
        request_id = self._request_id(message)
        if not self.allow_upload():
            await self._error(request_id, "Upload permission required.")
            return
        if self.upload is not None:
            await self._error(request_id, "Already receiving a file.")
            return
        raw_name = message.get("name")
        size = message.get("size")
        requested_ack_window = message.get("ack_window", 0)
        if not isinstance(raw_name, str) or not raw_name or len(raw_name) > 512:
            await self._error(request_id, "Invalid file name.")
            return
        if (
            not isinstance(size, int)
            or isinstance(size, bool)
            or size < 0
            or size > self.maximum_upload_bytes
        ):
            await self._error(request_id, "File exceeds upload limit.")
            return
        if (
            not isinstance(requested_ack_window, int)
            or isinstance(requested_ack_window, bool)
            or requested_ack_window < 0
            or requested_ack_window > MAX_ACK_WINDOW_CHUNKS
        ):
            raise ProtocolViolation("file upload acknowledgement window is invalid")
        try:
            available_bytes = self.available_upload_bytes()
        except OSError:
            await self._error(request_id, "Could not check free space on PC.")
            return
        if available_bytes < size:
            await self._error(request_id, "PC storage full.")
            return
        ack_window = min(requested_ack_window, UPLOAD_ACK_WINDOW_CHUNKS)
        transfer_id = str(uuid.uuid4())
        temporary_path = self.directory / f".praxis-upload-{transfer_id}.part"
        try:
            output = temporary_path.open("xb")
        except OSError:
            await self._error(request_id, "Temporary folder unavailable.")
            return
        self.upload = _IncomingUpload(
            transfer_id,
            request_id,
            safe_transfer_filename(raw_name),
            size,
            temporary_path,
            output,
            ack_window,
        )
        await self.send_json(
            {
                "type": "file_upload_ready",
                "request_id": request_id,
                "transfer_id": transfer_id,
                "chunk_size": BLOB_CHUNK_BYTES,
                "ack_window": ack_window,
            }
        )

    async def _finish_upload(self, message: dict[str, Any]) -> None:
        request_id = self._request_id(message)
        upload = self.upload
        digest = message.get("sha256")
        transfer_id = message.get("transfer_id")
        if upload is None or transfer_id != upload.transfer_id:
            await self._error(request_id, "No active upload.")
            return
        if not isinstance(digest, str) or SHA256_RE.fullmatch(digest) is None:
            await self._fail_upload("Invalid SHA-256.")
            return
        if upload.received != upload.expected_size or upload.digest.hexdigest() != digest:
            await self._fail_upload("File size or SHA-256 mismatch.")
            return
        target: Path | None = None
        try:
            upload.output.flush()
            os.fsync(upload.output.fileno())
            upload.close()
            target = self._reserve_unique_path(upload.filename)
            os.replace(upload.temporary_path, target)
        except OSError:
            if target is not None:
                target.unlink(missing_ok=True)
            await self._fail_upload("Could not save the file.")
            return
        self.upload = None
        await self.send_json(
            {
                "type": "file_upload_complete",
                "request_id": request_id,
                "transfer_id": transfer_id,
                "name": target.name,
                "size": upload.received,
                "sha256": digest,
            }
        )

    async def _start_download(self, message: dict[str, Any]) -> None:
        request_id = self._request_id(message)
        if not self.allow_download():
            await self._error(request_id, "Download permission required.")
            return
        filename = message.get("name")
        if not isinstance(filename, str) or safe_transfer_filename(filename) != filename:
            await self._error(request_id, "Invalid file name.")
            return
        path = self.directory / filename
        if path.is_symlink() or not path_is_within(path, self.directory) or not path.is_file():
            await self._error(request_id, "File not found.")
            return
        if self.download_tasks:
            await self._error(request_id, "Already sending a file.")
            return
        transfer_id = str(uuid.uuid4())
        self.download_acknowledgements[transfer_id] = asyncio.Queue(
            maxsize=DOWNLOAD_ACK_WINDOW_CHUNKS
        )
        await self.send_json(
            {
                "type": "file_download_ready",
                "request_id": request_id,
                "transfer_id": transfer_id,
                "name": path.name,
                "size": path.stat().st_size,
                "chunk_size": BLOB_CHUNK_BYTES,
                "ack_window": DOWNLOAD_ACK_WINDOW_CHUNKS,
            }
        )
        task = asyncio.create_task(
            self._send_download(request_id, transfer_id, path),
            name=f"bluetooth-download-{transfer_id}",
        )
        self.download_tasks[transfer_id] = task

    async def _send_download(self, request_id: str, transfer_id: str, path: Path) -> None:
        digest = hashlib.sha256()
        size = 0
        sequence = 0
        try:
            acknowledged = -1
            with path.open("rb") as source:
                while True:
                    if not self.allow_download():
                        raise PermissionError("Download permission revoked.")
                    block = await asyncio.to_thread(
                        source.read,
                        BLOB_CHUNK_BYTES * DOWNLOAD_ACK_WINDOW_CHUNKS,
                    )
                    if not block:
                        break
                    digest.update(block)
                    size += len(block)
                    for offset in range(0, len(block), BLOB_CHUNK_BYTES):
                        data = block[offset : offset + BLOB_CHUNK_BYTES]
                        await self.send_blob(encode_blob_chunk(transfer_id, sequence, data))
                        sequence += 1
                    expected = sequence - 1
                    while acknowledged < expected:
                        acknowledgement = await asyncio.wait_for(
                            self.download_acknowledgements[transfer_id].get(),
                            timeout=DOWNLOAD_ACK_TIMEOUT_SECONDS,
                        )
                        if acknowledgement <= acknowledged or acknowledgement > expected:
                            raise ProtocolViolation(
                                "file download acknowledgement is out of order"
                            )
                        acknowledged = acknowledgement
            await self.send_json(
                {
                    "type": "file_download_complete",
                    "request_id": request_id,
                    "transfer_id": transfer_id,
                    "size": size,
                    "sha256": digest.hexdigest(),
                }
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await self._error(request_id, f"Could not send file: {exc}")
        finally:
            self.download_tasks.pop(transfer_id, None)
            self.download_acknowledgements.pop(transfer_id, None)

    def _ack_download(self, message: dict[str, Any]) -> None:
        transfer_id = message.get("transfer_id")
        sequence = message.get("sequence")
        acknowledgements = self.download_acknowledgements.get(str(transfer_id))
        if acknowledgements is None:
            return
        if not isinstance(sequence, int) or isinstance(sequence, bool) or sequence < 0:
            raise ProtocolViolation("file download acknowledgement sequence is invalid")
        try:
            acknowledgements.put_nowait(sequence)
        except asyncio.QueueFull as exc:
            raise ProtocolViolation("duplicate file download acknowledgement") from exc

    async def _cancel(self, message: dict[str, Any]) -> None:
        request_id = self._request_id(message)
        transfer_id = message.get("transfer_id")
        if self.upload is not None and self.upload.transfer_id == transfer_id:
            self._discard_upload()
        task = self.download_tasks.pop(str(transfer_id), None)
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self.download_acknowledgements.pop(str(transfer_id), None)
        await self.send_json({"type": "file_transfer_cancelled", "request_id": request_id})

    async def _fail_upload(self, message: str) -> None:
        request_id = self.upload.request_id if self.upload else None
        self._discard_upload()
        await self._error(request_id, message)

    def _discard_upload(self) -> None:
        upload = self.upload
        self.upload = None
        if upload is None:
            return
        upload.close()
        upload.temporary_path.unlink(missing_ok=True)

    def _reserve_unique_path(self, filename: str) -> Path:
        stem = Path(filename).stem
        suffix = Path(filename).suffix
        for index in range(10_000):
            candidate_name = filename if index == 0 else f"{stem}_{index}{suffix}"
            candidate = self.directory / candidate_name
            try:
                candidate.touch(exist_ok=False)
            except FileExistsError:
                continue
            return candidate
        raise RuntimeError("Could not create a unique file name.")

    @staticmethod
    def _request_id(message: dict[str, Any]) -> str:
        request_id = message.get("request_id")
        if not isinstance(request_id, str) or not request_id:
            raise ProtocolViolation("file transfer message requires request_id")
        return request_id

    async def _error(self, request_id: str | None, message: str) -> None:
        await self.send_json(
            {"type": "error", "request_id": request_id, "code": "file_transfer", "message": message}
        )
