"""Shared Gemini (Vertex AI) client, embeddings, and the grounded-answer composer."""
import asyncio
import json
import logging
from functools import lru_cache

from ..core.config import get_settings

log = logging.getLogger("saathi.gemini")


@lru_cache
def client(location: str | None = None):
    """Vertex client. Default location (us-central1) serves Live + embeddings; the grounding
    composer passes settings.grounding_location because Flash text models may only be served
    from the `global` endpoint for this project."""
    from google import genai
    s = get_settings()
    if not s.gcp_project:
        raise RuntimeError("GCP_PROJECT is not set")
    return genai.Client(vertexai=True, project=s.gcp_project, location=location or s.gcp_location)


def embed(texts: list[str], task: str = "RETRIEVAL_DOCUMENT"):
    """Return a list of vectors, or None when Gemini is not configured (tests, offline)."""
    s = get_settings()
    if not s.gcp_project:
        return None
    from google.genai import types
    out = []
    for i in range(0, len(texts), 50):
        resp = client().models.embed_content(
            model=s.embedding_model,
            contents=texts[i:i + 50],
            config=types.EmbedContentConfig(
                task_type=task, output_dimensionality=768,
                # queries are latency-critical; index builds (RETRIEVAL_DOCUMENT batches) are not
                http_options=(types.HttpOptions(timeout=int(s.embed_timeout_s * 1000))
                              if task == "RETRIEVAL_QUERY" else None)),
        )
        out += [e.values for e in resp.embeddings]
    return out


GROUNDING_PROMPT = """You are the grounding checker for Saathi, a maintenance copilot in an Indian factory.
Answer the technician's question using ONLY the numbered sources below. Never add knowledge from
outside the sources. If the sources do not clearly answer the question, set "supported" to false.

Technician question: {question}
Machine (if known): {machine}
Reply language for "spoken_answer": {language}
Steps the technician has ALREADY done: {steps_done}

Sources:
{sources}

Rules:
- "steps": at most 4 short, concrete steps, in order, each tied to a source number.
- "spoken_answer": what Saathi should SAY, in the reply language, natural code-mixed speech is fine
  (e.g. Hinglish), max 60 words, mention the citation label of the main source naturally
  (e.g. "SOP-14 ke hisaab se"). Keep technical words, part numbers and values exactly as in the source.
- If any source contains a safety warning relevant to the steps, include it FIRST.
- "supported": true only if every step is directly stated in a source.
- Procedures are done in the source's step order (step 1, step 2, ...). The FIRST item in "steps" must be
  the lowest-numbered step that is NOT already done. Never skip an undone step and never repeat a done one.
"""

GROUNDING_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "supported": {"type": "BOOLEAN"},
        "safety_note": {"type": "STRING"},
        "steps": {
            "type": "ARRAY",
            "items": {"type": "OBJECT", "properties": {
                "text": {"type": "STRING"}, "source": {"type": "INTEGER"}},
                "required": ["text", "source"]},
        },
        "spoken_answer": {"type": "STRING"},
    },
    "required": ["supported", "steps", "spoken_answer"],
}


async def compose_grounded_answer(question: str, machine: str, language: str, hits,
                                  steps_done: list[str] | None = None) -> dict:
    """One structured Gemini call that writes the answer AND checks it is supported.

    Returns {"supported", "steps", "spoken_answer", "safety_note", "citations", "mode"}.
    On timeout/error returns mode="extractive": the raw top passages, which the Live model is
    instructed to summarise strictly (still grounded, just less polished).
    """
    s = get_settings()
    citations = [{"n": i + 1, "cite": h.chunk.cite, "title": h.chunk.title, "id": h.chunk.id}
                 for i, h in enumerate(hits)]
    if not hits:
        return {"supported": False, "steps": [], "spoken_answer": "", "citations": [], "mode": "no_sources"}

    sources = "\n\n".join(f"[{i + 1}] {h.chunk.cite} | {h.chunk.title}\n{h.chunk.text[:1200]}"
                          for i, h in enumerate(hits))
    extractive = {
        "supported": None, "mode": "extractive", "citations": citations,
        "passages": [{"cite": h.chunk.cite, "text": h.chunk.text[:600]} for h in hits[:3]],
        "steps": [], "spoken_answer": "",
    }
    if not s.gcp_project:
        return extractive
    from google.genai import types
    try:
        resp = await asyncio.wait_for(
            client(s.grounding_location).aio.models.generate_content(
                model=s.grounding_model,
                contents=GROUNDING_PROMPT.format(question=question, machine=machine or "unknown",
                                                 language=language, sources=sources,
                                                 steps_done="; ".join(steps_done or []) or "none"),
                config=types.GenerateContentConfig(
                    temperature=0.1,
                    response_mime_type="application/json",
                    response_schema=GROUNDING_SCHEMA,
                ),
            ),
            timeout=s.grounding_timeout_s,
        )
        data = json.loads(resp.text)
    except Exception as e:
        log.warning("grounding composer failed (%s); falling back to extractive", e)
        return extractive

    valid = {c["n"] for c in citations}
    steps = [st for st in data.get("steps", []) if st.get("source") in valid]
    used = sorted({st["source"] for st in steps})
    return {
        "supported": bool(data.get("supported")) and bool(steps),
        "steps": steps,
        "spoken_answer": data.get("spoken_answer", ""),
        "safety_note": data.get("safety_note", ""),
        "citations": [c for c in citations if c["n"] in used] or citations[:1],
        "mode": "composed",
    }
