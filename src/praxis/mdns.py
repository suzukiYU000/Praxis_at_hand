from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass
from typing import Any

from .network import NetworkAddress

try:
    from zeroconf import IPVersion, ServiceInfo, Zeroconf
except ImportError:  # Allows --no-mdns and minimal test environments to start.
    IPVersion = None  # type: ignore[assignment]
    ServiceInfo = None  # type: ignore[assignment]
    Zeroconf = None  # type: ignore[assignment]


@dataclass(frozen=True)
class MdnsStatus:
    supported: bool
    hostname: str
    reason: str = ""


class MdnsAdvertiser:
    """Advertise a stable .local hostname for Praxis on the local network."""

    SERVICE_TYPE = "_http._tcp.local."

    def __init__(
        self,
        *,
        hostname: str,
        port: int,
        addresses: list[NetworkAddress],
        display_name: str,
        scheme: str = "http",
    ) -> None:
        self.hostname = hostname.removesuffix(".local")
        self.port = port
        self.addresses = addresses
        self.display_name = display_name
        self.scheme = scheme
        self._zeroconf: Any | None = None
        self._service_info: Any | None = None

    @property
    def host(self) -> str:
        return f"{self.hostname}.local"

    def start(self) -> MdnsStatus:
        if Zeroconf is None or ServiceInfo is None or IPVersion is None:
            return MdnsStatus(
                False,
                self.host,
                "zeroconfパッケージがないためmDNSを利用できません。uv syncを実行してください。",
            )

        packed_addresses: list[bytes] = []
        for item in self.addresses:
            try:
                ip = ipaddress.ip_address(item.address)
            except ValueError:
                continue
            if isinstance(ip, ipaddress.IPv4Address):
                packed_addresses.append(socket.inet_aton(str(ip)))
        if not packed_addresses:
            return MdnsStatus(False, self.host, "広告できるIPv4アドレスがありません。")

        service_type = "_https._tcp.local." if self.scheme == "https" else self.SERVICE_TYPE
        instance = f"{self.display_name}-{self.hostname[-8:]}.{service_type}"
        info = ServiceInfo(
            type_=service_type,
            name=instance,
            addresses=packed_addresses,
            port=self.port,
            properties={
                b"path": b"/pair",
                b"product": b"Praxis",
                b"version": b"0.1.0",
            },
            server=f"{self.hostname}.local.",
        )
        zeroconf = Zeroconf(ip_version=IPVersion.V4Only)
        try:
            zeroconf.register_service(info, allow_name_change=True)
        except Exception as exc:
            zeroconf.close()
            return MdnsStatus(False, self.host, f"mDNS広告に失敗しました: {exc}")
        self._zeroconf = zeroconf
        self._service_info = info
        return MdnsStatus(True, self.host)

    def stop(self) -> None:
        zeroconf = self._zeroconf
        info = self._service_info
        self._zeroconf = None
        self._service_info = None
        if not zeroconf:
            return
        try:
            if info:
                zeroconf.unregister_service(info)
        finally:
            zeroconf.close()
