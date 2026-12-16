import time
import uuid
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from app import mcp_auth


@pytest.mark.asyncio
async def test_verifier_checks_tokens_and_linked_identity(monkeypatch):
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    verifier = mcp_auth.AnswerForgeTokenVerifier("auth.example", "https://example.com/mcp")
    monkeypatch.setattr(verifier.client, "get_signing_key_from_jwt", lambda token: SimpleNamespace(key=private_key.public_key()))
    user_id = uuid.uuid4()
    monkeypatch.setattr(mcp_auth, "get_user_uuid", lambda subject: user_id if subject == "linked" else None)
    claims = {"iss": verifier.issuer, "aud": verifier.audience, "sub": "linked", "exp": int(time.time()) + 60, "azp": "client", "scope": "documents:read profile"}

    async def verify(**overrides):
        return await verifier.verify_token(jwt.encode({**claims, **overrides}, private_key, algorithm="RS256"))

    result = await verify()
    assert result.subject == str(user_id)
    assert result.client_id == "client"
    assert result.scopes == ["documents:read", "profile"]
    assert await verify(aud="wrong") is None
    assert await verify(exp=int(time.time()) - 1) is None
    assert await verify(sub="unlinked") is None
    assert await verify(azp=None, client_id=None) is None
    assert await verify(scope=["documents:read"]) is None
    assert await verifier.verify_token("invalid") is None
