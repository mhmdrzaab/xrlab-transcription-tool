"""Process-wide runtime setup that must happen before heavy imports.

1. Offline flags: no Hugging Face / Transformers hub access at runtime.
2. CUDA user-space DLLs (cuBLAS / cuDNN) shipped as pip wheels under
   site-packages/nvidia/*/bin are made discoverable on Windows.
3. A network guard that blocks every non-loopback socket connection and counts
   attempts, so "no runtime network access" is enforced, not just promised.
"""
from __future__ import annotations

import ipaddress
import logging
import os
import socket
import sys
import threading
from pathlib import Path

log = logging.getLogger(__name__)

OFFLINE_FLAGS = {
    "HF_HUB_OFFLINE": "1",
    "TRANSFORMERS_OFFLINE": "1",
    "HF_DATASETS_OFFLINE": "1",
    "HF_HUB_DISABLE_TELEMETRY": "1",
    "DO_NOT_TRACK": "1",
}


def apply_offline_flags() -> dict[str, str]:
    for k, v in OFFLINE_FLAGS.items():
        os.environ[k] = v
    return {k: os.environ.get(k, "") for k in OFFLINE_FLAGS}


_added_dll_dirs: list[str] = []


def register_cuda_dll_dirs() -> list[str]:
    """Add site-packages/nvidia/<lib>/bin directories to the DLL search path."""
    if sys.platform != "win32" or _added_dll_dirs:
        return list(_added_dll_dirs)
    for entry in sys.path:
        nv = Path(entry) / "nvidia"
        if not nv.is_dir():
            continue
        for bin_dir in sorted(nv.glob("*/bin")):
            if not any(bin_dir.glob("*.dll")):
                continue
            p = str(bin_dir)
            os.add_dll_directory(p)
            # cuDNN loads its sub-libraries with plain LoadLibrary, which needs PATH.
            os.environ["PATH"] = p + os.pathsep + os.environ.get("PATH", "")
            _added_dll_dirs.append(p)
    return list(_added_dll_dirs)


class NetworkGuard:
    """Blocks outbound connections to non-loopback addresses and counts attempts."""

    def __init__(self) -> None:
        self.blocked: list[str] = []
        self._lock = threading.Lock()
        self._installed = False
        self._orig_connect = socket.socket.connect
        self._orig_connect_ex = socket.socket.connect_ex
        self._orig_create_connection = socket.create_connection

    @staticmethod
    def _is_loopback(address) -> bool:
        if isinstance(address, tuple) and address:
            host = address[0]
        else:
            return True  # AF_UNIX / other local families
        if host in ("localhost", ""):
            return True
        try:
            return ipaddress.ip_address(host).is_loopback
        except ValueError:
            return False  # a hostname that is not localhost

    def _check(self, address) -> None:
        if not self._is_loopback(address):
            with self._lock:
                self.blocked.append(repr(address))
            log.error("NetworkGuard blocked outbound connection to %r", address)
            raise ConnectionRefusedError(f"Network access is disabled at runtime (blocked {address!r})")

    def install(self) -> None:
        if self._installed:
            return
        guard = self

        def connect(sock, address):
            guard._check(address)
            return guard._orig_connect(sock, address)

        def connect_ex(sock, address):
            guard._check(address)
            return guard._orig_connect_ex(sock, address)

        def create_connection(address, *a, **kw):
            guard._check(address)
            return guard._orig_create_connection(address, *a, **kw)

        socket.socket.connect = connect  # type: ignore[method-assign]
        socket.socket.connect_ex = connect_ex  # type: ignore[method-assign]
        socket.create_connection = create_connection  # type: ignore[assignment]
        self._installed = True

    @property
    def installed(self) -> bool:
        return self._installed


network_guard = NetworkGuard()


def prepare_runtime(block_network: bool = True) -> None:
    apply_offline_flags()
    register_cuda_dll_dirs()
    if block_network:
        network_guard.install()
