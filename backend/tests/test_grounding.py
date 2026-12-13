import uuid
from types import SimpleNamespace

import pytest

from app.models import AgentRunStatus, EvidenceStatus
from app.schemas import SearchResult
from app.services.agent import AgentOrchestrator
from app.services.grounding import MISSING_ANSWER, report_conflict, select_citations, verified_citations
from app.services.llm import ConflictClaim, ConflictReport, ConflictVerification, DraftAnswer, VerificationResult


def make_passage() -> SearchResult:
    return SearchResult(
        chunk_id=uuid.uuid4(), document_id=uuid.uuid4(), filename="security.md",
        content="Encryption is enabled.", metadata={}, similarity_score=0.9,
    )


def test_unknown_id_invalidates_citation_set():
    passage = make_passage()
    assert select_citations([passage], [str(passage.chunk_id), str(uuid.uuid4())]) == []


def test_conflict_is_rejected_when_verifier_does_not_find_contradiction():
    first, second = make_passage(), make_passage()
    first.content, second.content = "Logs are retained for 90 days.", "Backups are retained for 180 days."
    class LLM:
        def generate_structured(self, _prompt, model):
            if model is ConflictReport:
                return ConflictReport(claims=[ConflictClaim(quote=first.content, citation_chunk_id=str(first.chunk_id)), ConflictClaim(quote=second.content, citation_chunk_id=str(second.chunk_id))])
            return ConflictVerification(supported=True, contradictory=False)
    assert report_conflict("How long are logs retained?", [first, second], LLM()) is None


def test_agent_persists_conflict_for_review(monkeypatch):
    first, second = make_passage(), make_passage()
    run = SimpleNamespace(id=uuid.uuid4(), question_id=uuid.uuid4(), status=AgentRunStatus.QUEUED)
    question = SimpleNamespace(id=run.question_id, question_text="How long?", questionnaire=SimpleNamespace(workspace_id=uuid.uuid4()))
    class Database:
        def get(self, model, _id): return run if model.__name__ == "AgentRun" else question
        def execute(self, _statement): return SimpleNamespace(rowcount=1)
        def commit(self): pass
        def refresh(self, _value): pass
    orchestrator = AgentOrchestrator(None, object(), max_rounds=1, top_k=5)
    monkeypatch.setattr(orchestrator, "research", lambda *_: ([first, second], False, [{"conflicting": True}]))
    monkeypatch.setattr("app.services.agent.report_conflict", lambda *_: ("Conflicting statements", [first, second]))
    monkeypatch.setattr(orchestrator, "_persist", lambda _db, _run, _question, answer, evidence, passages, *_: (answer, evidence, passages))
    assert orchestrator.process_run(Database(), run.id, uuid.uuid4()) == ("Conflicting statements", EvidenceStatus.CONFLICTING, [first, second])


def test_supported_but_incomplete_answer_is_not_accepted():
    passage = make_passage()
    verification = VerificationResult(supported=True, answers_question=False, evidence_status=EvidenceStatus.STRONG, usable_citation_ids=[str(passage.chunk_id)], missing_information=["role and team"])
    assert verified_citations("The contact is 506.", [passage], verification) == []


@pytest.mark.parametrize("extra", [
    {"unsupported_claims": ["unverified statement"]},
    {"conflicts": ["inconsistent sources"]},
])
def test_verifier_cannot_mark_inconsistent_result_as_supported(extra):
    passage = make_passage()
    verification = VerificationResult(
        supported=True, answers_question=True, evidence_status=EvidenceStatus.STRONG,
        usable_citation_ids=[str(passage.chunk_id)], **extra,
    )
    assert verified_citations("An answer", [passage], verification) == []


@pytest.mark.parametrize("valid", [True, False])
def test_agent_persists_only_verified_citations(monkeypatch, valid):
    passage = make_passage()
    run = SimpleNamespace(id=uuid.uuid4(), question_id=uuid.uuid4(), status=AgentRunStatus.QUEUED)
    question = SimpleNamespace(id=run.question_id, question_text="Is data encrypted?", questionnaire=SimpleNamespace(workspace_id=uuid.uuid4()))

    class Database:
        def get(self, model, _identifier):
            return run if model.__name__ == "AgentRun" else question

        def execute(self, _statement):
            return SimpleNamespace(rowcount=1)

        def commit(self):
            pass

        def refresh(self, _value):
            pass

    class LLM:
        def generate_structured(self, _prompt, model):
            if model is DraftAnswer:
                return DraftAnswer(answer="Encryption is enabled.", evidence_status=EvidenceStatus.STRONG, citation_chunk_ids=[str(passage.chunk_id)])
            return VerificationResult(supported=True, answers_question=True, evidence_status=EvidenceStatus.STRONG, usable_citation_ids=[str(passage.chunk_id) if valid else str(uuid.uuid4())])

    orchestrator = AgentOrchestrator(None, LLM(), max_rounds=1, top_k=5)
    monkeypatch.setattr(orchestrator, "research", lambda *_args: ([passage], True, []))
    monkeypatch.setattr(orchestrator, "_set_phase", lambda *_args: None)
    monkeypatch.setattr(orchestrator, "_persist", lambda _db, _run, _question, answer, evidence, passages, *_args: (answer, evidence, passages))

    answer, evidence, citations = orchestrator.process_run(Database(), run.id, uuid.uuid4())

    assert answer == ("Encryption is enabled." if valid else MISSING_ANSWER)
    assert evidence == (EvidenceStatus.STRONG if valid else EvidenceStatus.MISSING)
    assert citations == ([passage] if valid else [])
