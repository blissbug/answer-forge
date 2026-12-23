"""Optional, fictional-data-only instrumentation for corpus evaluation."""
from app.services.retrieval import RetrievalService


class TracedRetrieval(RetrievalService):
    def __init__(self, *args, events, **kwargs):
        super().__init__(*args, **kwargs)
        self.events = events

    def search(self, db, workspace_id, query, top_k, **kwargs):
        self._trace_query = query
        results = super().search(db, workspace_id, query, top_k, **kwargs)
        self.events.append({
            "stage": "retrieval_selected",
            "query": query,
            "top_k": top_k,
            "passages": [result.model_dump(mode="json") for result in results],
        })
        return results

    def _fuse(self, dense_rows, lexical_rows, top_k, exact_rows=None, relaxed_rows=None, **kwargs):
        groups = {
            "dense": dense_rows,
            "lexical": lexical_rows,
            "identifier": exact_rows or [],
            "relaxed": relaxed_rows or [],
        }
        membership = {}
        for channel, rows in groups.items():
            for rank, (chunk, document, score) in enumerate(rows, 1):
                item = membership.setdefault(str(chunk.id), {
                    "chunk_id": str(chunk.id), "filename": document.filename,
                    "chunk_index": chunk.chunk_index, "channels": {},
                    "content": chunk.content,
                    "metadata": self._authority_metadata(chunk, document),
                })
                item["channels"][channel] = {"rank": rank, "score": float(score)}
        ranked = super()._fuse(
            dense_rows, lexical_rows, len(membership), exact_rows, relaxed_rows, **kwargs
        )
        self.events.append({
            "stage": "candidate_fusion",
            "query": self._trace_query,
            "ranking": [membership[str(item.chunk_id)] for item in ranked],
            "top_k": top_k,
        })
        return ranked[:top_k]


class TracedLLM:
    def __init__(self, llm, events):
        self.llm = llm
        self.events = events

    def generate_structured(self, prompt, response_model, timeout_seconds=None):
        event = {"stage": "model_call", "response_model": response_model.__name__, "prompt": prompt}
        self.events.append(event)
        try:
            response = self.llm.generate_structured(prompt, response_model, timeout_seconds=timeout_seconds)
            event["response"] = response.model_dump(mode="json")
            return response
        except Exception as error:
            event["error"] = type(error).__name__
            raise
