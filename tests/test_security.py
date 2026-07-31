from __future__ import annotations

from praxis.security import (
    PairTokenManager,
    command_looks_privileged,
    hash_secret,
    verify_secret,
)


def test_pair_token_is_one_time() -> None:
    manager = PairTokenManager()
    token = manager.issue(300)
    assert manager.consume(token.value)
    assert not manager.consume(token.value)


def test_device_secret_hash_is_verifiable() -> None:
    digest = hash_secret("secret")
    assert digest != "secret"
    assert verify_secret("secret", digest)
    assert not verify_secret("wrong", digest)


def test_privileged_command_detection() -> None:
    assert command_looks_privileged("sudo", ["apt", "update"])
    assert command_looks_privileged("powershell", ["Start-Process", "cmd", "-Verb", "RunAs"])
    assert command_looks_privileged("osascript", ["do shell script 'id' with administrator privileges"])
    assert not command_looks_privileged("python", ["script.py"])
