"""Generates the SYNTHETIC test corpus (deterministic, offline).

  tests/data/noise/           noise beds without speech (silence / room-noise test)
  tests/data/hallucination/   borderline noise, speech-envelope noise, trailing-off speech
  tests/data/synthetic/<lang> TTS monologues (structure / duplicate / latency tests only)

Real recordings with reference text belong in tests/data/<lang>/ and are the ONLY basis for
accuracy (WER/CER) claims.

    python -m tools.gen_test_audio
"""
from __future__ import annotations

import subprocess
import sys
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.audio.wavio import load_wav_16k_mono  # noqa: E402

SR = 16000
DATA = ROOT / "tests" / "data"
RNG = np.random.default_rng(1234)


def write(path: Path, x: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())
    print(f"wrote {path.relative_to(ROOT)} ({len(x) / SR:.0f} s)")


def db(x, target_db):
    rms = np.sqrt(np.mean(x ** 2)) + 1e-12
    return x * (10 ** (target_db / 20) / rms)


def brown(n):
    w = RNG.standard_normal(n)
    b = np.cumsum(w)
    b -= np.convolve(b, np.ones(4001) / 4001, mode="same")   # remove drift
    return b / (np.abs(b).max() + 1e-9)


def pink(n):
    f = np.fft.rfftfreq(n, 1 / SR)
    spec = (RNG.standard_normal(f.size) + 1j * RNG.standard_normal(f.size)) / np.sqrt(np.maximum(f, 20))
    return np.fft.irfft(spec, n)


def fan(seconds, level_db=-42):
    n = int(seconds * SR)
    t = np.arange(n) / SR
    hum = sum(np.sin(2 * np.pi * h * t + RNG.uniform(0, 6)) / k for k, h in enumerate((50, 100, 150, 300), 1))
    mod = 1 + 0.15 * np.sin(2 * np.pi * 0.2 * t)
    return db((brown(n) + 0.3 * hum) * mod, level_db)


def clicks(seconds, rate_hz, level_db, burst=False):
    n = int(seconds * SR)
    x = np.zeros(n)
    t = 0.0
    while t < seconds:
        if burst:   # typing: bursts of keystrokes, then pauses
            for _ in range(RNG.integers(3, 15)):
                t += RNG.uniform(0.08, 0.3)
                _click(x, t, level_db)
            t += RNG.uniform(0.5, 4.0)
        else:
            t += RNG.exponential(1 / rate_hz)
            _click(x, t, level_db + RNG.uniform(-6, 6))
    return x


def _click(x, t, level_db):
    i = int(t * SR)
    L = int(RNG.uniform(0.004, 0.02) * SR)
    if i + L >= len(x):
        return
    env = np.exp(-np.arange(L) / (L / 5))
    c = RNG.standard_normal(L) * env
    x[i:i + L] += c * 10 ** (level_db / 20) * 4


def speechlike_noise(seconds, level_db):
    """Pink noise with a 3-6 Hz syllabic envelope: the hardest non-speech case for VAD + Whisper."""
    n = int(seconds * SR)
    t = np.arange(n) / SR
    env = np.zeros(n)
    pos = 0.0
    while pos < seconds:
        dur = RNG.uniform(0.8, 3.0)
        a, b = int(pos * SR), min(n, int((pos + dur) * SR))
        f = RNG.uniform(3, 6)
        env[a:b] = np.clip(np.sin(2 * np.pi * f * t[a:b]), 0, None) ** 2
        pos += dur + RNG.uniform(0.5, 2.5)
    return db(pink(n) * env, level_db)


def tts(culture: str, text: str, out: Path) -> np.ndarray:
    out.parent.mkdir(parents=True, exist_ok=True)
    txt = out.with_suffix(".txt")
    txt.write_text(text, encoding="utf-8")
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "tools" / "tts.ps1"),
                    "-Culture", culture, "-TextFile", str(txt), "-Out", str(out)], check=True, capture_output=True)
    print(f"wrote {out.relative_to(ROOT)} (TTS {culture})")
    return load_wav_16k_mono(out)


DE_1 = ("Die Ergebnisse der letzten Messreihe zeigen deutlich, dass sich die Temperatur im Raum über den Tag "
        "hinweg kaum verändert, obwohl die Sonne am Nachmittag direkt auf die Fenster scheint und die Luft "
        "draußen spürbar wärmer wird. Wir vermuten deshalb, dass die Wände aus Stein die Wärme speichern und "
        "erst in der Nacht langsam wieder abgeben, was für die Bewohner im Sommer ein großer Vorteil ist. "
        "Bevor wir jedoch endgültige Schlüsse ziehen, sollten wir die Sensoren an anderen Stellen anbringen "
        "und die Messung über mehrere Wochen wiederholen, damit zufällige Schwankungen keine Rolle mehr spielen. "
        "Außerdem möchte ich vorschlagen, dass wir die Daten jeden Abend sichern und in einer gemeinsamen Tabelle "
        "festhalten, damit alle Beteiligten jederzeit den aktuellen Stand nachvollziehen können.")
