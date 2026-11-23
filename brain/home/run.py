"""O Bip em casa: o notebook vira o servidor e qualquer aparelho da rede abre o Bip no navegador.

    ./scripts/bip                  # cérebro real (Ollama), câmera do notebook, HTTPS, bip.local
    ./scripts/bip --fake           # cérebro falso (sem Ollama), para ver o app
    ./scripts/bip --sem-camera     # sem a câmera do notebook (um aparelho pode emprestar a dele)

Sobe:
- o cérebro + event loop + percepção (câmera do notebook e/ou de um aparelho) + visão contínua + corpo emulado;
- o app em http://<ip>:8765 (texto) e https://<ip>:8443 (voz e câmera: precisam de conexão segura), e `bip.local`;
- o painel completo do dono em /painel;
- o terminal continua aceitando os comandos "/" do simulador.
Sem cadastro: qualquer aparelho da rede de casa abre o Bip direto. Quem está falando, o Bip vê pela câmera do aparelho;
de quem é cada aparelho, ele descobre conversando ("esse celular é meu") e olhando.
"""

from __future__ import annotations

import argparse
import os
import sys
import threading
import time
from pathlib import Path

from rich.console import Console
from rich.markup import escape

console = Console()


def _serve(app, host: str, port: int, *, ssl: tuple[Path, Path] | None = None, name: str = "http"):
    import uvicorn

    kw: dict = {}
    if ssl is not None:
        kw.update(ssl_certfile=str(ssl[0]), ssl_keyfile=str(ssl[1]))
    config = uvicorn.Config(app, host=host, port=port, log_level="warning", access_log=False, timeout_graceful_shutdown=2, **kw)
    server = uvicorn.Server(config)
    err: dict = {}

    def run() -> None:
        try:
            server.run()
        except BaseException as exc:  # noqa: BLE001 - porta ocupada etc.: o banner mostra
            err["exc"] = exc

    th = threading.Thread(target=run, name=f"web-{name}", daemon=True)
    th.start()
    t0 = time.time()
    while time.time() - t0 < 8 and not server.started and th.is_alive():
        time.sleep(0.05)
    if not server.started:
        raise RuntimeError(f"não subiu na porta {port}: {err.get('exc') or 'tempo esgotado'}")
    return server


