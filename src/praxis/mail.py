"""Recipient-scoped, short-lived transfers for the HTTPS phone setup service."""

from __future__ import annotations

import asyncio
import os
import re
import secrets
import subprocess
import threading
import time
import unicodedata
import webbrowser
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, unquote

from fastapi import HTTPException
from platformdirs import user_downloads_path
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.requests import ClientDisconnect, Request
from starlette.responses import JSONResponse, PlainTextResponse, Response

from .platform_paths import PathOpenUnavailableError, open_path
from .security import hash_secret, verify_secret

PC = "pc"
MAX_FILE = 25 * 1024**2
MAX_TEXT = 64 * 1024
MAX_PENDING = 64 * 1024**2
TTL = 600
PRESENCE = 15
GUEST_IDLE = 600
GUEST_LIFE = 3600
IPHONE_TICKET_LIFE = 180


class ShortcutForm(MultiPartParser):
    # A shared photo stays in memory until a recipient approves it.
    spool_max_size = MAX_FILE + MAX_TEXT + 1


async def shortcut_file(request: Request, size: int, *, chunked: bool):
    async def chunks():
        total = 0
        async for chunk in request.stream():
            total += len(chunk)
            if total > size:
                raise HTTPException(413, "Too large.")
            yield chunk
        if not chunked and total != size:
            raise HTTPException(400, "Incomplete upload.")

    if request.headers.get("content-type", "").split(";")[0] != "multipart/form-data":
        raise HTTPException(415, "Set Request Body to Form.")
    try:
        form = await ShortcutForm(
            request.headers, chunks(), max_fields=2, max_files=1, max_part_size=MAX_TEXT
        ).parse()
    except (MultiPartException, ValueError, UnicodeError):
        raise HTTPException(400, "Choose one file or message and a recipient.") from None
    try:
        label, item = form.get("to"), form.get("file")
        if len(form.multi_items()) != 2 or not isinstance(label, str) or not label.strip():
            raise HTTPException(400, "Choose a recipient.")
        if isinstance(item, UploadFile):
            if not item.size or item.size > MAX_FILE:
                raise HTTPException(413, "Choose one nonempty file up to 25 MiB.")
            return label, filename(quote(item.filename or "Photo.jpg")), False, await item.read()
        if isinstance(item, str) and len(item.encode()) <= MAX_TEXT:
            return (
                label,
                datetime.now().strftime("PraxisMail-%Y%m%d-%H%M%S.txt"),
                True,
                item.encode(),
            )
        raise HTTPException(400, "Add a Form field named file.")
    finally:
        await form.close()


def _clean(value: str) -> str:
    return "".join(
        c
        for c in unicodedata.normalize("NFC", value)
        if not unicodedata.category(c).startswith("C")
    )


def filename(header: str) -> str:
    try:
        name = _clean(unquote(header, errors="strict"))
        if len(name.encode()) > 180:
            raise HTTPException(400, "Shorten the file name.")
    except UnicodeError:
        raise HTTPException(400, "Invalid file name.") from None
    name = re.sub(r'[<>:"/\\|?*]', "_", name).strip(". ")
    if not name:
        raise HTTPException(400, "Choose a file with a name.")
    # Device names and folder metadata are special even with an extension on Windows.
    if re.fullmatch(
        r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³]", name.split(".")[0].rstrip(), re.I
    ) or name.lower() in {"desktop.ini", "autorun.inf"}:
        name = "_" + name
    return name


def mail_directory() -> Path:
    directory = user_downloads_path() / "PraxisMail"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if directory.is_symlink() or getattr(directory, "is_junction", lambda: False)():
        raise OSError("Unsafe destination")
    return directory


def show_directory(directory: Path) -> bool:
    try:
        open_path(directory)
    except (OSError, PathOpenUnavailableError):
        return False
    return True


def open_mail_folder() -> dict:
    """Open only the fixed local destination, without accepting any deliveries."""
    directory = mail_directory()
    return {"path": str(directory), "opened": show_directory(directory)}


def save_to_downloads(name: str, data: bytes) -> dict:
    directory = mail_directory()
    for index in range(1000):
        target = directory / name
        if index:
            target = target.with_name(f"{target.stem} ({index}){target.suffix}")
        try:
            stream = target.open("xb")
        except FileExistsError:
            continue
        try:
            with stream:
                stream.write(data)
        except OSError:
            target.unlink(missing_ok=True)
            raise
        return {"path": str(target), "opened": show_directory(directory)}
    raise OSError("No free name")


