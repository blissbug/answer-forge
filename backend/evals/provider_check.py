"""Fail fast when the configured Gemini key/model cannot make basic calls."""
from evals.retry import retry_call


def preflight_gemini(settings, *, embedding: bool = False, embedding_key: str | None = None) -> None:
    if not settings.generation_api_key:
        raise SystemExit("Gemini preflight failed: no generation or embedding API key is configured.")
    from google import genai
    from google.genai import types

    embedding_key = embedding_key or settings.generation_api_key
    client = genai.Client(api_key=settings.generation_api_key)
    embedding_client = client if embedding_key == settings.generation_api_key else genai.Client(api_key=embedding_key)
    try:
        retry_call(
            lambda: client.models.generate_content(model=settings.llm_model, contents="Reply with the single word ok."),
            label=f"preflight generate ({settings.llm_model})",
        )
        if embedding:
            retry_call(
                lambda: embedding_client.models.embed_content(
                    model=settings.embedding_model,
                    contents="health check",
                    config=types.EmbedContentConfig(output_dimensionality=settings.embedding_dimensions, task_type="RETRIEVAL_QUERY"),
                ),
                label=f"preflight embedding ({settings.embedding_model})",
            )
    except Exception as error:
        code = getattr(error, "code", None)
        message = getattr(error, "message", None) or str(error)
        raise SystemExit(f"Gemini preflight failed ({type(error).__name__}, code={code}): {message}") from None
    finally:
        if embedding_client is not client:
            embedding_client.close()
        client.close()
