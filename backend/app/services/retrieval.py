import uuid
import logging
import re

from sqlalchemy import Select, case, func, or_, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Document, DocumentChunk
from app.schemas import RetrievalFilters, SearchResult
from app.services.authority import covers_year, is_history_query, query_year, source_weight, tier_rank
from app.services.embeddings import EmbeddingError, EmbeddingService
from app.services.rerank import GeminiReranker, RerankLLM, Reranker


RRF_K = 60
logger = logging.getLogger("uvicorn.error")


class RetrievalService:
    def __init__(self, embeddings: EmbeddingService, hybrid_enabled: bool = True, candidate_multiplier: int = 5, candidate_minimum: int = 50, *, reranker: Reranker | None = None, rerank_candidates: int = 12) -> None:
        self.embeddings = embeddings
        self.hybrid_enabled = hybrid_enabled
        self.candidate_multiplier = candidate_multiplier
        self.candidate_minimum = candidate_minimum
        self.reranker = reranker
        self.rerank_candidates = max(1, rerank_candidates)

    def search(self, db: Session, workspace_id: uuid.UUID, query: str, top_k: int, document_id: uuid.UUID | None = None, filters: RetrievalFilters | None = None) -> list[SearchResult]:
        history, year = is_history_query(query), query_year(query)
        if self.reranker is not None:
            return self._rerank_search(db, workspace_id, query, top_k, document_id=document_id, filters=filters, history=history, year=year)
        candidate_limit = max(top_k * self.candidate_multiplier, self.candidate_minimum)
        try:
            vector = self.embeddings.embed_query(query)
            dense_rows = db.execute(self._dense_statement(vector, workspace_id, document_id, filters, candidate_limit)).all()
        except EmbeddingError as error:
            logger.warning("embedding_search_unavailable; falling back to lexical search: %s", error)
            dense_rows = []
        if not self.hybrid_enabled:
            if dense_rows:
                return self._fuse(dense_rows, [], top_k, history=history, year=year)
            lexical_rows = db.execute(self._lexical_statement(query, workspace_id, document_id, filters, candidate_limit)).all()
            return self._fuse([], lexical_rows, top_k, history=history, year=year)
        lexical_rows = db.execute(self._lexical_statement(query, workspace_id, document_id, filters, candidate_limit)).all()
        terms = list(dict.fromkeys(re.findall(r"[^\W_]+", query)))[:24]
        relaxed_rows = []
        if len(terms) > 1 and not re.search(r'"|(?:^|\s)-\w|\bOR\b', query, re.IGNORECASE):
            relaxed_query = " OR ".join(term for term in terms if term.lower() != "or")
            relaxed_rows = db.execute(self._lexical_statement(relaxed_query, workspace_id, document_id, filters, candidate_limit)).all()
        identifiers = [token for token in re.findall(r"(?<![\w-])(?:[A-Za-z][A-Za-z0-9_]*(?:-[A-Za-z0-9_]+)+|\d{2,12})(?![\w-])", query) if len(token) <= 64 and any(char.isdigit() for char in token)]
        identifiers = list(dict.fromkeys(identifiers))[:4]
        exact_rows = db.execute(self._identifier_statement(identifiers, workspace_id, document_id, filters, candidate_limit)).all() if identifiers else []
        return self._fuse(dense_rows, lexical_rows, top_k, exact_rows, relaxed_rows, history=history, year=year)

    def _rerank_search(self, db: Session, workspace_id: uuid.UUID, query: str, top_k: int, *, document_id: uuid.UUID | None, filters: RetrievalFilters | None, history: bool, year: int | None) -> list[SearchResult]:
        candidate_count = max(self.rerank_candidates, top_k)
        dense_limit = max(candidate_count * self.candidate_multiplier, self.candidate_minimum)
        try:
            vector = self.embeddings.embed_query(query)
            dense_rows = db.execute(self._dense_statement(vector, workspace_id, document_id, filters, dense_limit)).all()
        except EmbeddingError as error:
            logger.warning("embedding_search_unavailable; falling back to lexical search: %s", error)
            dense_rows = []
        if not dense_rows:
            lexical_limit = max(top_k * self.candidate_multiplier, self.candidate_minimum)
            lexical_rows = db.execute(self._lexical_statement(query, workspace_id, document_id, filters, lexical_limit)).all()
            return self._fuse([], lexical_rows, top_k, history=history, year=year)
        candidates = self._fuse(dense_rows, [], candidate_count, history=history, year=year)
        return self.reranker.rerank(query, candidates, top_k)  # type: ignore[union-attr]

    def _scoped(self, statement: Select, workspace_id: uuid.UUID, document_id: uuid.UUID | None, filters: RetrievalFilters | None) -> Select:
        statement = statement.join(Document, Document.id == DocumentChunk.document_id).where(Document.workspace_id == workspace_id, Document.is_deleted.is_(False))
        if document_id is not None:
            statement = statement.where(Document.id == document_id)
        if filters is None:
            return statement
        if filters.source_types:
            statement = statement.where(Document.source_type.in_(filters.source_types))
        if filters.departments:
            statement = statement.where(Document.department.in_(filters.departments))
        if filters.document_types:
            statement = statement.where(Document.document_type.in_(filters.document_types))
        if filters.effective_from:
            statement = statement.where(Document.effective_date >= filters.effective_from)
        if filters.effective_to:
            statement = statement.where(Document.effective_date <= filters.effective_to)
        return statement

    def _dense_statement(self, vector: list[float], workspace_id: uuid.UUID, document_id: uuid.UUID | None, filters: RetrievalFilters | None, limit: int) -> Select:
        distance = DocumentChunk.embedding.cosine_distance(vector)
        statement = self._scoped(select(DocumentChunk, Document, distance.label("distance")), workspace_id, document_id, filters)
        return statement.order_by(distance).limit(limit)

    def _lexical_statement(self, query: str, workspace_id: uuid.UUID, document_id: uuid.UUID | None, filters: RetrievalFilters | None, limit: int) -> Select:
        text_vector = func.to_tsvector("english", DocumentChunk.content)
        text_query = func.websearch_to_tsquery("english", query)
        rank = func.ts_rank_cd(text_vector, text_query)
        statement = self._scoped(select(DocumentChunk, Document, rank.label("lexical_rank")), workspace_id, document_id, filters)
        return statement.where(text_vector.op("@@")(text_query)).order_by(rank.desc()).limit(limit)

    def _identifier_statement(self, identifiers: list[str], workspace_id: uuid.UUID, document_id: uuid.UUID | None, filters: RetrievalFilters | None, limit: int) -> Select:
        matches = [DocumentChunk.content.op("~*")(rf"(^|[^[:alnum:]_-]){re.escape(identifier)}($|[^[:alnum:]_-])") for identifier in identifiers]
        rank = sum((case((match, 1), else_=0) for match in matches), start=0)
        statement = self._scoped(select(DocumentChunk, Document, rank.label("identifier_rank")), workspace_id, document_id, filters)
        return statement.where(or_(*matches)).order_by(rank.desc(), DocumentChunk.chunk_index).limit(limit)

    def _fuse(self, dense_rows: list[tuple], lexical_rows: list[tuple], top_k: int, exact_rows: list[tuple] | None = None, relaxed_rows: list[tuple] | None = None, *, history: bool = False, year: int | None = None) -> list[SearchResult]:
        candidates: dict[uuid.UUID, dict] = {}
        for rank, (chunk, document, distance) in enumerate(dense_rows, start=1):
            candidates[chunk.id] = {"chunk": chunk, "document": document, "distance": float(distance), "score": 1 / (RRF_K + rank)}
        for rank, (chunk, document, _lexical_score) in enumerate(lexical_rows, start=1):
            candidate = candidates.setdefault(chunk.id, {"chunk": chunk, "document": document, "distance": None, "score": 0.0})
            candidate["score"] += 1 / (RRF_K + rank)
        for rank, (chunk, document, _exact_score) in enumerate(exact_rows or [], start=1):
            candidate = candidates.setdefault(chunk.id, {"chunk": chunk, "document": document, "distance": None, "score": 0.0})
            candidate["score"] += 1 / (RRF_K + rank)
        for rank, (chunk, document, _relaxed_score) in enumerate(relaxed_rows or [], start=1):
            candidate = candidates.setdefault(chunk.id, {"chunk": chunk, "document": document, "distance": None, "score": 0.0})
            candidate["score"] += 0.1 / (RRF_K + rank)
        ranked = sorted(candidates.values(), key=lambda candidate: self._ranking_key(candidate, history=history, year=year))
        return [self._result(candidate["chunk"], candidate["document"], candidate["distance"]) for candidate in ranked[:top_k]]

    def _ranking_key(self, candidate: dict, *, history: bool, year: int | None) -> tuple:
        metadata = self._authority_metadata(candidate["chunk"], candidate["document"])
        tier = tier_rank(metadata)
        weight = source_weight(metadata)
        # History questions prefer archived evidence; everything else prefers current.
        # Tier is primary so a current chunk always outranks a superseded one.
        tier_key = -tier if history else tier
        if covers_year(metadata, year):
            weight *= 1.15
        return (tier_key, -(candidate["score"] * weight), candidate["chunk"].chunk_index)

    @staticmethod
    def _authority_metadata(chunk: object, document: object) -> dict:
        document_metadata = getattr(document, "document_metadata", None) or {}
        chunk_metadata = getattr(chunk, "chunk_metadata", None) or {}
        metadata = {key: document_metadata[key] for key in ("authority", "source_class", "valid_from", "valid_to") if document_metadata.get(key) is not None}
        metadata.update({key: chunk_metadata[key] for key in ("authority", "source_class", "valid_to") if chunk_metadata.get(key) is not None})
        return metadata

    @staticmethod
    def _result(chunk: DocumentChunk, document: Document, distance: float | None) -> SearchResult:
        similarity = 0.0 if distance is None else max(0.0, 1 - distance)
        return SearchResult(chunk_id=chunk.id, document_id=document.id, filename=document.filename, content=chunk.content, metadata=chunk.chunk_metadata, similarity_score=round(similarity, 4))


def build_reranker(settings: Settings, llm: RerankLLM | None) -> Reranker | None:
    if settings.retrieval_rerank_enabled and llm is not None:
        return GeminiReranker(
            llm,
            candidate_limit=settings.retrieval_rerank_candidates,
            timeout_seconds=settings.retrieval_rerank_timeout_seconds,
        )
    return None


def build_retrieval(embeddings: EmbeddingService, settings: Settings, llm: RerankLLM | None = None) -> RetrievalService:
    return RetrievalService(
        embeddings,
        settings.hybrid_retrieval_enabled,
        settings.retrieval_candidate_multiplier,
        settings.retrieval_candidate_minimum,
        reranker=build_reranker(settings, llm),
        rerank_candidates=settings.retrieval_rerank_candidates,
    )
