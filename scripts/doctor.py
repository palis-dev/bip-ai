"""Diagnóstico do ambiente do robô. Roda com qualquer Python 3.10+; não depende do pacote estar instalado.

    ./scripts/doctor.py            # completo (abre a câmera por ~2 s)
    ./scripts/doctor.py --rapido   # sem câmera

Cole a saída na conversa quando algo não funcionar.
"""

from __future__ import annotations

import importlib
import json
import os
import platform
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
OK, BAD, WARN = "✓", "✗", "!"


def line(status: str, text: str) -> None:
    print(f" {status} {text}")


def read_env() -> dict[str, str]:
    env: dict[str, str] = {}
    p = ROOT / ".env"
    if not p.exists():
        return env
    for raw in p.read_text().splitlines():
        s = raw.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        v = v.split(" #", 1)[0].strip().strip('"').strip("'")
        env[k.strip()] = v
    return env


def dup_env_keys() -> list[str]:
    p = ROOT / ".env"
    if not p.exists():
        return []
    seen: dict[str, int] = {}
    for raw in p.read_text().splitlines():
        s = raw.strip()
        if s and not s.startswith("#") and "=" in s:
            k = s.split("=", 1)[0].strip()
            seen[k] = seen.get(k, 0) + 1
    return [k for k, n in seen.items() if n > 1]


def is_icloud() -> bool:
    real = str(ROOT.resolve())
    if "Mobile Documents" in real:
        return True
    cloud = Path.home() / "Library" / "Mobile Documents" / "com~apple~CloudDocs"
    for sub in ("Documents", "Desktop"):
        cand = cloud / sub / ROOT.name
        try:
            if cand.exists() and cand.samefile(ROOT):
                return True
        except OSError:
            pass
    return False


def conflict_copies() -> list[Path]:
    out: list[Path] = []
    for base in (ROOT / "brain", ROOT / "scripts", ROOT / "tests", ROOT / ".venv" / "bin"):
        if base.exists():
            out += [p for p in base.rglob("* 2*") if p.is_file()]
    return out[:50]


