"""GPU proof as a test: real inference on CUDA, no CPU fallback. Synthetic audio = run-check only."""
import pytest

from src import languages, paths

pytestmark = pytest.mark.gpu


@pytest.fixture(scope="module")
def turbo():
    from faster_whisper import WhisperModel
    d = paths.WHISPER_MODELS / paths.WHISPER_LIVE
    if not (d / "model.bin").is_file():
        pytest.fail(f"model missing: {d} (run setup.bat)")
    return WhisperModel(str(d), device="cuda", compute_type="float16", local_files_only=True)


def test_turbo_runs_on_cuda(turbo):
    from src.audio.wavio import load_wav_16k_mono
    assert turbo.model.device == "cuda"
    audio = load_wav_16k_mono(paths.TEST_DATA / "smoke" / "en_smoke.wav")
    segs, _ = turbo.transcribe(audio, language=languages.get("en").whisper_code, task="transcribe",
                               condition_on_previous_text=False, vad_filter=False)
    text = " ".join(s.text for s in segs).lower()
    assert "room" in text and "minutes" in text


def test_cuda_failure_is_loud_not_cpu():
    """Asking for a nonexistent CUDA device must raise, never silently run on CPU."""
    from faster_whisper import WhisperModel
    with pytest.raises(Exception):
        WhisperModel(str(paths.WHISPER_MODELS / paths.WHISPER_LIVE), device="cuda", device_index=7,
                     compute_type="float16", local_files_only=True)
