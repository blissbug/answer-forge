"""Evaluate actual parsed Markdown chunks in isolated fictional workspaces.

Requires BENCHMARK_DISPOSABLE_DB=1 and database name answerforge_eval_*.
Calls Gemini and uses quota. Inserts are rolled back; stdout is JSONL.
"""
import argparse
import json
import os
import time
import uuid
from datetime import date

from sqlalchemy.engine import make_url

from app.config import get_settings
from app.database import SessionLocal
from app.models import Document, DocumentChunk, DocumentStatus, User, Workspace
from app.services.authority import detect
from app.services.chunking import chunk_pages
from app.services.embeddings import EmbeddingError, GeminiEmbeddingService
from app.services.knowledge_ask import KnowledgeAskService
from app.services.llm import GeminiLLMProvider
from app.services.parsing import parse_document
from app.services.retrieval import RetrievalService, build_reranker
from evals.corpus_v1 import load_corpus, resolve_case, summary
from evals.provider_check import preflight_gemini
from evals.retry import retry_call
from evals.run_research_benchmark import RecordingRetrieval


class RetryingEmbeddingService(GeminiEmbeddingService):
    @staticmethod
    def _unwrap(error):
        cause = error.__cause__
        if cause is not None and isinstance(getattr(cause, "code", None), int):
            return cause
        return error

    def embed_texts(self, texts):
        try:
            return retry_call(lambda: GeminiEmbeddingService.embed_texts(self, texts), label="embed_texts")
        except EmbeddingError as error:
            raise self._unwrap(error) from None

    def embed_query(self, query):
        try:
            return retry_call(lambda: GeminiEmbeddingService.embed_query(self, query), label="embed_query")
        except EmbeddingError as error:
            raise self._unwrap(error) from None


