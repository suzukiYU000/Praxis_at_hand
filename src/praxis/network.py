from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass, replace
from pathlib import Path

import psutil


@dataclass(frozen=True)
class NetworkAddress:
    interface: str
    address: str
    kind: str
    prefix_length: int | None = None
    network: str | None = None
    route_metric: int | None = None
    route_preferred: bool = True
    conflicting_interfaces: tuple[str, ...] = ()


_USB_MARKERS = ("usb", "rndis", "iphone", "android", "ipheth")
_TAILSCALE_IPV4_NETWORK = ipaddress.IPv4Network("100.64.0.0/10")
_VPN_MARKERS = ("wireguard", "vpn", "utun", "tun", "tap", "ppp")
_VIRTUAL_MARKERS = ("docker", "veth", "virbr", "vmnet", "vboxnet", "br-")


def classify_network_interface(interface: str) -> str:
    """Return a human-facing transport class for common OS interface names."""
    name = interface.strip().lower()
    if "tailscale" in name:
        return "tailscale"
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


def _is_tailscale_route(interface: str, address: str) -> bool:
    """Identify Tailscale on named adapters and macOS-style utun adapters."""
    if "tailscale" in interface.strip().lower():
        return True
    if classify_network_interface(interface) != "vpn":
        return False
    try:
        return ipaddress.IPv4Address(address) in _TAILSCALE_IPV4_NETWORK
    except ipaddress.AddressValueError:
        return False


def _prefix_length(address: str, netmask: str | None) -> int | None:
    if not netmask:
        return None
    try:
        return ipaddress.IPv4Interface(f"{address}/{netmask}").network.prefixlen
    except ValueError:
        return None


def _network(address: str, prefix_length: int | None) -> str | None:
    if prefix_length is None:
        return None
    try:
        return str(ipaddress.IPv4Interface(f"{address}/{prefix_length}").network)
    except ValueError:
        return None


def _linux_route_metrics(route_file: Path = Path("/proc/net/route")) -> dict[tuple[str, str], int]:
    """Return direct IPv4 route metrics keyed by interface and network."""
    try:
        lines = route_file.read_text(encoding="ascii").splitlines()[1:]
    except OSError:
        return {}
    metrics: dict[tuple[str, str], int] = {}
    for line in lines:
        fields = line.split()
        if len(fields) < 8:
            continue
        interface, destination_hex, gateway_hex, flags_hex, _, _, metric_text, mask_hex = fields[:8]
        try:
            flags = int(flags_hex, 16)
            if not flags & 0x1 or int(gateway_hex, 16) != 0:
                continue
            destination = ipaddress.IPv4Address(int(destination_hex, 16).to_bytes(4, "little"))
            mask = ipaddress.IPv4Address(int(mask_hex, 16).to_bytes(4, "little"))
            network = str(ipaddress.IPv4Network(f"{destination}/{mask}", strict=False))
            metric = int(metric_text)
        except (ValueError, OverflowError):
            continue
        key = (interface, network)
        metrics[key] = min(metric, metrics.get(key, metric))
    return metrics


def default_ipv4_source() -> str | None:
    """Ask the OS which source it would use. UDP connect sends no packet."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("192.0.2.1", 9))
            return str(sock.getsockname()[0])
    except OSError:
        return None


def _annotate_route_conflicts(
    addresses: list[NetworkAddress],
    route_metrics: dict[tuple[str, str], int],
) -> list[NetworkAddress]:
    # A /24 WLAN may sit inside a wired /22. Equal-CIDR grouping missed this.
    nets = {item.network: ipaddress.IPv4Network(item.network) for item in addresses if item.network}
    direct = {"wifi", "ethernet", "usb", "network"}
    default_source = default_ipv4_source() if len(addresses) > 1 else None
    annotated: list[NetworkAddress] = []
    for item in addresses:
        peers = [
            peer for peer in addresses
            if item.network and peer.network and (
                item.network == peer.network
                or (item.kind in direct and peer.kind in direct
                    and nets[item.network].overlaps(nets[peer.network]))
            )
        ]
        interfaces = tuple(sorted({peer.interface for peer in peers}))
        metric = route_metrics.get((item.interface, item.network or ""))
        preferred_interface = None
        measured = [
            (candidate_metric, peer.interface)
            for peer in peers
            if (candidate_metric := route_metrics.get((peer.interface, peer.network or "")))
            is not None
        ]
        if len({peer.network for peer in peers}) > 1 or not measured:
            # Prefixes can differ, and non-Linux PCs lack /proc/net/route.
            # The default source is a hint, not evidence of phone reachability.
            preferred_interface = next(
                (peer.interface for peer in peers if peer.address == default_source), None
            )
        else:
            preferred_interface = min(measured)[1]
        annotated.append(
            replace(
                item,
                route_metric=metric,
                route_preferred=(preferred_interface in {None, item.interface}),
                conflicting_interfaces=interfaces if len(interfaces) > 1 else (),
            )
        )
    return annotated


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
            prefix_length = _prefix_length(address, entry.netmask)
            results.append(
                NetworkAddress(
                    interface=interface,
                    address=address,
                    kind=(
                        "tailscale"
                        if _is_tailscale_route(interface, address)
                        else classify_network_interface(interface)
                    ),
                    prefix_length=prefix_length,
                    network=_network(address, prefix_length),
                )
            )
    results = _annotate_route_conflicts(results, _linux_route_metrics())
    priority = {
        "usb": 0,
        "wifi": 1,
        "ethernet": 2,
        "tailscale": 3,
        "network": 4,
        "vpn": 5,
        "virtual": 6,
    }
    results.sort(key=lambda item: (priority.get(item.kind, 9), item.interface, item.address))
    return results


def pairing_ipv4_addresses(
    addresses: list[NetworkAddress] | None = None,
) -> list[NetworkAddress]:
    """Return active LAN and Tailscale routes that can accept mobile pairing."""
    discovered = list(addresses if addresses is not None else discover_ipv4_addresses())
    return [
        item
        for item in discovered
        if item.kind in {"usb", "wifi", "ethernet", "tailscale", "network"}
    ]


def choose_advertise_host(preferred: str | None = None) -> str:
    if preferred:
        return preferred
    addresses = pairing_ipv4_addresses()
    if addresses:
        route = next((item for item in addresses if item.route_preferred), addresses[0])
        return route.address
    return default_ipv4_source() or "127.0.0.1"
