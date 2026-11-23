"""Casa 3D — o perfil de privacidade "só local" vale também para a análise do vídeo.

A análise manda quadros do vídeo (e, com a narração pela OpenAI, o áudio) a um modelo na nuvem. Com o Bip em "só local"
(painel › Personalidade), nada disso sai: a tela diz por quê, a análise não começa, e se o perfil mudar no meio de uma
análise ela para na próxima pergunta ao modelo — sem seguir com cômodos vazios. Um servidor de visão na rede da casa
(ROBO_MAP3D_BASE_URL local) continua valendo: as imagens não saem do notebook/da rede.
"""

import json
import shutil
import socket
import subprocess
import threading
import time
from types import SimpleNamespace as NS

import pytest

from brain.map3d import analyst as analyst_mod
from brain.map3d.analyst import HouseAnalyst
from brain.map3d.errors import Cancelled, MapError, VisionError
from brain.map3d.service import PRIVATE_ONLY, MapService, PrivacyBlocked, _CloudGate, _local_endpoint
from brain.map3d.vision import FakeVision, image_part, text_part

FFMPEG = shutil.which("ffmpeg")


@pytest.fixture
def cloud_settings(settings, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)  # a máquina pode ter a chave: aqui o provedor é sempre a OpenAI
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    monkeypatch.setattr(analyst_mod, "RETRY_WAIT_S", 0.01)
    # o servidor de visão e o da nuvem do .env/ambiente não valem aqui: a visão é a da nuvem, e só ela
    return settings.model_copy(update={"openai_api_key": "sk-teste", "anthropic_api_key": None, "map3d_provider": "auto", "map3d_stt": "off",
                                       "map3d_base_url": None, "cloud_base_url": None, "map3d_model": None})


@pytest.fixture
def offline(monkeypatch):
    """Nenhuma conexão sai do teste (os clientes dos SDKs falam com um transporte de mentira)."""
    def refuse(self, addr):
        raise AssertionError(f"conexão de verdade no teste: {addr}")

    monkeypatch.setattr(socket.socket, "connect", refuse)


def _video(path, seconds: int = 4, *, audio: bool = False):
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=duration={seconds}:size=320x240:rate=10"]
    if audio:
        cmd += ["-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=16000:duration={seconds}", "-af", "volume='between(t,1,2)+between(t,3,3.6)':eval=frame",
                "-c:a", "aac", "-shortest"]
    subprocess.run([*cmd, "-pix_fmt", "yuv420p", str(path)], check=True)
    return path


def _room(name: str, tipo: str) -> dict:
    return {"nome": name, "tipo": tipo, "largura": 4, "profundidade": 3, "moveis": [],
            "aberturas": [{"tipo": "porta", "parede": "entrada", "posicao": 0.5, "largura": 0.8, "leva_a": "rua", "e_entrada": True}]}


def _outline(*ids: str) -> dict:
    return {"nome": "Casa", "comodos": [{"id": rid, "nome": rid.capitalize(), "tipo": rid, "trechos": [[2 * k, 2 * k + 2]],
                                         "entrada": {"de": "rua" if k == 0 else ids[0], "como": "porta"}} for k, rid in enumerate(ids)],
            "percurso": list(ids)}


def _asked(parts: list[dict]) -> str:
    said = " ".join(p.get("text", "") for p in parts if p.get("type") == "text")
    return said.split("DESCREVA AGORA: `", 1)[1].split("`", 1)[0] if "DESCREVA AGORA: `" in said else "roteiro"


def test_local_only_profile_turns_the_analysis_off_and_says_why(cloud_settings, tmp_path):
    svc = MapService(cloud_settings, tmp_path / "casa3d")
    assert svc.status()["vision"]["available"] and svc.status()["cloud"] is True
    svc.cloud_allowed = lambda: False
    st = svc.status()
    assert st["vision"]["available"] is False and st["vision"]["reason"] == PRIVATE_ONLY
    assert st["ready"] is False and st["cloud"] is False
    assert st["vision"]["provider"] == "openai"  # a tela ainda mostra qual modelo seria usado


