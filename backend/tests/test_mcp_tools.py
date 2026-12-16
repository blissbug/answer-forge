import base64
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app import main, mcp_server
from app.auth import current_user_id
from app.services import retrieval


class FakeDB:
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        pass


def test_document_status_rejects_other_workspace(monkeypatch):
    user, workspace, document = uuid4(), uuid4(), uuid4()
    monkeypatch.setattr(mcp_server, "get_access_token", lambda: SimpleNamespace(subject=str(user), scopes=["documents:read"]))
    monkeypatch.setattr(mcp_server, "has_membership", lambda db, uid, wid: wid == workspace and uid == user)
    class StatusDB(FakeDB):
        def scalar(self, query):
            if query.column_descriptions[0]["entity"] is mcp_server.Document:
                return SimpleNamespace(id=document, filename="source.md", status=SimpleNamespace(value="READY"))
            return None
    monkeypatch.setattr(mcp_server, "SessionLocal", StatusDB)
    assert mcp_server.get_document_status(str(workspace), str(document))["status"] == "READY"
    with pytest.raises(PermissionError):
        mcp_server.get_document_status(str(uuid4()), str(document))


def test_search_checks_workspace_before_retrieval(monkeypatch):
    user, workspace = uuid4(), uuid4()
    monkeypatch.setattr(mcp_server, "get_access_token", lambda: SimpleNamespace(subject=str(user), scopes=["documents:read"]))
    monkeypatch.setattr(mcp_server, "SessionLocal", FakeDB)
    allowed = {workspace}
    monkeypatch.setattr(mcp_server, "has_membership", lambda db, uid, wid: uid == user and wid in allowed)
    monkeypatch.setattr(main, "get_embeddings", lambda: object())
    calls = []
    class FakeRetrieval:
        def __init__(self, *args, **kwargs):
            pass
        def search(self, db, wid, query, top_k):
            calls.append((wid, query, top_k))
            return [SimpleNamespace(model_dump=lambda **kwargs: {"filename": "source.md", "content": "evidence"})]
    monkeypatch.setattr(retrieval, "RetrievalService", FakeRetrieval)
    assert mcp_server.search_knowledge(str(workspace), "question", 3)[0]["filename"] == "source.md"
    with pytest.raises(PermissionError):
        mcp_server.search_knowledge(str(uuid4()), "question", 3)
    assert calls == [(workspace, "question", 3)]


def test_ask_requires_membership_and_returns_existing_answer(monkeypatch):
    user, workspace = uuid4(), uuid4()
    monkeypatch.setattr(mcp_server, "get_access_token", lambda: SimpleNamespace(subject=str(user), scopes=["documents:read"]))
    monkeypatch.setattr(mcp_server, "SessionLocal", FakeDB)
    monkeypatch.setattr(mcp_server, "has_membership", lambda db, uid, wid: uid == user and wid == workspace)
    monkeypatch.setattr(main, "get_embeddings", lambda: object())
    monkeypatch.setattr(main, "get_llm", lambda: object())
    calls = []
    def ask(wid, payload, **kwargs):
        calls.append(wid)
        return SimpleNamespace(model_dump=lambda **kwargs: {"answer": "I don't know", "citations": []})
    monkeypatch.setattr(main, "ask_knowledge", ask)
    with pytest.raises(PermissionError):
        mcp_server.ask_knowledge(str(uuid4()), "question")
    assert mcp_server.ask_knowledge(str(workspace), "question")["citations"] == []
    assert calls == [workspace]


@pytest.mark.asyncio
async def test_upload_requires_write_scope_membership_and_records_requester(monkeypatch):
    user, workspace, document, run = uuid4(), uuid4(), uuid4(), uuid4()
    token = SimpleNamespace(subject=str(user), scopes=["documents:read"])
    monkeypatch.setattr(mcp_server, "get_access_token", lambda: token)
    monkeypatch.setattr(mcp_server, "SessionLocal", FakeDB)
    checks = []
    def access(db, uid, wid, *, lock=False):
        checks.append((uid, wid, lock))
        if uid != user or wid != workspace:
            raise PermissionError("Not authorized")
    monkeypatch.setattr(mcp_server, "require_workspace_access", access)
    monkeypatch.setattr(main, "get_storage", lambda: object())
    monkeypatch.setattr(main, "get_ingestion_queue", lambda: object())
    async def upload(wid, *, file, **kwargs):
        assert current_user_id.get() == user
        assert wid == workspace and file.filename == "source.txt"
        assert await file.read() == b"hello"
        return SimpleNamespace(document=SimpleNamespace(id=document), ingestion_run=SimpleNamespace(id=run, status=SimpleNamespace(value="QUEUED")))
    monkeypatch.setattr(main, "upload_document", upload)
    data = base64.b64encode(b"hello").decode()
    with pytest.raises(PermissionError):
        await mcp_server.upload_document(str(workspace), "source.txt", data)
    token.scopes.append("documents:write")
    with pytest.raises(PermissionError):
        await mcp_server.upload_document(str(uuid4()), "source.txt", data)
    with pytest.raises(ValueError):
        await mcp_server.upload_document(str(workspace), "../source.txt", data)
    with pytest.raises(ValueError):
        await mcp_server.upload_document(str(workspace), "source.txt", "not-base64!")
    result = await mcp_server.upload_document(str(workspace), "source.txt", data)
    assert result == {"document_id": str(document), "ingestion_run_id": str(run), "status": "QUEUED"}
    assert checks[-1] == (user, workspace, True)
    assert current_user_id.get() is None
