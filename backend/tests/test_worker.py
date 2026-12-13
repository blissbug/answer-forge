from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
import uuid

from app.services.embeddings import EmbeddingError
import app.worker as worker
from app.models import AgentRunPhase, AgentRunStatus, QuestionWorkflowStatus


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
    run = SimpleNamespace(status=SimpleNamespace(value="QUEUED"), trace_id="trace", document=object())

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
    monkeypatch.setattr(worker, "GeminiEmbeddingService", lambda *_args: object())
    monkeypatch.setattr(worker, "IngestionService", lambda *_args: SimpleNamespace(process=fail))
    monkeypatch.setattr(worker, "mark_ingestion_failed", lambda _db, _run, _message, terminal: outcome.update(terminal=terminal))

    worker.process_ingestion_run(str(uuid.uuid4()))

    assert outcome == {"terminal": True}
