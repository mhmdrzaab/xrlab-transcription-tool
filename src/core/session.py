"""Session folder (one per Start … Stop):

    sessions/YYYY-MM-DD_HHMM[_title]/
      README.txt              what every file is
      session_info.json       when, title, speakers/sources/languages, models, duration, counts
      transcript/             transcript_<lang>.txt, transcript_bilingual.txt, transcript_<lang>.srt, transcript.json
      audio/                  NN_<speaker>.wav per speaker (optional; native rate, 24-bit)
      data/                   session.jsonl (crash-safe master record), rejected_segments.jsonl, session.log
"""
from __future__ import annotations

import json
import logging
import os
import queue
import re
import struct
import threading
import time
from pathlib import Path

import numpy as np

from src.diagnostics.rejected_log import RejectedLog

log = logging.getLogger(__name__)

README = """This folder is one recording session ({title}).

transcript/   Read these.
  transcript_<language>.txt     Everything said in that language (originals), with time and speaker.
                                A transcript_<language>.txt also exists for each translation language.
  transcript_bilingual.txt      Each sentence with its translation underneath.
  transcript_<language>.srt     Subtitles (times from the session start), e.g. for the video recording.
  transcript.json               All sentences with timing, speaker, languages, word timings (for tools).

audio/        One WAV per speaker, exactly the audio that was transcribed (only if "Save raw audio" was on).
              Native sample rate of the source, 24-bit, mono. Usable while recording; at most ~2 s can be lost
              in a crash.

data/         Technical records.
  session.jsonl                 Master record, written and flushed after every sentence (survives crashes).
  rejected_segments.jsonl       What the quality filter removed and why (never part of the transcript).
  session.log                   Technical log.

session_info.json               When, who, which sources and languages, models, duration, counts.
"""


def _slug(s: str) -> str:
    s = re.sub(r"[^\w\-]+", "-", s.strip(), flags=re.UNICODE).strip("-")
    return s[:48]


