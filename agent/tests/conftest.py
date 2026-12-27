import time
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from capy import guest
from capy.app import create_app
from capy.settings import Settings

from .fake_gateway import FakeGateway


@pytest.fixture(autouse=True)
def nothing_from_the_outside(monkeypatch):
    for name in (
        "ANTHROPIC_BASE_URL",
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "HTTP_PROXY",
        "http_proxy",
        "ALL_PROXY",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setattr("capy.pinecone.WAIT", 0.01)  # a new index takes a moment; don't wait for a real one


@pytest.fixture
def gateway():
    fake = FakeGateway()
    yield fake
    fake.close()


def settings(home: Path, gateway: str, **changes) -> Settings:
    usual = {
        "home": home,
        "guest": False,
        "public_url": "http://testserver",
        "timezone": "America/New_York",
        "gateway": gateway,
        "workos_client_id": "client_123",
        "workos_org_id": "org_herd",
        "model": "",
        "voice": "flux-sienna-en",
        "web": home / "no-web",
    }
    return Settings(**(usual | changes))


@pytest.fixture
def live(tmp_path, gateway):
    """The real app, talking to the fake gateway."""
    with TestClient(create_app(settings(tmp_path, gateway.root))) as client:
        yield client


@pytest.fixture
def visitor(tmp_path):
    """A guest at Rosa's, with no connectors at all."""
    with TestClient(create_app(settings(tmp_path, "http://127.0.0.1:9", guest=True))) as client:
        client.get("/api/me")
        yield client


def sign_in(client: TestClient, gateway: FakeGateway, user: str = "user_rosa") -> str:
    """Go through the front door the way a browser would. Returns where it ends up."""
    gateway.signing_in = user
    door = client.get("/auth/login", follow_redirects=False).headers["location"]
    state = parse_qs(urlsplit(door).query)["state"][0]
    return client.get(f"/auth/callback?code=abc&state={state}", follow_redirects=False).headers["location"]


def add_visit(client: TestClient, name: str, weeks_ago: int = 0) -> dict:
    day = client.app.state.capy.settings.today() - timedelta(weeks=weeks_ago)
    files = {"audio": (f"{name}.mp3", guest.recording(name), "audio/mpeg")}
    added = client.post("/api/visits", files=files, data={"day": day.isoformat(), "agreed": "true"})
    assert added.status_code == 201, added.text
    return wait_for(client, added.json()["id"])


def wait_for(client: TestClient, visit: str) -> dict:
    for _ in range(200):
        shown = client.get(f"/api/visits/{visit}").json()
        if shown["step"] in ("ready", "stuck"):
            return shown
        time.sleep(0.02)
    raise AssertionError(f"still {shown['step']}")
