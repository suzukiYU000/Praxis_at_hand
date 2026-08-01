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
    assert manager.verify(token.value)
    assert not manager.verify("wrong")
    assert manager.consume(token.value)
    assert not manager.verify(token.value)
    assert not manager.consume(token.value)


def test_scanned_pair_token_is_reserved_only_once() -> None:
    manager = PairTokenManager()
    token = manager.issue(30)

    reserved = manager.reserve(token.value, 180)
    reserved_again = manager.reserve(token.value, 600)

    assert reserved is not None
    assert reserved.reserved is True
    assert reserved.expires_at > token.expires_at
    assert reserved_again == reserved
    assert manager.reserve("wrong", 180) is None


def test_reserved_token_survives_qr_rotation_without_replacing_the_new_token() -> None:
    manager = PairTokenManager()
    old = manager.issue(30)
    assert manager.reserve(old.value, 600) is not None

    new = manager.issue(600)

    assert manager.verify(old.value)
    assert manager.verify(new.value)
    assert manager.consume(old.value)
    assert manager.current() == new
    assert manager.verify(new.value)


def test_previous_qr_remains_valid_during_rotation_grace() -> None:
    manager = PairTokenManager(previous_token_grace_seconds=600)
    old = manager.issue(-1)

    new = manager.issue(600)

    assert manager.verify(old.value)
    assert manager.verify(new.value)
    assert manager.consume(old.value)
    assert manager.current() == new
    assert not manager.consume(old.value)
    assert manager.verify(new.value)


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
