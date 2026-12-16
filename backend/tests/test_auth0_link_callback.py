import json
import time
from types import SimpleNamespace
from uuid import uuid4

import jwt
import pytest
import requests
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

from app import auth


class FakeDB:
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        pass


def test_callback_validates_auth0_id_token(monkeypatch, caplog):
    session_id = uuid4()
    user_id = uuid4()
    state = {"existing": None, "added": [], "race": False, "rolled_back": False, "valid_session": True}

    class LinkDB(FakeDB):
        def scalar(self, query):
            if query.column_descriptions[0]["entity"] is auth.UserSession:
                return SimpleNamespace(id=session_id, user_id=user_id) if state["valid_session"] else None
            return state["existing"]

        def add(self, identity):
            state["added"].append(identity)

        def commit(self):
            if state["race"]:
                raise IntegrityError("insert", {}, Exception("duplicate"))

        def rollback(self):
            state["rolled_back"] = True

    settings = SimpleNamespace(auth0_domain="tenant.example", auth0_link_client_id="link-client", auth0_link_client_secret="secret", public_base_url="http://localhost", redis_url="redis://localhost")
    monkeypatch.setattr(auth, "get_settings", lambda: settings)
    monkeypatch.setattr(auth, "SessionLocal", LinkDB)
    monkeypatch.setattr(auth, "session_for", lambda db, token: SimpleNamespace(id=session_id) if token == "session" else None)
    attempt = json.dumps({"session_id": str(session_id), "nonce": "nonce-value", "verifier": "verifier-value"})
    monkeypatch.setattr(auth.Redis, "from_url", lambda *args, **kwargs: SimpleNamespace(getdel=lambda key: attempt if key == "auth0-link:state" else None, close=lambda: None))
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    monkeypatch.setattr(auth, "_auth0_signing_keys", lambda domain: SimpleNamespace(get_signing_key_from_jwt=lambda token: SimpleNamespace(key=private_key.public_key())))
    request = SimpleNamespace(cookies={auth.SESSION_COOKIE: "session"})
    claims = {"iss": "https://tenant.example/", "aud": "link-client", "sub": "auth0-user", "iat": int(time.time()), "exp": int(time.time()) + 60, "nonce": "nonce-value", "email": "User@example.com", "email_verified": True}
    sent = {}

    def check(expected_status, **overrides):
        signed = jwt.encode({**claims, **overrides}, private_key, algorithm="RS256")
        def post(url, **kwargs):
            sent.update(url=url, **kwargs)
            return SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: {"id_token": signed})
        monkeypatch.setattr(auth.requests, "post", post)
        if expected_status == 303:
            response = auth.auth0_link_callback(request, code="code", state="state")
            assert response.status_code == 303
            assert response.headers["location"] == "http://localhost/?enter=1"
        else:
            with pytest.raises(HTTPException) as exc:
                auth.auth0_link_callback(request, code="code", state="state")
            assert exc.value.status_code == expected_status

    check(303)
    assert state["added"][0].user_id == user_id
    assert state["added"][0].subject == "auth0-user"
    assert state["added"][0].email == "user@example.com"
    assert sent["url"] == "https://tenant.example/oauth/token"
    assert sent["data"]["code_verifier"] == "verifier-value"
    assert sent["data"]["redirect_uri"] == "http://localhost/api/auth/auth0/callback"
    assert sent["allow_redirects"] is False
    check(400, aud="wrong")
    check(400, iss="https://wrong.example/")
    check(400, nonce="wrong")
    check(400, exp=int(time.time()) - 1)
    check(400, sub="")
    check(400, aud=["link-client", "other"], azp="other")
    check(400, email_verified=False)
    state["existing"] = SimpleNamespace(user_id=user_id)
    check(303)
    assert len(state["added"]) == 1
    state["existing"] = SimpleNamespace(user_id=uuid4())
    check(409)
    state["existing"] = None
    state["valid_session"] = False
    check(401)
    state["valid_session"] = True
    state["race"] = True
    check(409)
    assert state["rolled_back"]

    monkeypatch.setattr(auth.requests, "post", lambda *args, **kwargs: (_ for _ in ()).throw(requests.Timeout()))
    with pytest.raises(HTTPException) as exc:
        auth.auth0_link_callback(request, code="code", state="state")
    assert exc.value.status_code == 400
    assert "auth0_link_verification_failed stage=token_exchange error_type=Timeout" in caplog.text
    assert "verifier-value" not in caplog.text
    assert settings.auth0_link_client_secret not in caplog.text


def test_link_failure_returns_to_app_without_callback_parameters(monkeypatch):
    def fail(*args, **kwargs):
        raise HTTPException(status_code=400, detail="Verification failed")

    monkeypatch.setattr(auth, "auth0_link_callback", fail)
    response = auth.auth0_link_callback_route(SimpleNamespace(), code="secret", state="secret")
    assert response.status_code == 303
    assert response.headers["location"] == "/?enter=1&mcp=error"
