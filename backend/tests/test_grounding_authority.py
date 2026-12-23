import uuid

from app.models import EvidenceStatus
from app.schemas import SearchResult
from app.services.grounding import annotated_passages, answerable_passages, conflict_candidates, report_conflict, verified_citations
from app.services.knowledge_ask import KnowledgeAskService, MISSING_ANSWER
from app.services.llm import DraftAnswer, EvidenceAssessment, VerificationResult


def passage(content: str, *, authority: str | None = None, source_class: str | None = None) -> SearchResult:
    metadata = {"page_number": 1}
    if authority:
        metadata["authority"] = authority
    if source_class:
        metadata["source_class"] = source_class
    return SearchResult(chunk_id=uuid.uuid4(), document_id=uuid.uuid4(), filename="doc.md", content=content, metadata=metadata, similarity_score=0.9)


class RecordingLLM:
    def __init__(self, values):
        self.values = list(values)
        self.prompts: list[str] = []

    def generate_structured(self, prompt, _model):
        self.prompts.append(prompt)
        return self.values.pop(0)


def test_annotated_passages_label_only_special_sources() -> None:
    labelled = passage("Archived terms.", authority="superseded", source_class="community")
    plain = passage("Current terms.", authority="current")
    assert annotated_passages([labelled, plain]) == [
        (str(labelled.chunk_id), "superseded source=community", "Archived terms."),
        (str(plain.chunk_id), "current", "Current terms."),
    ]


def test_answerable_passages_drops_superseded_unless_history_is_allowed() -> None:
    archived = passage("Old rate.", authority="superseded")
    current = passage("New rate.", authority="current")
    assert answerable_passages([archived, current]) == [current]
    assert answerable_passages([archived, current], allow_superseded=True) == [archived, current]


def test_conflict_candidates_prefer_higher_tier_and_authoritative_sources() -> None:
    archived = passage("7 years.", authority="superseded")
    community = passage("7 years.", source_class="community")
    official = passage("5 years.", source_class="official")
    assert conflict_candidates([archived, community, official]) == [official]
    assert conflict_candidates([archived, official]) == [official]
    assert conflict_candidates([community, community]) == [community, community]


def test_community_claim_cannot_create_a_conflict_with_an_authoritative_source() -> None:
    from app.services.llm import ConflictReport

    official = passage("Starter has no uptime SLA.", source_class="official")
    community = passage("Starter has a 99.99% uptime guarantee, I read it somewhere.", source_class="community")
    llm = RecordingLLM([ConflictReport(claims=[])])
    assert report_conflict("Does Starter have an SLA?", [official, community], llm) is None
    assert "no uptime SLA" in llm.prompts[0]
    assert "99.99%" not in llm.prompts[0]


def test_superseded_value_cannot_create_a_conflict_with_a_current_document() -> None:
    from app.services.llm import ConflictReport

    archived = passage("Inverter warranty: 7 years.", authority="superseded")
    current = passage("Inverter: 5 years.", authority="current")
    llm = RecordingLLM([ConflictReport(claims=[])])
    assert report_conflict("What is the inverter warranty?", [archived, current], llm) is None
    assert "5 years" in llm.prompts[0]
    assert "7 years" not in llm.prompts[0]


class ScriptedLLM:
    def __init__(self, values):
        self.values = iter(values)

    def generate_structured(self, _prompt, _model):
        return next(self.values)


class Retrieval:
    def __init__(self, results):
        self.results = results

    def search(self, *_args, **_kwargs):
        return self.results


def test_knowledge_ask_abstains_when_only_superseded_evidence_is_retrieved() -> None:
    archived = passage("Zone C rate was £0.70.", authority="superseded")
    llm = ScriptedLLM([])
    response = KnowledgeAskService(Retrieval([archived]), llm, max_rounds=1).ask(None, uuid.uuid4(), "What is the Zone C rate?")
    assert response.answer == MISSING_ANSWER
    assert response.evidence_status == EvidenceStatus.MISSING
    assert response.citations == []


