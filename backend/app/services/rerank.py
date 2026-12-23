import logging
import time
from typing import Protocol, TypeVar

from pydantic import BaseModel

from app.schemas import SearchResult

logger = logging.getLogger("uvicorn.error")
T = TypeVar("T", bound=BaseModel)


class RerankOutput(BaseModel):
    indices: list[int]


class RerankLLM(Protocol):
    def generate_structured(self, prompt: str, response_model: type[T], timeout_seconds: float | None = None) -> T: ...


class Reranker(Protocol):
    def rerank(self, query: str, candidates: list[SearchResult], top_k: int) -> list[SearchResult]: ...


RERANK_PROMPT = (
    "Question: {question}\n\n"
    "Candidate passages:\n{candidates}\n\n"
    "Choose the {top_k} passages that most directly help answer the question, best first. "
    "Prefer passages containing the exact policy, price, deadline or condition needed. "
    "Return only their 1-based candidate numbers in order."
)


class GeminiReranker:
    """Reorder dense candidates with a structured Gemini LLM call."""

    def __init__(self, llm: RerankLLM, candidate_limit: int = 12, max_chars: int = 1200, timeout_seconds: float | None = 30.0) -> None:
        self.llm = llm
        self.candidate_limit = max(1, candidate_limit)
        self.max_chars = max(1, max_chars)
        self.timeout_seconds = timeout_seconds

    def rerank(self, query: str, candidates: list[SearchResult], top_k: int) -> list[SearchResult]:
        if top_k <= 0:
            return []
        candidates = list(candidates[:max(self.candidate_limit, top_k)])
        fallback = candidates[:top_k]
        if len(candidates) <= 1:
            return fallback
        desired = min(top_k, len(candidates))
        numbered = "\n\n".join(
            f"[{index}] {candidate.content[:self.max_chars]}"
            for index, candidate in enumerate(candidates, start=1)
        )
        prompt = RERANK_PROMPT.format(question=query, candidates=numbered, top_k=desired)
        started = time.monotonic()
        try:
            raw = self.llm.generate_structured(prompt, RerankOutput, timeout_seconds=self.timeout_seconds).indices
        except Exception as error:
            logger.warning(
                "retrieval_rerank_fallback error_type=%s elapsed_ms=%s",
                type(error).__name__,
                int((time.monotonic() - started) * 1000),
            )
            return fallback
        chosen: list[int] = []
        for index in raw:
            if 1 <= index <= len(candidates) and index not in chosen:
                chosen.append(index)
            if len(chosen) >= top_k:
                break
        if not chosen:
            logger.warning("retrieval_rerank_fallback reason=no_valid_indices elapsed_ms=%s", int((time.monotonic() - started) * 1000))
            return fallback
        for index in range(1, len(candidates) + 1):
            if len(chosen) >= top_k:
                break
            if index not in chosen:
                chosen.append(index)
        return [candidates[index - 1] for index in chosen[:top_k]]
