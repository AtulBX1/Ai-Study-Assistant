"""Grounded, word-bounded study sheets for uploaded documents."""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Callable, Sequence
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Document, DocumentPage
from app.nlp.preprocessing import strip_number_masks
from app.services.study.summaries import (
    DocumentSection,
    extract_sections,
    normalize_whitespace,
    split_sentences,
)

WORD_BUDGETS = {"short": 350, "standard": 600, "detailed": 900}
_PLACEHOLDER = re.compile(r"<[^>]*>")
_MARKDOWN = re.compile(r"[*_`#]")
_TABLE_RULE = re.compile(r"^\s*\|?[\s:|-]+\|?\s*$")


def _usable_text(value: Any) -> str:
    text = normalize_whitespace(strip_number_masks(str(value or "")))
    if not text or _PLACEHOLDER.search(text) or _TABLE_RULE.fullmatch(text):
        return ""
    if text.count("|") >= 2:
        return ""
    return text


def validate_items(
    items: list[dict[str, Any]], section: DocumentSection
) -> list[dict[str, Any]]:
    """Keep only items with exact source evidence and derive their page."""
    valid = []
    for item in items:
        if not isinstance(item, dict):
            continue
        evidence = _usable_text(item.get("evidence_sentence")).casefold()
        text = _usable_text(item.get("text"))
        if not evidence or not text:
            continue
        page = next(
            (
                number
                for number, source in section.pages
                if evidence in normalize_whitespace(source).casefold()
            ),
            None,
        )
        if page is not None:
            valid.append(
                {
                    **item,
                    "text": text,
                    "evidence_sentence": evidence_text(item),
                    "page": page,
                }
            )
    return valid


def evidence_text(item: dict[str, Any]) -> str:
    return normalize_whitespace(
        strip_number_masks(str(item.get("evidence_sentence", "")))
    )


def _shorten(text: str, limit: int = 20) -> str:
    words = text.split()
    if len(words) <= limit:
        return text
    return " ".join(words[:limit]).rstrip(" ,;:") + "…"


def _source_items(section: DocumentSection, limit: int = 5) -> list[dict[str, Any]]:
    candidates = []
    for page, page_text in section.pages:
        for sentence in split_sentences(page_text):
            sentence = _usable_text(sentence)
            if len(sentence.split()) < 7:
                continue
            candidates.append(
                {
                    "kind": "important_point",
                    "text": _shorten(sentence),
                    "evidence_sentence": sentence,
                    "page": page,
                }
            )
    frequencies = Counter(
        word.casefold()
        for sentence in (item["evidence_sentence"] for item in candidates)
        for word in re.findall(r"[A-Za-z][A-Za-z0-9-]+", sentence)
        if len(word) > 3
    )
    candidates.sort(
        key=lambda item: (
            sum(
                frequencies[word.casefold()]
                for word in re.findall(r"[A-Za-z][A-Za-z0-9-]+", item["text"])
                if len(word) > 3
            ),
            len(item["text"].split()),
        ),
        reverse=True,
    )
    return _unique_items(candidates)[:limit]


def _unique_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    unique = []
    for item in items:
        key = normalize_whitespace(item.get("text", "")).casefold()
        if key and key not in seen:
            seen.add(key)
            unique.append(item)
    return unique


def _fill_items(
    items: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
    minimum: int,
    maximum: int,
) -> tuple[list[dict[str, Any]], bool]:
    result = []
    seen: set[str] = set()
    for item in items + candidates:
        evidence = normalize_whitespace(item.get("evidence_sentence", "")).casefold()
        key = evidence or normalize_whitespace(item.get("text", "")).casefold()
        if key and key not in seen:
            seen.add(key)
            result.append(item)
        if len(result) == maximum:
            break
    return result, len(items) < minimum and len(result) > len(items)


def _words(text: str) -> int:
    return len(_MARKDOWN.sub("", text).split())


