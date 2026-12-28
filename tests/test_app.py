import pytest
from fastapi.testclient import TestClient

from app import main
from probe.run import account, pay, run


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "DB", str(tmp_path / "t.db"))
    return TestClient(main.app)


def test_probe_passes(client):
    assert all(run(client).values())


def test_key_reuse_rejected(client):
    a, b = account(client, 500), account(client, 0)
    assert pay(client, a, b, 10, "k1").status_code == 201
    assert pay(client, a, b, 20, "k1").status_code == 409
