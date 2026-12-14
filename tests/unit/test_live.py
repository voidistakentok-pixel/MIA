"""WebSocket live channel: auth, version notices. The version query is replaced by a fake, so no
database is needed. The 5 second poll is shortened so the test runs quickly."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from mia.api import live
from mia.config import Settings

KEY = "test-key-0123456789"


def _app(tmp_path, versions, **overrides) -> FastAPI:
    settings = Settings(
        _env_file=None,
        database_url="postgresql+psycopg://u:p@127.0.0.1:1/none",
        data_dir=tmp_path / "data",
        **overrides,
    )
    app = FastAPI()
    app.state.engine = object()
    live.install_live(app, settings, poll_seconds=0.01)
    return app


def _fake_versions(monkeypatch, values):
    seq = iter(values)

    async def fake(engine):
        return next(seq, values[-1])

    monkeypatch.setattr(live, "data_version", fake)


def test_ready_then_changed_notice_when_version_moves(tmp_path, monkeypatch):
    _fake_versions(monkeypatch, ["v1", "v1", "v2"])
    with TestClient(_app(tmp_path, [])).websocket_connect("/ws/live") as ws:
        assert ws.receive_json() == {"type": "ready", "version": "v1"}
        assert ws.receive_json() == {"type": "changed", "version": "v2"}


def test_wrong_key_is_closed_with_policy_violation(tmp_path, monkeypatch):
    _fake_versions(monkeypatch, ["v1"])
    app = _app(tmp_path, [], api_key=KEY)
    with TestClient(app).websocket_connect("/ws/live") as ws:
        ws.send_json({"type": "auth", "api_key": "not-the-key"})
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
    assert closed.value.code == live.CLOSE_POLICY_VIOLATION


def test_correct_key_receives_ready(tmp_path, monkeypatch):
    _fake_versions(monkeypatch, ["v1"])
    app = _app(tmp_path, [], api_key=KEY)
    with TestClient(app).websocket_connect("/ws/live") as ws:
        ws.send_json({"type": "auth", "api_key": KEY})
        assert ws.receive_json() == {"type": "ready", "version": "v1"}


def test_oversized_first_message_is_refused(tmp_path, monkeypatch):
    _fake_versions(monkeypatch, ["v1"])
    app = _app(tmp_path, [], api_key=KEY)
    with TestClient(app).websocket_connect("/ws/live") as ws:
        ws.send_text("x" * (live.MAX_MESSAGE_BYTES + 1))
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
    assert closed.value.code == live.CLOSE_POLICY_VIOLATION