def _payload_words(payload: dict[str, Any]) -> int:
    texts = list(payload.get("crux", [])) + list(payload.get("must_know", []))
    for section in payload.get("sections", []):
        texts.extend(section.get("items", []))
    texts.extend(payload.get("formulas", []))
    texts.extend(payload.get("exam_tips", []))
    count = sum(_words(item.get("text", "")) for item in texts)
    count += sum(
        _words(item.get("question", "")) + _words(item.get("answer", ""))
        for item in payload.get("self_check", [])
    )
    count += 2 * (len(texts) + len(payload.get("self_check", [])))
    count += len(payload.get("self_check", []))
    count += 2 * len(payload.get("sections", []))
    count += sum(
        _words(section.get("title", "")) for section in payload.get("sections", [])
    )
    heading_words = sum(
        _words(heading)
        for heading in (
            "The crux",
            "Must-know points",
            "Formulas and algorithms",
            "Common mistakes and exam tips",
            "Self-check",
            "Study sheet",
        )
    )
    return count + heading_words


def _fit_budget(payload: dict[str, Any], budget: int) -> None:
    """Trim lower-ranked material until the visible study sheet fits."""
    payload["must_know"] = payload["must_know"][:15]
    payload["crux"] = payload["crux"][:5]
    payload["exam_tips"] = payload["exam_tips"][:5]
    payload["formulas"] = payload["formulas"][:8]
    payload["sections"] = payload["sections"][:6]
    for item in payload["must_know"]:
        item["text"] = _shorten(item["text"], 22)
    for collection in (payload["crux"], payload["exam_tips"], payload["formulas"]):
        for item in collection:
            item["text"] = _shorten(item["text"], 20)
    for section in payload["sections"]:
        section["title"] = _shorten(section["title"], 8)
        section["items"] = section["items"][:5]
        for item in section["items"]:
            item["text"] = _shorten(item["text"], 20)
    for item in payload["self_check"]:
        item["question"] = _shorten(item["question"], 10)
        item["answer"] = _shorten(item["answer"], 12)
    while _payload_words(payload) > budget:
        removable = next(
            (
                section
                for section in reversed(payload["sections"])
                if len(section["items"]) > 3
            ),
            None,
        )
        if removable:
            removable["items"].pop()
            continue
        if len(payload["sections"]) > 1:
            payload["sections"].pop()
            continue
        if len(payload["must_know"]) > 10:
            payload["must_know"].pop()
            continue
        if payload["formulas"]:
            payload["formulas"].pop()
            continue
        if len(payload["exam_tips"]) > 3:
            payload["exam_tips"].pop()
            continue
        texts = (
            payload["must_know"]
            + payload["crux"]
            + payload["exam_tips"]
            + payload["formulas"]
            + [item for section in payload["sections"] for item in section["items"]]
        )
        longest = max(texts, key=lambda item: _words(item["text"]), default=None)
        if longest and _words(longest["text"]) > 5:
            longest["text"] = _shorten(
                longest["text"], max(5, _words(longest["text"]) - 3)
            )
            continue
        break
    payload["word_count"] = _payload_words(payload)


