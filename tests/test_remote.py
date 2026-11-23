"""O cérebro remoto (Qwen grande no vLLM do Modal) com o local de reserva."""

import threading
import time

from brain.cli import build_fake_agent
from brain.llm.client import FakeChatClient, OpenAICompatChat
from brain.llm.remote import RemoteFirstChat, is_cold


class _HTTPError(Exception):
    def __init__(self, status_code: int) -> None:
        super().__init__(f"HTTP {status_code}")
        self.status_code = status_code


class _Remote(FakeChatClient):
    """Remoto falso: levanta `fail` (uma vez cada) antes de responder."""

    def __init__(self, *fail: Exception, **kw) -> None:
        super().__init__(name="remoto", **kw)
        self.fail = list(fail)
        self.kwargs: list[dict] = []

    def chat(self, messages, **kw):
        self.kwargs.append(kw)
        if self.fail:
            self.calls.append({"messages": list(messages), **kw, "failed": True})
            raise self.fail.pop(0)
        return super().chat(messages, **{k: v for k, v in kw.items() if k in ("thinking", "max_tokens", "temperature", "json_mode", "tools")})


def _wait(pred, timeout=2.0):
    t0 = time.time()
    while not pred():
        assert time.time() - t0 < timeout, "não aconteceu a tempo"
        time.sleep(0.01)


MSGS = [{"role": "user", "content": "oi"}]


def test_acordado_responde_pelo_remoto():
    remote, local = _Remote(queue=["[feliz] do remoto"]), FakeChatClient(queue=["[feliz] do local"])
    brain = RemoteFirstChat(remote, local, ping=lambda: None)
    assert brain.chat(MSGS).text == "[feliz] do remoto"
    assert brain.state == "acordado" and not local.calls and brain.stats["remote"] == 1


def test_gpu_dormindo_cai_no_local_e_acorda_em_paralelo():
    pinged = threading.Event()
    ready = threading.Event()

    def ping():
        pinged.set()
        if not ready.is_set():
            raise _HTTPError(503)

    remote = _Remote(_HTTPError(503), queue=["[feliz] do remoto"])
    local = FakeChatClient(queue=["[feliz] do local", "[feliz] local de novo"])
    brain = RemoteFirstChat(remote, local, ping=ping, wake_every_s=0.01)
    assert brain.chat(MSGS).text == "[feliz] do local"  # a fala não espera o boot
    assert brain.state == "acordando" and pinged.wait(1)
    assert brain.chat(MSGS).text == "[feliz] local de novo"  # acordando: nem tenta o remoto
    assert len(remote.calls) == 1
    ready.set()
    _wait(lambda: brain.awake)
    assert brain.chat(MSGS).text == "[feliz] do remoto"
    assert brain.stats["wakes"] == 1 and brain.stats["fallback"] == 2


def test_token_errado_nao_fica_acordando_a_gpu():
    pings = []
    remote, local = _Remote(_HTTPError(401)), FakeChatClient(queue=["[feliz] local", "[feliz] local 2"])
    brain = RemoteFirstChat(remote, local, ping=lambda: pings.append(1))
    assert brain.chat(MSGS).text == "[feliz] local"
    assert brain.state == "erro" and "401" in brain.status()["last_error"]
    assert not brain.wake() and not pings
    brain.chat(MSGS)
    assert len(remote.calls) == 1  # com erro de credencial, o remoto não é mais tentado


def test_erro_de_pedido_vale_so_para_aquela_fala():
    remote = _Remote(_HTTPError(400), queue=["[feliz] remoto"])
    brain = RemoteFirstChat(remote, FakeChatClient(queue=["[feliz] local"]), ping=lambda: None)
    assert brain.chat(MSGS).text == "[feliz] local"
    assert brain.state == "frio" and brain.stats["wakes"] == 0
    assert brain.chat(MSGS).text == "[feliz] remoto"


def test_thinking_no_remoto_ganha_orcamento_maior():
    remote = _Remote(queue=["[pensativo] ok"])
    brain = RemoteFirstChat(remote, FakeChatClient(), think_max_tokens=2000, ping=lambda: None)
    brain.chat(MSGS, thinking=True, max_tokens=700)
    assert remote.kwargs[0]["thinking"] is True and remote.kwargs[0]["max_tokens"] == 2000


def test_desiste_de_acordar_depois_do_prazo():
    brain = RemoteFirstChat(_Remote(), FakeChatClient(), wake_timeout_s=0.05, wake_every_s=0.01,
                            ping=lambda: (_ for _ in ()).throw(ConnectionError("sem rede")))
    assert brain.wake()
    _wait(lambda: brain.state == "frio")
    assert "não acordou" in brain.last_error


def test_is_cold():
    assert is_cold(_HTTPError(503)) and is_cold(ConnectionError()) and is_cold(TimeoutError())
    assert not is_cold(_HTTPError(400)) and not is_cold(_HTTPError(401))


def test_sabor_vllm_desliga_o_thinking_do_qwen():
    c = OpenAICompatChat(base_url="http://x/v1", api_key="k", model="qwen3.8-27b", flavor="vllm")
    _, extra = c._thinking_params(False)
    assert extra["chat_template_kwargs"] == {"enable_thinking": False} and extra["presence_penalty"] == 1.5
    _, extra = c._thinking_params(True)
    assert extra["chat_template_kwargs"] == {"enable_thinking": True} and "presence_penalty" not in extra


# ============================================================================ no agente
def _agent_with_remote(settings, name):
    settings.tools_enabled = True
    a = build_fake_agent(settings, name)
    remote = _Remote(responder=lambda m, t, j: "[]" if j else "[feliz] resposta do Qwen grande")
    a.remote = RemoteFirstChat(remote, a.local, ping=lambda: None)
    return a, remote


def test_agente_conversa_pelo_remoto_e_ve_pelo_local(settings):
    a, remote = _agent_with_remote(settings, "r1")
    try:
        reply = a.respond("me conta uma curiosidade sobre polvos")
        assert reply.route != "cloud" and reply.text == "resposta do Qwen grande" and reply.model == "remoto"
        before = len(remote.calls)
        a.look("aGVsbG8=", "o que você vê?")
        assert len(remote.calls) == before  # imagens nunca saem do Mac
    finally:
        a.tools.reminders.stop()
        a.store.close()


def test_so_local_no_nivel_minimo_de_inteligencia(settings):
    a, remote = _agent_with_remote(settings, "r2")
    try:
        a.set_profile({"intelligence": 5})
        a.respond("oi, tudo bem?")
        assert not remote.calls
    finally:
        a.tools.reminders.stop()
        a.store.close()


def test_pedido_de_ferramenta_fica_no_remoto_acordado(settings):
    a, remote = _agent_with_remote(settings, "r3")
    a.cloud.calls.clear()
    try:
        a.respond("me lembra de tirar o lixo daqui a 10 minutos")  # remoto frio: ferramenta vai para a nuvem (como antes)
        assert a.cloud.calls and a.remote.state == "frio"
        a.remote.state = "acordado"
        a.cloud.calls.clear()
        a.respond("me lembra de regar as plantas daqui a 20 minutos")
        assert not a.cloud.calls and remote.calls
    finally:
        a.tools.reminders.stop()
        a.store.close()
