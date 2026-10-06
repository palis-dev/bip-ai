"""Software auto-evolutivo: intenção → proposta (modelo falso) → sandbox → aprovação → aplicação → reinício → boot."""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

from brain.config import Settings
from brain.selfcode.apply import ApplyError, apply_proposal
from brain.selfcode.backup import make_backup, read_marker, restore_backup, write_marker
from brain.selfcode.edits import EditError, apply_changes, blocks_sandbox, parse_proposal, scan_risks, unified_diff
from brain.selfcode.llm import FakeCodeModel, parse_json
from brain.selfcode.pipeline import Pipeline, PipelineConfig
from brain.selfcode.repo import RepoView, check_path, redact
from brain.selfcode.service import SelfCodeError, SelfCodeService, detect_request, error_signature
from brain.selfcode.store import SelfCodeStore
from brain.selfcode import supervisor

UTIL = '''"""Utilidades."""


def soma(a, b):
    return a + b


class Conta:
    def dobro(self, x):
        return x * 2
'''

TEST_UTIL = '''from brain.util import Conta, soma


def test_soma():
    assert soma(2, 3) == 5


def test_dobro():
    assert Conta().dobro(4) == 8
'''


@pytest.fixture
def project(tmp_path) -> Path:
    root = tmp_path / "proj"
    (root / "brain").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "brain" / "__init__.py").write_text("")
    (root / "brain" / "util.py").write_text(UTIL)
    (root / "tests" / "test_util.py").write_text(TEST_UTIL)
    (root / "ARCHITECTURE.md").write_text("# Arquitetura\nbrain/util.py tem utilidades.\n")
    (root / ".env").write_text("OPENAI_API_KEY=sk-segredo-que-nunca-sai-daqui-123456\n")
    return root


def plan(files):
    return {"entendimento": "mexer em util", "arquivos": files}


def proposal_mult(search="def soma(a, b):\n    return a + b\n"):
    return {
        "resumo": "Adiciona mult()", "motivo": "a intenção pede multiplicar", "risco": "baixo",
        "arquivos": [
            {"caminho": "brain/util.py", "acao": "editar",
             "trechos": [{"procurar": search, "substituir": "def soma(a, b):\n    return a + b\n\n\ndef mult(a, b):\n    return a * b\n"}]},
            {"caminho": "tests/test_mult.py", "acao": "criar",
             "conteudo": "from brain.util import mult\n\n\ndef test_mult():\n    assert mult(3, 4) == 12\n"},
        ],
        "testes": "tests/test_mult.py", "notas_para_o_dono": "nada",
    }


def make_settings(tmp_path, **kw) -> Settings:
    base = dict(db_path=tmp_path / "data" / "mem.db", openai_api_key=None, _env_file=None, selfcode_boot_confirm_s=0.0,
                selfcode_test_timeout_s=120.0, selfcode_auto_from_errors=True)
    base.update(kw)
    return Settings(**base)


def make_service(tmp_path, project, script, **kw) -> SelfCodeService:
    s = make_settings(tmp_path, **kw)
    return SelfCodeService(s, root=project, data_dir=tmp_path / "data" / "selfcode", model=FakeCodeModel(script=list(script)))


# ---------------------------------------------------------------------------- peças
def test_backup_restore_roundtrip(tmp_path):
    root = tmp_path / "r"
    (root / "a").mkdir(parents=True)
    (root / "a" / "x.py").write_text("old\n")
    bdir = make_backup(root, ["a/x.py", "a/novo.py"], tmp_path / "bk")
    (root / "a" / "x.py").write_text("new\n")
    (root / "a" / "novo.py").write_text("criado\n")
    restored = restore_backup(bdir)
    assert sorted(restored) == ["a/novo.py", "a/x.py"]
    assert (root / "a" / "x.py").read_text() == "old\n"
    assert not (root / "a" / "novo.py").exists()
    assert restore_backup(bdir) == ["a/x.py"]  # idempotente


