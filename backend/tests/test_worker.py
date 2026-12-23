from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
import uuid

import pytest

from app.auth import WorkspaceAccessRevoked
from app.services.embeddings import EmbeddingError
from app.services.ingestion import IngestionService
import app.services.ingestion as ingestion
import app.worker as worker
import app.services.agent as agent
from app.models import AgentRunPhase, AgentRunStatus, DocumentStatus, IngestionRunStatus, QuestionWorkflowStatus


def test_agent_job_does_not_run_after_workspace_access_is_revoked(monkeypatch):
    user_id, workspace_id = uuid.uuid4(), uuid.uuid4()
    question = SimpleNamespace(questionnaire=SimpleNamespace(workspace_id=workspace_id), current_answer_version_id=None, workflow_status=QuestionWorkflowStatus.PROCESSING)
    run = SimpleNamespace(status=AgentRunStatus.QUEUED, requested_by_id=user_id, question=question)

    class Database:
        def __enter__(self): return self
        def __exit__(self, *_args): return None
        def get(self, *_args): return run
        def commit(self): pass

    monkeypatch.setattr(worker, "get_settings", lambda: SimpleNamespace())
    monkeypatch.setattr(worker, "configure_telemetry", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(worker, "SessionLocal", Database)
    monkeypatch.setattr(worker, "span", lambda *_args, **_kwargs: nullcontext())
    monkeypatch.setattr(worker, "has_membership", lambda _db, user, workspace: (user, workspace) != (user_id, workspace_id))
    monkeypatch.setattr(worker, "AgentOrchestrator", lambda *_args: (_ for _ in ()).throw(AssertionError("must not start")))

    worker.process_agent_run(str(uuid.uuid4()))

    assert run.status == AgentRunStatus.CANCELLED
    assert run.phase == AgentRunPhase.FAILED
    assert run.completed_at is not None
    assert question.workflow_status == QuestionWorkflowStatus.FAILED


def test_ingestion_quota_failure_is_terminal(monkeypatch) -> None:
    run = SimpleNamespace(status=SimpleNamespace(value="QUEUED"), requested_by_id=uuid.uuid4(), trace_id="trace", document=SimpleNamespace(workspace_id=uuid.uuid4()))

    class Database:
        def __enter__(self): return self
        def __exit__(self, *_args): return None
        def get(self, *_args): return run
        def rollback(self): return None

    def fail(*_args):
        raise EmbeddingError("quota exhausted")

    outcome = {}
    monkeypatch.setattr(worker, "get_settings", lambda: SimpleNamespace(storage_path=Path("."), gemini_api_key="key", embedding_api_key=None, embedding_model="model", embedding_dimensions=3))
    monkeypatch.setattr(worker, "configure_telemetry", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(worker, "get_current_job", lambda: SimpleNamespace(retries_left=3))
    monkeypatch.setattr(worker, "SessionLocal", Database)
    monkeypatch.setattr(worker, "span", lambda *_args, **_kwargs: nullcontext())
    monkeypatch.setattr(worker, "require_workspace_access", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(worker, "GeminiEmbeddingService", lambda *_args: object())
    monkeypatch.setattr(worker, "IngestionService", lambda *_args: SimpleNamespace(process=fail))
    monkeypatch.setattr(worker, "mark_ingestion_failed", lambda _db, _run, _message, terminal: outcome.update(terminal=terminal))

    worker.process_ingestion_run(str(uuid.uuid4()))

    assert outcome == {"terminal": True}


@pytest.mark.parametrize("revoked_during_processing", [False, True])
def test_ingestion_job_is_cancelled_when_requester_loses_access(monkeypatch, revoked_during_processing):
    document = SimpleNamespace(workspace_id=uuid.uuid4(), status=DocumentStatus.UPLOADED, document_metadata={})
    run = SimpleNamespace(status=IngestionRunStatus.QUEUED, requested_by_id=uuid.uuid4(), trace_id="trace", document=document)

    class Database:
        def __enter__(self): return self
        def __exit__(self, *_args): return None
        def get(self, *_args): return run
        def rollback(self): pass
        def commit(self): pass

    def check(*_args, **_kwargs):
        if not revoked_during_processing:
            raise WorkspaceAccessRevoked("Requester no longer has workspace access.")

    def process(*_args):
        raise WorkspaceAccessRevoked("Requester no longer has workspace access.")

    monkeypatch.setattr(worker, "get_settings", lambda: SimpleNamespace(storage_path=Path("."), gemini_api_key="key", embedding_api_key=None, embedding_model="model", embedding_dimensions=3))
    monkeypatch.setattr(worker, "configure_telemetry", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(worker, "get_current_job", lambda: None)
    monkeypatch.setattr(worker, "SessionLocal", Database)
    monkeypatch.setattr(worker, "span", lambda *_args, **_kwargs: nullcontext())
    monkeypatch.setattr(worker, "require_workspace_access", check)
    monkeypatch.setattr(worker, "GeminiEmbeddingService", lambda *_args: object())
    monkeypatch.setattr(worker, "IngestionService", lambda *_args: SimpleNamespace(process=process))

    worker.process_ingestion_run(str(uuid.uuid4()))

    assert run.status == IngestionRunStatus.CANCELLED
    assert run.completed_at is not None
    assert document.status == DocumentStatus.FAILED


def test_ingestion_does_not_replace_chunks_if_access_is_revoked_during_embedding(monkeypatch):
    document = SimpleNamespace(id=uuid.uuid4(), workspace_id=uuid.uuid4(), filename="sample.md", storage_path="sample", document_metadata={"mime_type": "text/markdown"})
    run = SimpleNamespace(requested_by_id=uuid.uuid4())
    state = {"access": True}

    class Database:
        def commit(self): pass
        def execute(self, *_args): raise AssertionError("must not replace chunks")

    def check(_db, _user, _workspace, **_kwargs):
        if not state["access"]:
            raise WorkspaceAccessRevoked("Requester no longer has workspace access.")

    def embed(_texts):
        state["access"] = False
        return [[1.0]]

    monkeypatch.setattr(ingestion, "require_workspace_access", check)
    monkeypatch.setattr(ingestion, "parse_document", lambda *_args: [SimpleNamespace(content="sample")])
    monkeypatch.setattr(ingestion, "chunk_pages", lambda *_args: [SimpleNamespace(content="fictional")])
    service = IngestionService(SimpleNamespace(get_path=lambda _path: Path("sample")), SimpleNamespace(embed_texts=embed), SimpleNamespace(chunk_size=10, chunk_overlap=1))

    with pytest.raises(WorkspaceAccessRevoked):
        service.process(Database(), document, run)


def test_answer_is_not_saved_if_access_is_revoked_before_persistence(monkeypatch):
    run = SimpleNamespace(id=uuid.uuid4(), status=AgentRunStatus.RUNNING)
    question = SimpleNamespace(id=uuid.uuid4(), questionnaire=SimpleNamespace(workspace_id=uuid.uuid4()))

    class Database:
        def __init__(self): self.results = iter([run, question])
        def rollback(self): pass
        def begin(self): return nullcontext()
        def scalar(self, _statement): return next(self.results)

    def revoke(_db, _user, _workspace, *, lock=False):
        assert lock
        raise WorkspaceAccessRevoked("Requester no longer has workspace access.")

    monkeypatch.setattr(agent, "require_workspace_access", revoke)
    monkeypatch.setattr(agent, "create_version", lambda *_args: (_ for _ in ()).throw(AssertionError("must not save")))
    with pytest.raises(WorkspaceAccessRevoked):
        agent.AgentOrchestrator(None, None, 1, 1)._persist(Database(), run, question, "answer", None, [], uuid.uuid4(), [], 0)
