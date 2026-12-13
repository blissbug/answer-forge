import uuid
from datetime import datetime, timezone

from rq import get_current_job

from app.config import get_settings
from app.auth import WorkspaceAccessRevoked, has_membership, require_workspace_access
from app.database import SessionLocal
from app.models import AgentRun, AgentRunStatus, AgentRunPhase, DocumentStatus, IngestionPhase, IngestionRun, IngestionRunStatus, QuestionWorkflowStatus
from app.services.agent import AgentOrchestrator
from app.services.embeddings import EmbeddingError, GeminiEmbeddingService
from app.services.ingestion import IngestionService, mark_ingestion_failed
from app.services.llm import GeminiLLMProvider
from app.services.retrieval import RetrievalService
from app.services.storage import LocalFileStorage
from app.telemetry import configure_telemetry, current_trace_id, extract_trace_context, span


def process_agent_run(run_id: str, trace_context: dict[str, str] | None = None) -> None:
    settings = get_settings()
    configure_telemetry(settings, service_name="answerforge-agent-worker")
    with SessionLocal() as db:
        with span("agent.job", {"agent_run.id": run_id}, extract_trace_context(trace_context)):
            pending = db.get(AgentRun, uuid.UUID(run_id))
            if pending is None or pending.status != AgentRunStatus.QUEUED:
                return
            if pending.requested_by_id is None:
                pending.status = AgentRunStatus.FAILED
                pending.phase = AgentRunPhase.FAILED
                pending.error_message = "Legacy run has no authenticated requester; generate again."
                pending.question.workflow_status = QuestionWorkflowStatus.FAILED
                db.commit()
                return
            if not has_membership(db, pending.requested_by_id, pending.question.questionnaire.workspace_id):
                pending.status = AgentRunStatus.CANCELLED
                pending.phase = AgentRunPhase.FAILED
                pending.progress_message = "Generation cancelled"
                pending.error_message = "Requester no longer has workspace access."
                pending.completed_at = datetime.now(timezone.utc)
                pending.question.workflow_status = QuestionWorkflowStatus.READY_FOR_REVIEW if pending.question.current_answer_version_id else QuestionWorkflowStatus.FAILED
                db.commit()
                return
            orchestrator = AgentOrchestrator(RetrievalService(GeminiEmbeddingService(settings.gemini_api_key or settings.embedding_api_key, settings.embedding_model, settings.embedding_dimensions), settings.hybrid_retrieval_enabled, settings.retrieval_candidate_multiplier, settings.retrieval_candidate_minimum), GeminiLLMProvider(settings.generation_api_key, settings.llm_model), settings.max_retrieval_rounds, settings.agent_retrieval_top_k)
            run = orchestrator.process_run(db, uuid.UUID(run_id), pending.requested_by_id)
            if run and not run.trace_id:
                run.trace_id = current_trace_id()
                db.commit()


def process_ingestion_run(run_id: str, trace_context: dict[str, str] | None = None) -> None:
    settings = get_settings()
    configure_telemetry(settings, service_name="answerforge-ingestion-worker")
    job = get_current_job()
    with SessionLocal() as db:
        run = db.get(IngestionRun, uuid.UUID(run_id))
        if run is None or run.status.value in {"SUCCEEDED", "FAILED", "CANCELLED"}:
            return
        try:
            require_workspace_access(db, run.requested_by_id, run.document.workspace_id)
            with span("ingestion.job", {"ingestion_run.id": run_id}, extract_trace_context(trace_context)):
                if not run.trace_id:
                    run.trace_id = current_trace_id()
                    db.commit()
                IngestionService(LocalFileStorage(settings.storage_path), GeminiEmbeddingService(settings.gemini_api_key or settings.embedding_api_key, settings.embedding_model, settings.embedding_dimensions), settings).process(db, run.document, run)
        except WorkspaceAccessRevoked as error:
            db.rollback()
            run = db.get(IngestionRun, uuid.UUID(run_id))
            if run is None or run.status in {IngestionRunStatus.SUCCEEDED, IngestionRunStatus.FAILED, IngestionRunStatus.CANCELLED}:
                return
            run.status = IngestionRunStatus.CANCELLED
            run.phase = IngestionPhase.FAILED
            run.error_type = type(error).__name__
            run.error_message = str(error)
            run.completed_at = datetime.now(timezone.utc)
            run.document.status = DocumentStatus.FAILED
            run.document.document_metadata = {**run.document.document_metadata, "processing_error": str(error)}
            db.commit()
        except Exception as error:
            db.rollback()
            run = db.get(IngestionRun, uuid.UUID(run_id))
            if run is None:
                raise
            retries_left = getattr(job, "retries_left", 0) if job else 0
            terminal = isinstance(error, EmbeddingError) or retries_left <= 0
            mark_ingestion_failed(db, run, str(error), terminal=terminal)
            if terminal:
                return
            raise