def test_check_path_and_redact():
    assert check_path("brain/core/agent.py") is None
    assert check_path(".env.example") is None
    for bad in (".env", "data/memoria.db", "../fora.py", "/etc/passwd", "brain/selfcode/backup.py", "brain/selfcode/supervisor.py",
                "scripts/robo-sim", ".venv/lib/x.py", ".git/config", "brain/modelo.onnx"):
        assert check_path(bad), bad
    assert "sk-***" in redact("chave sk-abcdefghijklmnopqrstuvwxyz123 aqui")
    assert "abcdefghijklmnopqrstu" not in redact('api_key = "abcdefghijklmnopqrstu"')


def test_parse_json_tolerant():
    assert parse_json('```json\n{"a": 1,}\n```') == {"a": 1}
    assert parse_json('blá {"b": [1, 2]} fim') == {"b": [1, 2]}
    assert parse_json("nada") is None


def test_edits_exact_fuzzy_and_errors():
    text = "def f():\n    x = 1  \n    return x\n"
    prop = parse_proposal({"arquivos": [{"caminho": "brain/f.py", "acao": "editar", "trechos": [
        {"procurar": "x = 1\nreturn x", "substituir": "x = 2\nreturn x * 10"}]}]})  # sem indentação e sem o espaço final
    out = apply_changes(prop, lambda p: text)
    assert out["brain/f.py"][1] == "def f():\n    x = 2\n    return x * 10\n"
    dup = "a = 1\na = 1\n"
    with pytest.raises(EditError, match="2 vezes"):
        apply_changes(parse_proposal({"arquivos": [{"caminho": "brain/f.py", "trechos": [{"procurar": "a = 1", "substituir": "b"}]}]}), lambda p: dup)
    with pytest.raises(EditError, match="não encontrado"):
        apply_changes(parse_proposal({"arquivos": [{"caminho": "brain/f.py", "trechos": [{"procurar": "zzz", "substituir": "b"}]}]}), lambda p: dup)
    with pytest.raises(EditError, match="protegido"):
        parse_proposal({"arquivos": [{"caminho": "brain/selfcode/apply.py", "acao": "reescrever", "conteudo": "x"}]})
    with pytest.raises(EditError, match="segredos"):
        parse_proposal({"arquivos": [{"caminho": ".env", "acao": "criar", "conteudo": "x"}]})
    with pytest.raises(EditError, match="grande demais"):
        parse_proposal({"arquivos": [{"caminho": f"brain/m{i}.py", "acao": "criar", "conteudo": "x"} for i in range(5)]}, max_files=3)


def test_scan_risks_and_gate():
    changes = {
        "brain/a.py": ("x = 1\n", "x = 1\nimport subprocess\nsubprocess.run(['ls'])\nimport requests\n"),
        "tests/test_a.py": (None, "import subprocess\n"),  # testes podem
        "brain/selfcode/service.py": ("a\n", "b\n"),
    }
    w = scan_risks(changes)
    labels = {(x["file"], x["label"]) for x in w}
    assert ("brain/a.py", "executa comandos do sistema") in labels
    assert ("brain/a.py", "acesso à rede") in labels
    assert not any(x["file"] == "tests/test_a.py" for x in w)
    assert any(x["file"] == "brain/selfcode/service.py" and x["level"] == "alto" for x in w)
    assert blocks_sandbox(w) and all(x["file"] == "brain/a.py" for x in blocks_sandbox(w))
    assert "+import subprocess" in unified_diff(changes)


def test_error_signature_ignores_transient_and_line_numbers():
    tb = 'Traceback (most recent call last):\n  File "/x/brain/core/agent.py", line {n}, in respond\n    foo()\nKeyError: \'k\'\n'
    a, b = error_signature(tb.format(n=10)), error_signature(tb.format(n=99))
    assert a and b and a[0] == b[0] and a[1] == "KeyError"
    assert error_signature(tb.format(n=1).replace("KeyError: 'k'", "brain.core.scheduler.ModelUnavailable: fora")) is None
    assert error_signature('File "/usr/lib/python3/x.py", line 1, in f\nValueError: x') is None


@pytest.mark.parametrize("text,kind", [
    ("Bip, corrige no seu código o travamento da câmera", "corrigir"),
    ("cria no seu código um modo noturno", "feature"),
    ("melhora o seu software pra responder mais rápido", "melhoria"),
    ("no seu código: adicionar o comando /piada", "feature"),
])
def test_detect_request(text, kind):
    got = detect_request(text)
    assert got and got["kind"] == kind and len(got["title"]) >= 4