def test_a_broken_profile_check_counts_as_local_only(cloud_settings, tmp_path):
    svc = MapService(cloud_settings, tmp_path / "casa3d")
    svc.cloud_allowed = lambda: 1 / 0  # na dúvida sobre o perfil, nada sai
    assert svc.status()["vision"]["reason"] == PRIVATE_ONLY


def test_a_vision_server_on_the_home_network_still_works(cloud_settings, tmp_path):
    svc = MapService(cloud_settings.model_copy(update={"map3d_base_url": "http://192.168.0.20:8000/v1"}), tmp_path / "casa3d")
    svc.cloud_allowed = lambda: False
    assert svc.status()["vision"]["available"] is True


@pytest.mark.parametrize("url, local", [
    ("http://localhost:11434/v1", True), ("http://127.0.0.1:8000", True), ("http://10.0.0.5:8000/v1", True),
    ("http://192.168.1.40/v1", True), ("http://gpu.local:8000/v1", True), ("http://[::1]:8000", True), ("192.168.0.9:8000", True),
    ("http://172.16.0.1", True), ("http://169.254.10.1/v1", True), ("http://[fd00::1]:8000", True), ("http://[fe80::1%25en0]:8000", True),
    ("http://[::ffff:192.168.0.1]", True), ("http://0.0.0.0:8000", True),  # 0.0.0.0 como destino é este notebook (ou nem conecta)
    ("https://api.openai.com/v1", False), ("https://meu-servidor.modal.run/v1", False), ("http://8.8.8.8/v1", False), (None, False), ("", False),
    # o que o `ip.is_private` do Python aceitava e leva o pedido para fora: Teredo, NAT64, documentação, testes de rede, reservado
    ("http://[2001:0:4136:e378:8000:63bf:3fff:fdd2]", False), ("http://[64:ff9b:1::808:808]", False), ("http://[2001:db8::1]", False),
    ("http://198.18.0.1", False), ("http://240.0.0.1", False), ("http://[::ffff:8.8.8.8]", False), ("http://100.100.1.1", False),
    ("http://192.168.0.5@api.openai.com/v1", False), ("http://[::1]@api.openai.com/", False), ("http://api.openai.com#.local", False),
    ("http://010.0.0.1", False), ("http://2130706433", False),
])
def test_local_endpoint(url, local):
    assert _local_endpoint(url) is local


def test_adjust_refuses_when_local_only(cloud_settings, tmp_path):
    svc = MapService(cloud_settings, tmp_path / "casa3d")
    meta = svc.create_demo()
    svc.cloud_allowed = lambda: False
    with pytest.raises(MapError, match="só local"):
        svc.adjust(meta["id"], "cozinha", "a geladeira fica do outro lado")
    assert svc.job() is None  # nenhum trabalho começou


