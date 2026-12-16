import base64
import hashlib
import json
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest
from fastapi import HTTPException
from redis.exceptions import RedisError

from app import auth


class FakeDB:
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        pass


def test_link_start_saves_session_bound_pkce_attempt(monkeypatch):
    user_session = uuid4()
    stored = {}
    redis = SimpleNamespace(set=lambda key, value, ex: stored.update(key=key, value=value, ttl=ex), close=lambda: None)
    settings = SimpleNamespace(auth0_domain="tenant.example", auth0_link_client_id="client", auth0_link_client_secret="secret", public_base_url="http://localhost", redis_url="redis://localhost")
    monkeypatch.setattr(auth, "get_settings", lambda: settings)
    monkeypatch.setattr(auth, "SessionLocal", FakeDB)
    monkeypatch.setattr(auth, "session_for", lambda db, token: SimpleNamespace(id=user_session) if token == "session" else None)
    monkeypatch.setattr(auth.Redis, "from_url", lambda *args, **kwargs: redis)
    request = SimpleNamespace(cookies={auth.SESSION_COOKIE: "session"})

    response = auth.auth0_link_start(request)
    url = urlsplit(response.headers["location"])
    query = parse_qs(url.query)
    attempt = json.loads(stored["value"])
    assert response.status_code == 303
    assert (url.scheme, url.netloc, url.path) == ("https", "tenant.example", "/authorize")
    assert query["redirect_uri"] == ["http://localhost/api/auth/auth0/callback"]
    assert query["state"] == [stored["key"].removeprefix("auth0-link:")]
    assert query["nonce"] == [attempt["nonce"]]
    assert attempt["session_id"] == str(user_session)
    assert stored["ttl"] == 600
    challenge = base64.urlsafe_b64encode(hashlib.sha256(attempt["verifier"].encode()).digest()).decode().rstrip("=")
    assert query["code_challenge"] == [challenge]
    assert query["code_challenge_method"] == ["S256"]
    assert settings.auth0_link_client_secret not in response.headers["location"]
    assert attempt["verifier"] not in response.headers["location"]

    with pytest.raises(HTTPException) as exc:
        auth.auth0_link_start(SimpleNamespace(cookies={}))
    assert exc.value.status_code == 401

    def fail(*args, **kwargs):
        raise RedisError("unavailable")

    redis.set = fail
    with pytest.raises(HTTPException) as exc:
        auth.auth0_link_start(request)
    assert exc.value.status_code == 503
