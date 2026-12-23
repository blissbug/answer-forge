"""Prepare recorded contexts for evaluation without requiring Ragas."""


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
