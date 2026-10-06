"""Endereços do notebook na rede de casa."""

from __future__ import annotations

import ipaddress
import socket


def _private(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return a.version == 4 and a.is_private and not a.is_loopback and not a.is_link_local


def primary_ip() -> str | None:
    """IP pelo qual o notebook sai para a rede (sem mandar pacote nenhum)."""
    for target in ("192.168.0.1", "10.255.255.255", "8.8.8.8"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect((target, 1))
                ip = s.getsockname()[0]
                if _private(ip):
                    return ip
        except OSError:
            continue
    return None


def lan_ips() -> list[str]:
    ips: list[str] = []
    first = primary_ip()
    if first:
        ips.append(first)
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if _private(ip) and ip not in ips:
                ips.append(ip)
    except OSError:
        pass
    return ips


def host_names(alias: str = "bip") -> list[str]:
    """Nomes pelos quais o notebook responde: bip.local (anunciado pelo Bip), o nome Bonjour do Mac e localhost."""
    names = [f"{alias}.local"]
    try:
        h = socket.gethostname().strip().rstrip(".")
    except OSError:
        h = ""
    if h:
        local = h if h.endswith(".local") else f"{h.split('.')[0]}.local"
        if local not in names:
            names.append(local)
    names.append("localhost")
    return names


def is_loopback(host: str | None) -> bool:
    if not host:
        return False
    if host in ("localhost", "testclient-local"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False
