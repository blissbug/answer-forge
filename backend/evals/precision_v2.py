"""Versioned Ragas precision prompt for partially useful passages."""
from ragas.metrics.collections.context_precision.util import (
    ContextPrecisionInput,
    ContextPrecisionOutput,
    ContextPrecisionPrompt,
)


PRECISION_VERSION = "partial-support-v1"


class PartialSupportPrompt(ContextPrecisionPrompt):
    instruction = (
        "Given a question, reference answer and one context passage, decide whether "
        "the passage provides material evidence useful for any part of the question "
        "or reference answer. Give verdict 1 if it supports at least one relevant "
        "fact or aspect, even if other aspects are missing; give 0 if it supplies "
        "no relevant evidence. Keyword overlap alone is not enough. Do not require "
        "one passage to support the complete reference or optional historical "
        "details. Source metadata, when supplied, is provenance, not proof of "
        "correctness. Explain the specific evidence or its absence."
    )
    examples = [
        (
            ContextPrecisionInput(
                question="What is the annual price and refund window?",
                answer="$120 per year; refunds within 30 days.",
                context="Annual subscription: $120 per year.",
            ),
            ContextPrecisionOutput(
                reason="It supports the annual price, even though it does not state the refund window.",
                verdict=1,
            ),
        ),
        (
            ContextPrecisionInput(
                question="Is the site survey free?",
                answer="No, it costs 1500; it was free last year.",
                context="The site survey fee is 1500, credited against an order.",
            ),
            ContextPrecisionOutput(
                reason="It establishes the current fee; the historical offer is not needed for this evidence to be useful.",
                verdict=1,
            ),
        ),
        (
            ContextPrecisionInput(
                question="What is the annual price and refund window?",
                answer="$120 per year; refunds within 30 days.",
                context="Customer support is available on weekdays.",
            ),
            ContextPrecisionOutput(
                reason="It provides neither pricing nor refund evidence.",
                verdict=0,
            ),
        ),
    ]


def partial_precision(llm):
    """Use Ragas's own scoring implementation with a different prompt."""
    from ragas.metrics.collections import ContextPrecision

    metric = ContextPrecision(llm=llm)
    metric.prompt = PartialSupportPrompt()
    return metric


def judge_contexts(case, view):
    if view == "raw":
        return case["retrieved_contexts"]
    if view != "authority":
        raise ValueError("Unknown context view")
    metadata = case.get("retrieved_context_metadata")
    if metadata is None:
        raise ValueError("Authority-annotated view requires recorded metadata")
    if len(metadata) != len(case["retrieved_contexts"]) or not all(isinstance(m, dict) for m in metadata):
        raise ValueError("Misaligned context metadata")
    fields = ("filename", "authority", "source_class", "valid_from", "valid_to")
    annotated = []
    for text, entry in zip(case["retrieved_contexts"], metadata, strict=True):
        label = ", ".join(f"{key}={entry.get(key) or 'unknown'}" for key in fields)
        annotated.append(f"[Source metadata: {label}]\n{text}")
    return annotated