DE_2 = ("Im zweiten Teil der Besprechung geht es um die Planung für das kommende Quartal. Das Team hat sich "
        "darauf geeinigt, zuerst die Benutzeroberfläche zu überarbeiten und danach die Geschwindigkeit der "
        "Verarbeitung zu verbessern, weil viele Rückmeldungen genau diese beiden Punkte betreffen. Es ist "
        "wichtig, dass wir dabei die Zuverlässigkeit nicht aus den Augen verlieren, denn ein Werkzeug, das "
        "gelegentlich falsche Wörter anzeigt, verliert sehr schnell das Vertrauen der Menschen, die damit "
        "arbeiten. Deshalb werden wir jede Änderung zuerst mit echten Aufnahmen prüfen und erst dann "
        "freigeben, wenn die Messwerte eindeutig besser sind als vorher.")
EN_1 = ("The results of the latest series of measurements clearly show that the temperature in the room "
        "barely changes over the course of the day, even though the afternoon sun shines directly onto the "
        "windows and the air outside becomes noticeably warmer. We therefore suspect that the stone walls store "
        "the heat and release it slowly during the night, which is a great advantage for the people living "
        "there in summer. Before we draw any final conclusions, however, we should mount the sensors in other "
        "places and repeat the measurement over several weeks, so that random fluctuations no longer matter. "
        "I would also like to suggest that we back up the data every evening and record it in a shared table, "
        "so that everyone involved can follow the current state at any time.")


def main() -> int:
    # --- noise beds (silence / room-noise test) ---
    write(DATA / "noise" / "room_mix_10min.wav",
          fan(600, -44) + clicks(600, 0, -38, burst=True) + clicks(600, 0.3, -32) + db(pink(600 * SR), -60))
    write(DATA / "noise" / "fan_2min.wav", fan(120, -38))
    write(DATA / "noise" / "keyboard_2min.wav", fan(120, -55) + clicks(120, 0, -30, burst=True))
    write(DATA / "noise" / "clicks_2min.wav", fan(120, -55) + clicks(120, 0.8, -26))
    write(DATA / "noise" / "near_silence_2min.wav", db(RNG.standard_normal(120 * SR), -72))
    write(DATA / "noise" / "digital_silence_1min.wav", np.zeros(60 * SR))

    # --- hallucination bait ---
    write(DATA / "hallucination" / "speechlike_noise_2min.wav", speechlike_noise(120, -30) + fan(120, -50))
    write(DATA / "hallucination" / "borderline_pink_2min.wav",
          db(pink(120 * SR), -45) * (1 + 0.8 * np.sin(2 * np.pi * 0.25 * np.arange(120 * SR) / SR)))

    # --- TTS monologues (synthetic) ---
    syn = DATA / "synthetic"
    de60 = tts("de-DE", DE_1, syn / "de" / "monologue_de_1.wav")
    de60b = tts("de-DE", DE_2, syn / "de" / "monologue_de_2.wav")
    en60 = tts("en-US", EN_1, syn / "en" / "monologue_en_1.wav")
    for lang, sp, txt in (("de", de60, DE_1), ("en", en60, EN_1)):
        # trailing off: speech fading to -60 dB, then 15 s of room noise
        n = len(sp)
        fade = np.ones(n)
        k = int(0.4 * n)
        fade[-k:] = np.logspace(0, -3, k)
        write(DATA / "hallucination" / f"trailing_off_{lang}.wav",
              np.concatenate([sp * fade + fan(n / SR, -52)[:n], fan(15, -50)]))
    # 5-minute German monologue: both paragraphs alternated, natural 0.8 s pauses between paragraphs
    gap = np.zeros(int(0.8 * SR))
    parts, ref = [], []
    while sum(len(p) for p in parts) < 300 * SR:
        for a, t in ((de60, DE_1), (de60b, DE_2)):
            parts += [a, gap]
            ref.append(t)
    write(syn / "de" / "monologue_de_5min.wav", np.concatenate(parts))   # >= 5 min, whole paragraphs
    (syn / "de" / "monologue_de_5min.txt").write_text(" ".join(ref), encoding="utf-8")
    # language switch: German paragraph, pause, English paragraph
    write(syn / "switch_de_en.wav", np.concatenate([de60, np.zeros(2 * SR), en60]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
