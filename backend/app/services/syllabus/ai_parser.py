"""Local PDF text extraction and hosted-AI parsing for uploaded syllabi."""

import json
import re
from difflib import SequenceMatcher
from io import BytesIO
from typing import Any

import pdfplumber

from app.core.config import Settings, get_settings
from app.services.rag.providers import (
    GeminiProvider,
    GroqProvider,
    ProviderChain,
    ProviderError,
)

MAX_PROMPT_CHARS = 15_000
MIN_READABLE_CHARACTERS = 50
GROQ_SYLLABUS_MODEL = "openai/gpt-oss-120b"


class SyllabusPdfError(ValueError):
    """The uploaded file could not be read as a syllabus PDF."""


class ScannedSyllabusError(SyllabusPdfError):
    """The PDF has too little embedded text for local parsing."""


class SyllabusResponseError(ValueError):
    """The hosted model returned invalid or unusable syllabus data."""


def extract_pdf_text(content: bytes, *, max_pages: int) -> str:
    """Extract embedded PDF text locally without OCR or external services."""
    try:
        with pdfplumber.open(BytesIO(content)) as pdf:
            if len(pdf.pages) > max_pages:
                raise SyllabusPdfError(
                    f"PDF has {len(pdf.pages)} pages; maximum is {max_pages}."
                )
            text = "\n".join(page.extract_text() or "" for page in pdf.pages)
    except SyllabusPdfError:
        raise
    except Exception as error:
        raise SyllabusPdfError(f"Could not read PDF: {error}") from error

    if len(re.sub(r"\s+", "", text)) < MIN_READABLE_CHARACTERS:
        raise ScannedSyllabusError("Scanned PDF, no readable text.")
    return text


def get_syllabus_provider(settings: Settings | None = None) -> ProviderChain:
    """Build the required external-only Groq-first, Gemini-fallback chain."""
    cfg = settings or get_settings()
    feature_provider = cfg.feature_syllabus_provider
    feature_key = cfg.feature_syllabus_api_key
    groq_key = (
        feature_key if feature_provider in {"groq", "openai_compat"} else None
    ) or cfg.groq_api_key
    gemini_key = (
        feature_key if feature_provider == "gemini" else None
    ) or cfg.gemini_api_key
    groq = GroqProvider(
        api_key=groq_key,
        model_name=GROQ_SYLLABUS_MODEL,
        base_url=cfg.feature_syllabus_base_url or cfg.groq_base_url,
    )
    gemini = GeminiProvider(
        api_key=gemini_key,
        model_name=cfg.feature_syllabus_model or cfg.llm_model,
    )
    for provider in (groq, gemini):
        provider.rpm_limit = cfg.feature_syllabus_rpm or getattr(
            provider, "rpm_limit", None
        )
        provider.tpm_limit = cfg.feature_syllabus_tpm or getattr(
            provider, "tpm_limit", None
        )
    return ProviderChain(
        [groq, gemini],
        context_budget=cfg.llm_context_token_budget,
        rate_limit_retries=1,
        rate_limit_retry_delay_seconds=0.25,
    )


def syllabus_prompt(text: str) -> str:
    """Build the single bounded extraction prompt."""
    return (
        "Return strict JSON only with this shape: "
        '{"course_title":"...","units":[{"number":"...","title":"...",'
        '"topics":["..."],"hours":0}]}. Copy unit titles and topics exactly as '
        "written in the PDF, in the same order. Create one entry per top-level "
        "Unit, Module, or Chapter. Sub-topics, bullets, and comma-separated "
        "topics belong inside that unit's topics list, never as separate units. "
        "Do not invent or merge units. Ignore course outcomes, references, and "
        "marks tables. Use an empty topics list only when the unit has no listed "
        "topics. Preserve the unit number as written.\n\nPDF TEXT:\n"
        + text[:MAX_PROMPT_CHARS]
    )


def _json_object(raw: str) -> dict[str, Any]:
    cleaned = re.sub(
        r"^\s*```(?:json)?\s*|\s*```\s*$", "", raw.strip(), flags=re.IGNORECASE
    )
    try:
        value = json.loads(cleaned)
    except json.JSONDecodeError:
        decoder = json.JSONDecoder()
        value = None
        for index, character in enumerate(cleaned):
            if character != "{":
                continue
            try:
                value, _ = decoder.raw_decode(cleaned[index:])
                break
            except json.JSONDecodeError:
                continue
        if value is None:
            raise SyllabusResponseError(
                "AI response did not contain valid JSON."
            ) from None
    if not isinstance(value, dict):
        raise SyllabusResponseError("AI response must be a JSON object.")
    if (
        not isinstance(value.get("course_title"), str)
        or not value["course_title"].strip()
    ):
        raise SyllabusResponseError("AI response is missing course_title.")
    if not isinstance(value.get("units"), list):
        raise SyllabusResponseError("AI response is missing a units list.")
    return value


