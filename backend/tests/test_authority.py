import uuid
from pathlib import Path
from types import SimpleNamespace

from app.services import ingestion
from app.services.authority import (
    AUTHORITY_CURRENT,
    AUTHORITY_DRAFT,
    AUTHORITY_SUPERSEDED,
    AUTHORITY_UNKNOWN,
    SOURCE_COMMUNITY,
    SOURCE_INTERNAL,
    SOURCE_OFFICIAL,
    SOURCE_UNKNOWN,
    authority_label,
    covers_year,
    detect,
    is_history_query,
    query_year,
    source_weight,
    tier_rank,
)
from app.services.ingestion import IngestionService

SUPERSEDED_DOC = """---
doc_id: CF-04
company: Copperline Freight
title: 2025 Tariff (Archived)
status: superseded
effective_date: 2025-04-01
visibility: public
---
# Copperline Freight: 2025 Tariff (Archived)

Zone C: £0.70 per kg.
"""


def test_front_matter_superseded_sets_temporal_authority_and_validity() -> None:
    result = detect("CF-04_tariff.md", SUPERSEDED_DOC)
    assert (result.authority, result.authority_source, result.authority_confidence) == (AUTHORITY_SUPERSEDED, "front_matter", 1.0)
    assert result.valid_from == "2025-04-01"
    assert result.valid_to is None
    assert result.source_class == SOURCE_UNKNOWN
    assert result.chunk_metadata() == {"authority": AUTHORITY_SUPERSEDED, "source_class": SOURCE_UNKNOWN, "valid_to": None}


def test_unverified_public_front_matter_is_community_and_internal_is_internal() -> None:
    community = "---\nstatus: unverified\nvisibility: public\ntitle: Community Posts\n---\nbody"
    internal = "---\nstatus: unverified\nvisibility: internal\ntitle: Internal Notes\n---\nbody"
    assert detect("posts.md", community).source_class == SOURCE_COMMUNITY
    assert detect("posts.md", community).source_class_confidence == 0.95
    assert detect("notes.md", internal).source_class == SOURCE_INTERNAL


def test_current_front_matter_wins_over_prose_and_markers() -> None:
    content = "---\nstatus: current\neffective_date: 2026-10-01\n---\nThis replaces the 2025 archived tariff."
    result = detect("archived_copy.md", content)
    assert result.authority == AUTHORITY_CURRENT
    assert result.authority_source == "front_matter"


def test_title_markers_are_used_when_front_matter_is_missing_or_malformed() -> None:
    assert detect("CF-04_tariff_2025_archived.md", "plain text").authority == AUTHORITY_SUPERSEDED
    assert detect("pricing_archived.md", "plain text").authority_source == "title"
    assert detect("policy_draft.md", "plain text").authority == AUTHORITY_DRAFT
    assert detect("community_reviews.md", "plain text").source_class == SOURCE_COMMUNITY
    assert detect("internal_notes.md", "plain text").source_class == SOURCE_INTERNAL
    malformed = "---\nstatus: superseded\nno closing marker"
    assert detect("2025_tariff_archived.md", malformed).authority == AUTHORITY_SUPERSEDED


def test_unmarked_document_stays_neutral() -> None:
    result = detect("handbook.pdf", "Ordinary policy text.")
    assert (result.authority, result.source_class) == (AUTHORITY_UNKNOWN, SOURCE_UNKNOWN)
    assert tier_rank(result.to_metadata()) == 0
    assert source_weight(result.to_metadata()) == 1.0
    assert authority_label(result.to_metadata()) == ""


def test_prompt_label_lists_only_the_signals_that_exist() -> None:
    metadata = {"authority": AUTHORITY_SUPERSEDED, "source_class": SOURCE_COMMUNITY, "valid_to": "2025-12-31"}
    assert authority_label(metadata) == "superseded source=community valid_to=2025-12-31"


def test_history_intent_and_year_window() -> None:
    assert is_history_query("What did the archived tariff say?")
    assert is_history_query("What was the old brochure's warranty?")
    assert not is_history_query("What is the inverter warranty?")
    # Dated questions are not history questions; the year is kept only for the within-tier boost.
    assert not is_history_query("Quote me 10 users on Pro. (For a new subscription on 17 December 2026.)")
    assert not is_history_query("What will Pro cost if I sign up in March 2027?")
    assert query_year("What did the 2025 tariff say?") == 2025
    assert query_year("What is the inverter warranty?") is None
    assert covers_year({"valid_from": "2025-04-01", "valid_to": None}, 2025)
    assert not covers_year({"valid_from": "2025-04-01", "valid_to": "2025-12-31"}, 2026)
    assert not covers_year({"valid_from": "2026-10-01", "valid_to": None}, 2025)


def test_ingestion_persists_authority_metadata_and_fills_missing_effective_date(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "CF-04_tariff_2025_archived.md"
    source.write_text(SUPERSEDED_DOC, encoding="utf-8")
    added: list = []
    document = SimpleNamespace(
        id=uuid.uuid4(), workspace_id=uuid.uuid4(), filename=source.name, storage_path="stored",
        document_metadata={"mime_type": "text/markdown"}, effective_date=None,
    )
    run = SimpleNamespace(requested_by_id=uuid.uuid4(), status=None, phase=None, total_chunks=None, processed_chunks=None, error_type=None, error_message=None, completed_at=None)

    class Database:
        def commit(self): pass
        def execute(self, _statement): pass
        def add_all(self, rows): added.extend(rows)
        def refresh(self, _document): pass

    monkeypatch.setattr(ingestion, "require_workspace_access", lambda *_args, **_kwargs: None)
    service = IngestionService(
        SimpleNamespace(get_path=lambda _path: source),
        SimpleNamespace(embed_texts=lambda texts: [[1.0] for _ in texts]),
        SimpleNamespace(chunk_size=200, chunk_overlap=20),
    )

    service.process(Database(), document, run)

    assert document.document_metadata["authority"] == AUTHORITY_SUPERSEDED
    assert document.document_metadata["valid_from"] == "2025-04-01"
    assert document.effective_date.isoformat() == "2025-04-01"
    chunks = [row for row in added if getattr(row, "chunk_metadata", None)]
    assert chunks and all(chunk.chunk_metadata["authority"] == AUTHORITY_SUPERSEDED for chunk in chunks)


def test_ingestion_keeps_uploaded_effective_date_authoritative(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "notes.md"
    source.write_text("---\neffective_date: 2025-01-01\n---\nbody", encoding="utf-8")
    document = SimpleNamespace(id=uuid.uuid4(), workspace_id=uuid.uuid4(), filename=source.name, storage_path="stored", document_metadata={"mime_type": "text/markdown"}, effective_date="2026-06-01")
    run = SimpleNamespace(requested_by_id=uuid.uuid4(), status=None, phase=None, total_chunks=None, processed_chunks=None, error_type=None, error_message=None, completed_at=None)

    class Database:
        def commit(self): pass
        def execute(self, _statement): pass
        def add_all(self, _rows): pass
        def refresh(self, _document): pass

    monkeypatch.setattr(ingestion, "require_workspace_access", lambda *_args, **_kwargs: None)
    service = IngestionService(SimpleNamespace(get_path=lambda _path: source), SimpleNamespace(embed_texts=lambda texts: [[1.0] for _ in texts]), SimpleNamespace(chunk_size=200, chunk_overlap=20))
    service.process(Database(), document, run)

    assert document.effective_date == "2026-06-01"
    assert document.document_metadata["valid_from"] == "2025-01-01"
