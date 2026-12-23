"""Run fictional knowledge-Q&A cases against an explicitly named disposable DB.

Run from backend: BENCHMARK_DISPOSABLE_DB=1 python -m evals.run_research_benchmark
The DB name must start with answerforge_eval_. Calls Gemini and uses quota.
Inserts are rolled back. This is not the queued questionnaire workflow.
"""
import json
import os
import time
import uuid
from pathlib import Path

from sqlalchemy.engine import make_url

from app.config import get_settings
from app.database import SessionLocal
from app.models import Document, DocumentChunk, DocumentStatus, User, Workspace
from app.services.embeddings import GeminiEmbeddingService
from app.services.knowledge_ask import KnowledgeAskService
from app.services.llm import GeminiLLMProvider
from app.services.retrieval import build_retrieval


class RecordingRetrieval:
    """Capture the same de-duplicated passages seen by the research loop."""
    def __init__(self, retrieval, metadata_resolver=None):
        self.retrieval = retrieval
        self.metadata_resolver = metadata_resolver
        self.contexts = []
        self.context_metadata = []
        self.seen = set()

    def reset(self):
        self.contexts.clear()
        self.context_metadata.clear()
        self.seen.clear()

    def search(self, *args, **kwargs):
        results = self.retrieval.search(*args, **kwargs)
        for result in results:
            if result.chunk_id not in self.seen:
                self.contexts.append(result.content)
                metadata = dict(getattr(result, "metadata", None) or {})
                if self.metadata_resolver:
                    metadata = {**self.metadata_resolver(result), **metadata}
                self.context_metadata.append({
                    "chunk_id": str(result.chunk_id),
                    "document_id": str(getattr(result, "document_id", "") or "") or None,
                    "filename": getattr(result, "filename", None),
                    **{key: metadata.get(key) for key in ("authority", "source_class", "valid_from", "valid_to", "page_number", "section_title")},
                })
                self.seen.add(result.chunk_id)
        return results


def main() -> None:
    settings = get_settings()
    db_name = make_url(settings.database_url).database or ""
    if os.getenv("BENCHMARK_DISPOSABLE_DB") != "1" or not db_name.startswith("answerforge_eval_"):
        raise ValueError("Use BENCHMARK_DISPOSABLE_DB=1 and a disposable database named answerforge_eval_*")
    split = os.getenv("BENCHMARK_SPLIT", "development")
    if split not in {"development", "challenge"}:
        raise ValueError("Invalid benchmark split")
    fixture = Path(__file__).with_name("retrieval-balanced-v2.json")
    data = json.loads(fixture.read_text(encoding="utf-8"))
    documents = [item for item in data["documents"] if item["split"] == split]
    cases = [item for item in data["cases"] if item["split"] == split]
    embeddings = GeminiEmbeddingService(settings.gemini_api_key or settings.embedding_api_key, settings.embedding_model, settings.embedding_dimensions)
    vectors = embeddings.embed_texts([item["text"] for item in documents])
    llm = GeminiLLMProvider(settings.generation_api_key, settings.llm_model)
    retrieval = build_retrieval(embeddings, settings, llm)
    recorded_retrieval = RecordingRetrieval(retrieval)
    service = KnowledgeAskService(recorded_retrieval, llm, settings.max_retrieval_rounds, settings.agent_retrieval_top_k)
    print(json.dumps({"event": "settings", "fixture": fixture.name, "split": split, "cases": len(cases), "documents": len(documents), "model": settings.llm_model, "embedding_model": settings.embedding_model, "top_k": settings.agent_retrieval_top_k, "max_rounds": settings.max_retrieval_rounds, "scope": "knowledge_ask", "token_usage": None}), flush=True)
    with SessionLocal() as db:
        user = User(id=uuid.uuid4(), name="Fictional evaluation")
        workspace = Workspace(id=uuid.uuid4(), name="Fictional evaluation", created_by_id=user.id)
        db.add_all([user, workspace])
        db.flush()
        for index, (item, vector) in enumerate(zip(documents, vectors, strict=True)):
            document = Document(id=uuid.uuid4(), workspace_id=workspace.id, filename=f"{item['id']}.md", storage_path="benchmark", status=DocumentStatus.READY, document_metadata={"mime_type": "text/markdown"})
            db.add(document)
            db.flush()
            db.add(DocumentChunk(id=uuid.uuid4(), document_id=document.id, chunk_index=index, content=item["text"], embedding=vector, chunk_metadata={}))
        db.flush()
        for case in cases:
            recorded_retrieval.reset()
            started = time.monotonic()
            try:
                with db.begin_nested():
                    result = service.ask(db, workspace.id, case["query"])
                row = {"event": "case", "id": case["id"], "category": case["category"], "question": case["query"], "answer": result.answer, "evidence_status": result.evidence_status.value, "citations": [citation.model_dump(mode="json") for citation in result.citations], "error": None}
            except Exception as error:
                row = {"event": "case", "id": case["id"], "category": case["category"], "error": type(error).__name__}
            row["seconds"] = round(time.monotonic() - started, 3)
            row["retrieved_contexts"] = list(recorded_retrieval.contexts)
            row["retrieved_context_metadata"] = list(recorded_retrieval.context_metadata)
            print(json.dumps(row, ensure_ascii=False), flush=True)
        db.rollback()


if __name__ == "__main__":
    main()
