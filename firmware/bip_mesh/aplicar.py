"""Aplica a modificação do Bip no código do Meshtastic: copia a tela do rosto e a ligação com o Bip (src/) e faz as
poucas alterações nos arquivos deles para a tela entrar na lista, ganhar menu, reagir às mensagens e obedecer ao Bip.

Cada alteração procura um trecho exato do código original e confere que ele aparece uma vez só. Se uma versão nova
do Meshtastic mudar esse trecho, o script para e diz qual foi, em vez de aplicar pela metade. As alterações partem
sempre do arquivo original (o do git do Meshtastic, `git show HEAD:arquivo`): rodar de novo, ou depois de mudar a
modificação, refaz tudo do zero em vez de aplicar por cima. Uso:  python aplicar.py CAMINHO_DO_MESHTASTIC
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
MARK = "BIP"  # todo trecho inserido leva este marcador num comentário

# (arquivo, trecho original que serve de âncora, o que entra, "antes" ou "depois" da âncora)
EDITS: list[tuple[str, str, str, str]] = [
    # --- a tela entra na lista, na frente da tela inicial
    ("src/graphics/Screen.h", "            uint8_t chirpy = 255;\n", "            uint8_t bip = 255; // BIP: a tela do rosto\n", "depois"),
    ("src/graphics/Screen.h", "        bool chirpy = true;\n", "        bool bip = false; // BIP: a tela do rosto\n", "depois"),
    ("src/graphics/Screen.cpp", '#include "draw/ClockRenderer.h"\n', '#include "draw/BipFace.h" // BIP\n#include "modules/BipLink.h" // BIP\n', "antes"),
    ("src/graphics/Screen.cpp", "#if defined(DISPLAY_CLOCK_FRAME)\n    if (!hiddenFrames.clock) {\n        fsi.positions.clock = numframes;\n",
     "    // BIP: o rosto é a primeira tela\n"
     "    if (!hiddenFrames.bip) {\n"
     "        fsi.positions.bip = numframes;\n"
     "        normalFrames[numframes++] = graphics::BipFace::drawBipFrame;\n"
     "        indicatorIcons.push_back(icon_bip);\n"
     "    }\n\n", "antes"),
    # --- o rosto precisa de mais quadros por segundo que as telas paradas
    ("src/graphics/Screen.cpp", "    if (targetFramerate != desiredFramerate && ui->getUiState()->frameState == FIXED) {\n",
     "    // BIP: com o rosto na tela, anima\n"
     "    if (showingNormalScreen && framesetInfo.positions.bip != 255 && ui->getUiState()->currentFrame == framesetInfo.positions.bip &&\n"
     "        desiredFramerate < graphics::BipFace::FRAMERATE) {\n"
     "        desiredFramerate = graphics::BipFace::FRAMERATE;\n"
     "    }\n\n", "antes"),
    # --- mostrar/esconder e o nome da tela
    ("src/graphics/Screen.cpp", '    if (frameName == "chirpy") {\n        hiddenFrames.chirpy = !hiddenFrames.chirpy;\n    }\n',
     '    if (frameName == "bip") { // BIP\n        hiddenFrames.bip = !hiddenFrames.bip;\n    }\n', "depois"),
    ("src/graphics/Screen.cpp", '    if (frameName == "chirpy")\n        return hiddenFrames.chirpy;\n',
     '    if (frameName == "bip") // BIP\n        return hiddenFrames.bip;\n', "depois"),
    ("src/graphics/Screen.cpp", '    else if (targetIdx == p.chirpy)\n        name = "chirpy";\n',
     '    else if (targetIdx == p.bip) // BIP\n        name = "bip";\n', "depois"),
    # --- chegou mensagem: o rosto reage
    ("src/graphics/Screen.cpp", "            devicestate.has_rx_text_message = true; // Needed to include the message frame\n",
     "            graphics::BipFace::noteMessage();       // BIP: o rosto fica feliz e mexe a boca\n", "depois"),
    # --- toque longo no rosto abre o menu do Bip
    ("src/graphics/Screen.cpp", "                if (this->ui->getUiState()->currentFrame == framesetInfo.positions.home) {\n                    menuHandler::homeBaseMenu();\n",
     "                if (this->ui->getUiState()->currentFrame == framesetInfo.positions.bip) { // BIP\n"
     "                    if (bipEar) // segurou: aos 2 s a placa ouve para o Bip; soltou antes, abre o menu\n"
     "                        bipEar->holdStarted();\n"
     "                    else\n"
     "                        menuHandler::bipBaseMenu();\n"
     "                } else\n", "antes"),
    ("src/graphics/draw/MenuHandler.h", "    static void homeBaseMenu();\n", "    static void bipBaseMenu(); // BIP: o menu da tela do rosto\n", "depois"),
    ("src/graphics/draw/MenuHandler.cpp", "void menuHandler::textMessageMenu()\n",
     "// BIP: o menu da tela do rosto (toque longo): perguntar ao Bip, chamá-lo, recado pronto, modo do rádio, apagar a tela\n"
     "void menuHandler::bipBaseMenu()\n"
     "{\n"
     "    enum optionsNumbers { Back, Casa, Chamar, Recado, Modo, Sleep, enumEnd };\n"
     '    static const char *optionsArray[enumEnd] = {"Voltar", "Como está a casa?", "Chamar o Bip", "Mandar recado", "Modo do rádio",\n'
     '                                                "Apagar a tela"};\n'
     "    BannerOverlayOptions bannerOptions;\n"
     '    bannerOptions.message = "Bip";\n'
     "    bannerOptions.optionsArrayPtr = optionsArray;\n"
     "    bannerOptions.optionsCount = enumEnd;\n"
     "    bannerOptions.bannerCallback = [](int selected) -> void {\n"
     "        if (selected == Casa || selected == Chamar) {\n"
     "            if (!graphics::BipFace::bipOnline() || !bipLinkModule) {\n"
     '                screen->showSimpleBanner("O Bip não está\\nligado na placa", 2500);\n'
     "            } else {\n"
     '                bipLinkModule->ask(selected == Casa ? "casa" : "chamar");\n'
     '                screen->showSimpleBanner(selected == Casa ? "Perguntei ao Bip..." : "Chamei o Bip", 1500);\n'
     "            }\n"
     "        } else if (selected == Recado) {\n"
     "            cannedMessageModule->LaunchWithDestination(NODENUM_BROADCAST);\n"
     "        } else if (selected == Modo) {\n"
     "            menuHandler::menuQueue = menuHandler::RadioPresetPicker;\n"
     "        } else if (selected == Sleep) {\n"
     "            screen->setOn(false);\n"
     "        }\n"
     "    };\n"
     "    screen->showOverlayBanner(bannerOptions);\n"
     "}\n\n", "antes"),
    ("src/graphics/draw/MenuHandler.cpp", '#include "modules/AdminModule.h"\n',
     '#include "graphics/draw/BipFace.h" // BIP\n#include "modules/BipLink.h"       // BIP\n', "antes"),
    # --- a placa obedece ao Bip: o módulo que recebe os comandos dele, e um jeito de pular para a tela do rosto
    ("src/modules/Modules.cpp", '#include "modules/StatusLEDModule.h"\n', '#include "modules/BipLink.h" // BIP: a ligação com o Bip\n', "depois"),
    ("src/modules/Modules.cpp", "    // Example: Put your module here\n",
     "    bipLinkModule = new BipLinkModule(); // BIP: recebe os comandos do Bip pela USB (rosto, fala, alarme)\n", "antes"),
    ("src/graphics/Screen.h", "    bool isScreenOn() { return screenOn; }\n",
     "    // BIP: pula para a tela do rosto (alarme, resposta do Bip)\n"
     "    void focusBip()\n"
     "    {\n"
     "        if (ui && framesetInfo.positions.bip != 255)\n"
     "            ui->switchToFrame(framesetInfo.positions.bip);\n"
     "    }\n", "depois"),
    # --- com o rádio em CORE_PORTNUMS_ONLY (ou EVENT_MODE) o Meshtastic descarta a porta PRIVATE_APP antes dos módulos;
    #     os comandos do Bip, que vêm do cabo para a própria placa, passam assim mesmo
    ("src/mesh/Router.cpp", "        if (shouldIgnoreNonstandardPorts && p->which_payload_variant == meshtastic_MeshPacket_decoded_tag &&\n",
     "        // BIP: os comandos do Bip para a própria placa (vindos do cabo, from == 0) não são \"porta fora do padrão\"\n"
     "        if (p->from == 0 && isToUs(p) && p->which_payload_variant == meshtastic_MeshPacket_decoded_tag &&\n"
     "            p->decoded.portnum == meshtastic_PortNum_PRIVATE_APP)\n"
     "            shouldIgnoreNonstandardPorts = false;\n", "antes"),
    # --- quem fala segurando o botão na tela do rosto passaria dos 3,9 s: o "segurou demais, desliga" não vale para esse aperto
    ("src/modules/SystemCommandsModule.cpp", '#include "SystemCommandsModule.h"\n', '#include "modules/BipLink.h" // BIP\n', "depois"),
    ("src/modules/SystemCommandsModule.cpp", "    case INPUT_BROKER_SHUTDOWN:\n        shutdownAtMsec = millis();\n",
     "    case INPUT_BROKER_SHUTDOWN:\n"
     "        if (bipEar && bipEar->ownsPress()) // BIP: o aperto começou na tela do rosto (segure para falar)\n"
     "            return true;\n", "antes_troca"),
    # --- a placa na bateria, sem o cabo: a API serial se achava conectada por 15 min depois do último pacote e levava
    #     para o cabo vazio o que era do Bip no Wi‑Fi (a fila para os clientes é uma só). 330 s: acima do sinal de vida
    #     da biblioteca meshtastic (300 s), para não ensurdecer um cliente que só escuta; o cabo tirado com o Bip no
    #     Wi‑Fi a prova dele resolve antes (BipLink.cpp, ramo "prova")
    ("src/SerialConsole.cpp", "#define SERIAL_CONNECTION_TIMEOUT (15 * 60) * 1000UL\n",
     "// BIP: 330 s (acima do heartbeat de 300 s da biblioteca); 15 min prendia a fila no cabo depois de tirá-lo\n"
     "#define SERIAL_CONNECTION_TIMEOUT (330 * 1000UL)\n", "antes_troca"),
    ("src/mesh/PhoneAPI.h", "    bool isConnected() { return state != STATE_SEND_NOTHING; }\n",
     "    uint32_t msSinceContact() const { return millis() - lastContactMsec; } // BIP: a serial ficou para trás?\n", "depois"),
    # --- o ícone da tela na barra de navegação
    ("src/graphics/images.h", "const uint8_t icon_home[] PROGMEM = {\n",
     "// BIP: o rosto (dois olhos e um sorriso)\n"
     "const uint8_t icon_bip[] PROGMEM = {\n"
     "    0b00000000, //\n"
     "    0b01100110, //  ██  ██\n"
     "    0b01100110, //  ██  ██\n"
     "    0b01100110, //  ██  ██\n"
     "    0b00000000, //\n"
     "    0b01000010, //  █    █\n"
     "    0b00111100, //   ████\n"
     "    0b00000000  //\n"
     "};\n\n", "antes"),
]

# arquivo nosso → pasta deles
FILES = {"BipFaceCore.h": "src/graphics/draw", "BipFace.h": "src/graphics/draw", "BipFace.cpp": "src/graphics/draw",
         "BipLink.h": "src/modules", "BipLink.cpp": "src/modules"}


def original(root: Path, rel: str) -> str:
    """O arquivo como veio do Meshtastic (o do git), para a modificação partir sempre do zero. Sem git (código baixado
    de outro jeito), o arquivo como está: aí uma alteração que já está lá é pulada."""
    if (root / ".git").exists():
        r = subprocess.run(["git", "-C", str(root), "show", f"HEAD:{rel}"], capture_output=True)
        if r.returncode == 0:
            return r.stdout.decode("utf-8")
    return (root / rel).read_text(encoding="utf-8")


def apply(root: Path) -> list[str]:
    done: list[str] = []
    texts: dict[str, str] = {}
    for rel, anchor, new, where in EDITS:
        text = texts.get(rel)
        if text is None:
            text = texts[rel] = original(root, rel)
        if new in text:
            continue  # já aplicada (código sem git)
        if text.count(anchor) != 1:
            raise SystemExit(f"{rel}: o trecho esperado aparece {text.count(anchor)} vez(es), devia ser 1:\n{anchor}")
        if where == "antes_troca":  # o trecho novo já traz a primeira linha da âncora (um `case`, que não pode repetir)
            first = anchor.split("\n", 1)[0] + "\n"
            texts[rel] = text.replace(anchor, new + anchor[len(first):])
        else:
            texts[rel] = text.replace(anchor, new + anchor if where == "antes" else anchor + new)
        done.append(rel)
    for rel, text in texts.items():  # só grava se todas as alterações couberam
        path = root / rel
        if not path.is_file() or path.read_text(encoding="utf-8") != text:
            path.write_text(text, encoding="utf-8")
    for name, folder in FILES.items():
        dst = root / folder / name
        if not dst.is_file() or dst.read_bytes() != (HERE / "src" / name).read_bytes():
            shutil.copyfile(HERE / "src" / name, dst)  # só copia o que mudou: o PlatformIO não recompila o resto
    return done


SECRET_FILE = Path(os.environ.get("BIP_MESH_SECRET_FILE") or HERE.parent.parent / "data" / "malha" / "segredo")


def write_secret(root: Path) -> None:
    """O segredo desta placa: assina o endereço para onde vai a voz do microfone (ver BipLink.h). Criado na primeira vez
    em data/malha/segredo (o Bip lê o mesmo arquivo), e gravado no firmware como BipSecret.h — fora do git."""
    import secrets as _secrets

    if not SECRET_FILE.is_file() or len(SECRET_FILE.read_text().strip()) < 32:
        SECRET_FILE.parent.mkdir(parents=True, exist_ok=True)
        SECRET_FILE.write_text(_secrets.token_hex(16) + "\n")
        os.chmod(SECRET_FILE, 0o600)
    secret = SECRET_FILE.read_text().strip()
    if not all(c in "0123456789abcdef" for c in secret):
        raise SystemExit(f"{SECRET_FILE}: o segredo deve ser hexadecimal (apague o arquivo para gerar outro)")
    header = f'// gerado pelo aplicar.py a partir de {SECRET_FILE.name}: não compartilhe\n#pragma once\n#define BIP_SECRET "{secret}"\n'
    dst = root / "src/modules/BipSecret.h"
    if not dst.is_file() or dst.read_text() != header:
        dst.write_text(header)


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    root = Path(sys.argv[1]).resolve()
    if not (root / "src/graphics/Screen.cpp").is_file():
        raise SystemExit(f"{root} não parece o código do Meshtastic (falta src/graphics/Screen.cpp)")
    done = apply(root)
    write_secret(root)
    print(f"modificação do Bip aplicada em {root.name}: {len(EDITS)} alterações em {len(set(done))} arquivo(s) deles, {len(FILES)} arquivo(s) nossos")


if __name__ == "__main__":
    main()
