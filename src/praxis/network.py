from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass

import psutil


@dataclass(frozen=True)
class NetworkAddress:
    interface: str
    address: str
    kind: str
    prefix_length: int | None = None


_USB_MARKERS = ("usb", "rndis", "iphone", "android", "ipheth")
_VPN_MARKERS = ("tailscale", "wireguard", "vpn", "utun", "tun", "tap", "ppp")
_VIRTUAL_MARKERS = ("docker", "veth", "virbr", "vmnet", "vboxnet", "br-")


def classify_network_interface(interface: str) -> str:
    """Return a human-facing transport class for common OS interface names."""
    name = interface.strip().lower()
    if (
        any(marker in name for marker in _USB_MARKERS)
        or name.startswith("enx")
    ):
        return "usb"
    if (
        any(marker in name for marker in ("wi-fi", "wifi", "wireless", "airport"))
        or name.startswith(("wlan", "wlp", "wlx"))
        or name == "en0"
    ):
        return "wifi"
    if any(marker in name for marker in _VPN_MARKERS) or name.startswith("wg"):
        return "vpn"
    if any(marker in name for marker in _VIRTUAL_MARKERS):
        return "virtual"
    if (
        "ethernet" in name
        or "ether" in name
        or name.startswith(("eth", "enp", "eno", "ens"))
    ):
        return "ethernet"
    return "network"


def _prefix_length(address: str, netmask: str | None) -> int | None:
    if not netmask:
        return None
    try:
        return ipaddress.IPv4Interface(f"{address}/{netmask}").network.prefixlen
    except ValueError:
        return None


def discover_ipv4_addresses() -> list[NetworkAddress]:
    results: list[NetworkAddress] = []
    seen: set[str] = set()
    stats = psutil.net_if_stats()
    for interface, entries in psutil.net_if_addrs().items():
        interface_stats = stats.get(interface)
        if interface_stats is not None and not interface_stats.isup:
            continue
        for entry in entries:
            if entry.family != socket.AF_INET:
                continue
            address = entry.address
            try:
                ip = ipaddress.ip_address(address)
            except ValueError:
                continue
            if ip.is_loopback or ip.is_unspecified or ip.is_multicast:
                continue
            if address in seen:
                continue
            seen.add(address)
            results.append(
                NetworkAddress(
                    interface=interface,
                    address=address,
                    kind=classify_network_interface(interface),
                    prefix_length=_prefix_length(address, entry.netmask),
                )
            )
    priority = {
        "usb": 0,
        "wifi": 1,
        "ethernet": 2,
        "vpn": 3,
        "network": 4,
        "virtual": 5,
    }
    results.sort(key=lambda item: (priority.get(item.kind, 9), item.interface, item.address))
    return results


def choose_advertise_host(preferred: str | None = None) -> str:
    if preferred:
        return preferred
    addresses = discover_ipv4_addresses()
    if addresses:
        return addresses[0].address
    # Fallback: UDP connect does not transmit packets, but asks the kernel for a route.
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("192.0.2.1", 9))
        return str(sock.getsockname()[0])
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()
