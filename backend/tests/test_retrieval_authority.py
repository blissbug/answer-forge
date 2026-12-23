import uuid
from types import SimpleNamespace

from app.services.retrieval import RetrievalService


def row(index: int, *, authority: str | None = None, source_class: str | None = None, valid_to: str | None = None) -> tuple:
    chunk_metadata = {key: value for key, value in {"authority": authority, "source_class": source_class, "valid_to": valid_to}.items() if value is not None}
    document_metadata = {key: value for key, value in {"authority": authority, "source_class": source_class}.items() if value is not None}
    chunk = SimpleNamespace(id=uuid.uuid4(), chunk_index=index, content=f"chunk {index}", chunk_metadata=chunk_metadata)
    document = SimpleNamespace(id=uuid.uuid4(), filename="doc.md", document_metadata=document_metadata)
    return chunk, document, 0.1


def ids(results) -> list:
    return [result.chunk_id for result in results]


def test_current_beats_superseded_even_with_a_higher_raw_score() -> None:
    service = RetrievalService(embeddings=object())  # type: ignore[arg-type]
    superseded = row(1, authority="superseded")
    current = row(2, authority="current")
    # Superseded appears in both lists (higher RRF), current in dense only.
    results = service._fuse([superseded, current], [superseded], top_k=2)
    assert ids(results) == [current[0].id, superseded[0].id]


def test_draft_sits_between_current_and_superseded() -> None:
    service = RetrievalService(embeddings=object())  # type: ignore[arg-type]
    superseded = row(1, authority="superseded")
    draft = row(2, authority="draft")
    current = row(3, authority="current")
    results = service._fuse([superseded, draft, current], [], top_k=3)
    assert ids(results) == [current[0].id, draft[0].id, superseded[0].id]


def test_history_question_prefers_superseded_evidence() -> None:
    service = RetrievalService(embeddings=object())  # type: ignore[arg-type]
    current = row(1, authority="current")
    superseded = row(2, authority="superseded")
    results = service._fuse([current, superseded], [], top_k=2, history=True)
    assert ids(results) == [superseded[0].id, current[0].id]


def test_history_year_boosts_the_superseded_document_valid_in_that_year() -> None:
    service = RetrievalService(embeddings=object())  # type: ignore[arg-type]
    older = row(1, authority="superseded", valid_to="2024-12-31")
    matching = row(2, authority="superseded", valid_to="2025-12-31")
    # Same list rank order would put `older` first; the year window lifts `matching`.
    results = service._fuse([older, matching], [], top_k=2, history=True, year=2025)
    assert ids(results) == [matching[0].id, older[0].id]


def test_community_source_is_down_weighted_against_official() -> None:
    service = RetrievalService(embeddings=object())  # type: ignore[arg-type]
    community = row(1, source_class="community")
    official = row(2, source_class="official")
    results = service._fuse([community, official], [community, official], top_k=2)
    assert ids(results) == [official[0].id, community[0].id]


def test_community_only_evidence_is_still_returned() -> None:
    service = RetrievalService(embeddings=object())  # type: ignore[arg-type]
    community = row(1, source_class="community")
    results = service._fuse([community], [], top_k=5)
    assert ids(results) == [community[0].id]


def test_unmarked_documents_keep_neutral_ordering() -> None:
    service = RetrievalService(embeddings=object())  # type: ignore[arg-type]
    left, right = row(1), row(2)
    results = service._fuse([left, right], [], top_k=2)
    assert ids(results) == [left[0].id, right[0].id]
