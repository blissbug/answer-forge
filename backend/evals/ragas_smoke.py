"""Run one hand-written Ragas/Gemini plumbing check; not a benchmark."""
import json
import os
import sys

os.environ.setdefault("RAGAS_DO_NOT_TRACK", "true")

from google import genai
from ragas.llms import llm_factory
from ragas.metrics.collections import ContextPrecision, ContextRecall, Faithfulness

from app.config import get_settings
from evals.ragas_evaluate import score_case


def main():
    settings = get_settings()
    if not settings.generation_api_key:
        raise RuntimeError("Configure a Gemini generation key")
    llm = llm_factory(settings.llm_model, provider="google", client=genai.Client(api_key=settings.generation_api_key))
    metrics = {"faithfulness": Faithfulness(llm=llm), "context_precision": ContextPrecision(llm=llm), "context_recall": ContextRecall(llm=llm)}
    case = {"id": "manual-plumbing-check", "user_input": "Who owns request XVA-23113?", "response": "Priya Shah owns the request.", "reference": "Priya Shah owns removal request XVA-23113.", "retrieved_contexts": ["Removal request XVA-23113 is owned by reviewer Priya Shah."], "response_evidence_status": "STRONG"}
    result = score_case(case, metrics)
    print(json.dumps({"kind": "manual_plumbing_check_not_benchmark", "judge_model": settings.llm_model, **result}))
    if result["errors"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