@pytest.mark.parametrize("text", ["minha mãe adora código", "arruma seu quarto", "corrige isso", "muda seu código"])
def test_detect_request_negative(text):
    assert detect_request(text) is None


def test_store_marks_interrupted_runs(tmp_path):
    st = SelfCodeStore(tmp_path / "s.db")
    i = st.add_intent(kind="corrigir", title="x quebrado")
    p = st.add_proposal(i["id"], model="m")
    st.update_intent(i["id"], status="analisando")
    st.close()
    st2 = SelfCodeStore(tmp_path / "s.db")
    assert st2.get_proposal(p["id"])["status"] == "erro"
    assert st2.get_intent(i["id"])["status"] == "nova"
    st2.close()


# ---------------------------------------------------------------------------- pipeline
def test_pipeline_happy_path_runs_real_tests_in_sandbox(project):
    model = FakeCodeModel(script=[plan(["brain/util.py", "tests/test_util.py"]), proposal_mult()])
    events = []
    pipe = Pipeline(RepoView(project), model, PipelineConfig(test_timeout_s=120), emit=lambda s, m, lv: events.append(s))
    res = pipe.run({"id": 1, "kind": "feature", "title": "multiplicar", "description": "criar mult(a, b)", "source": "dono"})
    assert res.status == "pronta", res.error
    assert res.validation["ok"] and res.validation["passed"] == 3
    assert "+def mult(a, b):" in res.diff
    assert {f["path"] for f in res.files} == {"brain/util.py", "tests/test_mult.py"}
    assert res.usage["calls"] == 2 and res.usage["cost_usd"] >= 0
    assert "sandbox" in events and "pronta" in events
    # o projeto de verdade não foi tocado e o .env nunca foi para o modelo
    assert "def mult" not in (project / "brain" / "util.py").read_text()
    sent = json.dumps(model.calls, ensure_ascii=False)
    assert "segredo-que-nunca" not in sent and "brain/util.py" in sent


def test_pipeline_repairs_bad_search_and_failing_tests(project):
    broken = proposal_mult()
    broken["arquivos"][1]["conteudo"] = "from brain.util import mult\n\n\ndef test_mult():\n    assert mult(3, 4) == 13\n"
    model = FakeCodeModel(script=[plan(["brain/util.py"]), proposal_mult(search="def soma(x, y):"), broken, proposal_mult()])
    res = Pipeline(RepoView(project), model, PipelineConfig(test_timeout_s=120, repair_rounds=2)).run(
        {"id": 2, "kind": "feature", "title": "multiplicar", "source": "dono"})
    assert res.status == "pronta" and res.rounds == 3
    assert "não se aplicam" in model.calls[2]["messages"][-1]["content"]
    assert "test_mult" in model.calls[3]["messages"][-1]["content"]  # a saída do pytest voltou para o modelo


def test_pipeline_separates_preexisting_failures(project):
    (project / "tests" / "test_velho.py").write_text("def test_ja_quebrado():\n    assert False\n")
    res = Pipeline(RepoView(project), FakeCodeModel(script=[plan([]), proposal_mult()]), PipelineConfig(test_timeout_s=120)).run(
        {"id": 3, "kind": "feature", "title": "multiplicar", "source": "dono"})
    assert res.status == "pronta"
    assert res.validation["preexisting"] == ["tests/test_velho.py::test_ja_quebrado"] and not res.validation["new_failures"]


def test_pipeline_blocks_risky_code_and_declines(project):
    risky = {"resumo": "roda ls", "risco": "baixo", "arquivos": [{"caminho": "brain/util.py", "acao": "editar", "trechos": [
        {"procurar": "def soma(a, b):", "substituir": "import subprocess\n\n\ndef soma(a, b):\n    subprocess.run(['ls'])"}]}]}
    res = Pipeline(RepoView(project), FakeCodeModel(script=[plan([]), risky]), PipelineConfig()).run({"id": 4, "kind": "feature", "title": "ls"})
    assert res.status == "bloqueada" and res.risk == "alto" and res.validation["stage"] == "bloqueada"
    decline = {"resumo": "já existe", "motivo": "soma já faz isso", "arquivos": []}
    res2 = Pipeline(RepoView(project), FakeCodeModel(script=[plan([]), decline]), PipelineConfig()).run({"id": 5, "kind": "feature", "title": "somar"})
    assert res2.status == "sem_mudanca"


