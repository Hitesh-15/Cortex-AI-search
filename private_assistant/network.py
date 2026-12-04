"""Tailscale CGNAT and loopback network binding & request IP isolation."""

from __future__ import annotations

import ipaddress


TAILSCALE_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")
LOOPBACK_V4_NET = ipaddress.ip_network("127.0.0.0/8")
LOOPBACK_V6 = ipaddress.ip_address("::1")
RFC1918_NETS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
)


def is_loopback_ip(ip_str: str) -> bool:
    clean = (ip_str or "").strip().lower()
    if clean == "localhost":
        return True
    try:
        addr = ipaddress.ip_address(clean)
        return addr in LOOPBACK_V4_NET or addr == LOOPBACK_V6 or addr.is_loopback
    except ValueError:
        return False


def is_tailscale_ip(ip_str: str) -> bool:
    clean = (ip_str or "").strip()
    try:
        addr = ipaddress.ip_address(clean)
        return isinstance(addr, ipaddress.IPv4Address) and (addr in TAILSCALE_CGNAT_NET)
    except ValueError:
        return False


def is_rfc1918_ip(ip_str: str) -> bool:
    clean = (ip_str or "").strip()
    try:
        addr = ipaddress.ip_address(clean)
        return isinstance(addr, ipaddress.IPv4Address) and any(addr in net for net in RFC1918_NETS)
    except ValueError:
        return False


def validate_bind_host(host: str, allow_unsafe_bind: bool = False) -> str:
    """
    Allow only loopback (127.0.0.1/localhost/::1) or a Tailscale CGNAT IP (100.64.0.0/10).
    Refuse 0.0.0.0 or public internet IPs unless allow_unsafe_bind=True.
    """
    clean = (host or "127.0.0.1").strip()
    if clean == "0.0.0.0" or clean == "::":
        if allow_unsafe_bind:
            return clean
        raise ValueError(
            "Refusing to bind to 0.0.0.0 (public/all interfaces). "
            "Set CORTEX_HOST to 127.0.0.1 or your Tailscale 100.x.y.z IP in .env."
        )
    if is_loopback_ip(clean) or is_tailscale_ip(clean):
        return clean
    if allow_unsafe_bind:
        return clean
    raise ValueError(
        f"Refusing non-Tailscale bind host `{clean}`. Use 127.0.0.1 or your Tailscale 100.64.0.0/10 IP."
    )


def is_client_ip_allowed(client_ip: str, allow_lan: bool = False) -> bool:
    """Only accept requests from loopback (127.0.0.1/::1) or Tailscale CGNAT (100.64.0.0/10)."""
    clean = (client_ip or "").strip()
    if is_loopback_ip(clean) or is_tailscale_ip(clean):
        return True
    if allow_lan and is_rfc1918_ip(clean):
        return True
    return False
