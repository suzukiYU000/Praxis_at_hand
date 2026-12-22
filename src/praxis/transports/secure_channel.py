from __future__ import annotations

import asyncio
import base64
import hashlib
import os
import socket
import ssl
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

TLS_HANDSHAKE_TIMEOUT_SECONDS = 10.0
TLS_IO_TIMEOUT_SECONDS = 10.0
TLS_CLOSE_TIMEOUT_SECONDS = 0.5
_TLS_READ_SIZE = 64 * 1024
_CERTIFICATE_LIFETIME = timedelta(days=3650)


class HostIdentityError(RuntimeError):
    """Raised when the persisted Bluetooth TLS identity is unusable."""


class SecureChannelError(RuntimeError):
    """Raised when a TLS channel cannot complete or closes unexpectedly."""


def _spki_sha256(public_key: ec.EllipticCurvePublicKey) -> str:
    encoded = public_key.public_bytes(
        serialization.Encoding.DER,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    digest = hashlib.sha256(encoded).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _atomic_write(path: Path, data: bytes, mode: int) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name != "nt":
        path.parent.chmod(0o700)
    with NamedTemporaryFile(
        mode="wb",
        dir=path.parent,
        delete=False,
        prefix=f"{path.name}-",
        suffix=".tmp",
    ) as temporary:
        temporary.write(data)
        temporary.flush()
        os.fsync(temporary.fileno())
        temporary_path = Path(temporary.name)
    try:
        if os.name != "nt":
            temporary_path.chmod(mode)
        os.replace(temporary_path, path)
    finally:
        temporary_path.unlink(missing_ok=True)


@dataclass(frozen=True, slots=True)
class HostTlsIdentity:
    key_path: Path
    certificate_path: Path
    certificate: x509.Certificate
    spki_sha256: str

    @classmethod
    def load_or_create(cls, data_dir: Path, host_name: str) -> HostTlsIdentity:
        identity_dir = Path(data_dir) / "bluetooth"
        key_path = identity_dir / "host-key.pem"
        certificate_path = identity_dir / "host-certificate.pem"
        existing = (key_path.exists(), certificate_path.exists())
        if existing == (False, False):
            cls._create(key_path, certificate_path, host_name)
        elif existing != (True, True):
            raise HostIdentityError(
                "Bluetooth TLS鍵と証明書の片方だけが存在します。自動再生成は行いません。"
            )
        return cls._load(key_path, certificate_path)

    @staticmethod
    def _create(key_path: Path, certificate_path: Path, host_name: str) -> None:
        private_key = ec.generate_private_key(ec.SECP256R1())
        now = datetime.now(timezone.utc)
        subject = x509.Name(
            [x509.NameAttribute(NameOID.COMMON_NAME, f"Praxis {host_name}")]
        )
        certificate = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(subject)
            .public_key(private_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5))
            .not_valid_after(now + _CERTIFICATE_LIFETIME)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(
                x509.KeyUsage(
                    digital_signature=True,
                    content_commitment=False,
                    key_encipherment=False,
                    data_encipherment=False,
                    key_agreement=False,
                    key_cert_sign=False,
                    crl_sign=False,
                    encipher_only=None,
                    decipher_only=None,
                ),
                critical=True,
            )
            .add_extension(
                x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),
                critical=False,
            )
            .add_extension(
                x509.SubjectAlternativeName([x509.DNSName(host_name)]),
                critical=False,
            )
            .add_extension(
                x509.SubjectKeyIdentifier.from_public_key(private_key.public_key()),
                critical=False,
            )
            .sign(private_key, hashes.SHA256())
        )
        key_bytes = private_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        certificate_bytes = certificate.public_bytes(serialization.Encoding.PEM)
        _atomic_write(key_path, key_bytes, 0o600)
        _atomic_write(certificate_path, certificate_bytes, 0o644)

    @classmethod
    def _load(cls, key_path: Path, certificate_path: Path) -> HostTlsIdentity:
        try:
            private_key = serialization.load_pem_private_key(
                key_path.read_bytes(),
                password=None,
            )
            certificate = x509.load_pem_x509_certificate(certificate_path.read_bytes())
        except (OSError, ValueError, TypeError) as exc:
            raise HostIdentityError(f"Bluetooth TLS identityを読み込めません: {exc}") from exc
        if not isinstance(private_key, ec.EllipticCurvePrivateKey) or not isinstance(
            certificate.public_key(), ec.EllipticCurvePublicKey
        ):
            raise HostIdentityError("Bluetooth TLS identityはEC P-256鍵である必要があります。")
        if private_key.curve.name != "secp256r1":
            raise HostIdentityError("Bluetooth TLS秘密鍵の曲線がsecp256r1ではありません。")
        public_key = certificate.public_key()
        if private_key.public_key().public_numbers() != public_key.public_numbers():
            raise HostIdentityError("Bluetooth TLS鍵と証明書が一致しません。")
        if certificate.issuer != certificate.subject:
            raise HostIdentityError("Bluetooth TLS証明書は自己署名証明書ではありません。")
        try:
            public_key.verify(
                certificate.signature,
                certificate.tbs_certificate_bytes,
                ec.ECDSA(certificate.signature_hash_algorithm),
            )
        except InvalidSignature as exc:
            raise HostIdentityError("Bluetooth TLS証明書の自己署名が不正です。") from exc
        now = datetime.now(timezone.utc)
        if not certificate.not_valid_before_utc <= now <= certificate.not_valid_after_utc:
            raise HostIdentityError(
                "Bluetooth TLS証明書の有効期間外です。明示的な再登録が必要です。"
            )
        try:
            basic_constraints = certificate.extensions.get_extension_for_class(
                x509.BasicConstraints
            ).value
            usages = certificate.extensions.get_extension_for_class(
                x509.ExtendedKeyUsage
            ).value
        except x509.ExtensionNotFound as exc:
            raise HostIdentityError("Bluetooth TLS証明書に必要な用途情報がありません。") from exc
        if basic_constraints.ca or ExtendedKeyUsageOID.SERVER_AUTH not in usages:
            raise HostIdentityError("Bluetooth TLS証明書の用途がサーバー認証用ではありません。")
        return cls(
            key_path=key_path,
            certificate_path=certificate_path,
            certificate=certificate,
            spki_sha256=_spki_sha256(public_key),
        )

    def create_server_context(self) -> ssl.SSLContext:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_3
        context.maximum_version = ssl.TLSVersion.TLSv1_3
        context.load_cert_chain(self.certificate_path, self.key_path)
        return context


