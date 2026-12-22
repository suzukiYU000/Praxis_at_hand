from __future__ import annotations

import ctypes
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from ctypes import wintypes


class _Guid(ctypes.Structure):
    _fields_ = [
        # ``ctypes.wintypes.DWORD`` is backed by ``c_ulong``.  It is 4 bytes
        # on Windows but 8 bytes on 64-bit Linux, so importing this module on
        # Linux used to turn a 16-byte GUID into a 24-byte structure and fail.
        ("data1", ctypes.c_uint32),
        ("data2", ctypes.c_uint16),
        ("data3", ctypes.c_uint16),
        ("data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def parse(cls, value: str) -> _Guid:
        return cls.from_buffer_copy(uuid.UUID(value).bytes_le)


_CLSID_MM_DEVICE_ENUMERATOR = _Guid.parse("BCDE0395-E52F-467C-8E3D-C4579291692E")
_IID_MM_DEVICE_ENUMERATOR = _Guid.parse("A95664D2-9614-4F35-A746-DE8DB63617E6")
_IID_AUDIO_ENDPOINT_VOLUME = _Guid.parse("5CDF2C82-841E-4546-9722-0CF74078229A")

_CLSCTX_ALL = 23
_COINIT_APARTMENTTHREADED = 2
_RPC_E_CHANGED_MODE = -2147417850


def _check_hresult(result: int, operation: str) -> None:
    if result < 0:
        raise OSError(f"{operation} failed: 0x{result & 0xFFFFFFFF:08X}")


def _method(pointer: ctypes.c_void_p, index: int, restype, *argtypes):
    vtable = ctypes.cast(
        pointer,
        ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)),
    ).contents
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtable[index])


def _release(pointer: ctypes.c_void_p) -> None:
    if pointer:
        _method(pointer, 2, wintypes.ULONG)(pointer)


@contextmanager
def _default_endpoint_volume() -> Iterator[ctypes.c_void_p]:
    ole32 = ctypes.WinDLL("ole32")
    ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    ole32.CoInitializeEx.restype = ctypes.c_long
    ole32.CoCreateInstance.argtypes = [
        ctypes.POINTER(_Guid),
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_Guid),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    ole32.CoCreateInstance.restype = ctypes.c_long
    ole32.CoUninitialize.argtypes = []
    ole32.CoUninitialize.restype = None

    initialized = ole32.CoInitializeEx(None, _COINIT_APARTMENTTHREADED)
    if initialized < 0 and initialized != _RPC_E_CHANGED_MODE:
        _check_hresult(initialized, "CoInitializeEx")

    enumerator = ctypes.c_void_p()
    endpoint = ctypes.c_void_p()
    volume = ctypes.c_void_p()
    try:
        result = ole32.CoCreateInstance(
            ctypes.byref(_CLSID_MM_DEVICE_ENUMERATOR),
            None,
            _CLSCTX_ALL,
            ctypes.byref(_IID_MM_DEVICE_ENUMERATOR),
            ctypes.byref(enumerator),
        )
        _check_hresult(result, "CoCreateInstance(IMMDeviceEnumerator)")

        get_default_endpoint = _method(
            enumerator,
            4,
            ctypes.c_long,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_void_p),
        )
        result = get_default_endpoint(enumerator, 0, 1, ctypes.byref(endpoint))
        _check_hresult(result, "IMMDeviceEnumerator.GetDefaultAudioEndpoint")

        activate = _method(
            endpoint,
            3,
            ctypes.c_long,
            ctypes.POINTER(_Guid),
            wintypes.DWORD,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        )
        result = activate(
            endpoint,
            ctypes.byref(_IID_AUDIO_ENDPOINT_VOLUME),
            _CLSCTX_ALL,
            None,
            ctypes.byref(volume),
        )
        _check_hresult(result, "IMMDevice.Activate(IAudioEndpointVolume)")
        yield volume
    finally:
        _release(volume)
        _release(endpoint)
        _release(enumerator)
        if initialized in (0, 1):
            ole32.CoUninitialize()


def _get_scalar(volume: ctypes.c_void_p) -> float:
    scalar = ctypes.c_float()
    result = _method(
        volume,
        9,
        ctypes.c_long,
        ctypes.POINTER(ctypes.c_float),
    )(volume, ctypes.byref(scalar))
    _check_hresult(result, "IAudioEndpointVolume.GetMasterVolumeLevelScalar")
    return max(0.0, min(1.0, float(scalar.value)))


def _get_muted(volume: ctypes.c_void_p) -> bool:
    muted = wintypes.BOOL()
    result = _method(
        volume,
        15,
        ctypes.c_long,
        ctypes.POINTER(wintypes.BOOL),
    )(volume, ctypes.byref(muted))
    _check_hresult(result, "IAudioEndpointVolume.GetMute")
    return bool(muted.value)


def _set_scalar(volume: ctypes.c_void_p, scalar: float) -> None:
    result = _method(
        volume,
        7,
        ctypes.c_long,
        ctypes.c_float,
        ctypes.c_void_p,
    )(volume, ctypes.c_float(max(0.0, min(1.0, scalar))), None)
    _check_hresult(result, "IAudioEndpointVolume.SetMasterVolumeLevelScalar")


def _set_muted(volume: ctypes.c_void_p, muted: bool) -> None:
    result = _method(
        volume,
        14,
        ctypes.c_long,
        wintypes.BOOL,
        ctypes.c_void_p,
    )(volume, wintypes.BOOL(muted), None)
    _check_hresult(result, "IAudioEndpointVolume.SetMute")


def get_master_state() -> dict[str, int | bool]:
    with _default_endpoint_volume() as volume:
        return {
            "volume": round(_get_scalar(volume) * 100),
            "muted": _get_muted(volume),
        }


def set_master_volume(percent: float) -> None:
    with _default_endpoint_volume() as volume:
        _set_scalar(volume, percent / 100.0)
        if percent > 0 and _get_muted(volume):
            _set_muted(volume, False)


def change_master_volume(delta: float) -> None:
    with _default_endpoint_volume() as volume:
        _set_scalar(volume, _get_scalar(volume) + delta / 100.0)
        if delta > 0 and _get_muted(volume):
            _set_muted(volume, False)


def toggle_master_mute() -> None:
    with _default_endpoint_volume() as volume:
        _set_muted(volume, not _get_muted(volume))


def set_master_mute(muted: bool) -> None:
    with _default_endpoint_volume() as volume:
        _set_muted(volume, muted)