def _normalized(value: str) -> str:
    return " ".join(value.casefold().split())


def _normalized_words(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.casefold()).strip()


def _title_is_in_text(title: str, text: str, lines: list[str]) -> bool:
    normalized_title = _normalized(title)
    if normalized_title in _normalized(text):
        return True

    target = _normalized_words(title)
    if len(target) < 8:
        return False
    candidates = lines + [
        f"{lines[index]} {lines[index + 1]}" for index in range(len(lines) - 1)
    ]
    return any(
        SequenceMatcher(None, target, _normalized_words(candidate)).ratio() >= 0.9
        for candidate in candidates
        if candidate.strip()
    )


def _validated_units(data: dict[str, Any], extracted_text: str) -> list[dict[str, Any]]:
    lines = [line.strip() for line in extracted_text.splitlines() if line.strip()]
    units: list[dict[str, Any]] = []
    skipped_titles = 0
    duplicate_titles = 0
    for raw_unit in data["units"]:
        if not isinstance(raw_unit, dict):
            continue
        title = raw_unit.get("title")
        number = raw_unit.get("number")
        topics = raw_unit.get("topics")
        if (
            not isinstance(title, str)
            or not title.strip()
            or number is None
            or not str(number).strip()
            or not isinstance(topics, list)
            or any(not isinstance(topic, str) for topic in topics)
        ):
            continue
        title = title.strip()
        if not _title_is_in_text(title, extracted_text, lines):
            skipped_titles += 1
            continue
        normalized_title = _normalized(title)
        normalized_number = _normalized(str(number))
        if any(
            _normalized(unit["title"]) == normalized_title
            or _normalized(str(unit["number"])) == normalized_number
            or SequenceMatcher(
                None, _normalized_words(unit["title"]), _normalized_words(title)
            ).ratio()
            >= 0.96
            for unit in units
        ):
            duplicate_titles += 1
            continue
        units.append(
            {
                "number": str(number).strip(),
                "title": title,
                "topics": [topic.strip() for topic in topics if topic.strip()],
            }
        )
    if not units:
        raise SyllabusResponseError(
            "No valid syllabus units remained after checking the PDF text "
            f"({skipped_titles} unsupported titles and {duplicate_titles} duplicates)."
        )
    return units


def parse_syllabus_text(
    extracted_text: str, provider: Any
) -> tuple[dict[str, Any], str]:
    """Parse bounded PDF text, retrying once only when the response is invalid."""
    prompt = syllabus_prompt(extracted_text)
    last_error: SyllabusResponseError | None = None
    parsed: dict[str, Any] | None = None
    for attempt in range(2):
        retry_prompt = prompt
        if attempt:
            retry_prompt += (
                "\nYour previous response was invalid. Return one valid strict "
                "JSON object with course_title and units only."
            )
        try:
            parsed = _json_object(provider.generate_json(retry_prompt, max_tokens=4000))
            break
        except SyllabusResponseError as error:
            last_error = error
    if parsed is None:
        raise last_error or SyllabusResponseError(
            "AI response could not be parsed after one retry."
        )

    units = _validated_units(parsed, extracted_text)
    provider_name = getattr(provider, "last_provider", None) or getattr(
        provider, "name", ""
    )
    model_name = getattr(provider, "last_model", None) or getattr(
        provider, "model_name", ""
    )
    if provider_name not in {"groq", "gemini"} or not model_name:
        raise ProviderError("The syllabus provider did not report its model.")
    normalized_model = str(model_name).removeprefix("openai/")
    return (
        {"course_title": parsed["course_title"].strip(), "units": units},
        f"{provider_name}:{normalized_model}",
    )


def provider_failure_reason(provider: Any, error: Exception) -> str:
    """Return sanitized provider diagnostics rather than the chain's generic error."""
    records = [
        record
        for record in (
            getattr(provider, "history", []) + getattr(provider, "skipped", [])
        )
        if isinstance(record, dict)
    ]
    reasons = [
        " ".join(
            part
            for part in (
                str(record.get("provider", "")).strip(),
                str(record.get("reason", "")).strip(),
                str(record.get("message", "")).strip(),
            )
            if part
        )
        for record in records
    ]
    detail = "; ".join(reasons) or str(error)
    return " ".join(detail.split())[:500] or "Unknown provider error."