def test_the_gate_stops_instead_of_failing_one_room():
    fake = FakeVision(script=[{"ok": 1}, {"ok": 2}])
    allowed = {"v": True}
    gate = _CloudGate(fake, lambda: allowed["v"])
    assert gate.name == fake.name  # o resto do modelo passa direto
    gate.ask("s", [])
    allowed["v"] = False
    with pytest.raises(PrivacyBlocked) as err:
        gate.ask("s", [])
    assert not isinstance(err.value, VisionError)  # VisionError faria o cômodo "falhar" e a análise seguir com ele vazio
    assert len(fake.calls) == 1


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="precisa do ffmpeg")
def test_profile_switched_mid_analysis_stops_before_the_next_frame_leaves(cloud_settings, tmp_path, monkeypatch):
    import brain.map3d.vision as vision_mod

    video = tmp_path / "casa.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=duration=4:size=320x240:rate=10", "-pix_fmt", "yuv420p", str(video)], check=True)
    allowed = {"v": True}
    room = lambda name, tipo: {"nome": name, "tipo": tipo, "largura": 4, "profundidade": 3,  # noqa: E731
                               "aberturas": [{"tipo": "porta", "parede": "entrada", "posicao": 0.5, "largura": 0.8, "leva_a": "rua", "e_entrada": True}], "moveis": []}

    def first_room(_system, _parts):
        allowed["v"] = False  # o dono passa o Bip para "só local" enquanto o modelo descreve a sala
        return room("Sala", "sala")

    fake = FakeVision(script=[{"nome": "Casa", "comodos": [
        {"id": "sala", "nome": "Sala", "tipo": "sala", "trechos": [[0, 2]], "entrada": {"de": "rua", "como": "porta"}},
        {"id": "cozinha", "nome": "Cozinha", "tipo": "cozinha", "trechos": [[2, 4]], "entrada": {"de": "sala", "como": "porta"}}],
        "percurso": ["sala", "cozinha"]}, first_room, room("Cozinha", "cozinha")])
    monkeypatch.setattr(vision_mod, "build_vision", lambda _s: fake)
    s = cloud_settings.model_copy(update={"map3d_parallel": 1, "map3d_max_frames": 20, "map3d_frames_per_room": 4, "map3d_frame_side": 480,
                                          "map3d_room_side": 384})
    svc = MapService(s, tmp_path / "casa3d")
    svc.cloud_allowed = lambda: allowed["v"]
    meta = svc.import_video(video, name="Casa de teste")
    job = svc.wait(60)
    assert job["status"] == "erro" and job["error"] == PRIVATE_ONLY
    assert len(fake.calls) == 2  # o roteiro e a sala; a cozinha não saiu
    assert svc.get(meta["id"])["meta"]["status"] == "erro"
    assert (tmp_path / "casa3d" / meta["id"] / "analise" / "comodo-sala.json").exists()  # "Tentar de novo" continua daqui


def test_only_local_label_is_exactly_when_the_cloud_is_closed():
    """O painel não pode dizer "Só local — nunca consulta a nuvem" num valor em que a nuvem está aberta (era o caso de 11 e 12)."""
    from brain.profile import LOCAL_ONLY_MAX, Profile, profile_options

    for v in range(101):
        p = Profile(intelligence=v)
        assert (p.intelligence_label == "Só local") is (not p.allows_cloud), v
    assert profile_options()["local_only_max"] == LOCAL_ONLY_MAX  # o painel usa o mesmo corte


def test_build_tools_ties_the_map_service_to_the_privacy_profile(settings):
    """A ligação segue o perfil ATUAL: o painel › Personalidade troca o objeto do perfil (`set_profile`), e uma ligação que
    guardasse o perfil de quando o Bip subiu continuaria deixando sair."""
    from brain.cli import build_fake_agent

    agent = build_fake_agent(settings, "privacidade")
    try:
        maps = agent.tools.maps
        assert maps is not None and maps.cloud_allowed() is agent.profile.allows_cloud is True
        old = agent.profile
        agent.set_profile({"intelligence": 5})  # o nível "só local", como o painel muda
        assert agent.profile is not old and maps.cloud_allowed() is False
        agent.set_profile({"intelligence": 50})
        assert maps.cloud_allowed() is True
    finally:
        if agent.tools is not None:
            agent.tools.reminders.stop()
            agent.tools.close()
        agent.store.close()


def test_analyze_refuses_right_away_when_local_only(cloud_settings, tmp_path):
    """No "só local" (com a visão na nuvem) a análise nem começa: a recusa vem na hora, com o porquê, e nenhum trabalho nasce."""
    svc = MapService(cloud_settings, tmp_path / "casa3d")
    src = tmp_path / "passeio.mp4"
    src.write_bytes(b"um video de mentira " * 64)
    mid = svc.import_video(src, analyze=False)["id"]
    svc.cloud_allowed = lambda: False
    with pytest.raises(MapError, match="só local") as err:
        svc.analyze(mid)
    assert str(err.value) == PRIVATE_ONLY and svc.job() is None and svc.get(mid)["meta"]["status"] == "novo"