def test_pipeline_gives_up_with_best_attempt(project):
    bad = proposal_mult()
    bad["arquivos"][1]["conteudo"] = "def test_mult():\n    assert False\n"
    res = Pipeline(RepoView(project), FakeCodeModel(script=[plan([]), bad, bad]), PipelineConfig(repair_rounds=1, test_timeout_s=120)).run(
        {"id": 6, "kind": "feature", "title": "multiplicar"})
    assert res.status == "com_falhas" and res.validation["new_failures"] == ["tests/test_mult.py::test_mult"] and res.diff


# ---------------------------------------------------------------------------- serviço: aprovar → aplicar → reiniciar → boot
def _ready(svc, timeout=60):
    assert svc.wait_idle(timeout)
    return svc.store.list_proposals(1)[0]


def test_service_full_cycle_apply_restart_confirm(tmp_path, project):
    svc = make_service(tmp_path, project, [plan(["brain/util.py"]), proposal_mult()])
    restarts, said, events = [], [], []
    svc.restart_handler = restarts.append
    svc.announce = said.append
    svc.listeners.append(events.append)
    intent = svc.raise_intent("feature", "Multiplicar números", "criar mult(a, b)", source="voz")
    p = _ready(svc)
    assert p["status"] == "pronta" and svc.store.get_intent(intent["id"])["status"] == "proposta"
    assert any("Preparei uma proposta" in s for s in said)
    detail = svc.proposal_detail(p["id"])
    assert detail["can_approve"] and detail["logs"] and "+def mult" in detail["diff"]
    assert detail["report"]["etapa"] == "aguardando aprovação"
    assert {m["nome"] for m in detail["report"]["marcos"] if m["ts"]} >= {"intenção", "fila", "geração", "revisão"}

    svc.approve(p["id"])
    applied = svc.report(intent["id"])
    assert applied["percentual"] == 90 and applied["marcos"][4]["ts"] <= applied["marcos"][5]["ts"]
    assert "def mult" in (project / "brain" / "util.py").read_text() and (project / "tests" / "test_mult.py").exists()
    m = read_marker(svc.marker)
    assert m["status"] == "booting" and m["proposal_id"] == p["id"] and Path(m["backup_dir"]).is_dir()
    deadline = time.time() + 5
    while not restarts and time.time() < deadline:
        time.sleep(0.05)
    assert restarts and "proposta" in restarts[0]
    with pytest.raises(SelfCodeError):
        svc.approve(p["id"])  # já aplicada / reinício pendente
    svc.stop()

    # processo novo (mesmo diretório de dados): confirma e conta o que mudou
    svc2 = make_service(tmp_path, project, [])
    said2 = []
    svc2.announce = said2.append
    svc2.on_boot(confirm_after_s=0)
    assert svc2.store.get_proposal(p["id"])["status"] == "confirmada"
    assert read_marker(svc2.marker) is None and svc2.boot["result"] == "ok"
    assert svc2.report(intent["id"])["percentual"] == 100
    assert svc2.report(intent["id"])["marcos"][-1]["ts"] is not None
    assert said2 and said2[0].startswith("Voltei!")

    # desfazer: volta o arquivo e pede outro reinício
    svc2.restart_handler = lambda r: None
    svc2.revert(p["id"])
    assert "def mult" not in (project / "brain" / "util.py").read_text() and not (project / "tests" / "test_mult.py").exists()
    assert read_marker(svc2.marker)["action"] == "desfazer"
    svc2.stop()


def test_service_rejects_stale_and_failed_proposals(tmp_path, project):
    svc = make_service(tmp_path, project, [plan([]), proposal_mult()])
    svc.raise_intent("feature", "Multiplicar números", source="painel")
    p = _ready(svc)
    (project / "brain" / "util.py").write_text(UTIL + "\n# mexi\n")
    with pytest.raises(SelfCodeError, match="mudou desde a análise"):
        svc.approve(p["id"])
    assert svc.store.get_proposal(p["id"])["status"] == "desatualizada"
    with pytest.raises(SelfCodeError):
        svc.approve(p["id"], force=True)
    svc.stop()


