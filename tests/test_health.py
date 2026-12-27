from fastapi.testclient import TestClient

from palengke import __version__
from palengke.main import create_app


def test_root_carries_the_disclaimer() -> None:
    client = TestClient(create_app())

    response = client.get("/")

    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "Palengke"
    assert "not an official service" in body["disclaimer"].lower()
    assert body["endpoints"]["metrics"] == "/metrics"


def test_health_returns_ok() -> None:
    client = TestClient(create_app())

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": __version__}


def test_version_reports_environment() -> None:
    client = TestClient(create_app())

    response = client.get("/version")

    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "Palengke"
    assert body["version"] == __version__
    assert body["environment"]
