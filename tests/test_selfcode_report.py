"""Diagnóstico do pipeline sem rede nem modelo real."""

from __future__ import annotations

import threading

from brain.selfcode.llm import FakeCodeModel
from brain.selfcode.service import SelfCodeService


def test_report_distingue_fila_parada_de_espera_pelo_dono(settings, tmp_path):
    svc = SelfCodeService(settings, root=tmp_path, data_dir=tmp_path / "sc", model=FakeCodeModel())
    try:
        intent = svc.raise_intent("feature", "Mostrar andamento", auto=False)
        assert svc.report(intent["id"])["sinal"] == "normal"
        queued = svc.store.update_intent(intent["id"], status="na_fila")
        svc.store.log("aguardando geração", intent_id=intent["id"], stage="fila")
        report = svc.report(intent["id"], now=queued["updated_at"] + 180)
        assert report["sinal"] == "fila_bloqueada" and report["etapa"] == "aguardando geração"
        prop = svc.store.add_proposal(intent["id"], model="fake-code")
        svc.store.update_intent(intent["id"], status="proposta", proposal_id=prop["id"])
        svc.store.update_proposal(prop["id"], status="pronta", stage="fim")
        report = svc.report(intent["id"], now=prop["ts"] + 100_000)
        assert report["sinal"] == "normal" and report["percentual"] == 70
        assert report["marcos"][0]["ts"] == intent["ts"]
        assert report["eventos"][-1]["stage"] == "fila"
    finally:
        svc.close()


def test_report_aponta_atraso_sem_chamar_de_bug(settings, tmp_path):
    svc = SelfCodeService(settings, root=tmp_path, data_dir=tmp_path / "sc", model=FakeCodeModel())
    try:
        intent = svc.raise_intent("feature", "Mostrar andamento", auto=False)
        prop = svc.store.add_proposal(intent["id"], model="fake-code")
        svc.store.update_intent(intent["id"], status="analisando", proposal_id=prop["id"])
        svc._worker = threading.current_thread()
        svc._current = {"intent_id": intent["id"], "proposal_id": prop["id"], "stage": "proposta",
                        "message": "gerando", "started": prop["ts"], "cancel": threading.Event()}
        fresh = svc.report(intent["id"], now=prop["updated_at"] + 30)
        late = svc.report(intent["id"], now=prop["updated_at"] + settings.selfcode_timeout_s + 100)
        assert fresh["sinal"] == "normal" and late["sinal"] == "atraso"
        assert late["sem_avanco_s"] > late["limite_s"] and "travamento" in late["diagnostico"]
        svc.store.update_proposal(prop["id"], status="erro", error="falha interna: RuntimeError: exemplo")
        svc.store.update_intent(intent["id"], status="falhou", error="falha interna: RuntimeError: exemplo")
        assert svc.report(intent["id"])["sinal"] == "bug"
    finally:
        svc._current = None
        svc._worker = None
        svc.close()


def test_report_nao_condena_sandbox_aguardando_autorizacao(settings, tmp_path):
    svc = SelfCodeService(settings, root=tmp_path, data_dir=tmp_path / "sc", model=FakeCodeModel())
    try:
        intent = svc.raise_intent("feature", "Mostrar andamento", auto=False)
        prop = svc.store.add_proposal(intent["id"], model="fake-code")
        svc.store.update_intent(intent["id"], status="proposta", proposal_id=prop["id"])
        svc.store.update_proposal(prop["id"], status="bloqueada", stage="fim")
        report = svc.report(intent["id"], now=prop["ts"] + 100_000)
        assert report["sinal"] == "normal" and "autorização" in report["diagnostico"]
        svc.store.update_proposal(prop["id"], status="com_falhas", error="testes falharam")
        assert svc.report(intent["id"])["sinal"] == "erro"
    finally:
        svc.close()
