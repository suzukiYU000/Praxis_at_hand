# ruff: noqa: F722, F821
# dbus-next intentionally reads D-Bus signatures from string annotations.

import asyncio
import contextlib
import os
import socket
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from dbus_next import DBusError, Variant
from dbus_next.aio import MessageBus
from dbus_next.constants import BusType
from dbus_next.service import ServiceInterface, method

from .bluetooth import (
    BluetoothServiceStatus,
    IncomingConnectionHandler,
    IncomingRfcommConnection,
)

BLUEZ_SERVICE = "org.bluez"
BLUEZ_ROOT_PATH = "/org/bluez"
BLUEZ_PROFILE_MANAGER = "org.bluez.ProfileManager1"
BLUEZ_OBJECT_MANAGER = "org.freedesktop.DBus.ObjectManager"
BLUEZ_ADAPTER = "org.bluez.Adapter1"
PROFILE_INTERFACE = "org.bluez.Profile1"
PROFILE_OBJECT_PATH = "/dev/praxis/RfcommProfile"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _variant_value(value: Any, default: Any = "") -> Any:
    return value.value if isinstance(value, Variant) else default


def registration_options() -> dict[str, Variant]:
    """BlueZ profile options for a server-side, OS-paired RFCOMM service."""

    return {
        "Name": Variant("s", "Praxis Control"),
        "Role": Variant("s", "server"),
        # Vendor profiles have no RFCOMM default in BlueZ. Zero requests an
        # available channel and includes it in the generated SDP record.
        "Channel": Variant("q", 0),
        "RequireAuthentication": Variant("b", True),
        "RequireAuthorization": Variant("b", False),
    }


class _BluezProfile(ServiceInterface):
    def __init__(self, owner: "BluezRfcommService") -> None:
        super().__init__(PROFILE_INTERFACE)
        self._owner = owner

    @method()
    def Release(self):
        self._owner.profile_released()

    @method()
    def NewConnection(
        self,
        device: "o",
        file_descriptor: "h",
        properties: "a{sv}",
    ):
        if file_descriptor is None:
            raise DBusError("org.bluez.Error.Rejected", "BlueZ did not provide an RFCOMM fd")
        try:
            connection_socket = socket.socket(fileno=file_descriptor)
            connection_socket.setblocking(False)
        except (OSError, ValueError) as exc:
            with contextlib.suppress(OSError):
                os.close(file_descriptor)
            raise DBusError(
                "org.bluez.Error.Rejected",
                f"Praxis could not accept the RFCOMM fd: {exc}",
            ) from exc
        self._owner.accept_connection(device, connection_socket, properties)

    @method()
    def RequestDisconnection(self, device: "o"):
        self._owner.disconnect_device(device)


