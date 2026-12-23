"""DJ_SLOW_TESTS=1 also runs the ones marked slow (more tempos, longer renders, real-time playback)."""

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))


def pytest_configure(config):
    config.addinivalue_line("markers", "slow: only with DJ_SLOW_TESTS=1")


def pytest_collection_modifyitems(items):
    if os.environ.get("DJ_SLOW_TESTS"):
        return
    skip = pytest.mark.skip(reason="set DJ_SLOW_TESTS=1")
    for item in items:
        if "slow" in item.keywords:
            item.add_marker(skip)