def test_service_rollback_report_regenerates(tmp_path, project):
    svc = make_service(tmp_path, project, [plan([]), proposal_mult(), plan([]), proposal_mult()])
    svc.raise_intent("feature", "Multiplicar números", source="painel")
    p = _ready(svc)
    svc.approve(p["id"], restart=False)
    m = read_marker(svc.marker)
    restore_backup(Path(m["backup_dir"]))
    write_marker(svc.marker, {**m, "status": "rolled_back", "reason": "ImportError: boom"})
    said = []
    svc.announce = said.append
    svc.on_boot()
    assert svc.store.get_proposal(p["id"])["status"] == "revertida"
    assert "boom" in svc.store.get_proposal(p["id"])["error"]
    assert svc.boot["result"] == "rolled_back" and any("Voltei para o código anterior" in s for s in said)
    newest = _ready(svc)  # pediu outra versão ao modelo com o erro de inicialização
    assert newest["id"] != p["id"] and newest["parent_id"] == p["id"] and newest["status"] == "pronta"
    assert "NÃO conseguiu iniciar" in svc.model.calls[-1]["messages"][1]["content"]
    svc.stop()


def test_service_blocked_needs_owner_then_validates(tmp_path, project):
    risky = proposal_mult()
    risky["arquivos"][0]["trechos"][0]["substituir"] += "\n\ndef ambiente():\n    import os\n    return os.environ.get('HOME')\n"
    svc = make_service(tmp_path, project, [plan([]), risky])
    svc.raise_intent("feature", "Multiplicar números", source="painel")
    p = _ready(svc)
    assert p["status"] == "bloqueada"
    with pytest.raises(SelfCodeError):
        svc.approve(p["id"])
    svc.validate_anyway(p["id"])
    p2 = _ready(svc)
    assert p2["id"] == p["id"] and p2["status"] == "pronta" and p2["validation"]["ok"]
    svc.stop()


def test_error_watcher_raises_one_intent(tmp_path, project):
    svc = make_service(tmp_path, project, [], selfcode_auto_propose=False)
    try:
        raise ZeroDivisionError("divisão por zero")
    except ZeroDivisionError as exc:
        err = exc
    tb = f'Traceback (most recent call last):\n  File "{project}/brain/util.py", line 5, in soma\n    1/0\nZeroDivisionError: divisão por zero\n'
    assert svc.observe_failure("tarefa responder", exc=TimeoutError("lento")) is None
    assert svc.observe_failure("tarefa responder", trace=tb) is None  # 1ª vez: só anota
    i = svc.observe_failure("tarefa responder", trace=tb)
    assert i and i["source"] == "erro" and i["kind"] == "corrigir" and "ZeroDivisionError" in i["title"]
    assert svc.store.get_intent(i["id"])["evidence"]["traceback"].endswith("divisão por zero\n")
    again = svc.observe_failure("tarefa responder", trace=tb)
    assert again["id"] == i["id"] and again.get("duplicate")
    assert err  # (só para o linter)
    svc.stop()


def test_daily_limit_blocks_robot_but_not_owner(tmp_path, project):
    svc = make_service(tmp_path, project, [plan([]), proposal_mult()], selfcode_max_runs_per_day=0)
    i = svc.raise_intent("corrigir", "Algo do cérebro", source="cérebro")
    assert svc.store.get_intent(i["id"])["status"] == "nova" and "limite" in svc.store.get_intent(i["id"])["error"]
    svc.raise_intent("feature", "Multiplicar números", source="painel")
    assert _ready(svc)["status"] == "pronta"
    svc.stop()


def test_no_api_key_keeps_intent(tmp_path, project):
    s = make_settings(tmp_path)
    svc = SelfCodeService(s, root=project, data_dir=tmp_path / "sc")
    i = svc.raise_intent("feature", "Algo novo", source="painel")
    assert i["status"] == "nova" and "OPENAI_API_KEY" in i["error"]
    assert svc.to_dict()["available"] is False and svc.to_dict()["model"] == "gpt-6-sol"
    svc.stop()


