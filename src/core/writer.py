"""Crash-safe session writer (own thread).

session.jsonl records, each flushed + fsynced immediately:
  {"type": "segment", "event": {...}}   first time a canonical segment is finalized
  {"type": "update",  "event": {...}}   later revisions of the same id (translation ok/failed)
Readers merge by id (last record wins) and tolerate a truncated final line.
transcript_<lang>.txt files are split by language (source and translation).
"""
from __future__ import annotations

import json
import logging
import os
import queue
import threading
import time
from pathlib import Path

from src.core.events import CANONICAL, TR_OK, TranscriptEvent

log = logging.getLogger(__name__)
_STOP = object()


def fmt_ts(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def read_session_jsonl(path: Path) -> tuple[list[TranscriptEvent], int]:
    """Returns (events merged by id in first-seen order, number of corrupt/truncated lines)."""
    merged: dict[str, TranscriptEvent] = {}
    bad = 0
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
                ev = TranscriptEvent.from_dict(rec["event"])
            except Exception:
                bad += 1
                continue
            merged[ev.id] = ev
    return list(merged.values()), bad


class SessionWriter:
    def __init__(self, folder: Path, bus, stats, max_queue: int = 10000):
        self.folder = Path(folder)
        self.data_dir = self.folder / "data"
        self.transcript_dir = self.folder / "transcript"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.transcript_dir.mkdir(parents=True, exist_ok=True)
        self.jsonl_path = self.data_dir / "session.jsonl"
        self.stats = stats
        self.q: queue.Queue = queue.Queue(maxsize=max_queue)
        self._jsonl = open(self.jsonl_path, "a", encoding="utf-8")
        self._txt: dict[str, object] = {}
        self._seen: set[str] = set()
        self.last_saved: float | None = None
        self.word_count = 0
        self._unsub = bus.subscribe(self._on_event, TranscriptEvent)
        self._t = threading.Thread(target=self._run, name="writer", daemon=True)
        self._t.start()

    def _on_event(self, ev: TranscriptEvent) -> None:
        if ev.stage != CANONICAL or not ev.is_final:
            return
        try:
            self.q.put(ev, timeout=2.0)
        except queue.Full:
            self.stats.inc("writer.queue_overflow")
            log.error("writer queue full; event %s NOT saved", ev.id)

    def _txt_file(self, lang: str):
        if lang not in self._txt:
            self._txt[lang] = open(self.transcript_dir / f"transcript_{lang}.txt", "a", encoding="utf-8")
        return self._txt[lang]

    @staticmethod
    def _sync(fh) -> None:
        fh.flush()
        os.fsync(fh.fileno())

    def _run(self) -> None:
        while True:
            ev = self.q.get()
            try:
                if ev is _STOP:
                    return
                self._write(ev)
            except Exception:
                self.stats.inc("writer.errors")
                log.exception("writer failed for %s", getattr(ev, "id", "?"))
            finally:
                self.q.task_done()

    def _write(self, ev: TranscriptEvent) -> None:
        first = ev.id not in self._seen
        rec = {"type": "segment" if first else "update", "event": ev.to_dict()}
        self._jsonl.write(json.dumps(rec, ensure_ascii=False) + "\n")
        self._sync(self._jsonl)
        if first:
            self._seen.add(ev.id)
            self.word_count += len(ev.source_text.split())
            fh = self._txt_file(ev.source_language)
            fh.write(f"[{fmt_ts(ev.start)}] {ev.speaker}: {ev.source_text}\n")
            self._sync(fh)
        if ev.translation_status == TR_OK and ev.translated_text and ev.target_language:
            fh = self._txt_file(ev.target_language)
            fh.write(f"[{fmt_ts(ev.start)}] {ev.speaker}: {ev.translated_text}\n")
            self._sync(fh)
        self.last_saved = time.time()
        self.stats.inc("writer.records")

    def close(self) -> None:
        self._unsub()
        self.q.put(_STOP)
        self._t.join(timeout=30)
        self._sync(self._jsonl)
        self._jsonl.close()
        for fh in self._txt.values():
            fh.close()
        events, bad = read_session_jsonl(self.jsonl_path)
        events.sort(key=lambda e: (e.start, e.mic_id))
        self.events = events
        out = {"session_id": self.folder.name, "segments": [e.to_dict() for e in events], "corrupt_lines": bad}
        self._atomic(self.transcript_dir / "transcript.json", json.dumps(out, ensure_ascii=False, indent=2))
        # reader-friendly extras (derived from session.jsonl, which stays the master record)
        lines = []
        for e in events:
            lines.append(f"[{fmt_ts(e.start)}] {e.speaker} ({e.source_language}): {e.source_text}")
            if e.translated_text:
                lines.append(f"{' ' * 11}({e.target_language}) {e.translated_text}")
            lines.append("")
        self._atomic(self.transcript_dir / "transcript_bilingual.txt", "\n".join(lines))
        langs = {e.source_language for e in events} | {e.target_language for e in events if e.translated_text}
        for lang in sorted(l for l in langs if l):
            cues = []
            for e in events:
                if e.source_language == lang:
                    cues.append((e.start, e.end, e.speaker, e.source_text))
                elif e.target_language == lang and e.translated_text:
                    cues.append((e.start, e.end, e.speaker, e.translated_text))
            self._atomic(self.transcript_dir / f"transcript_{lang}.srt", srt(cues))

    def _atomic(self, path: Path, text: str) -> None:
        tmp = path.with_suffix(path.suffix + ".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(text)
            self._sync(fh)
        os.replace(tmp, path)


def _srt_time(t: float) -> str:
    ms = int(round(max(0.0, t) * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def srt(cues, max_line: int = 42) -> str:
    """SubRip subtitles: one cue per sentence, wrapped to two-line-ish blocks, min 1.2 s on screen."""
    import textwrap
    out = []
    for n, (a, b, speaker, text) in enumerate(cues, start=1):
        b = max(b, a + 1.2)
        body = "\n".join(textwrap.wrap(f"{speaker}: {text}", max_line)) or text
        out.append(f"{n}\n{_srt_time(a)} --> {_srt_time(b)}\n{body}\n")
    return "\n".join(out)