def _port_free(port: int) -> bool:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("0.0.0.0", port))
            return True
        except OSError:
            return False


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="bip", description="o Bip em casa: o notebook é o servidor, qualquer aparelho abre o app")
    ap.add_argument("--fake", action="store_true", help="cérebro falso (sem Ollama)")
    ap.add_argument("--sem-camera", action="store_true", help="não usa a câmera do notebook")
    ap.add_argument("--camera", type=int, default=None, help="índice da câmera do notebook")
    ap.add_argument("--porta", type=int, default=None, help="porta HTTP (padrão ROBO_WEB_PORT=8765)")
    ap.add_argument("--porta-segura", type=int, default=None, help="porta HTTPS (padrão ROBO_HOME_HTTPS_PORT=8443)")
    ap.add_argument("--sem-https", action="store_true", help="só HTTP (sem voz nem câmera nos outros aparelhos)")
    ap.add_argument("--sem-mdns", action="store_true", help="não anuncia bip.local na rede")
    ap.add_argument("--sem-corpo", action="store_true")
    ap.add_argument("--falar-aqui", action="store_true", help="o notebook também fala as respostas pelo próprio alto-falante")
    ap.add_argument("--abrir", action="store_true", help="abre o app no navegador do notebook")
    ap.add_argument("--session", default=None)
    ap.add_argument("--db", default=None)
    args = ap.parse_args(argv)

    from brain.cli import build_fake_agent
    from brain.config import load_settings
    from brain.core.agent import build_agent
    from brain.sim.camera import Camera, open_camera
    from brain.sim.perception import Perception, build_engine
    from brain.sim.run import Simulator
    from brain.sim.voice import NullTTS, build_tts
    from brain.web.app import create_app
    from brain.web.events import EventBus

    from .api import HomeContext
    from .certs import ensure_certs
    from .devices import DeviceRegistry
    from .eyes import EyesHub
    from .mdns import Advertiser
    from .net import host_names, lan_ips
    from .sight import SightHub
    from .speech import ServerSpeech

    overrides: dict = {}
    if args.db:
        overrides["db_path"] = args.db
    if args.camera is not None:
        overrides["camera_index"] = args.camera
    s = load_settings(**overrides)
    http_port = args.porta or s.web_port
    https_port = args.porta_segura or int(os.environ.get("ROBO_HOME_HTTPS_PORT", "8443"))
    alias = os.environ.get("ROBO_HOME_NAME", "bip").strip().lower() or "bip"

    console.print(f"[bold]{s.robot_name} em casa[/] · subindo o cérebro…")
    session = args.session or "casa"  # sessão fixa: a conversa recente continua depois de reiniciar
    agent = build_fake_agent(s, session) if args.fake else build_agent(s, session_id=session)
    data_home = Path(s.db_path).expanduser().parent / "casa"
    registry = DeviceRegistry(data_home / "aparelhos.json")
    ips = lan_ips()
    names = host_names(alias)

    certs = None
    cert_msg = ""
    if not args.sem_https:
        try:
            certs = ensure_certs(data_home / "certs", names, ips, robot=s.robot_name)
            cert_msg = "certificado da casa renovado" if certs.renewed else "certificado da casa ok"
        except ImportError:
            cert_msg = "HTTPS desligado: falta o pacote cryptography (pip install cryptography)"
        except Exception as exc:  # noqa: BLE001
            cert_msg = f"HTTPS desligado: {exc}"

    # olhos: a câmera do notebook (se houver) + a de um aparelho que empresta
    engine, engine_msg = build_engine(s.face_det_model, s.face_rec_model, s.face_score_threshold)
    local_cam = None
    camera_msg = "câmera do notebook desligada (--sem-camera)"
    if not args.sem_camera:
        cam, camera_msg = open_camera(s.camera_index, s.camera_width, s.camera_height)
        local_cam = cam if isinstance(cam, Camera) else None
    eyes = EyesHub(local=local_cam)
    if local_cam is None:  # só olhos emprestados (2–4 quadros/s): reconhece mais rápido com menos quadros
        s.sim_detect_every_n_frames = 1
        s.face_debounce_frames = 2
        s.face_absence_frames = 10
    perception = Perception(engine, match_threshold=s.face_match_threshold, debounce_frames=s.face_debounce_frames,
                            absence_frames=s.face_absence_frames, cooldown_s=s.presence_cooldown_s)
    n_faces = perception.reload_faces(agent.store)

    tts = NullTTS()
    if args.falar_aqui:
        tts, _ = build_tts(s.tts_backend, s.tts_voice, s.tts_rate, s.piper_model)
    sim = Simulator(agent, perception, eyes, s, window=None, recorder=None, stt=None, tts=tts, proactive=False,
                    describe_unknown=s.vision_describe_unknown and not args.fake, debug=False)
    sim.quit_on_eof = False  # servidor: sem terminal (stdin fechado) não é motivo para desligar
    # quem fala pela voz (voz local dos aparelhos): as mesmas amostras de voz do simulador
    voice_id_msg = ""
    try:
        from brain.sim.voiceid import VoiceIdentifier, build_speaker_engine

        voice_engine, voice_id_msg = build_speaker_engine(s)
        if voice_engine is not None:
            agent.voiceid = VoiceIdentifier(agent, voice_engine, s)
    except Exception as exc:  # noqa: BLE001 - opcional
        voice_id_msg = f"voz de quem fala: desligada ({exc})"
    face_msg = ""
    from brain.mesh.link import build_mesh, mesh_ports, reserve_for

    if s.body_enabled and not args.sem_corpo:
        from brain.body import build_body_driver, build_face

        driver, _ = build_body_driver(s)
        face, face_msg = build_face(s, exclude=mesh_ports(s))
        body = sim.enable_body(driver, face)
        body.telemetry_hz = 10.0  # os aparelhos desenham o corpo com a pose real, 10× por segundo
    from brain.body import build_gas, build_touch

    touch_link, touch_msg = build_touch(s, sim.body.face if sim.body is not None else None, exclude=mesh_ports(s))
    sim.enable_touch(touch_link)
    gas_link, gas_msg = build_gas(s)
    sim.enable_gas(gas_link)
    try:  # a placa LoRa (Heltec com Meshtastic): o rádio do Bip que funciona sem internet
        mesh_link, mesh_msg = build_mesh(s, reserve=reserve_for(sim))
    except Exception as exc:  # noqa: BLE001 - opcional: o Bip sobe sem ela
        mesh_link, mesh_msg = None, f"malha LoRa: desligada ({type(exc).__name__})"
    sim.enable_mesh(mesh_link)
    try:
        from brain.boards import build_boards

        boards, boards_msg = build_boards(s, sim)
    except Exception as exc:  # noqa: BLE001 - as placas são opcionais: o Bip sobe sem elas
        boards, boards_msg = None, f"placas: desligadas ({type(exc).__name__})"
    sim.enable_boards(boards)  # o painel acha o gerente em `sim.boards` a cada pedido; o `sim.run()` o fecha no fim

    speech = ServerSpeech(s)
    sim.speech_server = speech  # a voz do microfone da placa da malha usa o mesmo Whisper dos aparelhos
    bus = EventBus()
    # a câmera de cada aparelho: um detector próprio (o do laço de percepção não é dividido entre threads)
    device_engine = engine
    if getattr(engine, "recognizes", False):
        device_engine, _ = build_engine(s.face_det_model, s.face_rec_model, s.face_score_threshold)
    hub = SightHub(agent, s, registry, perception, device_engine, publish=lambda k, d: bus.publish(k, d))
    sim.linker.on_enroll = lambda _e: hub.faces_changed()  # rosto guardado pela câmera do notebook vale para os aparelhos também
    primary = ips[0] if ips else "127.0.0.1"
    http_url = f"http://{primary}:{http_port}"
    https_url = f"https://{primary}:{https_port}" if certs else None
    ctx = HomeContext(registry=registry, hub=hub, eyes=eyes, certs=certs, http_url=http_url, https_url=https_url,
                      lan_urls=[f"http://{ip}:{http_port}" for ip in ips], speech=speech,
                      trusted_ips=set(ips) if os.environ.get("ROBO_HOME_TRUST_SELF", "1") != "0" else set())
    app = create_app(agent, sim=sim, bus=bus, home=ctx)
    sim.events = bus
    sim.panel_url = https_url or http_url
    if agent.tools is not None:  # lembretes e recados também saem falados no notebook
        agent.tools.announcers.append(lambda p: sim.announce(p["text"]) if p.get("speak") and p.get("text") else None)
        if getattr(agent.tools, "watch", None) is not None:  # o que as vigias das câmeras veem aparece no terminal
            agent.tools.watch.on_note = lambda text: sim.out.put(("msg", f"[dim]{escape(text)}[/]"))

    servers = []
    for port in (http_port, https_port):
        if not _port_free(port):
            console.print(f"[red]a porta {port} está ocupada (outro Bip rodando? ./scripts/robo-sim com painel?). Feche e tente de novo.[/]")
            return
    try:
        servers.append(_serve(app, "0.0.0.0", http_port, name="http"))
        if certs:
            servers.append(_serve(app, "0.0.0.0", https_port, ssl=(certs.cert, certs.key), name="https"))
    except RuntimeError as exc:
        console.print(f"[red]{escape(str(exc))}[/]")
        for srv in servers:
            srv.should_exit = True
        return

    adv = None
    if not args.sem_mdns:
        adv = Advertiser(alias, ips, http_port, https_port if certs else None, robot=s.robot_name)
        if adv.start():
            ctx.mdns = f"{alias}.local"

    if s.vision_stream_enabled and not args.fake:
        sim.vision.start()
    if not args.fake:
        speech.warm_up()
    agent.start_background()

    # ---- banner
    cams_msg = getattr(agent.tools, "cameras_msg", "") if agent.tools is not None else ""
    best = f"https://{ctx.mdns}:{https_port}" if (ctx.mdns and certs) else (https_url or http_url)
    console.print()
    console.print(f"  [bold]{s.robot_name} está no ar.[/] Abra em qualquer aparelho da casa (mesmo Wi‑Fi) — sem cadastro:")
    console.print(f"    [bold cyan]{best}[/]" + (f"   ·   {https_url}" if https_url and best != https_url else ""))
    console.print(f"    só texto (sem certificado): {http_url}")
    try:
        import segno

        qr = segno.make(https_url or http_url, error="l")
        console.print("  ou aponte a câmera do celular:")
        qr.terminal(compact=True, border=1)
    except Exception:  # noqa: BLE001
        pass
    console.print(f"  [dim]quem fala, o {s.robot_name} vê pela câmera do aparelho; de quem é cada aparelho, ele descobre conversando "
                  f"(\"esse celular é meu\") e olhando[/]")
    console.print(f"  painel do dono: {http_url}/painel (neste notebook: http://localhost:{http_port}/painel)")
    console.print(f"  [dim]{escape(cert_msg)} · {escape(camera_msg)} · {escape(engine_msg)} · {n_faces} rosto(s) · "
                  f"voz: {'natural (OpenAI Realtime) + ' if s.openai_api_key else ''}local ({'Whisper' if speech.stt_available else 'navegador'}) · "
                  f"{'bip.local anunciado' if ctx.mdns else ('mDNS: ' + escape(adv.error or 'desligado') if adv else 'mDNS desligado')}"
                  f"{' · ' + escape(voice_id_msg) if voice_id_msg else ''}"
                  f"{' · ' + escape(face_msg) if face_msg else ''} · {escape(touch_msg)} · {escape(gas_msg)} · {escape(mesh_msg)} · {escape(boards_msg)}"
                  f"{' · ' + escape(cams_msg) if cams_msg else ''}[/]")
    if getattr(agent, "embed_warning", None):
        console.print(f"  [bold yellow]atenção:[/] {escape(agent.embed_warning)}")
    if certs:
        console.print("  [dim]primeira vez num iPhone/iPad? no app, toque em “Ativar” (instala o certificado da casa e libera o microfone)[/]")
    console.print()
    if args.abrir:
        import webbrowser

        webbrowser.open(f"http://localhost:{http_port}/")

    try:
        sim.run()  # laço principal: percepção, entregas, corpo (sem janela)
    finally:
        if adv is not None:
            adv.stop()
        for srv in servers:
            srv.should_exit = True
        eyes.close()
        registry.flush()
        time.sleep(0.3)
    if sim.restart_reason:
        from brain.selfcode.service import exit_for_restart

        console.print(f"[bold]{s.robot_name}: já volto com o código novo… 🔧[/]")
        exit_for_restart("brain.home.run", [a for a in sys.argv[1:] if a != "--abrir"])


if __name__ == "__main__":
    main(sys.argv[1:])