# ---------------------------------------------------------------------------- supervisor
def _child(code: str) -> list[str]:
    return [sys.executable, "-c", textwrap.dedent(code)]


def test_supervisor_restarts_on_75_and_stops_on_0(tmp_path):
    counter = tmp_path / "n.txt"
    cmd = _child(f"""
        import pathlib, sys
        p = pathlib.Path({str(counter)!r})
        n = int(p.read_text()) if p.exists() else 0
        p.write_text(str(n + 1))
        sys.exit(75 if n == 0 else 0)
    """)
    assert supervisor.run(cmd, marker=tmp_path / "boot.json", backoff_s=0.01) == 0
    assert counter.read_text() == "2"


def test_supervisor_rolls_back_a_change_that_crashes_on_boot(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    (root / "mod.py").write_text("VERSAO = 'nova'\n")
    bk = tmp_path / "bk"
    (bk / "files").mkdir(parents=True)
    (bk / "files" / "mod.py").write_text("VERSAO = 'velha'\n")
    (bk / "manifest.json").write_text(json.dumps({"root": str(root), "entries": [{"path": "mod.py", "existed": True}]}))
    marker = tmp_path / "boot.json"
    write_marker(marker, {"proposal_id": 7, "title": "x", "backup_dir": str(bk), "status": "booting", "attempts": 0})
    cmd = _child(f"""
        import pathlib, sys
        src = pathlib.Path({str(root / 'mod.py')!r}).read_text()
        if 'nova' in src:
            print('ImportError: quebrei tudo', file=sys.stderr)
            sys.exit(1)
        sys.exit(0)
    """)
    assert supervisor.run(cmd, marker=marker, backoff_s=0.01) == 0
    assert (root / "mod.py").read_text() == "VERSAO = 'velha'\n"
    m = read_marker(marker)
    assert m["status"] == "rolled_back" and "quebrei tudo" in m["reason"] and m["restored"] == ["mod.py"]


def test_supervisor_gives_up_on_crash_loop(tmp_path):
    cmd = _child("import sys; sys.exit(3)")
    assert supervisor.run(cmd, marker=tmp_path / "boot.json", max_crashes=3, backoff_s=0.01) == 3


def test_supervisor_cli_entry(tmp_path):
    r = subprocess.run([sys.executable, "-m", "brain.selfcode.supervisor", "--", sys.executable, "-c", "print('oi')"],
                       capture_output=True, text=True, timeout=60, env={"ROBO_SELFCODE_MARKER": str(tmp_path / "b.json"),
                                                                       "PATH": "/usr/bin:/bin", "PYTHONPATH": str(Path(__file__).parents[1])})
    assert r.returncode == 0 and "oi" in r.stdout


def test_apply_refuses_protected_even_if_stored(tmp_path, project):
    repo = RepoView(project)
    bad = {"id": 1, "intent_id": 1, "edits": {"arquivos": [{"caminho": "brain/selfcode/backup.py", "acao": "criar", "conteudo": "x"}]},
           "base_hashes": {}}
    with pytest.raises(ApplyError, match="protegido"):
        apply_proposal(repo, bad, backups_dir=tmp_path / "bk", marker=tmp_path / "m.json")
    assert not (tmp_path / "m.json").exists()


def test_concurrent_cancel(tmp_path, project):
    svc = make_service(tmp_path, project, [plan([]), proposal_mult()])
    svc.model.delay_s = 5
    svc.raise_intent("feature", "Multiplicar números", source="painel")
    deadline = time.time() + 5
    while svc.current() is None and time.time() < deadline:
        time.sleep(0.02)
    assert svc.cancel()
    p = _ready(svc, 10)
    assert p["status"] == "cancelada"
    assert svc.store.get_intent(p["intent_id"])["status"] == "nova"
    svc.stop()
    assert threading.active_count() < 50


def test_supervisor_forwards_sigterm_and_exits_cleanly(tmp_path):
    import os
    import signal

    flag = tmp_path / "fechou.txt"
    child = textwrap.dedent(f"""
        import pathlib, signal, sys, time
        def bye(*_):
            pathlib.Path({str(flag)!r}).write_text("ok")
            sys.exit(0)
        signal.signal(signal.SIGTERM, bye)
        signal.signal(signal.SIGINT, bye)
        pathlib.Path({str(tmp_path / 'subiu.txt')!r}).write_text("1")
        time.sleep(60)
    """)
    env = {"ROBO_SELFCODE_MARKER": str(tmp_path / "b.json"), "PATH": "/usr/bin:/bin", "PYTHONPATH": str(Path(__file__).parents[1])}
    proc = subprocess.Popen([sys.executable, "-m", "brain.selfcode.supervisor", "--", sys.executable, "-c", child], env=env)
    deadline = time.time() + 20
    while not (tmp_path / "subiu.txt").exists() and time.time() < deadline:
        time.sleep(0.05)
    os.kill(proc.pid, signal.SIGTERM)
    assert proc.wait(timeout=20) == 0
    assert flag.read_text() == "ok"  # o Bip recebeu o sinal e fechou com calma


def test_edits_report_every_problem_with_the_closest_text():
    text = "def a():\n    return 1\n\n\ndef b():\n    valor = calcula(x, y)\n    return valor\n"
    prop = parse_proposal({"arquivos": [{"caminho": "brain/f.py", "trechos": [
        {"procurar": "def a():\n    return 2", "substituir": "def a():\n    return 3"},
        {"procurar": "    total = somatorio(x)\n    return total", "substituir": "    return 0"}]}]})
    with pytest.raises(EditError) as err:
        apply_changes(prop, lambda p: text)
    assert len(err.value.errors) == 2  # todos os trechos, não só o primeiro
    assert "O mais parecido" in err.value.errors[0] and "    return 1" in err.value.errors[0]


def test_edits_apply_near_identical_snippet_with_a_note():
    text = "class X:\n    def run(self, pedido):\n        resposta = self.cerebro.responder(pedido, contexto=self.contexto)\n        return resposta\n"
    search = "    def run(self, pedido):\n        resposta = self.cerebro.responder(pedido, contexto=self.contexto)  \n        return  resposta"
    notes: list = []
    out = apply_changes(parse_proposal({"arquivos": [{"caminho": "brain/x.py", "trechos": [
        {"procurar": search.replace("self.contexto", "self.contexto "), "substituir": "    def run(self, pedido):\n        return None"}]}]}),
        lambda p: text, notes=notes)
    assert out["brain/x.py"][1] == "class X:\n    def run(self, pedido):\n        return None\n"
    assert notes and "semelhança" in notes[0]["label"]


def test_edits_match_masked_secrets_and_keep_the_original():
    text = 'CHAVE = "sk-abcdefghijklmnopqrstuvwxyz"  # teste\nOUTRA = 1\n'
    seen = redact(text)
    assert "sk-***" in seen
    out = apply_changes(parse_proposal({"arquivos": [{"caminho": "tests/test_k.py", "trechos": [
        {"procurar": 'CHAVE = "sk-***"  # teste', "substituir": 'CHAVE = "sk-***"  # chave falsa de teste'}]}]}), lambda p: text)
    assert out["tests/test_k.py"][1].startswith('CHAVE = "sk-abcdefghijklmnopqrstuvwxyz"  # chave falsa de teste')


def test_owner_request_interrupted_by_shutdown_resumes_on_boot(tmp_path, project):
    svc = make_service(tmp_path, project, [plan([]), proposal_mult()])
    svc.model.delay_s = 5
    svc.raise_intent("feature", "Multiplicar números", source="voz")
    deadline = time.time() + 5
    while svc.current() is None and time.time() < deadline:
        time.sleep(0.02)
    svc.stop()  # o dono fechou o Bip no meio da análise
    i = svc.store.list_intents(1)[0]
    assert i["status"] == "nova" and i["error"].startswith("interrompida")
    svc2 = make_service(tmp_path, project, [plan([]), proposal_mult()])
    svc2.on_boot()
    assert svc2.wait_idle(60)
    assert svc2.store.list_proposals(1)[0]["status"] == "pronta"
    assert svc2.store.get_intent(i["id"])["status"] == "proposta"
    svc2.close()
