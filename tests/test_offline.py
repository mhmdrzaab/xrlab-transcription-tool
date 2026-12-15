import os
import re
import socket
from pathlib import Path

import pytest

from src.runtime_env import OFFLINE_FLAGS, network_guard

ROOT = Path(__file__).resolve().parent.parent


def test_offline_flags_set():
    for k, v in OFFLINE_FLAGS.items():
        assert os.environ.get(k) == v


def test_network_guard_blocks_external_and_counts():
    assert network_guard.installed
    n = len(network_guard.blocked)
    with pytest.raises(ConnectionRefusedError):
        socket.create_connection(("192.0.2.1", 443), timeout=1)  # TEST-NET-1, never routed
    assert len(network_guard.blocked) == n + 1
    network_guard.blocked.pop()


def test_network_guard_allows_loopback():
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    c = socket.create_connection(srv.getsockname(), timeout=1)
    c.close()
    srv.close()


def test_runtime_code_has_no_urls():
    """Only setup tooling may reference download URLs."""
    offenders = []
    for p in list((ROOT / "src").rglob("*.py")) + [ROOT / "app.py", ROOT / "config.py"]:
        # the SVG XML namespace identifier is not a network address
        text = p.read_text(encoding="utf-8").replace("http://www.w3.org/2000/svg", "")
        # the remote-control link shown to the phone is this PC's own LAN address, not a remote host
        text = text.replace('f"http://{ip}:{self.port}', "")
        if re.search(r"https?://", text):
            offenders.append(str(p.relative_to(ROOT)))
    assert offenders == []


def test_no_language_hardcoding_outside_registry():
    """Engine/UI/writer code must not mention specific language codes or names."""
    pattern = re.compile(r"""["'](de|en|deu_Latn|eng_Latn|Deutsch|English)["']""")
    allowed = {"languages.py", "diagnostic.py"}  # diagnostic: test sentences per registry language
    offenders = []
    for p in (ROOT / "src").rglob("*.py"):
        if p.name in allowed:
            continue
        if pattern.search(p.read_text(encoding="utf-8")):
            offenders.append(str(p.relative_to(ROOT)))
    assert offenders == []
