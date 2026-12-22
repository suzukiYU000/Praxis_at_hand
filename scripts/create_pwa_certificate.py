#!/usr/bin/env python3
"""Create a private local CA and a 90-day HTTPS certificate for Praxis."""
from __future__ import annotations

import argparse
import ipaddress
import os
import plistlib
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID


def write_private(path: Path, data: bytes) -> None:
    # Do not leave newly created private keys world-readable even briefly.
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(data)
    path.chmod(0o600)


def key_bytes(key) -> bytes:
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption())


def create(directory: Path, hosts: list[str]) -> dict[str, str]:
    if not hosts:
        raise ValueError("接続先のホスト名またはIPアドレスを指定してください。")
    names = []
    for host in dict.fromkeys(hosts):
        try:
            names.append(x509.IPAddress(ipaddress.ip_address(host)))
        except ValueError:
            if not host or any(char in host for char in "/:* "):
                raise ValueError(f"無効なホスト名: {host}") from None
            names.append(x509.DNSName(host.rstrip('.').encode('idna').decode('ascii')))
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    directory.chmod(0o700)
    public = directory / "public"
    public.mkdir(exist_ok=True, mode=0o755)
    ca_key_path, ca_path = directory / "ca-key.pem", directory / "ca.pem"
    now = datetime.now(timezone.utc)
    if ca_key_path.exists() != ca_path.exists():
        raise ValueError("CAの証明書と鍵が揃っていません。既存ファイルは上書きしません。")
    if ca_path.exists():
        ca = x509.load_pem_x509_certificate(ca_path.read_bytes())
        ca_key = serialization.load_pem_private_key(ca_key_path.read_bytes(), password=None)
        if ca_key.public_key().public_numbers() != ca.public_key().public_numbers():
            raise ValueError("CA証明書と秘密鍵が一致しません。")
        if ca.not_valid_after_utc < now + timedelta(days=91):
            raise ValueError("CAの更新が必要です。新しい保存先で作成し、端末で再度信頼してください。")
    else:
        ca_key = ec.generate_private_key(ec.SECP256R1())
        ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Praxis Local CA")])
        ca = (x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name)
              .public_key(ca_key.public_key()).serial_number(x509.random_serial_number())
              .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=1095))
              .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
              .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True)
              .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
              .sign(ca_key, hashes.SHA256()))
        write_private(ca_key_path, key_bytes(ca_key))
        ca_path.write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    server_key = ec.generate_private_key(ec.SECP256R1())
    server = (x509.CertificateBuilder()
              .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Praxis HTTPS")]))
              .issuer_name(ca.subject).public_key(server_key.public_key())
              .serial_number(x509.random_serial_number())
              .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=90))
              .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
              .add_extension(x509.SubjectAlternativeName(names), critical=False)
              .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
              .add_extension(x509.KeyUsage(True, False, False, False, False, False, False, False, False), critical=True)
              .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
              .sign(ca_key, hashes.SHA256()))
    write_private(directory / "server-key.pem", key_bytes(server_key))
    (directory / "server.pem").write_bytes(server.public_bytes(serialization.Encoding.PEM))
    der = ca.public_bytes(serialization.Encoding.DER)
    (public / "Praxis-CA.cer").write_bytes(der)
    identifier = "dev.praxis.local-ca." + ca.fingerprint(hashes.SHA256()).hex()[:16]
    profile = {
        "PayloadType": "Configuration", "PayloadVersion": 1,
        "PayloadIdentifier": identifier, "PayloadUUID": str(uuid.uuid4()),
        "PayloadDisplayName": "Praxis HTTPS", "PayloadRemovalDisallowed": False,
        "PayloadDescription": "このPCのPraxisをHTTPSで利用するための証明書です。",
        "PayloadContent": [{"PayloadType": "com.apple.security.root", "PayloadVersion": 1,
                            "PayloadIdentifier": identifier + ".root", "PayloadUUID": str(uuid.uuid4()),
                            "PayloadDisplayName": "Praxis Local CA", "PayloadContent": der}],
    }
    (public / "Praxis-CA.mobileconfig").write_bytes(plistlib.dumps(profile))
    return {"fingerprint_sha256": ca.fingerprint(hashes.SHA256()).hex(),
            "expires": server.not_valid_after_utc.isoformat()}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", required=True, type=Path)
    parser.add_argument("--host", action="append", required=True)
    args = parser.parse_args()
    for name, value in create(args.directory, args.host).items():
        print(f"{name}: {value}")


if __name__ == "__main__":
    main()
