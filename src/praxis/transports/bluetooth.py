from __future__ import annotations

import platform
import socket
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from typing import Any, Protocol


@dataclass(frozen=True, slots=True)
class IncomingRfcommConnection:
    """An accepted, unauthenticated RFCOMM byte stream."""

    device_path: str
    socket: socket.socket
    properties: dict[str, Any]


IncomingConnectionHandler = Callable[[IncomingRfcommConnection], Awaitable[None]]


@dataclass(slots=True)
class BluetoothServiceStatus:
    state: str = "stopped"
    supported: bool = False
    reason: str = "Bluetoothサービスは開始されていません。"
    service_uuid: str = ""
    adapter_name: str = ""
    adapter_address: str = ""
    adapter_path: str = ""
    adapter_pairable: bool = False
    active_connections: int = 0
    accepted_connections: int = 0
    secured_connections: int = 0
    authenticated_connections: int = 0
    received_messages: int = 0
    max_pending_messages: int = 0
    watchdog_disconnects: int = 0
    last_device_path: str = ""
    last_connected_at: str | None = None
    last_message_at: str | None = None
    last_watchdog_at: str | None = None
    last_disconnect_reason: str = ""
    last_tls_version: str = ""
    last_error: str = ""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class BluetoothService(Protocol):
    status: BluetoothServiceStatus

    async def start(self) -> None: ...

    async def stop(self) -> None: ...


def create_bluetooth_service(
    service_uuid: str,
    on_connection: IncomingConnectionHandler,
) -> BluetoothService | None:
    """Create the native adapter without importing unavailable platform bindings."""

    system = platform.system()
    if system == "Linux":
        from .bluez import BluezRfcommService

        return BluezRfcommService(service_uuid, on_connection)
    if system == "Windows":
        from .windows import WindowsRfcommService

        return WindowsRfcommService(service_uuid, on_connection)
    return None