class RawRecorder:
    """Crash-safe WAV writer on its own thread: native rate, 24-bit PCM, mono.

    The header's size fields are rewritten and the file flushed + fsynced every `sync_s`, so a crash
    loses at most that much audio and the file stays playable."""

    def __init__(self, path: Path, sync_s: float = 2.0):
        self.path = path
        self.rate: int | None = None
        self.frames = 0
        self.sync_s = sync_s
        self.q: queue.Queue = queue.Queue(maxsize=2000)
        self.dropped = 0
        self._fh = None
        self._t = threading.Thread(target=self._run, name=f"rec-{path.stem}", daemon=True)
        self._t.start()

    def write_native(self, block: np.ndarray, rate: int) -> None:
        """Called from the audio processor thread: enqueue only (no I/O here)."""
        try:
            self.q.put_nowait((block, rate))
        except queue.Full:
            self.dropped += 1

    def _header(self, data_bytes: int) -> bytes:
        ch, bits = 1, 24
        byte_rate = self.rate * ch * bits // 8
        return (b"RIFF" + struct.pack("<I", 36 + data_bytes) + b"WAVE" + b"fmt " +
                struct.pack("<IHHIIHH", 16, 1, ch, self.rate, byte_rate, ch * bits // 8, bits) +
                b"data" + struct.pack("<I", data_bytes))

    def _sync(self):
        if self._fh is None:
            return
        pos = self._fh.tell()
        self._fh.seek(0)
        self._fh.write(self._header(self.frames * 3))
        self._fh.seek(pos)
        self._fh.flush()
        os.fsync(self._fh.fileno())

    def _run(self):
        last = time.monotonic()
        while True:
            try:
                item = self.q.get(timeout=self.sync_s)
            except queue.Empty:
                self._sync()                 # no new audio (e.g. silent source): still keep the file indexed
                last = time.monotonic()
                continue
            if item is None:
                break
            block, rate = item
            if self._fh is None:
                self.rate = int(rate)
                self._fh = open(self.path, "wb")
                self._fh.write(self._header(0))
            x = block.mean(axis=1) if block.ndim == 2 else block
            i = (np.clip(x, -1.0, 1.0 - 1.0 / 8388608) * 8388608.0).astype("<i4")
            b = i.view(np.uint8).reshape(-1, 4)[:, :3].tobytes()      # little-endian 24-bit
            self._fh.write(b)
            self.frames += len(i)
            if time.monotonic() - last >= self.sync_s:
                self._sync()
                last = time.monotonic()
        self._sync()
        if self._fh:
            self._fh.close()

    def close(self) -> None:
        self.q.put(None)
        self._t.join(timeout=10)


class Session:
    def __init__(self, root: Path, stats, save_raw_audio: bool = False, title: str = "",
                 info: dict | None = None):
        root.mkdir(parents=True, exist_ok=True)
        name = time.strftime("%Y-%m-%d_%H%M") + (f"_{_slug(title)}" if title.strip() else "")
        folder, i = root / name, 1
        while folder.exists():
            i += 1
            folder = root / f"{name}_{i}"
        folder.mkdir()
        self.folder = folder
        self.id = folder.name
        self.title = title.strip()
        for sub in ("transcript", "data"):
            (folder / sub).mkdir()
        self.transcript_dir = folder / "transcript"
        self.data_dir = folder / "data"
        self.audio_dir = folder / "audio"
        self.started = time.time()
        self.info = dict(info or {})
        self.info.update({"session_id": self.id, "title": self.title,
                          "started": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.started)),
                          "ended": None, "duration_s": None, "save_raw_audio": save_raw_audio})
        self._write_info()
        (folder / "README.txt").write_text(README.format(title=self.title or self.id), encoding="utf-8")
        self.rejected = RejectedLog(self.data_dir / "rejected_segments.jsonl", stats)
        self._log_handler = logging.FileHandler(self.data_dir / "session.log", encoding="utf-8")
        self._log_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        self._log_handler.setLevel(logging.INFO)
        logging.getLogger().addHandler(self._log_handler)
        self.raw: dict[int, RawRecorder] = {}
        self.save_raw_audio = save_raw_audio

    def _write_info(self):
        tmp = self.folder / "session_info.json.tmp"
        tmp.write_text(json.dumps(self.info, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.folder / "session_info.json")

    def raw_writer(self, mic_id: int, speaker: str = "") -> RawRecorder | None:
        if not self.save_raw_audio:
            return None
        self.audio_dir.mkdir(exist_ok=True)
        name = f"{mic_id + 1:02d}_{_slug(speaker) or 'speaker'}.wav"
        self.raw[mic_id] = RawRecorder(self.audio_dir / name)
        return self.raw[mic_id]

    def close(self, summary: dict | None = None) -> None:
        for w in self.raw.values():
            w.close()
        ended = time.time()
        self.info.update({"ended": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ended)),
                          "duration_s": round(ended - self.started, 1)})
        if self.raw:
            self.info["audio_files"] = {r.path.name: {"sample_rate": r.rate, "bits": 24, "channels": 1,
                                                      "seconds": round(r.frames / r.rate, 1) if r.rate else 0,
                                                      "dropped_blocks": r.dropped}
                                        for r in self.raw.values()}
        if summary:
            self.info["counts"] = summary
        self._write_info()
        self.rejected.close()
        logging.getLogger().removeHandler(self._log_handler)
        self._log_handler.close()


def list_sessions(root: Path) -> list[dict]:
    """For the 'Saved sessions' view: newest first."""
    out = []
    if not root.is_dir():
        return out
    for d in sorted((p for p in root.iterdir() if p.is_dir()), reverse=True):
        info = {}
        try:
            info = json.loads((d / "session_info.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        out.append({"folder": str(d), "name": d.name, "title": info.get("title", ""),
                    "started": info.get("started", d.name), "duration_s": info.get("duration_s"),
                    "speakers": [s.get("name") for s in info.get("speakers", [])],
                    "words": (info.get("counts") or {}).get("words")})
    return out