def notify_pc(url: str) -> None:
    """No private text, file name or remote URL in OS notifications."""
    message = "New delivery. Choose Save & show in PraxisMail to save it."
    try:
        if os.name == "nt":
            import ctypes

            prompt = "New delivery. Open the PraxisMail folder and review the delivery?"
            if ctypes.windll.user32.MessageBoxW(None, prompt, "PraxisMail", 0x40024) != 6:
                return
        else:
            result = subprocess.run(
                [
                    "notify-send",
                    "-a",
                    "PraxisMail",
                    "-A",
                    "default=Open folder",
                    "-A",
                    "folder=Open folder",
                    "PraxisMail",
                    message,
                ],
                capture_output=True,
                timeout=TTL,
                check=False,
            )
            if result.returncode or result.stdout.strip() not in (b"default", b"folder"):
                return
        try:
            webbrowser.open(url)
        except (OSError, webbrowser.Error):
            pass
        open_mail_folder()
    except (OSError, subprocess.TimeoutExpired):
        pass  # The local inbox also announces and retains the delivery.


@dataclass
class Member:
    id: str
    label: str
    seen: float
    device: str = ""
    expires: float = 0
    recent: deque[float] = field(default_factory=lambda: deque(maxlen=6))


@dataclass
class Delivery:
    sender: str
    label: str
    recipient: str
    name: str
    content: bytes
    text: bool
    expires: float
    saving: bool = False


