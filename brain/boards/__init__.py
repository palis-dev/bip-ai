"""Placas: os microcontroladores (ESP32/ESP8266) e sensores da casa — cadastro, gravação pela USB, Wi‑Fi e quem está online."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from .link import AUTOTESTE_SIG, BoardsLink, sign, split_signed
from .manager import ERRORS, BoardError, BoardManager
from .registry import ID_RE, ROLES, Board, BoardRegistry, WifiVault
from .usb import PortGuard, UsbPort, list_usb

if TYPE_CHECKING:
    from brain.config import Settings

__all__ = ["AUTOTESTE_SIG", "Board", "BoardError", "BoardManager", "BoardRegistry", "BoardsLink", "ERRORS", "ID_RE", "PortGuard", "ROLES", "UsbPort",
           "WifiVault", "build_boards", "list_usb", "sign", "split_signed"]


def build_boards(settings: "Settings", sim: Any = None) -> tuple[BoardManager | None, str]:
    """O gerente das placas pela configuração (`ROBO_BOARDS_ENABLED=false` desliga) e a frase para o banner.

    Os arquivos ficam em `<pasta do banco>/casa/`: `placas.json`, `wifi.json` e `placas.lock`. Com `ROBO_BOARDS_FAKE=true`
    a USB, a placa e o esptool são de mentira (`brain/boards/fake.py`) e os arquivos vão para `casa/mentira/`, para a
    demonstração não tocar no cadastro nem no Wi‑Fi de verdade."""
    port = int(getattr(settings, "boards_port", 8268) or 0)
    if not getattr(settings, "boards_enabled", True) or port <= 0:
        return None, "placas: desligadas"
    from .flash import OFF, Flasher, Tools, find_tools

    fake = bool(getattr(settings, "boards_fake", False))
    home = Path(settings.db_path).expanduser().parent / "casa"
    if fake:
        home = home / "mentira"
    registry = BoardRegistry(home / "placas.json")
    vault = WifiVault(home / "wifi.json")
    link = BoardsLink(registry, port)
    if getattr(settings, "radar_enabled", True):
        from .radar import WifiRadar

        link.radar = WifiRadar(registry, router_place=str(getattr(settings, "radar_router_place", "") or ""))
    guard = PortGuard(sim, settings)
    opener = comports = board = None
    if fake:
        from .fake import FAKE_PORT, FakeNodeBoard, FakeRunner, fake_comports, fake_flasher, fake_opener

        board = FakeNodeBoard(kind="muda", heartbeat=True)  # depois de "gravada" e configurada, manda batimentos de verdade no loopback
        board.wander = True  # o sinal dela balança de tempos em tempos: o radar tem o que mostrar
        flasher = fake_flasher(board, home / "pronto", runner=FakeRunner(board, step_s=0.08), comports=fake_comports)
        plug = fake_opener({FAKE_PORT: board})

        def opener(name: str, baud: int = 115200) -> object:
            ssid = vault.info()["ssid"]
            if ssid:
                board.sees(ssid)  # a placa de mentira "enxerga" a rede que o dono guardou
            return plug(name, baud)

        comports = fake_comports
    else:
        flasher = Flasher(Tools(None, note="procurando o esptool"))
    manager = BoardManager(settings, registry, vault, link, guard, flasher, opener=opener, comports=comports, lock_path=home / "placas.lock")
    if board is not None:
        manager.on_close.append(board.unplug)
    else:
        # o esptool do PlatformIO leva segundos só para dizer a versão: a procura fica numa thread, fora da partida do Bip
        manager.find_tools_later(lambda: find_tools(settings))
    gas = getattr(getattr(sim, "gas", None), "link", None)
    if gas is not None:
        manager.attach_gas(gas)
    count = len(registry.list())
    notes = [f"placas (bip-node): ouvindo a porta UDP {port}", f"{count} no cadastro" if count else "nenhuma no cadastro ainda"]
    if link.radar is not None:
        notes.append("radar de pessoas pelo Wi‑Fi ligado (/radar)")
    if fake:
        notes.append("placa de mentira na USB (ROBO_BOARDS_FAKE)")
    elif str(getattr(settings, "boards_esptool", "auto") or "auto").strip().lower() in OFF:
        notes.append("gravação desligada (ROBO_BOARDS_ESPTOOL=off)")
    elif not flasher.status()["firmware_ready"]:
        notes.append("sem firmware pronto: rode ./scripts/placas-firmware")
    if not manager.usb_owner:
        notes.append("outro Bip neste notebook cuida da USB")
    return manager, " · ".join(notes)
