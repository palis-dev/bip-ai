"""Endereços de acesso do servidor doméstico, sem serviços externos."""

from __future__ import annotations

import ipaddress
import socket
from functools import lru_cache
from urllib.parse import urlsplit


def http_url(host: str, port: int) -> str:
    host = f"[{host}]" if ":" in host and not host.startswith("[") else host
    return f"http://{host}:{port}"


@lru_cache(maxsize=1)
def lan_addresses() -> tuple[str, ...]:
    """Descobre IPv4 locais. UDP connect consulta a rota; não envia pacotes."""
    candidates: set[str] = set()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("192.0.2.1", 9))
            candidates.add(sock.getsockname()[0])
    except OSError:
        pass
    try:
        candidates.update(item[4][0] for item in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET))
    except OSError:
        pass
    result = []
    for address in candidates:
        ip = ipaddress.ip_address(address)
        if ip.is_private and not (ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast):
            result.append(address)
    return tuple(sorted(result))


def connection_info(host: str, port: int, *, demo: bool = False, current_url: str | None = None) -> dict:
    wildcard = host in {"0.0.0.0", "::", ""}
    local_host = "::1" if host == "::" else "127.0.0.1" if wildcard else host
    loopback = host.lower() == "localhost"
    try:
        loopback = loopback or ipaddress.ip_address(host).is_loopback
    except ValueError:
        pass
    urls = [http_url(address, port) for address in lan_addresses()] if host in {"0.0.0.0", ""} else []
    if not wildcard and not loopback:
        urls = [http_url(host, port)]
    return {
        "hostname": socket.gethostname(), "port": port, "local_url": http_url(local_host, port),
        "lan_urls": urls, "current_url": current_url, "lan_enabled": not loopback,
        "demo": demo, "shared_conversation": True,
    }


def same_origin(origin: str, request_url: str) -> bool:
    """Compara scheme, host e porta; rejeita Origin null e URLs malformadas."""
    def key(value: str) -> tuple[str, str, int]:
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("origem inválida")
        if parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
            raise ValueError("origem inválida")
        return parsed.scheme, parsed.hostname.lower(), parsed.port or (443 if parsed.scheme == "https" else 80)

    try:
        return key(origin) == key(request_url)
    except ValueError:
        return False