class PraxisMail:
    """One socket owner, plus isolated mail-only guests. All state lives on one event loop."""

    def __init__(self, runtime, local_url: str):
        self.runtime = runtime
        self.local_url = local_url
        self.inbox: dict[str, Delivery] = {}
        self.members: dict[str, Member] = {}
        self.guests: dict[str, str] = {}
        self.receipts: dict[str, dict] = {}
        self.iphone_ticket = ""
        self.iphone_until = 0.0
        # An issued key is not evidence that the shortcut saved or used it.
        # Keep only the last step, never request data, in this process.
        self.iphone_status = "waiting"
        # This sender never appears in the recipient list or guest sessions.
        self.iphone_sender = Member("iphone-shortcut", "iPhone · Shortcut", 0)
        self.invite = ""
        self.until = 0.0
        self.attempts = 0
        self.reserved = 0
        self.uploads: set[str] = set()
        self.closed = False
        self.notifier: threading.Thread | None = None

    def close(self):
        self.closed = True
        self.iphone_ticket = ""
        self.members.clear()
        self.guests.clear()
        self.receipts.clear()
        self.inbox.clear()
        self.invite = ""

    def finish(self, key: str, result: str):
        item = self.inbox.pop(key, None)
        if item and self.receipts.get(item.sender, {}).get("id") == key:
            self.receipts[item.sender] = {"id": key, "status": result}

    def remove(self, member_id: str):
        self.members.pop(member_id, None)
        self.receipts.pop(member_id, None)
        for key, item in list(self.inbox.items()):
            if member_id in (item.sender, item.recipient) and not item.saving:
                self.finish(key, "expired")

    def prune(self):
        now = time.monotonic()
        if now >= self.iphone_until:
            self.iphone_ticket = ""
        if now >= self.until:
            self.invite = ""
        for key, item in list(self.inbox.items()):
            if not item.saving and now >= item.expires:
                self.finish(key, "expired")
        for token, member_id in list(self.guests.items()):
            peer = self.members[member_id]
            if now >= peer.expires or now - peer.seen >= GUEST_IDLE:
                self.remove(self.guests.pop(token))
        for peer in list(self.members.values()):
            if peer.device and now - peer.seen >= TTL:
                self.remove(peer.id)

    def register(self, label: str, device: str = "") -> Member:
        key = secrets.token_hex(12)
        while any(other.startswith(key[:4]) for other in self.members):
            key = secrets.token_hex(12)
        now = time.monotonic()
        peer = Member(key, f"{label} · {key[:4].upper()}", now, device, now + GUEST_LIFE)
        self.members[key] = peer
        return peer

    def join(self, code: str, label: str):
        if not self.invite:
            raise HTTPException(410, "Ask the PC for a new mail code.")
        if not re.fullmatch("[0-9]{8}", code) or not secrets.compare_digest(code, self.invite):
            self.attempts -= 1
            if self.attempts <= 0:
                self.invite = ""
            raise HTTPException(401, "Check the mail code on the PC.")
        if len(self.guests) >= 8:
            raise HTTPException(409, "The PC already has eight guests.")
        self.invite = ""
        token = secrets.token_urlsafe(32)
        peer = self.register(label)
        self.guests[token] = peer.id
        return {"token": token}

    def authenticate(self, request: Request) -> Member:
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        if self.closed or not token or scheme.lower() != "bearer":
            raise HTTPException(401, "Join PraxisMail again.")
        if token in self.guests:
            return self.members[self.guests[token]]
        session = self.runtime.sessions.get(token)
        if not session:
            raise HTTPException(401, "Join PraxisMail again.")
        device = self.runtime.store.config.find_device(session.device_id)
        if not device or not device.enabled or self.runtime.active_device_id != device.id:
            raise HTTPException(403, "Connect to this PC first.")
        for peer in self.members.values():
            if peer.device == device.id:
                return peer
        return self.register(_clean(device.name).strip()[:32] or "Phone", device.id)

    def recipients(self, sender: str):
        result = [{"id": PC, "label": self.runtime.store.config.server.display_name + " · PC"}]
        for peer in self.members.values():
            if peer.id == sender or time.monotonic() - peer.seen >= PRESENCE:
                continue
            if peer.device and peer.device != self.runtime.active_device_id:
                continue
            result.append({"id": peer.id, "label": peer.label})
        return result

    def snapshot(self, recipient: str):
        items = [
            {
                "id": key,
                "from": d.label,
                "name": d.name,
                "size": len(d.content),
                "preview": d.content[:900].decode("utf8", "ignore") if d.text else None,
                "truncated": d.text and len(d.content) > 900,
                "saving": d.saving,
            }
            for key, d in self.inbox.items()
            if d.recipient == recipient
        ]
        if recipient == PC:
            return {
                "items": items,
                "guests": len(self.guests),
                "inviting": bool(self.invite),
                "iphonePending": bool(self.iphone_ticket),
                "iphoneLinked": bool(self.runtime.store.config.mail_iphone_hash),
                "iphoneStatus": self.iphone_status,
            }
        return {
            "items": items,
            "me": self.members[recipient].label,
            "recipients": self.recipients(recipient),
            "receipt": self.receipts.get(recipient),
            "maxFile": MAX_FILE,
            "maxText": MAX_TEXT,
        }

    def set_iphone_key(self, key: str):
        self.iphone_ticket = ""
        self.iphone_status = "waiting"
        self.runtime.store.mutate(
            lambda config: setattr(config, "mail_iphone_hash", hash_secret(key) if key else None)
        )

    def redeem_iphone_ticket(self, request: Request):
        self.prune()
        ticket = request.headers.get("x-praxis-install", "")
        if (
            self.closed or not self.iphone_ticket or not ticket.isascii()
            or not secrets.compare_digest(self.iphone_ticket, ticket)
        ):
            raise HTTPException(410, "Scan a new QR on your PC.")
        # No await between validation and consumption. Never embed this key in a URL.
        key = secrets.token_urlsafe(32)
        self.set_iphone_key(key)
        return {"key": key}

    def shortcut_owner(self, request: Request) -> Member:
        # Apple Shortcuts has a separate send-only key. It is never a session token.
        secret = request.headers.get("x-praxis-key", "")
        if not self.closed and 32 <= len(secret) <= 96:
            digest = self.runtime.store.config.mail_iphone_hash
            if digest and verify_secret(secret, digest):
                return self.iphone_sender
            for device in self.runtime.store.config.devices:
                if (
                    device.enabled
                    and device.mail_share_hash
                    and verify_secret(secret, device.mail_share_hash)
                ):
                    peer = next((p for p in self.members.values() if p.device == device.id), None)
                    if peer:
                        return peer
                    peer = self.register(_clean(device.name).strip()[:32] or "iPhone", device.id)
                    peer.seen = time.monotonic() - PRESENCE - 1
                    return peer
        raise HTTPException(401, "Check your PraxisMail shortcut key.")

    def shortcut_targets(self, peer: Member):
        return {
            r["label"].replace("\n", " ").replace("\r", " "): r["id"]
            for r in self.recipients(peer.id)
        }

    async def shortcut(self, request: Request):
        self.prune()
        path = request.url.path
        listing = request.method == "GET" and path in (
            "/api/mail/ios/recipients", "/api/mail/ios/contacts"
        )
        if not listing and not (request.method == "POST" and path == "/api/mail/ios/send"):
            raise HTTPException(404, "Unsupported shortcut action.")
        try:
            peer = self.shortcut_owner(request)
        except HTTPException:
            self.iphone_status = "rejected" if request.headers.get("x-praxis-key") else "missing"
            raise
        if listing:
            if peer is self.iphone_sender:
                self.iphone_status = "verified"
            targets = list(self.shortcut_targets(peer))
            if path == "/api/mail/ios/contacts":
                # A display name or newline convention must never decide authentication.
                return JSONResponse({"recipients": targets})
            return PlainTextResponse("\n".join(targets))
        try:
            await self.send(request, peer, shortcut=True)
        except HTTPException:
            if peer is self.iphone_sender and self.iphone_status != "waiting":
                self.iphone_status = "failed"
            raise
        if peer is self.iphone_sender:
            self.iphone_status = "sent"
        return PlainTextResponse("Sent. Waiting for the recipient to save.")

    async def send(self, request: Request, peer: Member, *, shortcut=False):
        target = request.headers.get("x-praxis-to", "")
        if not shortcut and target not in {v["id"] for v in self.recipients(peer.id)}:
            raise HTTPException(409, "Recipient unavailable. Choose again.")
        is_text = request.headers.get("content-type", "").split(";")[0] == "text/plain"
        if (
            not shortcut
            and not is_text
            and request.headers.get("content-type") != "application/octet-stream"
        ):
            raise HTTPException(415, "Choose text or one file.")
        if not shortcut:
            name = (
                datetime.now().strftime("PraxisMail-%Y%m%d-%H%M%S.txt")
                if is_text
                else filename(request.headers.get("x-praxis-name", ""))
            )
        length = request.headers.get("content-length", "")
        encoding = request.headers.get("transfer-encoding", "").lower()
        chunked = shortcut and not length and encoding == "chunked"
        limit = MAX_FILE + MAX_TEXT if shortcut else (MAX_TEXT if is_text else MAX_FILE)
        if not chunked and (encoding or not re.fullmatch("[0-9]{1,10}", length)):
            raise HTTPException(411, "File size required.")
        size = limit if chunked else int(length)
        if size > limit:
            raise HTTPException(413, "Text limit 64 KiB. File limit 25 MiB.")
        if len(peer.recent) == peer.recent.maxlen and time.monotonic() - peer.recent[0] < 10:
            raise HTTPException(429, "Wait a few seconds before sending again.")
        if (
            peer.id in self.uploads
            or len(self.inbox) + len(self.uploads) >= 16
            or size + self.reserved + sum(len(i.content) for i in self.inbox.values()) > MAX_PENDING
        ):
            raise HTTPException(429, "Inbox busy. Try again shortly.")
        self.reserved += size
        self.uploads.add(peer.id)
        try:
            body = bytearray()

            async def read():
                async for part in request.stream():
                    if len(body) + len(part) > size:
                        raise HTTPException(413, "Invalid size.")
                    body.extend(part)

            try:
                if shortcut:
                    label, name, is_text, body = await asyncio.wait_for(
                        shortcut_file(request, size, chunked=chunked), timeout=90
                    )
                    target = self.shortcut_targets(peer).get(label, "")
                else:
                    await asyncio.wait_for(read(), timeout=90)
            except (asyncio.TimeoutError, ClientDisconnect):
                raise HTTPException(408, "Transfer timed out.") from None
            if not shortcut and len(body) != size:
                raise HTTPException(400, "Incomplete transfer.")
            if is_text:
                try:
                    if not body.decode("utf8").strip():
                        raise HTTPException(400, "Enter a message.")
                except UnicodeError:
                    raise HTTPException(400, "Use UTF-8 text.") from None
            self.prune()
            authenticate = self.shortcut_owner if shortcut else self.authenticate
            if authenticate(request) is not peer or target not in {
                v["id"] for v in self.recipients(peer.id)
            }:
                raise HTTPException(409, "Connection changed. Try again.")
            key = secrets.token_hex(16)
            peer.recent.append(time.monotonic())
            self.inbox[key] = Delivery(
                peer.id, peer.label, target, name, bytes(body), is_text, time.monotonic() + TTL
            )
            if peer is not self.iphone_sender:
                self.receipts[peer.id] = {"id": key, "status": "waiting"}
            if (
                target == PC
                and not self.runtime.mock_input
                and not (self.notifier and self.notifier.is_alive())
            ):
                self.notifier = threading.Thread(
                    target=notify_pc, args=(self.local_url,), daemon=True
                )
                self.notifier.start()
            return {"id": key}
        finally:
            self.reserved -= size
            self.uploads.discard(peer.id)

    async def handle(self, request: Request, *, pc: bool):
        self.prune()
        route = request.url.path.removeprefix("/setup/mail/" if pc else "/api/mail/")
        if not pc and route == "iphone-install" and request.method == "POST":
            return self.redeem_iphone_ticket(request)
        if not pc and route == "join" and request.method == "POST":
            try:
                name = _clean(
                    unquote(request.headers.get("x-praxis-name", ""), errors="strict")
                ).strip()
            except UnicodeError:
                raise HTTPException(400, "Choose another name.") from None
            if not 1 <= len(name) <= 32:
                raise HTTPException(400, "Enter a name (1–32 characters).")
            return self.join(request.headers.get("x-praxis-code", ""), name)
        peer = None if pc else self.authenticate(request)
        recipient = peer.id if peer else PC
        if request.method == "GET" and route == "state":
            if peer:
                peer.seen = time.monotonic()
            return self.snapshot(recipient)
        if request.method != "POST":
            raise HTTPException(405, "Use POST.")
        if pc and route == "open-folder":
            try:
                return await asyncio.to_thread(open_mail_folder)
            except OSError:
                raise HTTPException(409, "Check your Downloads folder and permissions.") from None
        if pc and route == "iphone-qr":
            self.iphone_ticket = secrets.token_urlsafe(24)
            self.iphone_until = time.monotonic() + IPHONE_TICKET_LIFE
            return {"ticket": self.iphone_ticket}
        if pc and route == "iphone-cancel":
            self.iphone_ticket = ""
            return {}
        if pc and route == "iphone-revoke":
            self.set_iphone_key("")
            return {}
        if peer and peer.device and route in ("share-key", "revoke-key"):
            secret = secrets.token_urlsafe(32) if route == "share-key" else ""

            def change(config):
                device = config.find_device(peer.device)
                if not device or not device.enabled:
                    raise HTTPException(403, "Connect to the PC first.")
                device.mail_share_hash = hash_secret(secret) if secret else None

            self.runtime.store.mutate(change)
            return {"key": secret}
        if pc and route == "invite":
            self.invite = f"{secrets.randbelow(100_000_000):08d}"
            self.attempts = 5
            self.until = time.monotonic() + 180
            return {"code": self.invite}
        if pc and route == "end":
            self.invite = ""
            for member_id in self.guests.values():
                self.remove(member_id)
            self.guests.clear()
            return {}
        if peer and route == "leave" and not peer.device:
            self.remove(self.guests.pop(request.headers["authorization"][7:]))
            return {}
        if peer and route == "send":
            return await self.send(request, peer)
        action, _, key = route.partition("/")
        item = self.inbox.get(key)
        if (
            not item
            or item.recipient != recipient
            or item.saving
            or action not in ("save", "decline")
        ):
            raise HTTPException(404, "Delivery unavailable.")
        if action == "decline":
            self.finish(key, "declined")
            return {}
        if not pc:
            self.finish(key, "download")
            return Response(
                item.content,
                media_type="application/octet-stream",
                headers={"Content-Disposition": "attachment"},
            )
        item.saving = True
        try:
            result = await asyncio.to_thread(save_to_downloads, item.name, item.content)
        except OSError:
            item.saving = False
            raise HTTPException(
                500, "Could not save. Check your Downloads folder and try again."
            ) from None
        self.finish(key, "saved")
        return result