def test_the_lock_with_the_anthropic_provider(cloud_settings, tmp_path, monkeypatch):
    """O Claude roda sempre na nuvem — nem um ROBO_MAP3D_BASE_URL da rede de casa (que é só da OpenAI compatível) o torna local:
    no "só local" a análise fica desligada, e o modelo vem com a trava, também por dentro."""
    pytest.importorskip("anthropic")
    import brain.map3d.vision as vision_mod
    from brain.map3d.vision_anthropic import AnthropicVision

    s = cloud_settings.model_copy(update={"openai_api_key": None, "anthropic_api_key": "sk-ant-teste", "map3d_provider": "anthropic",
                                          "map3d_base_url": "http://192.168.0.20:8000/v1"})
    svc = MapService(s, tmp_path / "casa3d")
    assert svc.status()["vision"]["provider"] == "anthropic" and svc.status()["vision"]["local"] is False and svc._vision_leaves() is True
    real = AnthropicVision(api_key="sk-ant-teste")
    assert real._client.max_retries == 0  # o SDK não repete sozinho
    monkeypatch.setattr(vision_mod, "build_vision", lambda _s: real)
    allowed = {"v": True}
    svc.cloud_allowed = lambda: allowed["v"]
    vision = svc._vision()
    assert isinstance(vision, _CloudGate) and real.allowed is not None  # a trava foi para dentro do modelo
    allowed["v"] = False
    with pytest.raises(PrivacyBlocked):
        vision.ask("s", [text_part("json")])
    with pytest.raises(PrivacyBlocked):
        real._stream("s", [text_part("json")], 100, "low")  # e, por dentro, nem o envio sai
    st = svc.status()
    assert st["vision"]["available"] is False and st["vision"]["reason"] == PRIVATE_ONLY and st["ready"] is False


def test_the_openai_switch_to_chat_checks_the_lock_again():
    """Num servidor sem Responses, a mesma pergunta vai de novo pelo Chat — dentro do mesmo `ask`. Se o perfil virou "só local"
    nesse meio-tempo, o segundo envio não sai."""
    from brain.map3d.vision_openai import OpenAIVision

    sent: list[str] = []

    class NoResponses:
        def __init__(self) -> None:
            self.responses = NS(create=self._responses)
            self.chat = NS(completions=NS(create=lambda **kw: sent.append("chat")))

        def _responses(self, **kw):
            sent.append("responses")
            allowed["v"] = False  # o dono muda o perfil enquanto este pedido está no ar
            err = RuntimeError("Not Found")
            err.status_code = 404
            raise err

    allowed = {"v": True}
    v = OpenAIVision(api_key="sk-teste", timeout_s=5.0)
    v._client = NoResponses()
    gate = _CloudGate(v, lambda: allowed["v"])
    with pytest.raises(PrivacyBlocked):
        gate.ask("S", [text_part("json")])
    assert sent == ["responses"]


