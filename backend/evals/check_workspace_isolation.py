"""Two-user authorization smoke test; use only a disposable eval database.

Requires BENCHMARK_DISPOSABLE_DB=1 and an answerforge_eval_* database. Inserts
and HTTP requests use fictional data. Redis, the LLM and the queue are mocked;
authorization and retrieval use the real application and PostgreSQL.
"""
import json
import os
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from fastapi.testclient import TestClient
from sqlalchemy.engine import make_url

import app.main as main
from app.auth import _digest
from app.config import get_settings
from app.database import SessionLocal
from app.models import AgentRun, AgentRunStatus, AnswerOrigin, AnswerVersion, Citation, Document, DocumentChunk, DocumentStatus, EvidenceStatus, Question, Questionnaire, User, UserSession, Workspace, WorkspaceMembership


def main_check():
    settings = get_settings()
    name = make_url(settings.database_url).database or ""
    if os.getenv("BENCHMARK_DISPOSABLE_DB") != "1" or not name.startswith("answerforge_eval_"):
        raise ValueError("Use a disposable answerforge_eval_* database with BENCHMARK_DISPOSABLE_DB=1")
    vector = [1.0] + [0.0] * (settings.embedding_dimensions - 1)
    accounts = []
    with SessionLocal() as db:
        for label in ("alpha", "beta"):
            user = User(id=uuid.uuid4(), name=f"fictional-{label}")
            workspace = Workspace(id=uuid.uuid4(), name=label, created_by_id=user.id)
            db.add_all([user, workspace]); db.flush()
            token = secrets.token_urlsafe(32)
            db.add_all([WorkspaceMembership(user_id=user.id, workspace_id=workspace.id, role="owner"), UserSession(user_id=user.id, token_digest=_digest(token), expires_at=datetime.now(timezone.utc) + timedelta(hours=1))])
            document = Document(id=uuid.uuid4(), workspace_id=workspace.id, filename=f"{label}.md", storage_path="fictional", status=DocumentStatus.READY, document_metadata={"mime_type": "text/markdown"})
            questionnaire = Questionnaire(id=uuid.uuid4(), workspace_id=workspace.id, title=f"{label}-questionnaire", question_column="Question", answer_column="Answer", storage_path="fictional", original_filename=f"{label}.csv", source_format="csv")
            db.add_all([document, questionnaire]); db.flush()
            chunk = DocumentChunk(id=uuid.uuid4(), document_id=document.id, chunk_index=0, content=f"marker-{label} unique enterprise knowledge", embedding=vector, chunk_metadata={})
            question = Question(id=uuid.uuid4(), questionnaire_id=questionnaire.id, question_text=f"Question for {label}?", position=1, original_row=1, source_row={})
            db.add_all([chunk, question]); db.flush()
            answer = AnswerVersion(id=uuid.uuid4(), question_id=question.id, version_number=1, answer_text=f"answer-{label}", evidence_status=EvidenceStatus.STRONG, origin=AnswerOrigin.MANUAL, created_by_id=user.id)
            db.add(answer); db.flush()
            question.current_answer_version_id = answer.id
            citation = Citation(id=uuid.uuid4(), answer_version_id=answer.id, document_id=document.id, document_chunk_id=chunk.id, quoted_text=chunk.content)
            run = AgentRun(id=uuid.uuid4(), question_id=question.id, requested_by_id=user.id, status=AgentRunStatus.QUEUED)
            db.add_all([citation, run]); db.flush()
            accounts.append({"token": token, "workspace": workspace.id, "document": document.id, "questionnaire": questionnaire.id, "question": question.id, "answer": answer.id, "citation": citation.id, "run": run.id})
        db.commit()

    main.cleanup_expired = lambda: None
    main.Redis.from_url = lambda *_args, **_kwargs: SimpleNamespace(eval=lambda *_args: 1)
    class Embeddings:
        def embed_query(self, _query): return vector
    main.app.dependency_overrides[main.get_embeddings] = lambda: Embeddings()
    main.app.dependency_overrides[main.get_agent_queue] = lambda: SimpleNamespace(enqueue=lambda *_args: None)
    checks = 0
    try:
        with TestClient(main.app) as client:
            for index, owner in enumerate(accounts):
                other = accounts[1 - index]
                client.cookies.set("answerforge_session", owner["token"])
                assert client.get(f"/workspaces/{owner['workspace']}").status_code == 200
                own_search = client.post(f"/workspaces/{owner['workspace']}/search", headers={"origin": settings.public_base_url.rstrip("/")}, json={"query": "enterprise knowledge", "top_k": 5})
                assert own_search.status_code == 200, own_search.status_code
                assert f"marker-{('alpha', 'beta')[index]}" in own_search.text
                assert f"marker-{('beta', 'alpha')[index]}" not in own_search.text
                checks += 3
                paths = [f"/workspaces/{other['workspace']}", f"/workspaces/{other['workspace']}/documents", f"/documents/{other['document']}", f"/documents/{other['document']}/content", f"/documents/{other['document']}/chunks", f"/documents/{other['document']}/original/download", f"/questionnaires/{other['questionnaire']}", f"/questionnaires/{other['questionnaire']}/questions", f"/questionnaires/{other['questionnaire']}/export", f"/questions/{other['question']}/answers", f"/answer-versions/{other['answer']}", f"/answer-versions/{other['answer']}/citations", f"/agent-runs/{other['run']}", f"/questions/{other['question']}/events", f"/questionnaires/{other['questionnaire']}/events"]
                for path in paths:
                    response = client.get(path)
                    assert response.status_code == 404, (path, response.status_code)
                    checks += 1
                for path, payload in [(f"/workspaces/{other['workspace']}/search", {"query": "knowledge"}), (f"/workspaces/{other['workspace']}/knowledge/ask", {"question": "knowledge?"}), (f"/questions/{other['question']}/generate", {})]:
                    response = client.post(path, headers={"origin": settings.public_base_url.rstrip("/")}, json=payload)
                    assert response.status_code == 404, (path, response.status_code)
                    checks += 1
                response = client.delete(f"/citations/{other['citation']}", headers={"origin": settings.public_base_url.rstrip("/")})
                assert response.status_code == 404
                checks += 1
    finally:
        main.app.dependency_overrides.clear()
    print(json.dumps({"status": "passed", "checks": checks, "scope": "two users, real database and retrieval; fake Redis, embeddings and queue"}))


if __name__ == "__main__":
    main_check()
