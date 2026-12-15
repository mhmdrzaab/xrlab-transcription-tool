"""Mic amplification (live output). Silent: the real output is only opened with volume 0 and silence."""
import time

import numpy as np
import pytest

from src.audio.monitor import MAX_S, Monitor, output_devices, soft_limit

RATE, BLOCK = 48000, 960


def fake_running(m: Monitor, gain=1.0, only_active=True):
    m.enabled, m.gain, m.only_active, m._stream, m._out_rate = True, gain, only_active, object(), RATE
    return m


def block(levels):
    """4 channels, constant value per channel (easy to check the mix)."""
    return np.stack([np.full(BLOCK, v, np.float32) for v in levels], axis=1)


def pull(m: Monitor, frames=BLOCK):
    m._priming = False                                             # unit tests check the mix, not the cushion
    out = np.zeros((frames, 2), np.float32)
    m._callback(out, frames, None, None)
    return out


def test_only_the_person_speaking_is_amplified():
    m = fake_running(Monitor())
    gains = {0: 1.0, 1: 0.03, 2: 0.03, 3: 0.03}                 # mic separation: Anna talks
    m.push(block([0.2, 0.2, 0.2, 0.2]), gains, [0, 1, 2, 3], RATE)
    out = pull(m)
    assert out[0, 0] == pytest.approx(0.2 + 3 * 0.2 * 0.03, abs=1e-6) and np.array_equal(out[:, 0], out[:, 1])
    m2 = fake_running(Monitor(), only_active=False)               # every mic open
    m2.push(block([0.2, 0.2, 0.2, 0.2]), gains, [0, 1, 2, 3], RATE)
    assert pull(m2)[0, 0] == pytest.approx(0.8, abs=1e-5)


def test_volume_and_soft_limit_never_clip():
    m = fake_running(Monitor(), gain=4.0)                          # 400 %
    m.push(block([0.5, 0, 0, 0]), {0: 1.0}, [0], RATE)
    out = pull(m)
    assert 0.8 < out[0, 0] < 1.0                                   # boosted, bent below full scale
    assert np.all(np.abs(soft_limit(np.linspace(-3, 3, 101).astype(np.float32))) <= 1.0)   # never beyond full scale
    quiet = np.full(10, 0.3, np.float32)
    assert soft_limit(quiet) is quiet                              # normal levels untouched


def test_delay_never_grows_when_the_output_falls_behind():
    m = fake_running(Monitor())
    for _ in range(50):                                            # 1 s pushed, nothing pulled
        m.push(block([0.1, 0, 0, 0]), {0: 1.0}, [0], RATE)
    assert m._queued <= MAX_S * RATE + BLOCK and m.dropped > 0


def test_underrun_gives_silence_not_noise():
    m = fake_running(Monitor())
    out = pull(m)
    assert not out.any() and m.underruns == 1


def test_off_means_nothing_is_queued():
    m = Monitor()
    m.push(block([0.5, 0.5, 0.5, 0.5]), {}, [0, 1], RATE)
    assert m._queued == 0 and not m.running


def test_real_output_opens_runs_and_closes_silently():
    outs = output_devices()
    if not outs:
        pytest.skip("no audio output on this machine")
    m = Monitor()
    m.configure(True, None, 0)                                     # volume 0: silent
    if m.error:
        pytest.skip(f"output not available: {m.error}")
    assert m.running
    t0 = time.time()
    while time.time() - t0 < 1.0:                                  # 1 s of silence through the real device
        m.push(np.zeros((BLOCK, 4), np.float32), {0: 1.0}, [0], RATE)
        time.sleep(0.02)
    lat = m._stream.latency
    m.configure(False, None, 0)
    assert not m.running and lat < 0.1
    print(f"\noutput latency reported by Windows: {lat * 1000:.1f} ms")


def test_cushion_plays_smoothly_without_gaps():
    """Receiver: 20 ms pieces. Output: 10 ms requests at other moments. After the 30 ms cushion fills,
    there must be no gap (no crackle)."""
    m = fake_running(Monitor())
    out_frames, got, gaps = 480, [], 0
    for step in range(200):                                        # 2 s: push every 2nd output tick
        if step % 2 == 0:
            m.push(block([0.1, 0, 0, 0]), {0: 1.0}, [0], RATE)
        o = np.zeros((out_frames, 2), np.float32)
        before = m.underruns
        m._callback(o, out_frames, None, None)
        got.append(o[:, 0].copy())
        if step > 10 and m.underruns > before:
            gaps += 1
    played = np.concatenate(got)
    start = int(np.argmax(played > 0))
    assert gaps == 0 and np.all(played[start:] > 0)                # continuous once it started
    assert start <= 0.04 * RATE                                    # cushion adds ~30 ms, not more
