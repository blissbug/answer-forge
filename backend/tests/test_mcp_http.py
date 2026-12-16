from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from pydantic import AnyHttpUrl

from app import main
from app.config import get_settings


def test_mcp_http_discovery_and_bearer_protection(monkeypatch):
    monkeypatch.setenv("AUTH0_DOMAIN", "tenant.example")
    monkeypatch.setenv("AUTH0_AUDIENCE", "http://localhost/mcp")
    get_settings.cache_clear()
    from app import mcp_server

    config = get_settings().model_copy(update={"auth0_domain": "tenant.example", "auth0_audience": "http://localhost/mcp", "public_base_url": "http://localhost"})
    monkeypatch.setattr(main, "get_settings", lambda: config)
    monkeypatch.setattr(main, "cleanup_expired", lambda: None)
    monkeypatch.setattr(main.Redis, "from_url", lambda *args, **kwargs: SimpleNamespace(eval=lambda *args: 1))
    monkeypatch.setattr(mcp_server.mcp.settings, "auth", AuthSettings(issuer_url=AnyHttpUrl("https://tenant.example/"), resource_server_url=AnyHttpUrl("http://localhost/mcp"), validate_token_resource=True, required_scopes=["documents:read"]))

    user_id, workspace_id, other_workspace = uuid4(), uuid4(), uuid4()

    async def verify(token):
        if token not in ("valid", "missing-scope"):
            return None
        scopes = ["documents:read"] if token == "valid" else []
        return AccessToken(token=token, client_id="client", scopes=scopes, resource="http://localhost/mcp", subject=str(user_id))

    monkeypatch.setattr(mcp_server.token_verifier, "verify_token", verify)
    class FakeDB:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def scalars(self, query):
            return [SimpleNamespace(id=uuid4(), filename="allowed.md")]

    monkeypatch.setattr(mcp_server, "SessionLocal", FakeDB)
    monkeypatch.setattr(mcp_server, "has_membership", lambda db, user, workspace: user == user_id and workspace == workspace_id)
    with TestClient(main.app, base_url="http://localhost") as client:
        metadata = client.get("/.well-known/oauth-protected-resource/mcp")
        assert metadata.status_code == 200
        assert metadata.json()["resource"] == "http://localhost/mcp"
        assert metadata.json()["authorization_servers"] == ["https://tenant.example/"]
        assert metadata.json()["scopes_supported"] == ["documents:read"]
        for token in (None, "invalid"):
            headers = {"Authorization": f"Bearer {token}"} if token else {}
            response = client.post("/mcp", headers=headers, json={})
            assert response.status_code == 401
            assert "oauth-protected-resource/mcp" in response.headers["www-authenticate"]
        response = client.post("/mcp", headers={"Authorization": "Bearer missing-scope"}, json={})
        assert response.status_code == 403
        assert "insufficient_scope" in response.headers["www-authenticate"]
        client.cookies.set("answerforge_session", "browser-session")
        assert client.post("/mcp", json={}).status_code == 401
        client.cookies.clear()
        assert client.get("/workspaces").status_code == 401
        result = client.post("/mcp", headers={"Authorization": "Bearer valid", "Accept": "application/json, text/event-stream"}, json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}}})
        assert result.status_code == 200
        assert "AnswerForge" in result.text
        for requested_workspace, allowed in ((workspace_id, True), (other_workspace, False)):
            result = client.post("/mcp", headers={"Authorization": "Bearer valid", "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-06-18"}, json={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "list_documents", "arguments": {"workspace_id": str(requested_workspace)}}})
            assert result.status_code == 200
            assert ("allowed.md" in result.text) is allowed
            if not allowed:
                assert '"isError":true' in result.text
    get_settings.cache_clear()