class BluezRfcommService:
    """Register a server RFCOMM profile and own every FD handed over by BlueZ."""

    def __init__(
        self,
        service_uuid: str,
        on_connection: IncomingConnectionHandler,
        *,
        bus_factory: Callable[[], MessageBus] | None = None,
    ) -> None:
        self.service_uuid = service_uuid
        self.on_connection = on_connection
        self.status = BluetoothServiceStatus(service_uuid=service_uuid)
        self._bus_factory = bus_factory or (
            lambda: MessageBus(bus_type=BusType.SYSTEM, negotiate_unix_fd=True)
        )
        self._bus: MessageBus | None = None
        self._manager: Any = None
        self._profile: _BluezProfile | None = None
        self._registered = False
        self._stopping = False
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._sockets: dict[str, socket.socket] = {}

    async def start(self) -> None:
        if self._registered:
            return
        self._stopping = False
        self.status.state = "starting"
        self.status.reason = "BlueZへRFCOMMサービスを登録しています。"
        try:
            bus = await self._bus_factory().connect()
            self._bus = bus
            await self._load_adapter_status(bus)
            profile = _BluezProfile(self)
            self._profile = profile
            bus.export(PROFILE_OBJECT_PATH, profile)
            introspection = await bus.introspect(BLUEZ_SERVICE, BLUEZ_ROOT_PATH)
            proxy = bus.get_proxy_object(BLUEZ_SERVICE, BLUEZ_ROOT_PATH, introspection)
            manager = proxy.get_interface(BLUEZ_PROFILE_MANAGER)
            self._manager = manager
            await manager.call_register_profile(
                PROFILE_OBJECT_PATH,
                self.service_uuid,
                registration_options(),
            )
            self._registered = True
            self.status.supported = True
            self._mark_listening()
            self.status.last_error = ""
        except asyncio.CancelledError:
            await self.stop()
            raise
        except Exception as exc:
            self.status.state = "error"
            self.status.supported = False
            self.status.reason = f"Bluetoothサービスを開始できません: {exc}"
            self.status.last_error = str(exc)
            await self._close_bus()

    async def stop(self) -> None:
        if self._stopping:
            return
        self._stopping = True
        self.status.state = "stopping"
        self.status.reason = "Bluetoothサービスを終了しています。"

        for connection_socket in list(self._sockets.values()):
            with contextlib.suppress(OSError):
                connection_socket.close()
        for task in list(self._tasks.values()):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks.values(), return_exceptions=True)
        self._tasks.clear()
        self._sockets.clear()
        self.status.active_connections = 0

        if self._registered and self._manager is not None:
            with contextlib.suppress(Exception):
                await self._manager.call_unregister_profile(PROFILE_OBJECT_PATH)
        self._registered = False
        await self._close_bus()
        self.status.state = "stopped"
        self.status.supported = False
        self.status.reason = "Bluetoothサービスは停止しています。"
        self._stopping = False

    def profile_released(self) -> None:
        self._registered = False
        if not self._stopping:
            self.status.state = "error"
            self.status.supported = False
            self.status.reason = "BlueZがRFCOMMサービス登録を解除しました。"

    def accept_connection(
        self,
        device_path: str,
        connection_socket: socket.socket,
        properties: dict[str, Variant],
    ) -> None:
        if self._stopping or not self._registered:
            connection_socket.close()
            raise DBusError("org.bluez.Error.Rejected", "Praxis is not accepting connections")
        self.disconnect_device(device_path)
        self._sockets[device_path] = connection_socket
        self.status.active_connections = len(self._sockets)
        self.status.accepted_connections += 1
        self.status.last_device_path = device_path
        self.status.last_connected_at = _utc_now_iso()
        self.status.state = "connected"
        self.status.reason = "Bluetooth無線経路へ接続されました。TLS認証を開始しています。"
        incoming = IncomingRfcommConnection(
            device_path=device_path,
            socket=connection_socket,
            properties={key: value.value for key, value in properties.items()},
        )
        self._tasks[device_path] = asyncio.create_task(
            self._run_connection(incoming),
            name=f"praxis-rfcomm-{device_path.rsplit('/', 1)[-1]}",
        )

    def disconnect_device(self, device_path: str) -> None:
        connection_socket = self._sockets.pop(device_path, None)
        if connection_socket is not None:
            with contextlib.suppress(OSError):
                connection_socket.close()
        task = self._tasks.pop(device_path, None)
        if task is not None and task is not asyncio.current_task():
            task.cancel()
        self.status.active_connections = len(self._sockets)
        self._mark_listening()

    async def _run_connection(self, incoming: IncomingRfcommConnection) -> None:
        device_path = incoming.device_path
        try:
            await self.on_connection(incoming)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.status.last_error = str(exc)
        finally:
            current_socket = self._sockets.get(device_path)
            if current_socket is incoming.socket:
                self._sockets.pop(device_path, None)
            current_task = self._tasks.get(device_path)
            if current_task is asyncio.current_task():
                self._tasks.pop(device_path, None)
            with contextlib.suppress(OSError):
                incoming.socket.close()
            self.status.active_connections = len(self._sockets)
            self._mark_listening()

    async def _load_adapter_status(self, bus: MessageBus) -> None:
        introspection = await bus.introspect(BLUEZ_SERVICE, "/")
        proxy = bus.get_proxy_object(BLUEZ_SERVICE, "/", introspection)
        manager = proxy.get_interface(BLUEZ_OBJECT_MANAGER)
        objects = await manager.call_get_managed_objects()
        adapters = []
        for path, interfaces in objects.items():
            properties = interfaces.get(BLUEZ_ADAPTER)
            if properties is not None:
                adapters.append((path, properties))
        if not adapters:
            raise RuntimeError("BlueZのBluetoothアダプターが見つかりません。")
        powered = [item for item in adapters if _variant_value(item[1].get("Powered"), False)]
        if not powered:
            raise RuntimeError("Bluetoothアダプターがオフです。")
        path, properties = powered[0]
        self.status.adapter_path = path
        self.status.adapter_address = str(_variant_value(properties.get("Address")))
        self.status.adapter_name = str(
            _variant_value(properties.get("Alias"))
            or _variant_value(properties.get("Name"))
        )
        self.status.adapter_pairable = bool(
            _variant_value(properties.get("Pairable"), False)
        )

    def _listening_reason(self) -> str:
        if self.status.adapter_pairable:
            return "AndroidからのBluetooth接続を待っています。"
        return (
            "RFCOMM待受中です。未登録端末を追加する場合は、"
            "PCのBluetooth設定でペアリング受付を有効にしてください。"
        )

    def _mark_listening(self) -> None:
        if self._registered and not self._sockets:
            self.status.state = "listening"
            self.status.reason = self._listening_reason()

    async def _close_bus(self) -> None:
        bus = self._bus
        profile = self._profile
        self._bus = None
        self._manager = None
        self._profile = None
        if bus is None:
            return
        if profile is not None:
            with contextlib.suppress(Exception):
                bus.unexport(PROFILE_OBJECT_PATH, profile)
        with contextlib.suppress(Exception):
            bus.disconnect()
            await bus.wait_for_disconnect()