class MemoryBioTlsStream:
    """Drive a server-side SSLObject over an accepted RFCOMM socket."""

    def __init__(self, raw_socket: socket.socket, context: ssl.SSLContext) -> None:
        self.raw_socket = raw_socket
        self.incoming = ssl.MemoryBIO()
        self.outgoing = ssl.MemoryBIO()
        self.ssl_object = context.wrap_bio(
            self.incoming,
            self.outgoing,
            server_side=True,
        )
        self._closed = False

    @property
    def version(self) -> str | None:
        return self.ssl_object.version()

    async def handshake(self) -> None:
        await asyncio.wait_for(
            self._handshake(),
            timeout=TLS_HANDSHAKE_TIMEOUT_SECONDS,
        )

    async def _handshake(self) -> None:
        while True:
            try:
                self.ssl_object.do_handshake()
                await self._flush_ciphertext()
                return
            except ssl.SSLWantReadError:
                await self._flush_ciphertext()
                await self._receive_ciphertext()
            except ssl.SSLWantWriteError:
                await self._flush_ciphertext()

    async def read(self, size: int = _TLS_READ_SIZE) -> bytes:
        if size <= 0:
            raise ValueError("size must be positive")
        return await asyncio.wait_for(
            self._read(size),
            timeout=TLS_IO_TIMEOUT_SECONDS,
        )

    async def _read(self, size: int) -> bytes:
        while True:
            try:
                data = self.ssl_object.read(size)
                await self._flush_ciphertext()
                return data
            except ssl.SSLZeroReturnError:
                return b""
            except ssl.SSLWantReadError:
                await self._flush_ciphertext()
                await self._receive_ciphertext()
            except ssl.SSLWantWriteError:
                await self._flush_ciphertext()

    async def write(self, data: bytes | bytearray | memoryview) -> None:
        await asyncio.wait_for(
            self._write(data),
            timeout=TLS_IO_TIMEOUT_SECONDS,
        )

    async def _write(self, data: bytes | bytearray | memoryview) -> None:
        remaining = memoryview(data)
        while remaining:
            try:
                consumed = self.ssl_object.write(remaining)
                remaining = remaining[consumed:]
                await self._flush_ciphertext()
            except ssl.SSLWantReadError:
                await self._flush_ciphertext()
                await self._receive_ciphertext()
            except ssl.SSLWantWriteError:
                await self._flush_ciphertext()

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            try:
                await asyncio.wait_for(
                    self._shutdown_tls(),
                    timeout=TLS_CLOSE_TIMEOUT_SECONDS,
                )
            except (TimeoutError, OSError, SecureChannelError):
                pass
        finally:
            try:
                self.raw_socket.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self.raw_socket.close()

    async def _shutdown_tls(self) -> None:
        while True:
            try:
                self.ssl_object.unwrap()
                await self._flush_ciphertext()
                return
            except ssl.SSLWantReadError:
                await self._flush_ciphertext()
                await self._receive_ciphertext()
            except ssl.SSLWantWriteError:
                await self._flush_ciphertext()
            except ssl.SSLError:
                return

    async def _receive_ciphertext(self) -> None:
        try:
            data = await asyncio.get_running_loop().sock_recv(
                self.raw_socket, _TLS_READ_SIZE
            )
        except OSError as exc:
            raise SecureChannelError("Bluetooth接続からTLSデータを受信できません。") from exc
        if not data:
            self.incoming.write_eof()
            raise SecureChannelError("TLSハンドシェイク中にBluetooth接続が閉じられました。")
        self.incoming.write(data)

    async def _flush_ciphertext(self) -> None:
        while self.outgoing.pending:
            data = self.outgoing.read()
            if data:
                try:
                    await asyncio.get_running_loop().sock_sendall(self.raw_socket, data)
                except OSError as exc:
                    raise SecureChannelError(
                        "Bluetooth接続へTLSデータを送信できません。"
                    ) from exc
