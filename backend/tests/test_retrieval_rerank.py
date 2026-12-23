import uuid
from types import SimpleNamespace

import pytest

from app.schemas import SearchResult
from app.services.rerank import GeminiReranker, RerankOutput
from app.services.retrieval import RetrievalService


def result(index: int, content: str | None = None) -> SearchResult:
    return SearchResult(
        chunk_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        filename="policy.md",
        content=content or f"passage {index}",
        metadata={},
        similarity_score=0.9,
    )


def dense_row(index: int, distance: float = 0.1):
    chunk = SimpleNamespace(id=uuid.uuid4(), chunk_index=index, content=f"chunk {index}", chunk_metadata={})
    document = SimpleNamespace(id=uuid.uuid4(), filename="policy.md", document_metadata={})
    return chunk, document, distance


def test_gemini_reranker_orders_candidates_and_propagates_timeout() -> None:
    calls = []

    class FakeLLM:
        def generate_structured(self, prompt, response_model, timeout_seconds=None):
            calls.append((prompt, response_model, timeout_seconds))
            return response_model(indices=[3, 1, 99, 3, 2])

    candidates = [result(index, f"{index} passage") for index in range(1, 5)]
    reranker = GeminiReranker(FakeLLM(), candidate_limit=12, max_chars=9, timeout_seconds=12.5)  # type: ignore[arg-type]

    reranked = reranker.rerank("Which policy applies?", candidates, top_k=3)

    assert [item.chunk_id for item in reranked] == [candidates[2].chunk_id, candidates[0].chunk_id, candidates[1].chunk_id]
    prompt, response_model, timeout = calls[0]
    assert response_model is RerankOutput
    assert timeout == 12.5
    assert "Which policy applies?" in prompt
    assert "[1] 1 passage" in prompt and "[3] 3 passage" in prompt
    assert "Choose the 3 passages" in prompt


@pytest.mark.parametrize(
    "response",
    [
        RuntimeError("provider timeout"),
        RerankOutput(indices=[]),
        RerankOutput(indices=[0, 99]),
    ],
)
def test_gemini_reranker_falls_back_to_dense_order(response) -> None:
    class FakeLLM:
        def generate_structured(self, prompt, response_model, timeout_seconds=None):
            if isinstance(response, Exception):
                raise response
            return response

    candidates = [result(1), result(2), result(3)]
    reranker = GeminiReranker(FakeLLM())  # type: ignore[arg-type]

    assert [item.chunk_id for item in reranker.rerank("question", candidates, top_k=2)] == [candidates[0].chunk_id, candidates[1].chunk_id]


def test_gemini_reranker_fills_partial_selection_from_dense_order() -> None:
    class FakeLLM:
        def generate_structured(self, prompt, response_model, timeout_seconds=None):
            return response_model(indices=[2])

    candidates = [result(1), result(2), result(3)]
    reranker = GeminiReranker(FakeLLM())  # type: ignore[arg-type]

    assert [item.chunk_id for item in reranker.rerank("question", candidates, top_k=3)] == [
        candidates[1].chunk_id,
        candidates[0].chunk_id,
        candidates[2].chunk_id,
    ]


def test_retrieval_service_reranks_dense_top_twelve_candidates() -> None:
    rows = [dense_row(index, 0.01 * index) for index in range(60)]
    seen = {}

    class Embeddings:
        def embed_query(self, query):
            return [1.0]

    class Database:
        def execute(self, statement):
            return SimpleNamespace(all=lambda: rows)

    class FakeReranker:
        def rerank(self, query, candidates, top_k):
            seen["query"] = query
            seen["candidates"] = len(candidates)
            seen["top_k"] = top_k
            return candidates[-top_k:]

    service = RetrievalService(Embeddings(), reranker=FakeReranker(), rerank_candidates=12)  # type: ignore[arg-type]
    service._dense_statement = lambda *_args: None  # type: ignore[method-assign]

    results = service.search(Database(), uuid.uuid4(), "pricing question", 5)  # type: ignore[arg-type]

    assert seen == {"query": "pricing question", "candidates": 12, "top_k": 5}
    assert len(results) == 5
    assert [item.content for item in results] == [f"chunk {index}" for index in range(7, 12)]


def test_retrieval_with_reranker_falls_back_to_lexical_if_embeddings_fail() -> None:
    row = dense_row(1)

    class UnavailableEmbeddings:
        def embed_query(self, query):
            from app.services.embeddings import EmbeddingError

            raise EmbeddingError("quota exhausted")

    class Reranker:
        def rerank(self, query, candidates, top_k):
            raise AssertionError("reranker must not run without dense candidates")

    class Database:
        def execute(self, statement):
            return SimpleNamespace(all=lambda: [row])

    service = RetrievalService(UnavailableEmbeddings(), reranker=Reranker())  # type: ignore[arg-type]
    service._lexical_statement = lambda *_args: object()  # type: ignore[method-assign]

    results = service.search(Database(), uuid.uuid4(), "pricing", 5)  # type: ignore[arg-type]

    assert [item.chunk_id for item in results] == [row[0].id]
