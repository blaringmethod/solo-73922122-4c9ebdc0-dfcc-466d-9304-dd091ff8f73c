import os
import tempfile

import pytest


@pytest.fixture()
def client(monkeypatch):
    from pathlib import Path

    from app import database
    from app.main import app
    from fastapi.testclient import TestClient

    tmp_dir = tempfile.mkdtemp(prefix="regrind-test-")
    monkeypatch.setattr(database, "DB_PATH", Path(tmp_dir) / "test.db")
    database.init_db()
    with TestClient(app) as c:
        yield c, database