class RetryingLLMProvider(GeminiLLMProvider):
    def generate_structured(self, prompt, response_model, timeout_seconds=None):
        return retry_call(lambda: GeminiLLMProvider.generate_structured(self, prompt, response_model, timeout_seconds), label=f"generate_structured({response_model.__name__})")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=("development", "heldout"), default="development")
    parser.add_argument("--max-cases", type=int, default=5)
    parser.add_argument("--case-ids", default="", help="Comma-separated case IDs to run instead of the first --max-cases")
    parser.add_argument("--allow-unreviewed-development", action="store_true")
    parser.add_argument("--trace-stages", action="store_true", help="Record model prompts, outputs and retrieval candidates; fictional data only")
    args = parser.parse_args()
    if args.max_cases < 1:
        parser.error("--max-cases must be positive")
    settings = get_settings()
    name = make_url(settings.database_url).database or ""
    if os.getenv("BENCHMARK_DISPOSABLE_DB") != "1" or not name.startswith("answerforge_eval_"):
        parser.error("A disposable answerforge_eval_* database and BENCHMARK_DISPOSABLE_DB=1 are required")
    preflight_gemini(settings, embedding=True, embedding_key=settings.gemini_api_key or settings.embedding_api_key)
    documents, cases = load_corpus()
    eligible = [case for case in cases if not case.get("excluded_reason") and case["split"] == args.split and (case["review_status"] == "approved" or (args.split == "development" and args.allow_unreviewed_development))]
    if not eligible:
        parser.error("No approved cases for this split; development drafts require --allow-unreviewed-development")
    as_of = date.today()
    if args.case_ids:
        eligible_by_id = {case["id"]: case for case in eligible}
        wanted = [item.strip() for item in args.case_ids.split(",") if item.strip()]
        unknown = [item for item in wanted if item not in eligible_by_id]
        if not wanted or unknown:
            parser.error(f"Unknown or ineligible case IDs: {', '.join(unknown) or '(none given)'}")
        selected = [resolve_case(eligible_by_id[item], as_of) for item in wanted]
    else:
        selected = [resolve_case(case, as_of) for case in eligible[:args.max_cases]]
    organizations = {case["organization"] for case in selected}
    if any(case.get("workspace_scope") == "combined" for case in selected):
        organizations.update(doc["organization"] for doc in documents.values())
    selected_documents = {key: doc for key, doc in documents.items() if doc["organization"] in organizations}
    authorities = {key: detect(f"{key}.md", doc["text"]) for key, doc in selected_documents.items()}
    drafts = [(key, draft) for key, doc in selected_documents.items() for draft in chunk_pages(parse_document(doc["path"], "text/markdown"), settings.chunk_size, settings.chunk_overlap)]
    embeddings = RetryingEmbeddingService(settings.gemini_api_key or settings.embedding_api_key, settings.embedding_model, settings.embedding_dimensions)
    vectors = embeddings.embed_texts([draft.content for _, draft in drafts])
    llm = RetryingLLMProvider(settings.generation_api_key, settings.llm_model)
    events = []
    retrieval_class = RetrievalService
    retrieval_options = {}
    if args.trace_stages:
        from evals.pipeline_trace import TracedLLM, TracedRetrieval
        llm = TracedLLM(llm, events)
        retrieval_class = TracedRetrieval
        retrieval_options["events"] = events
    def resolve_metadata(result):
        authority = authorities.get(result.filename.removesuffix(".md"))
        return authority.to_metadata() if authority else {}

    retrieval = RecordingRetrieval(
        retrieval_class(
            embeddings,
            settings.hybrid_retrieval_enabled,
            settings.retrieval_candidate_multiplier,
            settings.retrieval_candidate_minimum,
            reranker=build_reranker(settings, llm),
            rerank_candidates=settings.retrieval_rerank_candidates,
            **retrieval_options,
        ),
        metadata_resolver=resolve_metadata,
    )
    service = KnowledgeAskService(retrieval, llm, settings.max_retrieval_rounds, settings.agent_retrieval_top_k)
    info = summary(settings.chunk_size, settings.chunk_overlap)
    print(json.dumps({"event": "settings", "fixture": "corpus-v1", "split": args.split, "as_of_date": as_of.isoformat(), "selected_cases": len(selected), "model": settings.llm_model, "embedding_model": settings.embedding_model, "top_k": settings.agent_retrieval_top_k, "max_rounds": settings.max_retrieval_rounds, "token_usage": None, **info}), flush=True)
    with SessionLocal() as db:
        user = User(id=uuid.uuid4(), name="Fictional evaluation")
        db.add(user)
        db.flush()
        workspaces = {org: Workspace(id=uuid.uuid4(), name=org, created_by_id=user.id) for org in organizations}
        if any(case.get("workspace_scope") == "combined" for case in selected):
            workspaces["combined"] = Workspace(id=uuid.uuid4(), name="combined", created_by_id=user.id)
        db.add_all(workspaces.values())
        db.flush()
        document_rows = {}
        for key, doc in selected_documents.items():
            scopes = [doc["organization"]] + (["combined"] if "combined" in workspaces else [])
            for scope in scopes:
                authority = authorities[key]
                metadata = {"mime_type": "text/markdown", **authority.to_metadata()}
                row = Document(id=uuid.uuid4(), workspace_id=workspaces[scope].id, filename=f"{key}.md", storage_path="fictional-eval", status=DocumentStatus.READY, document_metadata=metadata, effective_date=date.fromisoformat(authority.valid_from) if authority.valid_from else None)
                document_rows[scope, key] = row
                db.add(row)
        db.flush()
        counters = {key: 0 for key in document_rows}
        for (key, draft), vector in zip(drafts, vectors, strict=True):
            scopes = [documents[key]["organization"]] + (["combined"] if "combined" in workspaces else [])
            for scope in scopes:
                ref = (scope, key)
                db.add(DocumentChunk(id=uuid.uuid4(), document_id=document_rows[ref].id, chunk_index=counters[ref], content=draft.content, embedding=vector, chunk_metadata={**draft.metadata, **authorities[key].chunk_metadata()}))
                counters[ref] += 1
        db.flush()
        for case in selected:
            retrieval.reset()
            events.clear()
            started = time.monotonic()
            try:
                with db.begin_nested():
                    result = service.ask(db, workspaces[case.get("workspace_scope", case["organization"])].id, case["question"])
                row = {"event": "case", "id": case["id"], "organization": case["organization"], "category": case["category"], "review_status": case["review_status"], "question": case["question"], "answer": result.answer, "evidence_status": result.evidence_status.value, "citations": [citation.model_dump(mode="json") for citation in result.citations], "error": None}
            except Exception as error:
                row = {"event": "case", "id": case["id"], "question": case["question"], "error": type(error).__name__}
            row["seconds"] = round(time.monotonic() - started, 3)
            row["as_of_date"] = as_of.isoformat()
            row["retrieved_contexts"] = list(retrieval.contexts)
            row["retrieved_context_metadata"] = list(retrieval.context_metadata)
            if args.trace_stages:
                row["pipeline_trace"] = list(events)
            print(json.dumps(row, ensure_ascii=False), flush=True)
        db.rollback()


if __name__ == "__main__":
    main()