def test_a_home_vision_server_is_reached_directly_and_nobody_retries_behind_the_lock(monkeypatch):
    """Com o servidor de visão da rede de casa, o cliente não passa pelo proxy do ambiente (que pode estar fora de casa); e o
    SDK nunca repete um pedido sozinho (a repetição dele não passaria pela trava)."""
    httpx2 = pytest.importorskip("httpx2")
    from brain.map3d.vision_openai import OpenAIVision

    monkeypatch.setenv("HTTP_PROXY", "http://203.0.113.7:3128")  # um proxy fora de casa (endereço de documentação)
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    for url, direct in (("http://192.168.0.20:8000/v1", True), ("http://8.8.8.8/v1", False)):
        client = OpenAIVision(api_key="sk-teste", base_url=url)._get_client()
        pool = client._client._transport_for_url(httpx2.URL(url + "/responses"))._pool
        assert client.max_retries == 0 and (getattr(pool, "_proxy_url", None) is None) is direct, url


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
def test_a_failed_request_is_retried_by_the_analyst_only_after_the_lock(provider, cloud_settings, tmp_path, monkeypatch, offline):
    """O servidor falha (500/529) e o dono passa para "só local" enquanto o primeiro pedido está no ar: com a repetição dos SDKs,
    os quadros saíam mais duas vezes sem passar pela trava. Agora sai um pedido HTTP só — a segunda chance do analista bate
    na trava. Nada vai para a rede: os SDKs falam com um transporte de mentira."""
    httpx2 = pytest.importorskip("httpx2")
    sdk = pytest.importorskip(provider)
    log: list[bool] = []
    allowed = {"v": True}

    def handler(request):
        log.append(allowed["v"])
        allowed["v"] = False
        if provider == "openai":
            return httpx2.Response(500, json={"error": {"message": "server error", "type": "server_error"}})
        return httpx2.Response(529, json={"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}})

    cls = sdk.OpenAI if provider == "openai" else sdk.Anthropic
    monkeypatch.setattr(sdk, cls.__name__, lambda *a, **kw: cls(*a, **kw, http_client=httpx2.Client(transport=httpx2.MockTransport(handler))))
    s = cloud_settings.model_copy(update={"map3d_provider": provider, "map3d_timeout_s": 30.0, **({"anthropic_api_key": "sk-ant-teste"} if provider == "anthropic" else {})})
    svc = MapService(s, tmp_path / "casa3d")
    svc.cloud_allowed = lambda: allowed["v"]
    vision = svc._vision()
    assert isinstance(vision, _CloudGate)
    analyst = HouseAnalyst(vision, s, tmp_path, [], [])
    with pytest.raises(PrivacyBlocked):
        analyst._ask("sys", [text_part("Quadro #1 · 0:01"), image_part("QUFBQQ=="), text_part("Descreva `sala` em JSON.")], max_tokens=100, cancel=None,
                     what="sala", need="largura")
    assert log == [True]  # um pedido, com o perfil aberto; nenhum depois


def test_the_second_chance_waits_and_the_wait_obeys_cancel(settings, tmp_path, monkeypatch):
    """Depois de um erro da API, a segunda chance vem após uma espera curta (para o 429 e o 5xx passarem) — que o Cancelar corta."""
    monkeypatch.setattr(analyst_mod, "RETRY_WAIT_S", 0.4)
    times: list[float] = []

    def fails(_system, _parts):
        times.append(time.monotonic())
        raise VisionError("limite da OpenAI (429)")

    analyst = HouseAnalyst(FakeVision(script=[fails, {"largura": 4}]), settings, tmp_path, [], [])
    assert analyst._ask("s", [text_part("json")], max_tokens=10, cancel=None, what="sala", need="largura") == {"largura": 4}
    assert len(times) == 1 and time.monotonic() - times[0] >= 0.4
    vision = FakeVision(script=[fails, {"largura": 4}])
    analyst = HouseAnalyst(vision, settings, tmp_path, [], [])
    monkeypatch.setattr(analyst_mod, "RETRY_WAIT_S", 30.0)
    stop = threading.Event()
    threading.Timer(0.2, stop.set).start()
    t0 = time.monotonic()
    with pytest.raises(Cancelled):
        analyst._ask("s", [text_part("json")], max_tokens=10, cancel=stop, what="sala", need="largura")
    assert time.monotonic() - t0 < 5.0 and len(vision.calls) == 1


@pytest.mark.skipif(not FFMPEG, reason="precisa do ffmpeg")
def test_the_analysis_hands_the_lock_to_the_narration(cloud_settings, tmp_path, monkeypatch):
    """Visão num servidor da rede de casa (a análise vale no "só local") e narração em `auto`, com a chave da OpenAI: no
    "só local" nenhum pedaço do áudio vai à OpenAI — a análise passa a trava para a transcrição, e a narração que não foi
    ouvida fica marcada como incompleta (a próxima análise tenta de novo)."""
    import openai

    import brain.map3d.transcribe as stt
    import brain.map3d.vision as vision_mod

    calls: list[str] = []

    class Recorder:
        def __init__(self, **kw) -> None:
            self.audio = NS(transcriptions=NS(create=lambda **k: calls.append(k["file"].name)))

    monkeypatch.setattr(openai, "OpenAI", Recorder)
    monkeypatch.setattr(stt, "local_available", lambda: False)
    answer = lambda _system, parts: _outline("sala") if _asked(parts) == "roteiro" else _room("Sala", "sala")  # noqa: E731
    fake = FakeVision(script=[answer] * 4)
    monkeypatch.setattr(vision_mod, "build_vision", lambda _s: fake)
    s = cloud_settings.model_copy(update={"map3d_provider": "openai", "map3d_base_url": "http://192.168.0.20:8000/v1", "map3d_stt": "auto",
                                          "map3d_max_frames": 20, "map3d_frames_per_room": 4, "map3d_frame_side": 480, "map3d_room_side": 384})
    svc = MapService(s, tmp_path / "casa3d")
    svc.cloud_allowed = lambda: False
    assert svc.status()["vision"]["available"] and svc.status()["vision"]["local"] is True
    meta = svc.import_video(_video(tmp_path / "casa.mp4", audio=True), name="Casa")
    job = svc.wait(60)
    assert job["status"] == "pronto", job
    assert calls == [] and len(fake.calls) == 2  # nenhum áudio saiu; a visão (da casa) trabalhou
    assert any("só local" in line["text"] for line in job["log"])
    narration = json.loads((tmp_path / "casa3d" / meta["id"] / "transcricao.json").read_text())
    assert narration["segments"] == [] and narration["completa"] is False


@pytest.mark.skipif(not FFMPEG, reason="precisa do ffmpeg")
def test_rooms_already_with_the_model_are_kept_when_the_lock_closes(cloud_settings, tmp_path, monkeypatch):
    """Com três cômodos descritos ao mesmo tempo (o padrão), o dono passa para "só local" no meio: o que ainda não foi ao modelo
    não vai; os que já estavam lá terminam e ficam GRAVADOS — as imagens já saíram e a resposta já foi paga."""
    import brain.map3d.vision as vision_mod

    started = {"cozinha": threading.Event(), "quarto": threading.Event()}
    allowed = {"v": True}

    def answer(_system, parts):
        rid = _asked(parts)
        if rid == "roteiro":
            return _outline("sala", "cozinha", "quarto", "banheiro")
        if rid == "sala":  # a sala espera a cozinha e o quarto estarem no modelo; aí o dono muda o perfil
            assert started["cozinha"].wait(10) and started["quarto"].wait(10)
            allowed["v"] = False
            return _room("Sala", "sala")
        started[rid].set()
        time.sleep(0.5)  # o modelo ainda pensando na cozinha e no quarto
        return _room(rid.capitalize(), rid)

    fake = FakeVision(script=[answer] * 10)
    monkeypatch.setattr(vision_mod, "build_vision", lambda _s: fake)
    s = cloud_settings.model_copy(update={"map3d_provider": "openai", "map3d_parallel": 3, "map3d_max_frames": 20, "map3d_frames_per_room": 4,
                                          "map3d_frame_side": 480, "map3d_room_side": 384})
    svc = MapService(s, tmp_path / "casa3d")
    svc.cloud_allowed = lambda: allowed["v"]
    meta = svc.import_video(_video(tmp_path / "casa.mp4", 8), name="Casa")
    job = svc.wait(60)
    assert job["status"] == "erro" and job["error"] == PRIVATE_ONLY
    assert sorted(_asked(c["parts"]) for c in fake.calls) == ["cozinha", "quarto", "roteiro", "sala"]  # o banheiro não saiu
    saved = sorted(p.name for p in (tmp_path / "casa3d" / meta["id"] / "analise").glob("comodo-*.json"))
    assert saved == ["comodo-cozinha.json", "comodo-quarto.json", "comodo-sala.json"]  # "Tentar de novo" não paga de novo por eles
