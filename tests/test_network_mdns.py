from __future__ import annotations

import socket
from types import SimpleNamespace

import pytest

from praxis.mdns import MdnsAdvertiser
from praxis.network import (
    NetworkAddress,
    _annotate_route_conflicts,
    _linux_route_metrics,
    choose_advertise_host,
    classify_network_interface,
    discover_ipv4_addresses,
    pairing_ipv4_addresses,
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
        ("tailscale0", "tailscale"),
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


def test_linux_route_metrics_and_overlapping_interfaces_are_annotated(tmp_path) -> None:
    route_file = tmp_path / "route"
    route_file.write_text(
        "Iface Destination Gateway Flags RefCnt Use Metric Mask MTU Window IRTT\n"
        "enp2s0 0000A8C0 00000000 0001 0 0 100 00FCFFFF 0 0 0\n"
        "wlp3s0 0000A8C0 00000000 0001 0 0 600 00FCFFFF 0 0 0\n",
        encoding="ascii",
    )
    addresses = [
        NetworkAddress("wlp3s0", "192.168.3.180", "wifi", 22, "192.168.0.0/22"),
        NetworkAddress("enp2s0", "192.168.2.36", "ethernet", 22, "192.168.0.0/22"),
    ]

    annotated = _annotate_route_conflicts(addresses, _linux_route_metrics(route_file))

    wifi, ethernet = annotated
    assert wifi.route_metric == 600
    assert wifi.route_preferred is False
    assert ethernet.route_metric == 100
    assert ethernet.route_preferred is True
    assert wifi.conflicting_interfaces == ("enp2s0", "wlp3s0")


def test_default_advertise_host_uses_the_os_preferred_overlapping_route(monkeypatch) -> None:
    monkeypatch.setattr(
        "praxis.network.discover_ipv4_addresses",
        lambda: [
            NetworkAddress(
                "wlp3s0",
                "192.168.3.180",
                "wifi",
                22,
                "192.168.0.0/22",
                600,
                False,
                ("enp2s0", "wlp3s0"),
            ),
            NetworkAddress(
                "enp2s0",
                "192.168.2.36",
                "ethernet",
                22,
                "192.168.0.0/22",
                100,
                True,
                ("enp2s0", "wlp3s0"),
            ),
        ],
    )

    assert choose_advertise_host() == "192.168.2.36"


def test_pairing_routes_include_lan_and_tailscale_but_exclude_other_virtual_routes() -> None:
    addresses = [
        NetworkAddress("wlp3s0", "192.168.3.180", "wifi", 22, "192.168.0.0/22"),
        NetworkAddress("enp2s0", "192.168.2.36", "ethernet", 22, "192.168.0.0/22"),
        NetworkAddress("tailscale0", "100.84.152.65", "tailscale", 32, "100.84.152.65/32"),
        NetworkAddress("wg0", "10.20.0.2", "vpn", 24, "10.20.0.0/24"),
        NetworkAddress("docker0", "172.17.0.1", "virtual", 16, "172.17.0.0/16"),
    ]

    assert [item.address for item in pairing_ipv4_addresses(addresses)] == [
        "192.168.3.180",
        "192.168.2.36",
        "100.84.152.65",
    ]


def test_macos_tailscale_address_is_recognized_on_utun(monkeypatch) -> None:
    def ipv4(address: str, netmask: str = "255.255.255.255"):
        return SimpleNamespace(family=socket.AF_INET, address=address, netmask=netmask)

    monkeypatch.setattr(
        "praxis.network.psutil.net_if_addrs",
        lambda: {"utun5": [ipv4("100.84.152.65")]},
    )
    monkeypatch.setattr(
        "praxis.network.psutil.net_if_stats",
        lambda: {"utun5": SimpleNamespace(isup=True)},
    )

    routes = discover_ipv4_addresses()

    assert [(item.interface, item.address, item.kind) for item in routes] == [
        ("utun5", "100.84.152.65", "tailscale")
    ]
