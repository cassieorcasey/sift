import os
from pathlib import Path
from unittest.mock import Mock

import pytest
import requests


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch, request):
    if request.node.get_closest_marker("live"):
        return
    for k in os.environ:
        if k.startswith("TKDL_"):
            monkeypatch.delenv(k)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("TKDL_OUTPUT", str(tmp_path / "out"))
    monkeypatch.setattr(requests, "request", Mock(side_effect=AssertionError("offline")))


@pytest.fixture
def fixture():
    return lambda name: (Path(__file__).parent / "fixtures" / name).read_text("utf-8")
