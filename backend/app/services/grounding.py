from app.models import EvidenceStatus
from app.schemas import SearchResult
from app.services.llm import VerificationResult


MISSING_ANSWER = "Available company knowledge does not provide sufficient information to answer this question."


def select_citations(passages: list[SearchResult], citation_ids: list[str]) -> list[SearchResult]:
    """Accept only nonempty citation sets wholly contained in the supplied passages."""
    requested = set(citation_ids)
    available = {str(passage.chunk_id) for passage in passages}
    if not requested or not requested <= available:
        return []
    return [passage for passage in passages if str(passage.chunk_id) in requested]


def verified_citations(
    answer: str, passages: list[SearchResult], verification: VerificationResult
) -> list[SearchResult]:
    if (
        not answer.strip()
        or not verification.supported
        or not verification.answers_question
        or verification.missing_information
        or verification.evidence_status not in {EvidenceStatus.STRONG, EvidenceStatus.PARTIAL}
        or verification.unsupported_claims
        or verification.conflicts
    ):
        return []
    return select_citations(passages, verification.usable_citation_ids)
