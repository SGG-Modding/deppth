import pytest

from deppth2 import sggpio


@pytest.fixture
def small_chunks(monkeypatch):
    size = 4096
    monkeypatch.setattr(sggpio, "CHUNK_SIZE", size)
    return size