def _extractive_payload(sections: list[DocumentSection]) -> dict[str, Any]:
    grouped = []
    for section in sections:
        items = _source_items(section)
        if items:
            grouped.append(
                {
                    "title": section.title,
                    "page_start": section.page_start,
                    "page_end": section.page_end,
                    "items": items,
                }
            )
    all_items = _unique_items(
        [item for section in grouped for item in section["items"]]
    )
    crux = all_items[:5]
    must_know = []
    for item in all_items:
        short = _shorten(item["text"], 18)
        first_term = next(iter(re.findall(r"[A-Za-z][A-Za-z0-9-]*", short)), "")
        if first_term:
            short = short.replace(first_term, f"**{first_term}**", 1)
        must_know.append({**item, "text": short})
    formulas = [
        item
        for item in all_items
        if re.search(
            r"(?:=|→|←|∑|\\frac|algorithm|steps?\b)", item["evidence_sentence"], re.I
        )
    ][:8]
    tips = [
        item
        for item in all_items
        if re.search(
            r"\b(?:avoid|except|however|must|important|not|never)\b",
            item["evidence_sentence"],
            re.I,
        )
    ][:5]
    self_check = []
    for index in range(5):
        item = all_items[index % len(all_items)] if all_items else None
        if item:
            self_check.append(
                {
                    "question": f"What key idea is stated in point {index + 1}?",
                    "answer": _shorten(item["text"], 16),
                    "evidence_sentence": item["evidence_sentence"],
                    "page": item["page"],
                }
            )
    return {
        "crux": crux,
        "must_know": must_know,
        "sections": grouped,
        "formulas": formulas,
        "exam_tips": tips or all_items[:3],
        "self_check": self_check,
    }


def _llm_batch(
    provider: Any, sections: list[DocumentSection], length: str
) -> dict[str, Any]:
    source = "\n\n".join(
        (
            f"SECTION {index + 1}: {section.title} "
            f"(pages {section.page_start}-{section.page_end})\n"
        )
        + "\n".join(f"[p.{page}] {text[:4000]}" for page, text in section.pages)
        for index, section in enumerate(sections)
    )
    prompt = (
        "Create a concise, exam-ready study sheet from only the supplied source. "
        "Return valid JSON with keys crux, must_know, sections, formulas, "
        "exam_tips, self_check. "
        "Every entry is an object containing text and an exact "
        "evidence_sentence copied from source; "
        "self_check entries use question, answer, and evidence_sentence. "
        "Never infer facts. "
        "crux: 3-5 items; must_know: up to 15 items, each text <=22 words; "
        "each section: title and 3-5 items; formulas: only source formulas/algorithms; "
        "exam_tips: 3-5 grounded items; self_check: exactly 5 question/answer items. "
        "Do not include placeholders, table fragments, or duplicate points. "
        f"Length target is {length} ({WORD_BUDGETS[length]} words maximum).\n\n{source}"
    )
    raw = provider.generate(prompt)
    return json.loads(raw)


def _validated_llm(
    result: dict[str, Any], source_sections: list[DocumentSection]
) -> dict[str, Any]:
    by_title = {section.title.casefold(): section for section in source_sections}

    def validated(
        entries: Any, section: DocumentSection | None = None
    ) -> list[dict[str, Any]]:
        if not isinstance(entries, list):
            return []
        found = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            candidate_sections = [section] if section else source_sections
            for candidate in candidate_sections:
                found.extend(validate_items([entry], candidate))
                if found and found[-1].get("evidence_sentence") == evidence_text(entry):
                    break
        return _unique_items(found)

    validated_sections = []
    for index, raw_section in enumerate(result.get("sections", [])):
        if not isinstance(raw_section, dict) or not source_sections:
            continue
        source = by_title.get(str(raw_section.get("title", "")).casefold())
        if source is None:
            source = source_sections[min(index, len(source_sections) - 1)]
        items = validated(raw_section.get("items"), source)
        if items:
            validated_sections.append(
                {
                    "title": source.title,
                    "page_start": source.page_start,
                    "page_end": source.page_end,
                    "items": items[:5],
                }
            )

    self_check = []
    seen_questions: set[str] = set()
    for item in (
        result.get("self_check", [])
        if isinstance(result.get("self_check"), list)
        else []
    ):
        if not isinstance(item, dict):
            continue
        entry = {
            "text": item.get("answer", ""),
            "evidence_sentence": item.get("evidence_sentence", ""),
        }
        accepted = validated([entry])
        question = _usable_text(item.get("question"))
        question_key = question.casefold()
        if accepted and question and question_key not in seen_questions:
            seen_questions.add(question_key)
            self_check.append(
                {
                    "question": _shorten(question, 18),
                    "answer": _shorten(accepted[0]["text"], 18),
                    "evidence_sentence": accepted[0]["evidence_sentence"],
                    "page": accepted[0]["page"],
                }
            )
    return {
        "crux": validated(result.get("crux"))[:5],
        "must_know": validated(result.get("must_know"))[:15],
        "sections": validated_sections,
        "formulas": validated(result.get("formulas"))[:8],
        "exam_tips": validated(result.get("exam_tips"))[:5],
        "self_check": self_check[:5],
    }


