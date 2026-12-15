import numpy as np

from src.engine.segmenter import FRAME, FRAME_S, Segmenter, SegmenterConfig


def run(pattern, cfg=None, dbs=None):
    """pattern: list of (n_frames, prob). Frames carry their index as a constant value."""
    chunks, discards, snaps = [], [], []
    seg = Segmenter(cfg or SegmenterConfig(), 0, chunks.append, snaps.append,
                    lambda s, d, sp: discards.append((s, d, sp)), lambda: "xx")
    i = 0
    for n, p in pattern:
        for _ in range(n):
            frame = np.full(FRAME, i, dtype=np.float32)
            d = dbs(i) if dbs else (-20.0 if p >= 0.5 else -60.0)
            seg.push(frame, p, gate_open=d > -50, db=d)
            i += 1
    seg.flush()
    return chunks, discards, snaps


def frames(sec):
    return round(sec / FRAME_S)


def test_simple_utterance_with_preroll_and_postpad():
    chunks, discards, _ = run([(frames(1), 0.0), (frames(1.0), 0.9), (frames(1.0), 0.0)])
    assert len(chunks) == 1 and not discards
    c = chunks[0]
    first_speech = frames(1)
    first_frame = int(c.audio[0])
    assert first_speech - first_frame == round(0.3 / FRAME_S)      # 300 ms pre-roll
    last_frame = int(c.audio[-1])
    assert last_frame - (first_speech + frames(1.0) - 1) == round(0.15 / FRAME_S)   # 150 ms post-pad
    assert c.is_last and c.language == "xx"
    assert abs(c.start - first_frame * FRAME_S) < 1e-9


def test_short_blip_discarded_and_reported():
    chunks, discards, _ = run([(frames(1), 0.0), (3, 0.9), (frames(1), 0.0)])
    assert chunks == [] and len(discards) == 1


def test_gate_closed_prevents_start():
    chunks, _, _ = run([(frames(2), 0.9)], dbs=lambda i: -65.0)
    assert chunks == []


def test_long_monologue_cut_with_overlap_and_no_gap():
    # 20 s continuous speech, 160 ms low-energy gaps (between words) every 1.6 s
    dips = lambda i: -45.0 if (i % 50) < 5 else -20.0
    chunks, _, _ = run([(frames(0.5), 0.0), (frames(20), 0.9), (frames(1), 0.0)], dbs=dips)
    assert len(chunks) >= 3
    for a, b in zip(chunks, chunks[1:]):
        assert not a.is_last and a.duration <= 7.0 + 1e-6
        assert a.utterance_id == b.utterance_id and b.chunk_index == a.chunk_index + 1
        assert abs((a.end - b.start) - 0.45) < FRAME_S + 1e-6        # ~0.45 s overlap
        assert int(a.audio[-1]) % 50 in range(0, 5)                   # cut inside a low-energy gap
    assert chunks[-1].is_last
    # coverage: every frame between first and last appears in some chunk (no gap)
    covered = set()
    for c in chunks:
        covered.update(int(v) for v in c.audio[::FRAME])
    lo, hi = int(chunks[0].audio[0]), int(chunks[-1].audio[-1])
    assert set(range(lo, hi + 1)) <= covered


def test_brief_dip_inside_speech_does_not_split():
    chunks, _, _ = run([(frames(1), 0.9), (frames(0.3), 0.1), (frames(1), 0.9), (frames(1), 0.0)])
    assert len(chunks) == 1


def test_end_of_stream_flushes():
    chunks, _, _ = run([(frames(0.5), 0.0), (frames(1.0), 0.9)])
    assert len(chunks) == 1 and chunks[0].is_last


def test_snapshots_emitted_for_tier1():
    _, _, snaps = run([(frames(0.5), 0.0), (frames(2.0), 0.9), (frames(1), 0.0)])
    assert snaps and all(not s.is_last for s in snaps)
    assert len(snaps[-1].audio) > len(snaps[0].audio)
