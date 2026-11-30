import os
import tempfile
from pathlib import Path

import pytest

os.environ["DROP_ROUTE_DB"] = str(Path(tempfile.mkdtemp()) / "test.db")

from fastapi.testclient import TestClient

from drop_route.adapters import db
from drop_route.iface import web
from drop_route.iface.settings_store import SettingsStore


@pytest.fixture(autouse=True)
def fresh_seed(tmp_path, monkeypatch):
    db.reset_and_seed()
    monkeypatch.setattr(web, "settings_store", SettingsStore(tmp_path / "settings.json"))
    yield


@pytest.fixture
def client():
    return TestClient(web.app)
