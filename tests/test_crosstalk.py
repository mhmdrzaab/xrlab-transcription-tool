"""Mic separation: clip-on mics on one receiver hear each other (reported on the RTX 5080 PC with a DJI Mic 3).
Synthetic 4-channel audio: each person's voice reaches the other mics 18 dB quieter (typical at ~1 m)."""
import queue

import numpy as np

from src.audio.processor import apply_gain
from src.audio.sources import CrosstalkGate, CrosstalkSettings, DeviceStream, strength_to_margin

RATE, BLOCK = 48000, 960            # 20 ms blocks, like the app
rng = np.random.default_rng(0)


def voice(db):
    return (rng.standard_normal(BLOCK) * 10 ** (db / 20)).astype(np.float32)


def block(talkers: dict[int, float], bleed_db=18.0, floor_db=-66.0):
    """talkers: channel -> speaking level (dBFS). Every voice also reaches every other mic bleed_db quieter."""
    x = np.stack([voice(floor_db) for _ in range(4)], axis=1)
    for ch, db in talkers.items():
        v = voice(db)
        for c in range(4):
            x[:, c] += v if c == ch else v * 10 ** (-bleed_db / 20)
    return x


def run(gate, talkers, seconds=0.6, t0=0.0, **kw):
    t, g = t0, None
    for _ in range(int(seconds / 0.02)):
        g = dict(gate.update(block(talkers, **kw), t, RATE))
        t += 0.02
    return g, t


def settings(strength=6, enabled=True):
    s = CrosstalkSettings()
    s.enabled, s.margin_db = enabled, strength_to_margin(strength)
    return s


def test_one_person_talking_other_mics_are_lowered():
    gate = CrosstalkGate([0, 1, 2, 3], settings())
    g, _ = run(gate, {0: -22})
    assert g[0] == 1.0 and all(g[c] < 0.05 for c in (1, 2, 3))
    assert gate.suppressed == {0: False, 1: True, 2: True, 3: True}


def test_two_people_really_talking_at_once_both_stay_on():
    gate = CrosstalkGate([0, 1, 2, 3], settings())
    g, _ = run(gate, {0: -22, 2: -25})
    assert g[0] == 1.0 and g[2] == 1.0 and g[1] < 0.05 and g[3] < 0.05


def test_silence_is_never_gated():
    gate = CrosstalkGate([0, 1, 2, 3], settings())
    g, _ = run(gate, {})
    assert all(v == 1.0 for v in g.values())          # quiet room: speech detection decides, not the gate


def test_handover_keeps_the_end_of_a_sentence_then_switches():
    gate = CrosstalkGate([0, 1, 2, 3], settings())
    _, t = run(gate, {0: -22})
    g, t = run(gate, {1: -22}, seconds=0.1, t0=t)       # Ben starts: Anna's last words are not cut at once
    assert g[1] == 1.0 and g[0] == 1.0
    g, _ = run(gate, {1: -22}, seconds=0.6, t0=t)
    assert g[1] == 1.0 and g[0] < 0.05                  # after the hold, Anna's mic carries only Ben


def test_strength_and_switch():
    assert strength_to_margin(1) == 20 and strength_to_margin(6) == 10 and strength_to_margin(10) == 3
    gentle = CrosstalkGate([0, 1], settings(strength=1))
    g, _ = run(gentle, {0: -22}, bleed_db=14)           # 14 dB bleed is within 20 dB: gentle keeps it on
    assert g[1] == 1.0
    strong = CrosstalkGate([0, 1], settings(strength=8))
    g, _ = run(strong, {0: -22}, bleed_db=14)
    assert g[1] < 0.05
    off = CrosstalkGate([0, 1, 2, 3], settings(enabled=False))
    g, _ = run(off, {0: -22})
    assert all(v == 1.0 for v in g.values())


def test_gain_ramps_without_clicks():
    x = np.ones(BLOCK, dtype=np.float32)
    y = apply_gain(x, 1.0, 0.03)
    assert y[0] == 1.0 and abs(y[-1] - 0.03) < 1e-6 and np.all(np.diff(y) <= 0)   # smooth fade, no step
    assert apply_gain(x, 1.0, 1.0) is x                                           # open: untouched


class _Tap:
    def __init__(self, ch):
        self.channel, self.mic_id, self.q = ch, ch, queue.Queue()


def test_device_stream_sends_the_gain_with_each_block_and_raw_audio_untouched():
    st = DeviceStream("Microphone (3- Wireless Mic Rx)")
    st.rate = RATE
    st.taps = [_Tap(c) for c in range(4)]
    x = None
    for _ in range(30):
        x = block({0: -22})
        st._callback(x, BLOCK, None, None)
    items = [t.q.queue[-1] for t in st.taps]
    assert items[0][2] == 1.0 and all(it[2] < 0.05 for it in items[1:])
    assert np.array_equal(items[1][0], x[:, 1])        # the block itself is the original sound (recordings)
