import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from codev_mcp.engine import CodeVEngine  # noqa: E402
from fake_codev import Factory  # noqa: E402


@pytest.fixture
def make_engine(tmp_path):
    """Build engines backed by the fake; all are shut down after the test."""
    made = []

    def make(idle_seconds=None, **fake_kwargs):
        factory = Factory(**fake_kwargs)
        engine = CodeVEngine(start_dir=str(tmp_path / "work"), idle_seconds=idle_seconds, com_factory=factory)
        made.append(engine)
        return engine, factory

    yield make
    for engine in made:
        engine.shutdown()
        engine.stop()
