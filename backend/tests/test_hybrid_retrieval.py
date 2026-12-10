import uuid
from types import SimpleNamespace

from app.schemas import RetrievalFilters
from app.services.embeddings import EmbeddingError
from app.services.retrieval import RetrievalService


def row(index: int, distance: float = 0.1):
    chunk = SimpleNamespace(id=uuid.uuid4(), chunk_index=index, content=f"chunk {index}", chunk_metadata={})
    document = SimpleNamespace(id=uuid.uuid4(), filename="policy.md")
    return chunk, document, distance


def test_rrf_promotes_a_chunk_found_by_dense_and_lexical_search() -> None:
    dense_only = row(1)
    shared = row(2)
    lexical_only = row(3)
    service = RetrievalService(embeddings=object())  # type: ignore[arg-type]

    results = service._fuse([dense_only, shared], [shared, lexical_only], top_k=3)

    assert [result.chunk_id for result in results] == [shared[0].id, dense_only[0].id, lexical_only[0].id]


def test_rrf_promotes_a_chunk_found_by_exact_identifier():
    distractor, target = row(1), row(2)
    service = RetrievalService(embeddings=object())  # type: ignore[arg-type]
    results = service._fuse([distractor, target], [], top_k=1, exact_rows=[target])
    assert [result.chunk_id for result in results] == [target[0].id]


def test_search_passes_complete_identifiers_to_lookup():
    class Embeddings:
        def embed_query(self, _query):
            return [1.0]

    class Database:
        def execute(self, _statement):
            return SimpleNamespace(all=lambda: [])

    service = RetrievalService(Embeddings())  # type: ignore[arg-type]
    identifiers = []
    service._dense_statement = lambda *_args: None  # type: ignore[method-assign]
    service._lexical_statement = lambda *_args: None  # type: ignore[method-assign]
    service._identifier_statement = lambda ids, *_args: identifiers.extend(ids)  # type: ignore[method-assign]
    service.search(Database(), uuid.uuid4(), 'Find XVA-23113 and record 506.', 5)  # type: ignore[arg-type]
    assert identifiers == ['XVA-23113', '506']


def test_keyword_query_keeps_workspace_and_document_filters_and_binds_input():
    service = RetrievalService(embeddings=object())  # type: ignore[arg-type]
    workspace_id, document_id = uuid.uuid4(), uuid.uuid4()
    query = "takedown XVA-23113'"
    statement = service._lexical_statement(query, workspace_id, document_id, None, 5)
    compiled = statement.compile()

    assert "websearch_to_tsquery" in str(compiled)
    assert query not in str(compiled)
    assert query in compiled.params.values()
    assert workspace_id in compiled.params.values()
    assert document_id in compiled.params.values()


def test_search_falls_back_to_lexical_results_when_embeddings_are_unavailable() -> None:
    lexical = row(1)

    class UnavailableEmbeddings:
        def embed_query(self, _query: str) -> list[float]:
            raise EmbeddingError("quota exhausted")

    class Result:
        def all(self):
            return [lexical]

    class Database:
        def execute(self, _statement):
            return Result()

    service = RetrievalService(UnavailableEmbeddings())  # type: ignore[arg-type]
    service._lexical_statement = lambda *_args: object()  # type: ignore[method-assign]

    results = service.search(Database(), uuid.uuid4(), "pricing", 5)  # type: ignore[arg-type]

    assert [result.chunk_id for result in results] == [lexical[0].id]


def test_metadata_filter_rejects_reversed_dates() -> None:
    try:
        RetrievalFilters(effective_from="2026-02-01", effective_to="2026-01-01")
    except ValueError as error:
        assert "effective_from" in str(error)
    else:
        raise AssertionError("reversed metadata dates must fail validation")
