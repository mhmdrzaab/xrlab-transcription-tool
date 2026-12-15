"""Microphone enumeration (WASAPI, with a WDM-KS upgrade for multi-channel receivers) and a short probe.

Why WDM-KS: Windows shared mode (WASAPI) only offers a device at its "mix format". For the DJI Mic 3
receiver that is 2 channels carrying ONE mixed signal (measured: ch1 == ch2), so the four transmitters
cannot be separated. The kernel-streaming path (WDM-KS) of the same receiver delivers its 4 channels as
4 independent signals (measured on 2026-11-17: distinct levels per transmitter, 10 s stream, no dropouts).
When a device offers more channels through WDM-KS than through WASAPI, the WDM-KS endpoint is used under
the WASAPI name, so saved settings and the UI keep working unchanged.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace

import numpy as np


@dataclass(frozen=True)
class InputDevice:
    index: int
    name: str
    hostapi: str
    native_rate: int
    max_channels: int
    is_default: bool


def list_input_devices(wasapi_only: bool = True) -> list[InputDevice]:
    import sounddevice as sd
    apis = sd.query_hostapis()
    default_in = sd.default.device[0] if sd.default.device else -1
    wasapi_idx = next((i for i, a in enumerate(apis) if "WASAPI" in a["name"]), None)
    wasapi_default = apis[wasapi_idx]["default_input_device"] if wasapi_idx is not None else -1
    out, wdmks = [], []
    for i, d in enumerate(sd.query_devices()):
        if d["max_input_channels"] <= 0:
            continue
        dev = InputDevice(i, d["name"], apis[d["hostapi"]]["name"], int(d["default_samplerate"]),
                          int(d["max_input_channels"]), i in (default_in, wasapi_default))
        if "WDM-KS" in dev.hostapi:
            wdmks.append(dev)
        if wasapi_only and wasapi_idx is not None and d["hostapi"] != wasapi_idx:
            continue
        out.append(dev)
    if wasapi_only:
        out = [upgrade_channels(d, wdmks) for d in out]
    return out


def base_name(name: str) -> str:
    """'Microphone (3- Wireless Mic Rx)' and 'Microphone (Wireless Mic Rx)' are the same receiver."""
    return re.sub(r"\s+", " ", re.sub(r"\(\s*\d+\s*-\s*", "(", name)).strip().lower()


def upgrade_channels(dev: InputDevice, wdmks: list[InputDevice]) -> InputDevice:
    """Use the WDM-KS endpoint of the same device if it has more channels (keeps the WASAPI name)."""
    if "WASAPI" not in dev.hostapi:
        return dev
    match = [w for w in wdmks if base_name(w.name) == base_name(dev.name) and w.max_channels > dev.max_channels]
    if not match:
        return dev
    best = max(match, key=lambda w: w.max_channels)
    return replace(dev, index=best.index, hostapi=best.hostapi, native_rate=best.native_rate,
                   max_channels=best.max_channels)


def resolve(name: str | None, devices: list[InputDevice]) -> InputDevice | None:
    """Find a device by remembered name; None -> system default. Returns None if not present."""
    if name is None:
        return next((d for d in devices if d.is_default), devices[0] if devices else None)
    exact = [d for d in devices if d.name == name]
    if exact:
        return exact[0]
    return next((d for d in devices if name.lower() in d.name.lower()), None)


def probe(dev: InputDevice, seconds: float = 1.0) -> dict:
    """Open the device at its native rate and read `seconds` of audio. Returns level stats."""
    import sounddevice as sd
    frames = int(dev.native_rate * seconds)
    rec = sd.rec(frames, samplerate=dev.native_rate, channels=min(dev.max_channels, 2),
                 dtype="float32", device=dev.index, blocking=True)
    mono = rec.mean(axis=1) if rec.ndim == 2 else rec
    rms = float(np.sqrt(np.mean(mono ** 2))) if len(mono) else 0.0
    return {"samples": int(len(mono)), "rate": dev.native_rate,
            "rms_dbfs": round(20 * np.log10(max(rms, 1e-10)), 1),
            "peak": round(float(np.abs(mono).max()) if len(mono) else 0.0, 4)}
