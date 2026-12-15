"""Windows process-loopback capture (Windows 10 build 20348+ / Windows 11): record the audio that ONE program
(and its child processes) plays, or everything EXCEPT one program (used for "system audio" minus this app).

Uses ActivateAudioInterfaceAsync("VAD\\Process_Loopback") via comtypes. Delivers 48 kHz stereo int16 blocks
into a bounded queue with the same (block, wall_time) contract as MicCapture. When the program is silent,
WASAPI delivers no packets; silence is synthesized so the stream clock (and end-of-utterance detection) keeps
running.

Browsers: every tab plays through the browser's process tree, so a single TAB cannot be isolated from
outside the browser. Capturing the browser captures all of its tabs.
"""
from __future__ import annotations

import ctypes
import logging
import queue
import threading
import time
from ctypes import POINTER, Structure, byref, c_int, c_longlong, c_uint32, c_uint64, c_ulong, c_ushort, c_void_p
from ctypes import wintypes

import numpy as np

log = logging.getLogger(__name__)

RATE, CHANNELS = 48000, 2
INCLUDE_TREE, EXCLUDE_TREE = 0, 1

try:
    import comtypes
    from comtypes import COMMETHOD, GUID, HRESULT, COMObject, IUnknown

    class WAVEFORMATEX(Structure):
        _fields_ = [("wFormatTag", wintypes.WORD), ("nChannels", wintypes.WORD), ("nSamplesPerSec", wintypes.DWORD),
                    ("nAvgBytesPerSec", wintypes.DWORD), ("nBlockAlign", wintypes.WORD),
                    ("wBitsPerSample", wintypes.WORD), ("cbSize", wintypes.WORD)]

    class IAudioCaptureClient(IUnknown):
        _iid_ = GUID("{C8ADBD64-E71E-48a0-A4DE-185C395CD317}")
        _methods_ = [
            COMMETHOD([], HRESULT, "GetBuffer", (["out"], POINTER(POINTER(ctypes.c_byte)), "ppData"),
                      (["out"], POINTER(c_uint32), "pNumFramesToRead"), (["out"], POINTER(wintypes.DWORD), "pdwFlags"),
                      (["out"], POINTER(c_uint64), "pu64DevicePosition"), (["out"], POINTER(c_uint64), "pu64QPCPosition")),
            COMMETHOD([], HRESULT, "ReleaseBuffer", (["in"], c_uint32, "NumFramesRead")),
            COMMETHOD([], HRESULT, "GetNextPacketSize", (["out"], POINTER(c_uint32), "pNumFramesInNextPacket")),
        ]

    class IAudioClient(IUnknown):
        _iid_ = GUID("{1CB9AD4C-DBFA-4c32-B178-C2F568A703B2}")
        _methods_ = [
            COMMETHOD([], HRESULT, "Initialize", (["in"], c_int, "ShareMode"), (["in"], wintypes.DWORD, "StreamFlags"),
                      (["in"], c_longlong, "hnsBufferDuration"), (["in"], c_longlong, "hnsPeriodicity"),
                      (["in"], POINTER(WAVEFORMATEX), "pFormat"), (["in"], POINTER(GUID), "AudioSessionGuid")),
            COMMETHOD([], HRESULT, "GetBufferSize", (["out"], POINTER(c_uint32), "pNumBufferFrames")),
            COMMETHOD([], HRESULT, "GetStreamLatency", (["out"], POINTER(c_longlong), "phnsLatency")),
            COMMETHOD([], HRESULT, "GetCurrentPadding", (["out"], POINTER(c_uint32), "pNumPaddingFrames")),
            COMMETHOD([], HRESULT, "IsFormatSupported", (["in"], c_int, "ShareMode"),
                      (["in"], POINTER(WAVEFORMATEX), "pFormat"), (["out"], POINTER(POINTER(WAVEFORMATEX)), "ppClosest")),
            COMMETHOD([], HRESULT, "GetMixFormat", (["out"], POINTER(POINTER(WAVEFORMATEX)), "ppDeviceFormat")),
            COMMETHOD([], HRESULT, "GetDevicePeriod", (["out"], POINTER(c_longlong), "phnsDefault"),
                      (["out"], POINTER(c_longlong), "phnsMinimum")),
            COMMETHOD([], HRESULT, "Start"),
            COMMETHOD([], HRESULT, "Stop"),
            COMMETHOD([], HRESULT, "Reset"),
            COMMETHOD([], HRESULT, "SetEventHandle", (["in"], wintypes.HANDLE, "eventHandle")),
            COMMETHOD([], HRESULT, "GetService", (["in"], POINTER(GUID), "riid"), (["out"], POINTER(c_void_p), "ppv")),
        ]

    class IActivateAudioInterfaceAsyncOperation(IUnknown):
        _iid_ = GUID("{72A22D78-CDE4-431D-B8CC-843A71199B6D}")
        _methods_ = [COMMETHOD([], HRESULT, "GetActivateResult", (["out"], POINTER(HRESULT), "activateResult"),
                               (["out"], POINTER(POINTER(IUnknown)), "activatedInterface"))]

    class IActivateAudioInterfaceCompletionHandler(IUnknown):
        _iid_ = GUID("{41D949AB-9862-444A-80F6-C261334DA5EB}")
        _methods_ = [COMMETHOD([], HRESULT, "ActivateCompleted",
                               (["in"], POINTER(IActivateAudioInterfaceAsyncOperation), "activateOperation"))]

    class IAgileObject(IUnknown):
        _iid_ = GUID("{94ea2b94-e9cc-49e0-c0ff-ee64ca8f5b90}")
        _methods_ = []

    class _Handler(COMObject):
        _com_interfaces_ = [IActivateAudioInterfaceCompletionHandler, IAgileObject]

        def __init__(self):
            super().__init__()
            self.done = threading.Event()

        def ActivateCompleted(self, op):
            self.done.set()
            return 0

    class _LoopbackParams(Structure):
        _fields_ = [("TargetProcessId", wintypes.DWORD), ("ProcessLoopbackMode", c_int)]

    class _ActivationParams(Structure):
        _fields_ = [("ActivationType", c_int), ("ProcessLoopbackParams", _LoopbackParams)]

    class _Blob(Structure):
        _fields_ = [("cbSize", c_ulong), ("pBlobData", c_void_p)]

    class _PropVariant(Structure):
        _fields_ = [("vt", c_ushort), ("r1", c_ushort), ("r2", c_ushort), ("r3", c_ushort), ("blob", _Blob)]

    AVAILABLE = True
