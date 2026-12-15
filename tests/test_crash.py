"""Crash test: kill the process mid-session; session.jsonl must be intact up to the last finalized segment."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from src.core.writer import read_session_jsonl

ROOT = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.gpu


def test_kill_mid_session_keeps_jsonl_intact(tmp_path):
    wav = ROOT / "tests" / "data" / "synthetic" / "de" / "monologue_de_5min.wav"
    settings = tmp_path / "settings.json"
    sessions = tmp_path / "sessions"
    code = (
        "import sys; sys.path.insert(0, r'%s');"
        "from src.runtime_env import prepare_runtime; prepare_runtime();"
        "from pathlib import Path;"
        "from src.core.pipeline import Models, Pipeline, MicSpec, file_noise_floor;"
        "from src.audio.capture import FileSource;"
        "m = Models.load(tier1=False);"
        "src = FileSource(0, r'%s', realtime=True);"
        "p = Pipeline(m, [MicSpec(0, src, 'Speaker 1', 'de', 'en', floor_db=file_noise_floor(src.audio))],"
        " session_root=Path(r'%s'), enable_tier1=False);"
        "p.start(); print('STARTED', flush=True); p.wait_sources_done()"
    ) % (ROOT, wav, sessions)
    proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            text=True, cwd=ROOT)
    try:
        assert proc.stdout.readline().strip() == "STARTED"
        # wait until at least 3 segments were written, then kill hard
        deadline = time.time() + 120
        jsonl = None
        while time.time() < deadline:
            found = list(sessions.glob("*/data/session.jsonl"))
            if found and sum('"type": "segment"' in ln for ln in open(found[0], encoding="utf-8")) >= 3:
                jsonl = found[0]
                break
            time.sleep(0.2)
        assert jsonl is not None, "no segments written within 120 s"
        time.sleep(1.3)   # land somewhere in the middle of further decoding
    finally:
        proc.kill()       # TerminateProcess on Windows: no cleanup handlers run
        proc.wait(timeout=10)
    events, bad = read_session_jsonl(jsonl)
    lines = jsonl.read_text(encoding="utf-8").splitlines()
    assert len(events) >= 3
    assert bad == 0, "a fsynced line was corrupted"
    for ln in lines:
        json.loads(ln)                    # every line complete
    txt = jsonl.parent.parent / "transcript" / "transcript_de.txt"
    assert txt.exists() and len(txt.read_text(encoding="utf-8").splitlines()) == len(
        [l for l in lines if json.loads(l)["type"] == "segment"])
    assert not (jsonl.parent.parent / "transcript" / "transcript.json").exists()   # only written on clean close
