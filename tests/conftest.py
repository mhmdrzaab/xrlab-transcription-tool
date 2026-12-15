import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.runtime_env import prepare_runtime  # noqa: E402

prepare_runtime(block_network=True)


def pytest_configure(config):
    config.addinivalue_line("markers", "gpu: needs the NVIDIA GPU and installed models")
