"""Anuncia o Bip na rede de casa por mDNS/Bonjour: `bip.local` passa a apontar para o notebook.

iPhone, iPad e Macs resolvem `.local` sozinhos; Android e Windows recentes também (quando não, o QR usa o IP).
Opcional: sem o pacote `zeroconf`, o Bip segue acessível pelo IP e pelo nome Bonjour do próprio notebook.
"""

from __future__ import annotations

import socket


class Advertiser:
    def __init__(self, alias: str, ips: list[str], http_port: int, https_port: int | None, robot: str = "Bip") -> None:
        self.alias, self.ips, self.http_port, self.https_port, self.robot = alias, ips, http_port, https_port, robot
        self._zc = None
        self._infos: list = []
        self.error: str | None = None

    def start(self) -> bool:
        try:
            from zeroconf import IPVersion, ServiceInfo, Zeroconf
        except ImportError:
            self.error = "pacote zeroconf não instalado (pip install zeroconf)"
            return False
        if not self.ips:
            self.error = "sem IP na rede local"
            return False
        try:
            self._zc = Zeroconf(ip_version=IPVersion.V4Only)
            addrs = [socket.inet_aton(ip) for ip in self.ips]
            server = f"{self.alias}.local."
            services = [("_http._tcp.local.", self.http_port, {"path": "/"})]
            if self.https_port:
                services.append(("_https._tcp.local.", self.https_port, {"path": "/"}))
            for stype, port, props in services:
                info = ServiceInfo(stype, f"{self.robot}.{stype}", addresses=addrs, port=port, properties=props, server=server)
                self._zc.register_service(info, allow_name_change=True)
                self._infos.append(info)
            return True
        except Exception as exc:  # noqa: BLE001 - mDNS é conveniência: nunca impede o Bip de subir
            self.error = f"{type(exc).__name__}: {exc}"
            self.stop()
            return False

    def stop(self) -> None:
        if self._zc is None:
            return
        try:
            for info in self._infos:
                self._zc.unregister_service(info)
            self._zc.close()
        except Exception:  # noqa: BLE001
            pass
        self._zc = None
        self._infos = []
