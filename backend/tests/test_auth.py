"""Regression checks for the public boundary and workspace authorization."""
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

import app.auth as auth
import app.main as main


@pytest.fixture(autouse=True)
def allow_requests(monkeypatch):
    monkeypatch.setattr(main.Redis, "from_url", lambda *args, **kwargs: SimpleNamespace(eval=lambda *args: 1))
    monkeypatch.setattr(main, "cleanup_expired", lambda: None)


class FakeDB:
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        pass


def test_google_start_uses_pkce_state_and_nonce(monkeypatch):
    monkeypatch.setattr(auth, "get_settings", lambda: SimpleNamespace(google_client_id="client", google_client_secret="secret", public_base_url="http://localhost"))
    with TestClient(main.app) as client:
        response = client.get("/auth/google/start", follow_redirects=False)
    assert response.status_code == 302
    assert "code_challenge_method=S256" in response.headers["location"]
    assert "state=" in response.headers["location"] and "nonce=" in response.headers["location"]
    assert "HttpOnly" in response.headers["set-cookie"]


def test_callback_rejects_bad_state_before_contacting_google(monkeypatch):
    monkeypatch.setattr(auth, "get_settings", lambda: SimpleNamespace(google_client_id="client", google_client_secret="secret", public_base_url="http://localhost"))
    monkeypatch.setattr(auth.requests, "post", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("unexpected token request")))
    with TestClient(main.app) as client:
        response = client.get("/auth/google/callback?code=code&state=incorrect")
    assert response.status_code == 400


def test_rejects_insecure_public_origin():
    assert auth._valid_base_url("http://localhost")
    assert auth._valid_base_url("https://answerforge.example")
    assert not auth._valid_base_url("http://answerforge.example")
    assert not auth._valid_base_url("https://answerforge.example/extra")


def test_protected_resources_require_session_and_membership(monkeypatch):
    user_id, workspace_id = uuid4(), uuid4()
    monkeypatch.setattr(main, "SessionLocal", FakeDB)
    monkeypatch.setattr(main, "session_for", lambda db, token: SimpleNamespace(user_id=user_id) if token == "valid" else None)
    monkeypatch.setattr(main, "workspace_for_resource", lambda db, kind, resource_id: workspace_id)
    monkeypatch.setattr(main, "has_membership", lambda db, user, workspace: False)
    with TestClient(main.app) as client:
        assert client.get("/workspaces").status_code == 401
        client.cookies.set("answerforge_session", "valid")
        for kind in ("workspaces", "documents", "questionnaires", "questions", "answer-versions", "citations", "agent-runs"):
            assert client.get(f"/{kind}/{uuid4()}").status_code == 404
        assert client.post("/workspaces", json={"name": "test"}, headers={"origin": "https://attacker.example"}).status_code == 403


def test_expired_mcp_link_session_returns_to_app(monkeypatch):
    monkeypatch.setattr(main, "SessionLocal", FakeDB)
    monkeypatch.setattr(main, "session_for", lambda db, token: None)
    with TestClient(main.app) as client:
        for method, path in (("post", "/auth/auth0/start"), ("get", "/auth/auth0/callback?code=secret&state=secret")):
            response = getattr(client, method)(path, follow_redirects=False)
            assert response.status_code == 303
            assert response.headers["location"] == "/?enter=1&mcp=error"


def test_job_access_rejects_missing_requester_and_revoked_membership():
    db = SimpleNamespace(scalar=lambda _statement: None)
    with pytest.raises(auth.WorkspaceAccessRevoked, match="no authenticated requester"):
        auth.require_workspace_access(db, None, uuid4())
    with pytest.raises(auth.WorkspaceAccessRevoked, match="no longer has workspace access"):
        auth.require_workspace_access(db, uuid4(), uuid4(), lock=True)


def test_job_access_accepts_current_membership():
    db = SimpleNamespace(scalar=lambda _statement: uuid4())
    auth.require_workspace_access(db, uuid4(), uuid4(), lock=True)