def _merge_payloads(payloads: list[dict[str, Any]]) -> dict[str, Any]:
    merged = {
        "crux": [],
        "must_know": [],
        "sections": [],
        "formulas": [],
        "exam_tips": [],
        "self_check": [],
    }
    for payload in payloads:
        for key in ("crux", "must_know", "formulas", "exam_tips", "self_check"):
            merged[key].extend(payload[key])
        merged["sections"].extend(payload["sections"])
    for key in ("crux", "must_know", "formulas", "exam_tips"):
        merged[key] = _unique_items(merged[key])
    merged["self_check"] = merged["self_check"][:5]
    return merged


def generate_key_points(
    db: Session,
    document: Document,
    engine: str,
    provider: Any,
    *,
    length: str = "standard",
    scope: str = "document",
    unit: str | None = None,
    page_numbers: Sequence[int] | None = None,
    progress_callback: Callable[[str, int], None] | None = None,
) -> dict[str, Any]:
    """Generate an evidence-checked study sheet, falling back to extractive points."""
    if length not in WORD_BUDGETS:
        raise ValueError("Length must be short, standard, or detailed.")
    if scope not in {"document", "unit"}:
        raise ValueError("Scope must be document or unit.")
    pages = list(
        db.scalars(
            select(DocumentPage)
            .where(DocumentPage.document_id == document.id)
            .order_by(DocumentPage.page_number)
        )
    )
    if page_numbers is not None:
        selected_pages = set(page_numbers)
        pages = [page for page in pages if page.page_number in selected_pages]
        if not pages:
            raise ValueError("No mapped note pages are available for this topic.")
    sections = extract_sections(pages)
    if scope == "unit":
        needle = re.sub(
            r"^(?:unit\s+[ivxlcdm]+|module\s+\d+)\s*[:.)\-–—]\s*",
            "",
            (unit or "").strip(),
            flags=re.IGNORECASE,
        ).casefold()
        if not needle:
            raise ValueError("Enter a syllabus unit to use unit scope.")
        sections = [
            section
            for section in sections
            if needle in section.title.casefold() or needle in section.text.casefold()
        ]
        if not sections:
            raise ValueError(f"No document sections matched syllabus unit '{unit}'.")
    if progress_callback:
        progress_callback("Source sections ready", 20)

    def importance(section: DocumentSection) -> tuple[int, int, int]:
        candidates = _source_items(section, limit=20)
        terms = Counter(
            word.casefold()
            for sentence in (item["evidence_sentence"] for item in candidates)
            for word in re.findall(r"[A-Za-z][A-Za-z0-9-]+", sentence)
            if len(word) > 3
        )
        repeated_concepts = sum(count - 1 for count in terms.values() if count > 1)
        return repeated_concepts, len(candidates), -section.page_start

    section_limit = {"short": 3, "standard": 4, "detailed": 6}[length]
    selected_sections = sorted(sections, key=importance, reverse=True)[:section_limit]
    batches = [
        selected_sections[index : index + 3]
        for index in range(0, len(selected_sections), 3)
    ]
    fallback_reason = None
    llm_payloads = []
    if engine == "llm" and not (
        document.is_private and getattr(provider, "is_external", False)
    ):
        for index, batch in enumerate(batches):
            try:
                llm_payloads.append(
                    _validated_llm(_llm_batch(provider, batch, length), batch)
                )
            except Exception as exc:
                fallback_reason = str(exc)[:240]
            if progress_callback:
                progress_callback(
                    "Grounding sections "
                    f"{min((index + 1) * 3, len(selected_sections))}/"
                    f"{len(selected_sections)}",
                    30 + int(55 * (index + 1) / max(len(batches), 1)),
                )
    elif engine == "llm":
        fallback_reason = "Private document cannot be sent to an external provider."
    else:
        fallback_reason = "Extractive engine selected."

    llm_result = _merge_payloads(llm_payloads)
    extracted = _extractive_payload(selected_sections)
    payload = {
        key: llm_result[key] or extracted[key]
        for key in (
            "crux",
            "must_know",
            "sections",
            "formulas",
            "exam_tips",
            "self_check",
        )
    }
    if not payload["sections"]:
        payload["sections"] = extracted["sections"]
    used_extractive = any(
        payload[key] and not llm_result[key]
        for key in (
            "crux",
            "must_know",
            "sections",
            "formulas",
            "exam_tips",
            "self_check",
        )
    )
    payload["crux"], filled = _fill_items(payload["crux"], extracted["crux"], 3, 5)
    used_extractive = used_extractive or filled
    payload["must_know"], filled = _fill_items(
        payload["must_know"], extracted["must_know"], 10, 15
    )
    used_extractive = used_extractive or filled
    extracted_sections = {item["title"]: item for item in extracted["sections"]}
    completed_sections = []
    for section in payload["sections"]:
        fallback_section = extracted_sections.get(section["title"])
        if fallback_section:
            section["items"], filled = _fill_items(
                section["items"], fallback_section["items"], 3, 5
            )
            used_extractive = used_extractive or filled
        completed_sections.append(section)
    payload["sections"] = completed_sections
    payload["exam_tips"], filled = _fill_items(
        payload["exam_tips"],
        extracted["exam_tips"] + extracted["must_know"],
        3,
        5,
    )
    used_extractive = used_extractive or filled
    if len(payload["self_check"]) < 5:
        payload["self_check"] = extracted["self_check"][:5]
        used_extractive = True
    engines_used = {"llm"} if llm_payloads and any(llm_result.values()) else set()
    if used_extractive:
        engines_used.add("extractive")
    if not engines_used:
        engines_used.add("extractive")

    _fit_budget(payload, WORD_BUDGETS[length])
    if progress_callback:
        progress_callback("Study sheet ready", 95)
    return {
        **payload,
        "engine_requested": engine,
        "engine_used": next(iter(engines_used)) if len(engines_used) == 1 else "hybrid",
        "fallback_reason": fallback_reason,
        "length": length,
        "scope": scope,
        "unit": unit.strip() if unit and scope == "unit" else None,
        "word_budget": WORD_BUDGETS[length],
    }


def study_sheet_markdown(payload: dict[str, Any]) -> str:
    """Format the study sheet for clipboard and portable exports."""

    def bullet(item: dict[str, Any]) -> str:
        return f"- {item['text']} [p. {item['page']}]"

    lines = ["# Study sheet", "", "## The crux"]
    lines.extend(bullet(item) for item in payload.get("crux", []))
    lines.extend(["", "## Must-know points"])
    lines.extend(bullet(item) for item in payload.get("must_know", []))
    for section in payload.get("sections", []):
        lines.extend(["", f"## {section['title']}"])
        lines.extend(bullet(item) for item in section.get("items", []))
    lines.extend(["", "## Formulas and algorithms"])
    lines.extend(bullet(item) for item in payload.get("formulas", []))
    lines.extend(["", "## Common mistakes and exam tips"])
    lines.extend(bullet(item) for item in payload.get("exam_tips", []))
    lines.extend(["", "## Self-check"])
    lines.extend(
        f"- {item['question']} Answer: {item['answer']} [p. {item['page']}]"
        for item in payload.get("self_check", [])
    )
    return "\n".join(lines)