def test_knowledge_ask_resolves_community_disagreement_to_the_official_source() -> None:
    from app.services.llm import ConflictReport

    official = passage("Starter has no uptime SLA.", authority="current", source_class="official")
    community = passage("Starter has a 99.99% uptime guarantee.", authority="unknown", source_class="community")
    llm = RecordingLLM([
        EvidenceAssessment(status=EvidenceStatus.CONFLICTING, sufficient=False, conflicting_claims=["99.99% vs none"]),
        ConflictReport(claims=[]),
        DraftAnswer(answer="No. Starter has no uptime SLA.", evidence_status=EvidenceStatus.STRONG, citation_chunk_ids=[str(official.chunk_id)]),
        VerificationResult(supported=True, answers_question=True, evidence_status=EvidenceStatus.STRONG, usable_citation_ids=[str(official.chunk_id)]),
    ])
    response = KnowledgeAskService(Retrieval([official, community]), llm, max_rounds=1).ask(None, uuid.uuid4(), "Does Starter have an uptime guarantee?")
    assert response.evidence_status == EvidenceStatus.STRONG
    assert [citation.document_id for citation in response.citations] == [official.document_id]
    assert "99.99%" not in llm.prompts[1]


def test_knowledge_ask_keeps_a_conflict_between_top_tier_sources_despite_a_demoted_source() -> None:
    from app.services.llm import ConflictClaim, ConflictReport, ConflictVerification

    quote_a = "Workmanship warranty: 10 years."
    quote_b = "Workmanship: 5 years."
    first = passage(quote_a, authority="current", source_class="official")
    second = passage(quote_b, authority="current", source_class="official")
    community = passage("Workmanship warranty is lifetime, the salesman told me.", source_class="community")
    llm = RecordingLLM([
        EvidenceAssessment(status=EvidenceStatus.CONFLICTING, sufficient=False),
        ConflictReport(claims=[ConflictClaim(quote=quote_a, citation_chunk_id=str(first.chunk_id)), ConflictClaim(quote=quote_b, citation_chunk_id=str(second.chunk_id))]),
        ConflictVerification(supported=True, contradictory=True),
    ])
    response = KnowledgeAskService(Retrieval([first, second, community]), llm, max_rounds=1).ask(None, uuid.uuid4(), "Is the workmanship warranty lifetime?")
    assert response.evidence_status == EvidenceStatus.CONFLICTING
    assert "10 years" in response.answer and "5 years" in response.answer
    assert {citation.document_id for citation in response.citations} == {first.document_id, second.document_id}
    assert "salesman" not in llm.prompts[1]


def test_history_question_may_answer_from_a_superseded_document() -> None:
    archived = passage("2025 tariff: Zone C £0.70.", authority="superseded")
    llm = ScriptedLLM([
        EvidenceAssessment(status=EvidenceStatus.STRONG, sufficient=True),
        DraftAnswer(answer="The 2025 tariff charged £0.70 for Zone C.", evidence_status=EvidenceStatus.STRONG, citation_chunk_ids=[str(archived.chunk_id)]),
        VerificationResult(supported=True, answers_question=True, evidence_status=EvidenceStatus.STRONG, usable_citation_ids=[str(archived.chunk_id)]),
    ])
    response = KnowledgeAskService(Retrieval([archived]), llm, max_rounds=1).ask(None, uuid.uuid4(), "What did the archived 2025 tariff say for Zone C?")
    assert response.evidence_status == EvidenceStatus.STRONG
    assert [citation.document_id for citation in response.citations] == [archived.document_id]


def test_verified_citations_rejects_superseded_citation_without_history_intent() -> None:
    archived = passage("Old rate.", authority="superseded")
    verification = VerificationResult(supported=True, answers_question=True, evidence_status=EvidenceStatus.STRONG, usable_citation_ids=[str(archived.chunk_id)])
    assert verified_citations("Old rate.", [archived], verification) == []
    assert verified_citations("Old rate.", [archived], verification, allow_superseded=True) == [archived]
