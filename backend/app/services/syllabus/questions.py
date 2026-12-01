"""Evidence-first question batches from syllabus-mapped notes."""

import json
import logging
import re
from collections import Counter
from hashlib import sha256
from threading import RLock
from typing import Any

from app.services.rag.providers import (
    ProviderError,
    ProviderUnavailableError,
    RateLimitError,
)

logger = logging.getLogger(__name__)
_cache: dict[str, dict] = {}
_cache_lock = RLock()


def _sentences(text: str) -> list[str]:
    return [
        part.strip()
        for part in re.split(r"(?<=[.!?])\s+", text)
        if len(part.strip()) >= 35
    ]


def _difficulty(kind: str) -> str:
    if kind == "short":
        return "easy"
    if kind == "long":
        return "medium"
    return "hard"


def important_questions(
    topic: Any,
    mapped_chunks: list[tuple[Any, Any]],
    *,
    suggest_likely: bool = False,
    provider: Any | None = None,
) -> dict:
    """Return a single deterministic batch; every note item carries a verbatim quote."""
    del suggest_likely
    chunks = [
        (mapping, chunk) for mapping, chunk in mapped_chunks if chunk.text.strip()
    ]
    if not chunks:
        return {
            "topic_id": topic.id,
            "topic": topic.title,
            "status": "no_notes",
            "message": "No notes for this topic: upload notes covering it",
            "items": [],
        }
    terms = re.findall(r"[A-Za-z][A-Za-z0-9-]{3,}", topic.title.casefold())
    ranked: list[tuple[float, int, str, Any, Any]] = []
    counts: Counter[str] = Counter()
    for _mapping, chunk in chunks:
        for term in re.findall(r"[A-Za-z][A-Za-z0-9-]{3,}", chunk.text.casefold()):
            counts[term] += 1
    for mapping, chunk in chunks:
        for sentence in _sentences(chunk.text):
            tokens = set(re.findall(r"[A-Za-z][A-Za-z0-9-]{3,}", sentence.casefold()))
            heading = bool(
                chunk.section
                and any(word in chunk.section.casefold() for word in terms)
            )
            overlap = sum(word in tokens for word in terms)
            repetition = sum(counts[word] for word in tokens)
            ranked.append(
                (
                    overlap * 3 + int(heading) * 2 + repetition / max(len(tokens), 1),
                    chunk.id,
                    sentence,
                    mapping,
                    chunk,
                )
            )
    ranked.sort(key=lambda row: (-row[0], row[1], row[2]))
    if not ranked:
        return {
            "topic_id": topic.id,
            "topic": topic.title,
            "status": "no_notes",
            "message": "No notes for this topic: upload notes covering it",
            "items": [],
        }
    version = sha256(
        "|".join(
            f"{c.id}:{mapping.page_start}:{mapping.page_end}:{c.text}"
            for mapping, c in chunks
        ).encode()
    ).hexdigest()[:16]
    key = f"{topic.id}:{version}"
    with _cache_lock:
        cached = _cache.get(key)
        if cached:
            return {**cached, "cached": True}
    if provider is not None:
        generated = _provider_questions(topic, chunks, provider)
        if generated is not None:
            generated["batch_key"] = version
            with _cache_lock:
                _cache[key] = generated
            return generated
    # Repeat supported evidence when fewer than six passages are available.
    chosen = [ranked[index % len(ranked)] for index in range(6)]
    kinds = ["short"] * 3 + ["long"] * 2 + ["application"]
    labels = {
        "short": "What key point do the notes make about",
        "long": "Explain in detail what the notes state about",
        "application": "How would you apply the notes' explanation of",
    }
    items = []
    for index, (kind, row) in enumerate(zip(kinds, chosen, strict=True)):
        score, _chunk_id, quote, mapping, chunk = row
        page = mapping.page_start or chunk.page_start or chunk.page
        terms_in_quote = [w for w in terms if w in quote.casefold()]
        focus = " and ".join(terms_in_quote[:2]) or topic.title
        items.append(
            {
                "type": kind,
                "question": f"{labels[kind]} {focus}?",
                "model_answer_outline": [quote],
                "evidence_quote": quote,
                "label": f"From your notes (p.{page})",
                "page": page,
                "difficulty": _difficulty(kind),
                "importance_rank": index + 1,
                "importance_score": round(score, 3),
            }
        )
    with _cache_lock:
        result = {
            "topic_id": topic.id,
            "topic": topic.title,
            "status": "grounded",
            "batch_key": version,
            "generation": "local extractive",
            "cached": False,
            "items": items,
        }
        _cache[key] = result
    return result


def _provider_questions(
    topic: Any, chunks: list[tuple[Any, Any]], provider: Any
) -> dict | None:
    source = "\n\n".join(
        f"[page {mapping.page_start or chunk.page_start or chunk.page}] "
        f"{chunk.text[:3000]}"
        for mapping, chunk in chunks[:8]
    )
    prompt = (
        "Create exactly 6 study questions using only these notes. Return JSON with an "
        "items array. In order use types short, short, short, long, long, application. "
        "Each item has type, question, evidence_quote, page. evidence_quote must be an "
        "exact full sentence copied from notes; page must be its source page. Do not "
        "invent facts. Do not include an answer; the app builds a source-grounded "
        "answer outline from the exact evidence sentence.\n"
        f"Topic: {topic.title}\nNotes:\n{source}"
    )
    try:
        response = provider.generate(prompt)
        if isinstance(response, dict):
            payload = response
        else:
            raw = str(response).strip()
            raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.I)
            payload = json.loads(raw)
        values = payload.get("items") if isinstance(payload, dict) else None
        if not isinstance(values, list):
            return None
        expected = ["short", "short", "short", "long", "long", "application"]
        if len(values) != len(expected):
            return None
        items = []
        for kind, value in zip(expected, values, strict=True):
            if not isinstance(value, dict) or value.get("type") != kind:
                return None
            question = re.sub(r"\s+", " ", str(value.get("question", ""))).strip()
            quote = re.sub(r"\s+", " ", str(value.get("evidence_quote", ""))).strip()
            if not question or len(question) > 400 or not quote or "<" in question:
                return None
            match = next(
                (
                    (mapping, chunk)
                    for mapping, chunk in chunks
                    if quote.casefold()
                    in {
                        re.sub(r"\s+", " ", sentence).casefold()
                        for sentence in _sentences(chunk.text)
                    }
                ),
                None,
            )
            if match is None:
                return None
            mapping, chunk = match
            page = mapping.page_start or chunk.page_start or chunk.page
            if not isinstance(value.get("page"), int) or value["page"] != page:
                return None
            items.append(
                {
                    "type": kind,
                    "question": question,
                    "model_answer_outline": [quote],
                    "evidence_quote": quote,
                    "label": f"From your notes (p.{page})",
                    "page": page,
                    "difficulty": _difficulty(kind),
                    "importance_rank": len(items) + 1,
                    "importance_score": 0,
                }
            )
        if len(items) != 6:
            return None
        result = {
            "topic_id": topic.id,
            "topic": topic.title,
            "status": "grounded",
            "generation": getattr(provider, "last_provider", None)
            or getattr(provider, "name", "FEATURE_SYLLABUS"),
            "cached": False,
            "items": items,
        }
        return result if len(items) == 6 else None
    except (
        ProviderError,
        ProviderUnavailableError,
        RateLimitError,
        OSError,
        RuntimeError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
    ):
        logger.exception("FEATURE_SYLLABUS question generation failed")
        return None
