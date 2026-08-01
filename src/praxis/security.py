from __future__ import annotations

import ctypes
import hashlib
import os
import re
import secrets
import threading
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def hash_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def verify_secret(secret: str, expected_hash: str) -> bool:
    return secrets.compare_digest(hash_secret(secret), expected_hash)


@dataclass(frozen=True)
class PairToken:
    value: str
    expires_at: datetime
    reserved: bool = False


class PairTokenManager:
    def __init__(self, previous_token_grace_seconds: int = 0) -> None:
        self._lock = threading.Lock()
        self._current: PairToken | None = None
        self._reserved: dict[str, PairToken] = {}
        self._previous_token_grace_seconds = max(0, previous_token_grace_seconds)

    def _cleanup_locked(self, now: datetime) -> None:
        if self._current and self._current.expires_at <= now:
            grace_expiry = self._current.expires_at + timedelta(
                seconds=self._previous_token_grace_seconds
            )
            if grace_expiry > now:
                existing = self._reserved.get(self._current.value)
                self._reserved[self._current.value] = PairToken(
                    value=self._current.value,
                    expires_at=max(
                        grace_expiry,
                        existing.expires_at if existing else grace_expiry,
                    ),
                    reserved=True,
                )
            self._current = None
        self._reserved = {
            value: token
            for value, token in self._reserved.items()
            if token.expires_at > now
        }

    def issue(self, ttl_seconds: int) -> PairToken:
        with self._lock:
            self._cleanup_locked(utc_now())
            self._current = PairToken(
                value=secrets.token_urlsafe(32),
                expires_at=utc_now() + timedelta(seconds=ttl_seconds),
            )
            return self._current

    def current(self) -> PairToken | None:
        with self._lock:
            self._cleanup_locked(utc_now())
            return self._current

    def verify(self, value: str) -> bool:
        """Check a QR password without consuming it.

        The browser page uses this to reject ordinary, password-free navigation.
        The password is consumed only by the pairing or resume API.
        """
        with self._lock:
            now = utc_now()
            self._cleanup_locked(now)
            current = self._current
            if current is not None and secrets.compare_digest(current.value, value):
                return True
            return any(
                secrets.compare_digest(token.value, value)
                for token in self._reserved.values()
            )

    def consume(self, value: str) -> bool:
        with self._lock:
            now = utc_now()
            self._cleanup_locked(now)
            current = self._current
            if current is not None and secrets.compare_digest(current.value, value):
                self._current = None
                self._reserved.pop(current.value, None)
                return True
            for token_value, token in list(self._reserved.items()):
                if secrets.compare_digest(token.value, value):
                    self._reserved.pop(token_value, None)
                    return True
            return False

    def reserve(self, value: str, grace_seconds: int) -> PairToken | None:
        """Reserve a scanned QR token once so camera-to-browser handoff can finish."""
        with self._lock:
            now = utc_now()
            self._cleanup_locked(now)
            for token in self._reserved.values():
                if secrets.compare_digest(token.value, value):
                    return token
            current = self._current
            if current is None or not secrets.compare_digest(current.value, value):
                return None
            reserved = PairToken(
                value=current.value,
                expires_at=now + timedelta(seconds=max(1, grace_seconds)),
                reserved=True,
            )
            self._reserved[reserved.value] = reserved
            return reserved


@dataclass
class Session:
    token: str
    device_id: str
    expires_at: datetime


class SessionManager:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._sessions: dict[str, Session] = {}

    def issue(self, device_id: str, ttl_hours: int) -> Session:
        self.cleanup()
        session = Session(
            token=secrets.token_urlsafe(40),
            device_id=device_id,
            expires_at=utc_now() + timedelta(hours=ttl_hours),
        )
        with self._lock:
            self._sessions[session.token] = session
        return session

    def get(self, token: str | None) -> Session | None:
        if not token:
            return None
        with self._lock:
            session = self._sessions.get(token)
            if session is None:
                return None
            if session.expires_at <= utc_now():
                self._sessions.pop(token, None)
                return None
            return session

    def revoke_device(self, device_id: str) -> None:
        with self._lock:
            for token in [key for key, value in self._sessions.items() if value.device_id == device_id]:
                self._sessions.pop(token, None)

    def cleanup(self) -> None:
        now = utc_now()
        with self._lock:
            for token in [key for key, value in self._sessions.items() if value.expires_at <= now]:
                self._sessions.pop(token, None)


def is_process_elevated() -> bool:
    if os.name == "nt":
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False
    try:
        return os.geteuid() == 0
    except AttributeError:
        return False


_PRIVILEGED_PATTERNS = [
    re.compile(r"(^|[;&|]\s*)(sudo|doas|pkexec)\b", re.IGNORECASE),
    re.compile(r"\brunas\b", re.IGNORECASE),
    re.compile(r"start-process.+-verb\s+runas", re.IGNORECASE),
    re.compile(r"with\s+administrator\s+privileges", re.IGNORECASE),
]


def command_looks_privileged(command: str, arguments: Iterable[str] = ()) -> bool:
    joined = " ".join([command, *arguments]).strip()
    return any(pattern.search(joined) for pattern in _PRIVILEGED_PATTERNS)


def path_is_within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False