except Exception as _e:  # comtypes missing -> feature unavailable, reported in the UI / diagnostic
    AVAILABLE = False
    log.warning("process loopback unavailable: %s", _e)

AUDCLNT_STREAMFLAGS_LOOPBACK = 0x00020000
AUDCLNT_STREAMFLAGS_EVENTCALLBACK = 0x00040000
AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM = 0x80000000
AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY = 0x08000000
AUDCLNT_BUFFERFLAGS_SILENT = 0x2
VT_BLOB = 65
ACTIVATION_PROCESS_LOOPBACK = 1


class ProcessLoopbackError(RuntimeError):
    pass


class ProcessLoopbackCapture:
    """Same contract as MicCapture: .q gets (block float32 [n, 2], wall_time); .rate / .channels / .mic_id."""

    def __init__(self, mic_id: int, pid: int, mode: int = INCLUDE_TREE, stats=None, bus=None,
                 queue_blocks: int = 400, label: str = ""):
        if not AVAILABLE:
            raise ProcessLoopbackError("comtypes is not installed")
        self.mic_id = mic_id
        self.pid = pid
        self.mode = mode
        self.stats = stats
        self.bus = bus
        self.label = label
        self.rate, self.channels = RATE, CHANNELS
        self.q: queue.Queue = queue.Queue(maxsize=queue_blocks)
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._error: Exception | None = None
        self._t: threading.Thread | None = None
        self.packets = 0
        self.silence_fill_s = 0.0

    def _put(self, block: np.ndarray) -> None:
        try:
            self.q.put_nowait((block, time.time()))
        except queue.Full:
            if self.stats:
                self.stats.inc(f"mic{self.mic_id}.capture_overflow_blocks")

    def start(self, timeout: float = 5.0) -> None:
        self._t = threading.Thread(target=self._run, name=f"loopback{self.mic_id}", daemon=True)
        self._t.start()
        if not self._ready.wait(timeout):
            raise ProcessLoopbackError("process loopback did not start within 5 s")
        if self._error:
            raise ProcessLoopbackError(str(self._error))

    def stop(self) -> None:
        from src.audio.capture import EOF
        self._stop.set()
        if self._t:
            self._t.join(timeout=3)
        self.q.put(EOF)

    # ------------------------------------------------------------------
    def _activate(self):
        params = _ActivationParams(ACTIVATION_PROCESS_LOOPBACK, _LoopbackParams(self.pid, self.mode))
        pv = _PropVariant()
        pv.vt = VT_BLOB
        pv.blob.cbSize = ctypes.sizeof(params)
        pv.blob.pBlobData = ctypes.cast(ctypes.pointer(params), c_void_p)
        handler = _Handler()
        op = POINTER(IActivateAudioInterfaceAsyncOperation)()
        fn = ctypes.windll.Mmdevapi.ActivateAudioInterfaceAsync
        fn.argtypes = [wintypes.LPCWSTR, POINTER(GUID), POINTER(_PropVariant),
                       POINTER(IActivateAudioInterfaceCompletionHandler),
                       POINTER(POINTER(IActivateAudioInterfaceAsyncOperation))]
        fn.restype = HRESULT
        iid = IAudioClient._iid_
        fn("VAD\\Process_Loopback", byref(iid), byref(pv),
           handler.QueryInterface(IActivateAudioInterfaceCompletionHandler), byref(op))
        if not handler.done.wait(5):
            raise ProcessLoopbackError("activation callback timed out")
        hr, unk = op.GetActivateResult()
        if hr != 0:
            raise ProcessLoopbackError(f"activation failed (HRESULT 0x{hr & 0xFFFFFFFF:08X})")
        return unk.QueryInterface(IAudioClient)

    def _run(self) -> None:
        comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        try:
            client = self._activate()
            fmt = WAVEFORMATEX(1, CHANNELS, RATE, RATE * CHANNELS * 2, CHANNELS * 2, 16, 0)
            flags = (AUDCLNT_STREAMFLAGS_LOOPBACK | AUDCLNT_STREAMFLAGS_EVENTCALLBACK
                     | AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM | AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY)
            client.Initialize(0, flags, 200_000, 0, byref(fmt), None)        # 20 ms buffer, shared mode
            event = ctypes.windll.kernel32.CreateEventW(None, False, False, None)
            client.SetEventHandle(event)
            ptr = client.GetService(byref(IAudioCaptureClient._iid_))
            cap = ctypes.cast(ptr, POINTER(IAudioCaptureClient))
            client.Start()
        except Exception as e:
            self._error = e
            self._ready.set()
            comtypes.CoUninitialize()
            return
        self._ready.set()
        log.info("process loopback %s pid=%d mode=%d started", self.label, self.pid, self.mode)
        last = time.perf_counter()
        try:
            while not self._stop.is_set():
                ctypes.windll.kernel32.WaitForSingleObject(event, 100)
                got = False
                while True:
                    n = cap.GetNextPacketSize()
                    if n == 0:
                        break
                    data, frames, flg, _, _ = cap.GetBuffer()
                    if frames:
                        if flg & AUDCLNT_BUFFERFLAGS_SILENT:
                            x = np.zeros((frames, CHANNELS), np.float32)
                        else:
                            raw = ctypes.string_at(data, frames * CHANNELS * 2)
                            x = np.frombuffer(raw, "<i2").reshape(-1, CHANNELS).astype(np.float32) / 32768.0
                        self._put(x)
                        self.packets += 1
                        got = True
                    cap.ReleaseBuffer(frames)
                now = time.perf_counter()
                if got:
                    last = now
                elif now - last >= 0.1:
                    # program silent: WASAPI sends nothing; synthesize silence so the stream clock advances
                    n = int((now - last) * RATE)
                    self._put(np.zeros((n, CHANNELS), np.float32))
                    self.silence_fill_s += n / RATE
                    last = now
        except Exception as e:
            log.exception("process loopback stopped: %s", e)
            if self.stats:
                self.stats.inc(f"mic{self.mic_id}.loopback_error")
            if self.bus:
                from src.core.events import StatusEvent
                self.bus.publish(StatusEvent("source_lost", f"Audio source stopped: {self.label or self.pid}",
                                             "warning", {"mic_id": self.mic_id}))
        finally:
            try:
                client.Stop()
            except Exception:
                log.warning("loopback client stop failed")
            ctypes.windll.kernel32.CloseHandle(event)
            comtypes.CoUninitialize()


# ---------------------------------------------------------------------------
def list_audio_programs() -> list[dict]:
    """Top-level windows with a title -> [{pid, exe, title}], one entry per process (browsers included)."""
    user32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
    out: dict[int, dict] = {}
    me = k32.GetCurrentProcessId()

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        if n == 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, byref(pid))
        if pid.value == me or pid.value in out:
            return True
        h = k32.OpenProcess(0x1000, False, pid.value)       # PROCESS_QUERY_LIMITED_INFORMATION
        exe = ""
        if h:
            size = wintypes.DWORD(260)
            pbuf = ctypes.create_unicode_buffer(260)
            if k32.QueryFullProcessImageNameW(h, 0, pbuf, byref(size)):
                exe = pbuf.value.rsplit("\\", 1)[-1]
            k32.CloseHandle(h)
        if exe.lower() in ("explorer.exe", "textinputhost.exe", "applicationframehost.exe", "shellexperiencehost.exe"):
            return True
        out[pid.value] = {"pid": pid.value, "exe": exe, "title": buf.value}
        return True

    user32.EnumWindows(cb, 0)
    return sorted(out.values(), key=lambda d: d["exe"].lower())


def self_pid() -> int:
    return ctypes.windll.kernel32.GetCurrentProcessId()
