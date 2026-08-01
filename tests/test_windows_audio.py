from __future__ import annotations

import ctypes

from praxis import windows_audio


def test_guid_has_windows_layout_on_every_host_platform() -> None:
    assert ctypes.sizeof(windows_audio._Guid) == 16
    assert bytes(windows_audio._CLSID_MM_DEVICE_ENUMERATOR) == bytes.fromhex(
        "9503debc2fe57c468e3dc4579291692e"
    )