def main(argv: list[str]) -> int:
    quick = "--rapido" in argv
    env = read_env()
    print(f"robo doctor · {platform.system()} {platform.machine()} · python {platform.python_version()} ({sys.executable})")
    print(f"projeto: {ROOT}")

    # --- pasta / iCloud -------------------------------------------------------------
    print("\n[pasta]")
    icloud = is_icloud()
    if icloud:
        line(WARN, "a pasta está no iCloud Drive: use ./scripts/fix_env.sh (venv em .venv.nosync, banco em ~/.robo) ou mova o projeto para fora de ~/Documents")
    else:
        line(OK, "fora do iCloud")
    copies = conflict_copies()
    if copies:
        line(WARN, f"{len(copies)} cópia(s) de conflito de sincronização ('arquivo 2'), ex.: {copies[0].relative_to(ROOT)} — rode ./scripts/fix_env.sh")
    venv = ROOT / ".venv"
    if venv.is_symlink():
        line(OK, f".venv -> {os.readlink(venv)}")
    elif venv.exists():
        line(OK if not icloud else WARN, ".venv é uma pasta normal" + (" dentro do iCloud" if icloud else ""))
    else:
        line(BAD, "não existe .venv — rode ./scripts/setup_mac.sh (ou ./scripts/fix_env.sh)")

    # --- python / pacote -----------------------------------------------------------
    print("\n[python]")
    in_venv = Path(sys.executable).resolve().is_relative_to((ROOT / ".venv").resolve()) if venv.exists() else False
    line(OK if in_venv else WARN, ("este python é o do projeto" if in_venv else "este python NÃO é o do projeto — use ./scripts/robo-sim ou .venv/bin/python"))
    try:
        import brain  # noqa: F401

        line(OK, f"import brain → {Path(brain.__file__).parent}")
    except Exception as exc:  # noqa: BLE001
        line(BAD, f"import brain falhou ({exc}) — rode ./scripts/fix_env.sh")
    for mod, extra in (("cv2", "sim"), ("PIL", "sim"), ("sounddevice", "voice"), ("faster_whisper", "voice"), ("websockets", "voice"), ("openai", ""), ("sklearn", ""), ("sqlite_vec", ""), ("fastapi", ""), ("uvicorn", ""), ("sherpa_onnx", "voice")):
        try:
            m = importlib.import_module(mod)
            ver = getattr(m, "__version__", "")
            note = ""
            if mod == "cv2":
                note = f" · janela={'sim' if hasattr(m, 'imshow') else 'NÃO (headless)'} · rostos={'sim' if hasattr(m, 'FaceDetectorYN') else 'NÃO'}"
                if ver.startswith("5."):
                    note += " · OpenCV 5 falha na câmera do Mac: pip install 'opencv-python<5'"
            line(OK if not note or ("NÃO" not in note and "falha" not in note) else WARN, f"{mod} {ver}{note}")
        except Exception as exc:  # noqa: BLE001
            line(WARN, f"{mod} ausente ({str(exc)[:60]})" + (f" — pip install -e '.[{extra}]'" if extra else ""))

    # --- .env -----------------------------------------------------------------------
    print("\n[.env]")
    if not (ROOT / ".env").exists():
        line(WARN, "sem .env — cp .env.example .env")
    dups = dup_env_keys()
    if dups:
        line(WARN, f"chaves repetidas no .env (vale a última): {', '.join(dups)} — ./scripts/fix_env.sh limpa")
    key = env.get("OPENAI_API_KEY") or os.environ.get("OPENAI_API_KEY", "")
    line(OK if key else WARN, "OPENAI_API_KEY " + (f"presente ({key[:7]}…)" if key else "ausente — voz realtime desligada, nuvem desligada"))
    mode = env.get("ROBO_VOICE_MODE", "auto")
    line(OK, f"voz: modo={mode} realtime={env.get('ROBO_REALTIME_MODEL', 'gpt-realtime-2.1')}/{env.get('ROBO_REALTIME_VOICE', 'marin')} · local={env.get('ROBO_STT_MODEL', 'small')}+{env.get('ROBO_TTS_BACKEND', 'say')}")
    db = env.get("ROBO_DB_PATH", "data/memoria.db")
    db_path = Path(os.path.expanduser(db))
    db_path = db_path if db_path.is_absolute() else ROOT / db_path
    line(WARN if (icloud and db_path.is_relative_to(ROOT)) else OK, f"memória: {db_path}{' (SQLite dentro do iCloud — fix_env.sh move para ~/.robo)' if icloud and db_path.is_relative_to(ROOT) else ''}")
    web_on = env.get("ROBO_WEB_ENABLED", "true").lower() not in ("false", "0", "no")
    line(OK, f"painel web: {'http://' + env.get('ROBO_WEB_HOST', '127.0.0.1') + ':' + env.get('ROBO_WEB_PORT', '8765') if web_on else 'desligado'} · sentimento={env.get('ROBO_AFFECT_ENABLED', 'true')} · parental={env.get('ROBO_PARENTAL_ENABLED', 'true')}")
    if db_path.exists():
        try:
            import sqlite3

            con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            prof = con.execute("SELECT value FROM meta WHERE key='profile'").fetchone()
            kids = con.execute("SELECT COUNT(*) FROM child_profiles").fetchone()[0] if con.execute("SELECT name FROM sqlite_master WHERE name='child_profiles'").fetchone() else 0
            con.close()
            if prof:
                p = json.loads(prof[0])
                line(OK, f"perfil salvo: voz {p.get('voice')} · humanidade {p.get('humanity')} · personalidade {p.get('personality')} · inteligência {p.get('intelligence')} · {kids} criança(s)")
            else:
                line(OK, "perfil: padrão (ainda não editado no painel)")
        except Exception:  # noqa: BLE001
            pass

    # --- ollama ---------------------------------------------------------------------
    print("\n[ollama]")
    base = env.get("ROBO_LOCAL_BASE_URL", "http://localhost:11434/v1").rsplit("/v1", 1)[0]
    brain_model = env.get("ROBO_LOCAL_MODEL", "qwen3.5:9b")
    num_ctx = int(env.get("ROBO_LOCAL_NUM_CTX", "8192") or 0)
    tag_sizes: dict[str, int] = {}
    ollama_ok = False
    try:
        with urllib.request.urlopen(base + "/api/tags", timeout=3) as r:
            tag_sizes = {m["name"]: int(m.get("size") or 0) for m in json.load(r).get("models", [])}
        tags = set(tag_sizes)
        ollama_ok = True
        line(OK, f"servidor em {base} com {len(tags)} modelo(s)")
        for want in (brain_model, env.get("ROBO_EMBED_MODEL", "embeddinggemma")):
            have = any(t == want or t.startswith(want + ":") or t.split(":")[0] == want for t in tags)
            line(OK if have else BAD, f"modelo {want}" + ("" if have else f" ausente — ollama pull {want}"))
        if num_ctx and env.get("ROBO_LOCAL_TUNE", "true").lower() not in ("false", "0", "no"):
            slug = "".join(c if c.isalnum() or c == "." else "-" for c in brain_model.lower()).strip("-")
            derived = f"bip-{slug}-c{num_ctx}"
            has_derived = any(t.split(":")[0] == derived for t in tags)
            line(OK if has_derived else WARN, f"cérebro com contexto de {num_ctx} tokens: " + (derived if has_derived else "ainda não criado (o Bip cria na primeira partida; sem ele o Ollama pode cortar o prompt no contexto padrão do servidor)"))
    except Exception as exc:  # noqa: BLE001
        line(BAD, f"Ollama não responde em {base} ({str(exc)[:60]}) — ./scripts/setup_mac.sh ou `ollama serve`")

    # --- memória (tudo divide a mesma memória unificada do Mac) ----------------------
    print("\n[memória]")
    total_gb = 0.0
    try:
        if platform.system() == "Darwin":
            total_gb = int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True, timeout=5).stdout) / 1e9
        else:
            total_gb = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1e9
    except Exception:  # noqa: BLE001
        pass
    if total_gb:
        line(OK, f"RAM total: {total_gb:.0f} GB")
        # o que o cérebro ocupa: o medido pelo Ollama (/api/ps, já com o cache de contexto) ou o tamanho do arquivo + folga
        brain_gb, medido = 0.0, False
        if ollama_ok:
            try:
                with urllib.request.urlopen(base + "/api/ps", timeout=3) as r:
                    loaded = json.load(r).get("models", [])
                for m in loaded:
                    line(OK, f"carregado agora: {m['name']} · {int(m.get('size') or 0) / 1e9:.1f} GB" + (f" · contexto {m['context_length']}" if m.get("context_length") else ""))
                brain_loaded = [m for m in loaded if m["name"].startswith(("bip-", brain_model.split(":")[0]))]
                if brain_loaded:
                    brain_gb, medido = max(int(m.get("size") or 0) for m in brain_loaded) / 1e9, True
            except Exception:  # noqa: BLE001
                pass
            if not brain_gb:
                size = tag_sizes.get(brain_model) or tag_sizes.get(brain_model + ":latest", 0)
                brain_gb = size / 1e9 + 1.0 if size else 0.0
        outros = 6.0  # macOS ~3,5 + Whisper ~1 + Python/OpenCV/rostos ~1 + embedder e navegador/app ~0,5 (estimativa)
        if brain_gb:
            uso = brain_gb + outros
            pct = uso / total_gb * 100
            msg = f"cérebro {brain_gb:.1f} GB ({'medido' if medido else 'estimado'}) + resto ~{outros:.0f} GB (estimativa) = ~{uso:.1f} GB de {total_gb:.0f} GB ({pct:.0f}%)"
            if pct <= 85:
                line(OK, msg)
            elif pct <= 100:
                line(WARN, msg + " — apertado: feche navegador/apps pesados antes da demo; se travar, ROBO_LOCAL_MODEL=qwen3.5:4b")
            else:
                line(BAD, msg + " — não cabe: use um modelo menor (ROBO_LOCAL_MODEL=qwen3.5:4b)")
        if platform.system() == "Darwin":
            try:
                sw = subprocess.run(["sysctl", "-n", "vm.swapusage"], capture_output=True, text=True, timeout=5).stdout
                used = sw.split("used =")[1].split()[0] if "used =" in sw else "?"
                line(OK, f"swap em uso: {used} (se crescer durante a conversa, a memória está curta)")
            except Exception:  # noqa: BLE001
                pass
            if shutil.which("memory_pressure"):
                try:
                    mp = subprocess.run(["memory_pressure"], capture_output=True, text=True, timeout=10).stdout
                    free = [l for l in mp.splitlines() if "free percentage" in l]
                    if free:
                        pct_free = int(free[0].split(":")[1].strip().rstrip("%"))
                        line(OK if pct_free >= 20 else WARN, f"memória livre agora: {pct_free}%" + ("" if pct_free >= 20 else " — pouca; feche apps antes de abrir o Bip"))
                except Exception:  # noqa: BLE001
                    pass

    # --- modelos locais -------------------------------------------------------------
    print("\n[modelos locais]")
    for name, minimum in (("face_detection_yunet_2023mar.onnx", 100_000), ("face_recognition_sface_2021dec.onnx", 10_000_000),
                          ("wespeaker_en_voxceleb_CAM++.onnx", 20_000_000)):
        p = ROOT / "data" / "models" / name
        ok = p.exists() and p.stat().st_size > minimum
        line(OK if ok else WARN, f"{name}" + ("" if ok else " ausente — ./scripts/setup_sim.sh"))
    hf = Path.home() / ".cache" / "huggingface" / "hub"
    whisper = list(hf.glob("models--Systran--faster-whisper-*")) if hf.exists() else []
    line(OK if whisper else WARN, "whisper em cache: " + (", ".join(p.name.split("--")[-1] for p in whisper) if whisper else "nenhum (baixa na primeira vez / setup_sim.sh)"))

    # --- áudio ----------------------------------------------------------------------
    print("\n[áudio]")
    try:
        import sounddevice as sd

        line(OK, f"microfone: {sd.query_devices(kind='input')['name']}")
        line(OK, f"alto-falante: {sd.query_devices(kind='output')['name']}")
    except Exception as exc:  # noqa: BLE001
        line(WARN, f"sem acesso a áudio ({str(exc)[:70]})")
    if platform.system() == "Darwin" and shutil.which("say"):
        try:
            out = subprocess.run(["say", "-v", "?"], capture_output=True, text=True, timeout=10).stdout
            voices = [l.split()[0] for l in out.splitlines() if "pt_BR" in l]
            line(OK if voices else WARN, "vozes pt-BR do macOS: " + (", ".join(voices) if voices else "nenhuma (Ajustes > Acessibilidade > Conteúdo Falado > Vozes)"))
        except Exception:  # noqa: BLE001
            pass

    # --- câmera ---------------------------------------------------------------------
    print("\n[câmera]")
    if quick:
        line(WARN, "pulado (--rapido); rode sem a flag para testar a câmera")
    else:
        try:
            from brain.sim.camera import list_cameras

            for text in list_cameras(max_index=3):
                line(OK if "OK" in text else WARN, text)
        except Exception as exc:  # noqa: BLE001
            line(WARN, f"não deu para testar a câmera ({str(exc)[:70]})")
        if platform.system() == "Darwin":
            print("   (se nenhuma abrir: Ajustes do Sistema > Privacidade e Segurança > Câmera > permita o Terminal)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
