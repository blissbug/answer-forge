"""Optional integration checks; run only against a disposable migrated database."""
import os
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, select
from sqlalchemy.engine import make_url

from app.config import get_settings
from app.database import SessionLocal
from app.models import AgentRun, AgentRunStatus, AnswerVersion, Document, DocumentChunk, DocumentStatus, IngestionRun, IngestionRunStatus, Question, Questionnaire, User, Workspace, WorkspaceMembership
from app.services.agent import AgentOrchestrator
import app.worker as worker
import app.main as main


@pytest.fixture
def database():
    name = make_url(get_settings().database_url).database or ""
    if os.getenv("ANSWERFORGE_DISPOSABLE_SECURITY_DB") != "1" or not name.startswith("answerforge_eval_"):
        pytest.skip("requires an explicitly enabled disposable answerforge_eval_* database")
    with SessionLocal() as db:
        user = User(id=uuid.uuid4(), name="security-test")
        workspace = Workspace(id=uuid.uuid4(), name="security-test", created_by_id=user.id)
        db.add_all([user, workspace]); db.flush()
        db.add(WorkspaceMembership(user_id=user.id, workspace_id=workspace.id, role="owner"))
        db.commit()
        yield user.id, workspace.id


def revoke(user_id, workspace_id):
    with SessionLocal() as db:
        db.execute(delete(WorkspaceMembership).where(WorkspaceMembership.user_id == user_id, WorkspaceMembership.workspace_id == workspace_id))
        db.commit()


@pytest.mark.asyncio
async def test_mcp_lists_only_active_documents_in_selected_workspace(database, monkeypatch):
    from mcp import Client
    from app import mcp_server

    user_id, workspace_id = database
    monkeypatch.setattr(mcp_server, "get_access_token", lambda: SimpleNamespace(subject=str(user_id), scopes=["documents:read"]))
    with SessionLocal() as db:
        other = Workspace(name="other-workspace", created_by_id=user_id)
        db.add(other); db.flush()
        db.add_all([
            Document(workspace_id=workspace_id, filename="visible.txt", storage_path="visible", status=DocumentStatus.READY, document_metadata={}),
            Document(workspace_id=workspace_id, filename="removed.txt", storage_path="removed", status=DocumentStatus.READY, is_deleted=True, document_metadata={}),
            Document(workspace_id=other.id, filename="other.txt", storage_path="other", status=DocumentStatus.READY, document_metadata={}),
        ])
        db.commit()
    async with Client(mcp_server.mcp) as client:
        response = await client.call_tool("list_documents", {"workspace_id": str(workspace_id)})
    assert not response.is_error
    assert [item["filename"] for item in response.structured_content["result"]] == ["visible.txt"]


@pytest.mark.asyncio
async def test_mcp_cannot_read_or_upload_to_other_users_workspace(database, monkeypatch):
    from mcp import Client
    from app import mcp_server

    user_id, own_workspace = database
    with SessionLocal() as db:
        other_user = User(name="other-user")
        db.add(other_user); db.flush()
        other = Workspace(name="other-user-workspace", created_by_id=other_user.id)
        db.add(other); db.flush()
        db.add(WorkspaceMembership(user_id=other_user.id, workspace_id=other.id, role="owner"))
        db.add(Document(workspace_id=other.id, filename="private.txt", storage_path="private", status=DocumentStatus.READY, document_metadata={}))
        db.commit()
        other_workspace = other.id
    monkeypatch.setattr(mcp_server, "get_access_token", lambda: SimpleNamespace(subject=str(user_id), scopes=["documents:read", "documents:write"]))
    async with Client(mcp_server.mcp) as client:
        own = await client.call_tool("list_documents", {"workspace_id": str(own_workspace)})
        assert not own.is_error
        for name, arguments in (
            ("list_documents", {}),
            ("search_knowledge", {"query": "private"}),
            ("ask_knowledge", {"question": "What is private?"}),
            ("upload_document", {"filename": "test.txt", "content_base64": "dGVzdA=="}),
        ):
            response = await client.call_tool(name, {"workspace_id": str(other_workspace), **arguments})
            assert response.is_error, name
    with SessionLocal() as db:
        assert db.scalar(select(Document.id).where(Document.workspace_id == other_workspace, Document.filename == "test.txt")) is None


