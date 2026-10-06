import subprocess
import sys
import time

import numpy as np
import pytest

from brain.sim.voice import NullSTT, NullTTS, Recorder, Speech, _clean_for_speech, build_stt, build_tts

SR = 16000


def _block(seconds: float, amplitude: float, seed: int = 0) -> np.ndarray:
    rng = np.random.RandomState(seed)
    return (rng.randn(int(SR * seconds)) * amplitude).astype(np.float32)


def _recorder(**kw) -> Recorder:
    r = Recorder(silence_s=0.5, max_s=5.0, min_speech_s=0.2, **kw)
    # liga sem abrir o dispositivo (feed manual)
    r.active = True
    r._started_at = time.time()
    r._blocks = []
    r._spoke = False
    r._speech_seconds = r._silence_seconds = 0.0
    return r


def test_recorder_stops_after_speech_then_silence():
    r = _recorder()
    for _ in range(6):  # 0,3 s de ruído de fundo (calibra o piso)
        r.feed(_block(0.05, 0.002))
    assert not r.should_stop and not r.spoke
    for _ in range(8):  # 0,4 s de fala
        r.feed(_block(0.05, 0.1))
    assert r.spoke and r.level > 0.3 and not r.should_stop
    for _ in range(12):  # 0,6 s de silêncio -> para
        r.feed(_block(0.05, 0.002))
    assert r.should_stop
    audio = r.stop()
    assert audio.dtype == np.float32 and audio.size == int(SR * 0.05) * 26
    assert not r.active and r.level == 0.0


def test_recorder_does_not_stop_on_silence_before_speech():
    r = _recorder()
    for _ in range(40):  # 2 s só de silêncio
        r.feed(_block(0.05, 0.001))
    assert not r.should_stop and not r.spoke


def test_recorder_max_duration():
    r = _recorder()
    r._started_at = time.time() - 10
    assert r.should_stop


def test_recorder_ignores_feed_when_inactive():
    r = Recorder()
    r.feed(_block(0.05, 0.5))
    assert r.stop().size == 0


def test_clean_for_speech():
    assert _clean_for_speech("[[AJUDA]] *Oi*  `Leo`\n#top") == "Oi Leo top"


def test_speech_subprocess_lifecycle():
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(5)"])
    sp = Speech(proc, "x")
    assert sp.alive()
    sp.stop()
    time.sleep(0.2)
    assert not sp.alive()
    assert not Speech(None, "nada").alive()


def test_null_backends_and_factories(tmp_path):
    assert NullSTT().transcribe(np.zeros(SR, dtype=np.float32)) == ""
    assert NullTTS().speak("oi").proc is None
    stt, msg = build_stt("none", "small", "pt")
    assert isinstance(stt, NullSTT) and "desligada" in msg
    tts, msg = build_tts("none", "Luciana", 185, tmp_path / "x.onnx")
    assert isinstance(tts, NullTTS)
    tts, msg = build_tts("piper", None, 185, tmp_path / "nao-existe.onnx")
    assert isinstance(tts, NullTTS) and "fala desligada" in msg
