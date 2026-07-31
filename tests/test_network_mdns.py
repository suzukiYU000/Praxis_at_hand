from __future__ import annotations

import socket
from types import SimpleNamespace

import pytest

from praxis.mdns import MdnsAdvertiser
from praxis.network import (
    NetworkAddress,
    classify_network_interface,
    discover_ipv4_addresses,
)


def test_mdns_without_addresses_fails_safely() -> None:
    advertiser = MdnsAdvertiser(
        hostname="praxis-test",
        port=8765,
        addresses=[],
        display_name="Praxis",
    )
    status = advertiser.start()
    assert status.supported is False
    assert status.hostname == "praxis-test.local"
    advertiser.stop()


def test_mdns_host_is_stable() -> None:
    advertiser = MdnsAdvertiser(
        hostname="praxis-abc123",
        port=8765,
        addresses=[NetworkAddress(interface="wlan0", address="192.168.1.10", kind="wifi")],
        display_name="Praxis",
    )
    assert advertiser.host == "praxis-abc123.local"


@pytest.mark.parametrize(
    ("interface", "expected"),
    [
        ("enx127dc85f924d", "usb"),
        ("ipheth0", "usb"),
        ("wlp4s0", "wifi"),
        ("Wi-Fi", "wifi"),
        ("enp2s0", "ethernet"),
        ("Ethernet 2", "ethernet"),
        ("tailscale0", "vpn"),
        ("wg0", "vpn"),
        ("docker0", "virtual"),
        ("vmnet8", "virtual"),
        ("mystery0", "network"),
    ],
)
def test_interface_classification(interface: str, expected: str) -> None:
    assert classify_network_interface(interface) == expected


def test_discovery_keeps_active_routes_and_skips_down_interfaces(monkeypatch) -> None:
    def ipv4(address: str, netmask: str = "255.255.255.0"):
        return SimpleNamespace(family=socket.AF_INET, address=address, netmask=netmask)

    monkeypatch.setattr(
        "praxis.network.psutil.net_if_addrs",
        lambda: {
            "wlp4s0": [ipv4("192.168.3.76", "255.255.252.0")],
            "enx127dc85f924d": [ipv4("172.20.10.10", "255.255.255.240")],
            "docker0": [ipv4("172.17.0.1")],
            "lo": [ipv4("127.0.0.1")],
        },
    )
    monkeypatch.setattr(
        "praxis.network.psutil.net_if_stats",
        lambda: {
            "wlp4s0": SimpleNamespace(isup=True),
            "enx127dc85f924d": SimpleNamespace(isup=True),
            "docker0": SimpleNamespace(isup=False),
            "lo": SimpleNamespace(isup=True),
        },
    )

    routes = discover_ipv4_addresses()

    assert [(item.kind, item.interface, item.address, item.prefix_length) for item in routes] == [
        ("usb", "enx127dc85f924d", "172.20.10.10", 28),
        ("wifi", "wlp4s0", "192.168.3.76", 22),
    ]