def test_answer_revoked_mid_run_is_not_saved(database, monkeypatch):
    user_id, workspace_id = database
    with SessionLocal() as db:
        questionnaire = Questionnaire(workspace_id=workspace_id, title="test", question_column="Question", answer_column="Answer", storage_path="test.csv", original_filename="test.csv", source_format="csv")
        db.add(questionnaire); db.flush()
        question = Question(questionnaire_id=questionnaire.id, question_text="A question?", position=1, original_row=1, source_row={})
        db.add(question); db.flush()
        run = AgentRun(question_id=question.id, requested_by_id=user_id, status=AgentRunStatus.QUEUED)
        db.add(run); db.commit()
        run_id, question_id = run.id, question.id

    def research(*_args):
        revoke(user_id, workspace_id)
        return [], False, []

    orchestrator = AgentOrchestrator(None, None, 1, 1)
    monkeypatch.setattr(orchestrator, "research", research)
    monkeypatch.setattr(worker, "GeminiEmbeddingService", lambda *_args: object())
    monkeypatch.setattr(worker, "GeminiLLMProvider", lambda *_args: object())
    monkeypatch.setattr(worker, "AgentOrchestrator", lambda *_args: orchestrator)
    worker.process_agent_run(str(run_id))
    with SessionLocal() as db:
        assert db.get(AgentRun, run_id).status == AgentRunStatus.CANCELLED
        assert db.scalar(select(AnswerVersion).where(AnswerVersion.question_id == question_id)) is None


def test_ingestion_revoked_during_embedding_is_not_saved(database, monkeypatch, tmp_path):
    user_id, workspace_id = database
    path = tmp_path / "sample.txt"
    path.write_text("Fictional knowledge for a security test.", encoding="utf-8")
    with SessionLocal() as db:
        document = Document(workspace_id=workspace_id, filename="sample.txt", storage_path=str(path), status=DocumentStatus.UPLOADED, document_metadata={"mime_type": "text/plain"})
        db.add(document); db.flush()
        run = IngestionRun(document_id=document.id, requested_by_id=user_id, status=IngestionRunStatus.QUEUED)
        db.add(run); db.commit()
        run_id, document_id = run.id, document.id

    class Embeddings:
        def embed_texts(self, texts):
            revoke(user_id, workspace_id)
            return [[1.0] * 1536 for _ in texts]

    monkeypatch.setattr(worker, "GeminiEmbeddingService", lambda *_args: Embeddings())
    monkeypatch.setattr(worker, "LocalFileStorage", lambda _path: SimpleNamespace(get_path=lambda _name: path))
    worker.process_ingestion_run(str(run_id))
    with SessionLocal() as db:
        assert db.get(IngestionRun, run_id).status == IngestionRunStatus.CANCELLED
        assert db.scalar(select(DocumentChunk).where(DocumentChunk.document_id == document_id)) is None


def test_cleanup_removes_only_expired_documents(database, monkeypatch, tmp_path):
    _user_id, workspace_id = database
    old_path, new_path = tmp_path / "old.txt", tmp_path / "new.txt"
    old_path.write_text("old", encoding="utf-8"); new_path.write_text("new", encoding="utf-8")
    with SessionLocal() as db:
        old = Document(workspace_id=workspace_id, filename="old.txt", storage_path=str(old_path), status=DocumentStatus.READY, created_at=datetime.now(timezone.utc) - timedelta(days=2), document_metadata={})
        new = Document(workspace_id=workspace_id, filename="new.txt", storage_path=str(new_path), status=DocumentStatus.READY, document_metadata={})
        db.add_all([old, new]); db.commit()
        old_id, new_id = old.id, new.id
    monkeypatch.setattr(main, "get_storage", lambda: SimpleNamespace(delete=lambda path: __import__("pathlib").Path(path).unlink(missing_ok=True)))
    monkeypatch.setattr(main, "get_settings", lambda: SimpleNamespace(storage_path=tmp_path))
    main.cleanup_expired()
    with SessionLocal() as db:
        assert db.get(Document, old_id) is None
        assert db.get(Document, new_id) is not None
    assert not old_path.exists() and new_path.exists()
