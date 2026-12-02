"""Exercise the local API against one ready, non-private document."""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

MAX_LLM_REQUESTS = 15
RETRY_GAP_SECONDS = 20


def _quiz_generation_self_test() -> int:
    """Run hosted-only quiz checks with fake providers and an in-memory database."""
    backend_path = str(Path(__file__).resolve().parents[1] / "backend")
    if backend_path not in sys.path:
        sys.path.insert(0, backend_path)

    from app.routers import quizzes
    from app.services.quiz.generation import LLMEngine
    from app.services.quiz.schemas import GenerationRequest
    from app.services.rag.providers import ProviderChain, RateLimitError

    evidence = "Self-attention relates token representations using learned projections."
    source = SimpleNamespace(
        id=77,
        page=2,
        text=evidence + " Positional encodings provide order information.",
        section="Self-attention",
    )

    def items(chunk_id: int, start: int, amount: int, *, forbidden=False):
        result = []
        for index in range(start, start + amount):
            correct_index = index % 4
            options = [
                f"Concept {index} misconception A",
                f"Concept {index} misconception B",
                f"Concept {index} misconception C",
            ]
            options.insert(correct_index, f"Concept {index} correct")
            result.append(
                {
                    "question": (
                        "According to the passage, how does self-attention work?"
                        if forbidden
                        else f"In a transformer encoder, what does self-attention compute for token {index}?"
                    ),
                    "options": options,
                    "correct_index": correct_index,
                    "source_chunk_id": chunk_id,
                    "explanation": "Self-attention relates token representations.",
                    "difficulty": "medium",
                    "topic": "Self-attention",
                }
            )
        return result

    class FakeProvider:
        name = "groq"
        model_name = "openai/gpt-oss-120b"
        last_provider = "groq"
        last_model = "openai/gpt-oss-120b"

        def __init__(self, outputs=None):
            self.outputs = list(outputs or [])
            self.calls = 0
            self.last_prompt = ""

        def generate_json(self, prompt, **_kwargs):
            self.calls += 1
            self.last_prompt = prompt
            requested = int(re.search(r"Create exactly (\d+)", prompt).group(1))
            response = (
                self.outputs.pop(0)
                if self.outputs
                else items(source.id, 0, requested)
            )
            return json.dumps({"questions": response})

    cases: list[tuple[str, bool]] = []
    rejected_provider = FakeProvider([items(source.id, 0, 1, forbidden=True)])
    rejected_engine = LLMEngine(
        rejected_provider,
        min_delay_seconds=0,
        backoff_cap_seconds=0,
        output_token_cap=4000,
    )
    rejected = rejected_engine.generate_multiple_choice(
        [source], count=1, topic="Self-attention", subject="NLP", difficulty="medium"
    )
    cases.append(
        (
            "forbidden document-reference phrase rejected",
            not rejected and rejected_engine.last_rejections["forbidden_phrase"] == 1,
        )
    )
    cases.append(
        (
            "prompt includes topic subject and difficulty",
            all(
                text in rejected_provider.last_prompt
                for text in (
                    "Subject: NLP",
                    "Topic or heading: Self-attention",
                    "Difficulty: medium",
                    "self-contained",
                    "common misconceptions",
                )
            ),
        )
    )

    class RateLimitOnce:
        name = "groq"
        model_name = "openai/gpt-oss-120b"
        is_external = False

        def __init__(self):
            self.calls = 0

        def generate_json(self, *_args, **_kwargs):
            self.calls += 1
            if self.calls == 1:
                raise RateLimitError("simulated 429")
            return '{"questions": []}'

    retry_provider = RateLimitOnce()
    retry_chain = ProviderChain(
        [retry_provider], rate_limit_retries=1, rate_limit_retry_delay_seconds=0
    )
    retry_result = retry_chain.generate_json("return strict JSON")
    cases.append(
        (
            "429 retries once then succeeds",
            retry_result == '{"questions": []}' and retry_provider.calls == 2,
        )
    )

    route_result = _quiz_route_submission_self_test(
        items=items, provider_factory=FakeProvider
    )
    cases.extend(route_result)
    for label, passed in cases:
        print(f"quiz generation fake check | {'PASS' if passed else 'FAIL'} | {label}")
    return 0 if all(passed for _, passed in cases) else 1


def _quiz_route_submission_self_test(
    *,
    items: Callable[..., list[dict[str, Any]]],
    provider_factory: Callable[..., Any],
):
    """Check privacy, persistence, provider label, and idempotent submission."""
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from app.core.database import Base
    from app.models import Chunk, Document, Question, Quiz, User
    from app.routers import quizzes
    from app.routers.quizzes import AnswerItem, SubmitAnswers
    from app.services.quiz.schemas import GenerationRequest
    from fastapi import HTTPException

    database_engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(database_engine)
    session_factory = sessionmaker(
        bind=database_engine,
        autoflush=False,
        expire_on_commit=False,
    )
    session = session_factory()
    original_provider = quizzes._provider
    provider = None
    try:
        user = User(
            email="quiz-smoke@example.test",
            full_name="Quiz Smoke",
            password_hash="unused",
        )
        document = Document(
            owner_id=1,
            title="Natural Language Processing",
            status="ready",
            is_private=False,
        )
        session.add(user)
        session.flush()
        document.owner_id = user.id
        session.add(document)
        session.flush()
        chunk = Chunk(
            doc_id=document.id,
            page=2,
            page_start=2,
            page_end=2,
            section="Self-attention",
            text="Self-attention relates tokens with learned query and key vectors.",
            token_count=12,
            chunk_index=0,
        )
        session.add(chunk)
        session.commit()
        provider = provider_factory([items(chunk.id, 0, 12)])
        quizzes._provider = lambda: provider

        state = random.getstate()
        random.seed(472)
        try:
            response = quizzes.create_quiz(
                GenerationRequest(
                    title="Self-attention smoke",
                    subject="Natural Language Processing",
                    document_ids=[document.id],
                    topics=["Self-attention"],
                    count=10,
                    difficulty="medium",
                ),
                session,
                user,
            )
        finally:
            random.setstate(state)

        stored = list(
            session.scalars(
                select(Question)
                .where(Question.quiz_id == response["id"])
                .order_by(Question.id)
            )
        )
        indexes = {question.options["correct_index"] for question in stored}
        correct = all(
            question.options["choices"][question.options["correct_index"]]
            == question.answer
            for question in stored
        )
        cases = [
            (
                "12 generated MCQs truncate to 10 persisted",
                response["produced"] == 10 and len(stored) == 10 and provider.calls == 1,
            ),
            ("persisted correct indexes vary across 0-3", indexes == {0, 1, 2, 3}),
            ("shuffled correct indexes still point to correct options", correct),
            (
                "generator label records the actual provider",
                response["generator"] == "groq:gpt-oss-120b"
                and session.get(Quiz, response["id"]).generator == response["generator"],
            ),
        ]
        attempt = quizzes.start_attempt(response["id"], session, user)
        answer_payload = SubmitAnswers(
            answers=[
                AnswerItem(
                    question_id=question.id,
                    answer_index=question.options["correct_index"],
                )
                for question in stored
            ]
        )
        first = quizzes.submit_answers(
            response["id"], attempt["attempt_id"], answer_payload, session, user
        )
        second = quizzes.submit_answers(
            response["id"], attempt["attempt_id"], answer_payload, session, user
        )
        cases.append(
            (
                "submitting the same attempt twice returns the same full score",
                first["score"] == second["score"] == 1
                and first["correct"] == second["correct"] == 10
                and first["attempt_id"] == second["attempt_id"],
            )
        )

        private_document = Document(
            owner_id=user.id,
            title="Private notes",
            status="ready",
            is_private=True,
        )
        session.add(private_document)
        session.commit()
        provider_calls = provider.calls
        try:
            quizzes.create_quiz(
                GenerationRequest(
                    document_ids=[private_document.id],
                    topics=["Self-attention"],
                    count=1,
                ),
                session,
                user,
            )
        except HTTPException as error:
            blocked = (
                error.status_code == 403
                and error.detail == "Make this document non-private to generate a quiz."
            )
        else:
            blocked = False
        cases.append(
            ("private document blocked before any provider call", blocked and provider.calls == provider_calls)
        )
        return cases
    finally:
        quizzes._provider = original_provider
        session.close()
        Base.metadata.drop_all(database_engine)
        database_engine.dispose()


def _syllabus_ai_self_test() -> int:
    """Run fake-provider syllabus parsing and unit-quiz checks."""
    import pytest

    backend_path = Path(__file__).resolve().parents[1] / "backend"
    if str(backend_path) not in sys.path:
        sys.path.insert(0, str(backend_path))
    return int(
        pytest.main(
            ["-q", str(backend_path / "tests" / "test_syllabus_ai.py")]
        )
    )


@dataclass
class Result:
    status: int
    detail: str
    request_id: str
    payload: Any = None


def _safe_detail(value: Any) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=True)
    text = re.sub(
        r"(?i)(api[_ -]?key|access[_ -]?token|password|secret)"
        r"(\s*[:=]\s*[\"']?)[^,\s\"'}]+",
        r"\1\2[REDACTED]",
        text,
    )
    text = re.sub(
        r"\b(?:sk-[A-Za-z0-9_-]{12,}|gsk_[A-Za-z0-9_-]{12,}|"
        r"AIza[A-Za-z0-9_-]{20,})\b",
        "[REDACTED]",
        text,
    )
    return text.replace("\n", " ")[:240] or "OK"


class API:
    def __init__(self, base_url: str, max_llm_requests: int = MAX_LLM_REQUESTS):
        self.base_url = base_url.rstrip("/")
        self.token: str | None = None
        self.llm_requests = 0
        self.max_llm_requests = max_llm_requests
        self.llm_cooldowns: dict[str, float] = {}

    def request(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        query: dict[str, Any] | None = None,
        llm_feature: str | None = None,
    ) -> Result:
        if llm_feature:
            if self.llm_requests >= self.max_llm_requests:
                return Result(0, "15-request LLM budget exhausted", "-")
            delay = self.llm_cooldowns.get(llm_feature, 0.0) - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            self.llm_requests += 1

        url = f"{self.base_url}{path}"
        if query:
            url = f"{url}?{urlencode(query)}"
        headers = {"Accept": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if body is not None:
            headers["Content-Type"] = "application/json"
        request = Request(
            url,
            data=json.dumps(body).encode("utf-8") if body is not None else None,
            headers=headers,
            method=method,
        )
        try:
            with urlopen(request, timeout=120) as response:
                status = response.status
                response_headers = response.headers
                raw = response.read().decode("utf-8", errors="replace")
        except HTTPError as error:
            status = error.code
            response_headers = error.headers
            raw = error.read().decode("utf-8", errors="replace")
        except (URLError, TimeoutError, OSError) as error:
            return Result(0, _safe_detail(str(error)), "-")

        request_id = response_headers.get("x-request-id", "-")
        try:
            payload = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            payload = raw
        if isinstance(payload, dict):
            request_id = str(payload.get("request_id", request_id))
            detail = payload.get("detail", "OK" if status < 400 else raw)
        else:
            detail = "OK" if status < 400 else raw
        if llm_feature and status == 429:
            self.llm_cooldowns[llm_feature] = time.monotonic() + RETRY_GAP_SECONDS
        return Result(status, _safe_detail(detail), request_id, payload)


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quiz-generation-self-test", action="store_true")
    parser.add_argument("--syllabus-ai-self-test", action="store_true")
    parser.add_argument("--email")
    parser.add_argument("--password")
    parser.add_argument("--document-id", type=int)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    args = parser.parse_args()
    if args.quiz_generation_self_test:
        return _quiz_generation_self_test()
    if args.syllabus_ai_self_test:
        return _syllabus_ai_self_test()
    if not args.email or not args.password or args.document_id is None:
        parser.error("--email, --password, and --document-id are required")

    api = API(args.base_url)
    rows: list[tuple[str, str, Result]] = []

    def record(name: str, result: Result, valid: bool = True) -> bool:
        passed = 200 <= result.status < 300 and valid
        rows.append((name, "PASS" if passed else "FAIL", result))
        return passed

    def blocked(name: str, cause: Result) -> None:
        record(
            name,
            Result(
                cause.status,
                f"not run: prerequisite failed ({cause.detail})",
                cause.request_id,
            ),
            False,
        )

    login = api.request(
        "POST",
        "/auth/login",
        body={"email": args.email, "password": args.password},
    )
    if isinstance(login.payload, dict):
        api.token = login.payload.get("access_token")
    authenticated = bool(api.token) and 200 <= login.status < 300

    document_result = (
        api.request("GET", f"/documents/{args.document_id}") if authenticated else login
    )
    doc = document_result.payload if isinstance(document_result.payload, dict) else {}
    eligible = (
        authenticated
        and 200 <= document_result.status < 300
        and doc.get("status") == "ready"
        and not doc.get("is_private", True)
    )
    if not eligible and authenticated and 200 <= document_result.status < 300:
        document_result.detail = (
            "document must be ready and non-private "
            f"(status={doc.get('status')}, private={doc.get('is_private')})"
        )

    page_result = (
        api.request("GET", f"/documents/{args.document_id}/pages/1")
        if eligible
        else document_result
    )
    page = page_result.payload if isinstance(page_result.payload, dict) else {}
    page_text = page.get("text", "") if isinstance(page.get("text"), str) else ""
    words = re.findall(r"[A-Za-z][A-Za-z'-]{2,}", page_text)
    query_text = " ".join(words[:8]) or "Explain the key idea in this document"
    scope_term = words[0] if words else "document"

    search = (
        api.request(
            "POST",
            "/search",
            body={
                "query": query_text,
                "mode": "tfidf",
                "doc_ids": [args.document_id],
                "k": 1,
                "rerank": False,
            },
        )
        if eligible
        else document_result
    )
    search_payload = search.payload if isinstance(search.payload, dict) else {}
    search_results = search_payload.get("results", [])
    first_chunk = search_results[0] if search_results else {}
    chunk_id = first_chunk.get("chunk_id")
    page_number = first_chunk.get("page") or 1
    scoped_chunk = [chunk_id] if isinstance(chunk_id, int) else []
    topic_query = (
        f"Explain how {query_text} is described in the document, with a citation."
    )

    if not authenticated:
        for feature in (
            ["chat question", "summary"]
            + [
                f"quiz {engine}/{kind}"
                for engine in ("offline", "auto")
                for kind in (
                    "multiple_choice",
                    "true_false",
                    "fill_in_the_blank",
                    "short_answer",
                )
            ]
            + [
                "flashcards generate",
                "flashcards due list",
                "flashcards review",
                "syllabus create",
                "syllabus map",
                "syllabus coverage",
                "syllabus topic quiz",
                "syllabus topic flashcards",
                "syllabus topic summary",
            ]
        ):
            blocked(feature, login)
    elif not eligible:
        for feature in (
            ["chat question", "summary"]
            + [
                f"quiz {engine}/{kind}"
                for engine in ("offline", "auto")
                for kind in (
                    "multiple_choice",
                    "true_false",
                    "fill_in_the_blank",
                    "short_answer",
                )
            ]
            + [
                "flashcards generate",
                "flashcards due list",
                "flashcards review",
                "syllabus create",
                "syllabus map",
                "syllabus coverage",
                "syllabus topic quiz",
                "syllabus topic flashcards",
                "syllabus topic summary",
            ]
        ):
            blocked(feature, document_result)
    else:
        session_result = api.request(
            "POST", "/chat/sessions", body={"title": "API smoke check"}
        )
        session = (
            session_result.payload if isinstance(session_result.payload, dict) else {}
        )
        if session_result.status == 201 and session.get("id"):
            chat_result = api.request(
                "POST",
                f"/chat/sessions/{session['id']}/messages",
                body={"query": topic_query, "doc_ids": [args.document_id]},
                llm_feature="chat",
            )
            events = []
            if isinstance(chat_result.payload, str):
                for line in chat_result.payload.splitlines():
                    if line.startswith("data: "):
                        try:
                            events.append(json.loads(line[6:]))
                        except json.JSONDecodeError:
                            continue
            final_event = next(
                (event for event in reversed(events) if event.get("done")), {}
            )
            record(
                "chat question (citation)",
                chat_result,
                valid=bool(final_event.get("citations")),
            )
        else:
            record("chat question (citation)", session_result, False)

        summary_result = api.request(
            "POST",
            f"/study/documents/{args.document_id}/summaries",
            body={
                "summary_type": "short",
                "engine": "extractive",
                "page_start": page_number,
                "page_end": page_number,
                "regenerate": True,
            },
        )
        summary = (
            summary_result.payload if isinstance(summary_result.payload, dict) else {}
        )
        record(
            "summary",
            summary_result,
            valid=bool(summary.get("content") or summary.get("items")),
        )

        for engine in ("offline", "auto"):
            for kind in (
                "multiple_choice",
                "true_false",
                "fill_in_the_blank",
                "short_answer",
            ):
                body = {
                    "title": f"Smoke {engine} {kind}",
                    "document_ids": [args.document_id],
                    "question_types": [kind],
                    "count": 1,
                    "engine": engine,
                }
                result = api.request(
                    "POST",
                    "/quizzes",
                    body=body,
                    llm_feature="quiz" if engine == "auto" else None,
                )
                payload = result.payload if isinstance(result.payload, dict) else {}
                quiz_id = payload.get("id")
                detail_result = (
                    api.request("GET", f"/quizzes/{quiz_id}")
                    if isinstance(quiz_id, int)
                    else result
                )
                detail = (
                    detail_result.payload
                    if isinstance(detail_result.payload, dict)
                    else {}
                )
                questions = detail.get("questions", [])
                citations_valid = (
                    detail_result.status < 400
                    and isinstance(questions, list)
                    and bool(questions)
                    and all(
                        isinstance(question, dict)
                        and question.get("type") == kind
                        and isinstance(question.get("page"), int)
                        and question["page"] > 0
                        and bool(question.get("evidence"))
                        for question in questions
                    )
                )
                observed = result
                if detail_result.status >= 400:
                    observed = detail_result
                elif not citations_valid and result.status < 400:
                    observed = Result(
                        result.status,
                        "quiz result was missing its requested type or page evidence",
                        result.request_id,
                        result.payload,
                    )
                record(
                    f"quiz {engine}/{kind}",
                    observed,
                    valid=bool(payload.get("questions", 0)) and citations_valid,
                )

        flashcard_result = api.request(
            "POST",
            f"/study/documents/{args.document_id}/flashcards/generate",
            query={
                "count": 1,
                "page_start": page_number,
                "page_end": page_number,
            },
            llm_feature="flashcards",
        )
        flashcards = (
            flashcard_result.payload
            if isinstance(flashcard_result.payload, dict)
            else {}
        )
        record(
            "flashcards generate",
            flashcard_result,
            valid=(
                isinstance(flashcards.get("requested"), int)
                and flashcards["requested"] > 0
                and isinstance(flashcards.get("created"), int)
                and flashcards["created"] >= 0
                and isinstance(flashcards.get("cards"), list)
            ),
        )
        due_result = api.request(
            "GET",
            "/study/flashcards/due",
            query={"document_id": args.document_id},
        )
        due = due_result.payload if isinstance(due_result.payload, list) else []
        record(
            "flashcards due list",
            due_result,
            valid=isinstance(due_result.payload, list),
        )
        card_id = (
            (flashcards.get("cards") or [{}])[0].get("id")
            if flashcards.get("cards")
            else (due[0].get("id") if due else None)
        )
        if card_id:
            review_result = api.request(
                "POST",
                f"/study/flashcards/{card_id}/review",
                body={"rating": "Good"},
            )
            record("flashcards review", review_result)
        else:
            record(
                "flashcards review",
                Result(
                    due_result.status,
                    "no due card available to review",
                    due_result.request_id,
                ),
                False,
            )

        syllabus_result = api.request(
            "POST",
            "/syllabi",
            body={
                "title": "API smoke syllabus",
                "text": (
                    f"Unit I: {scope_term}\n1. Text Processing\n"
                    f"Unit II: {scope_term} Language Models\n1. Sequence Models"
                ),
                "note_document_ids": [args.document_id],
            },
        )
        syllabus = (
            syllabus_result.payload if isinstance(syllabus_result.payload, dict) else {}
        )
        record("syllabus create", syllabus_result, valid=bool(syllabus.get("id")))
        syllabus_id = syllabus.get("id")
        topics = syllabus.get("tree", []) if syllabus_id else []
        first_topic = topics[0] if topics else {}
        topic_id = first_topic.get("id")
        second_topic = topics[1] if len(topics) > 1 else {}
        second_topic_id = second_topic.get("id")
        if syllabus_id and topic_id and second_topic_id:
            map_result = api.request("POST", f"/syllabi/{syllabus_id}/remap")
            map_ok = record("syllabus map", map_result)
            for label, unit_id in (("unit I", topic_id), ("unit II", second_topic_id)):
                attach_result = (
                    api.request(
                        "POST",
                        f"/syllabi/{syllabus_id}/topics/{unit_id}/chunks",
                        body={
                            "document_id": args.document_id,
                            "page_start": page_number,
                            "page_end": page_number,
                        },
                    )
                    if isinstance(chunk_id, int)
                    else Result(0, "source chunk not found", "-")
                )
                map_ok = record(f"syllabus map {label}", attach_result) and map_ok
            coverage_result = api.request("GET", f"/syllabi/{syllabus_id}/coverage")
            coverage_payload = (
                coverage_result.payload
                if isinstance(coverage_result.payload, dict)
                else {}
            )
            record(
                "syllabus coverage",
                coverage_result,
                valid=(
                    map_ok
                    and len(coverage_payload.get("units", [])) == 2
                    and all(
                        unit.get("documents")
                        for unit in coverage_payload.get("units", [])
                    )
                ),
            )
            quiz_result = api.request(
                "POST",
                "/quizzes",
                body={
                    "title": "Smoke syllabus topic quiz",
                    "syllabus_id": syllabus_id,
                    "topic_ids": [topic_id],
                    "chunk_ids": scoped_chunk,
                    "question_types": ["short_answer"],
                    "count": 1,
                    "engine": "offline",
                },
            )
            quiz_payload = (
                quiz_result.payload if isinstance(quiz_result.payload, dict) else {}
            )
            record(
                "syllabus topic quiz",
                quiz_result,
                valid=bool(quiz_payload.get("questions", 0)),
            )
            flashcards_result = api.request(
                "POST",
                f"/study/syllabi/{syllabus_id}/topics/{topic_id}/flashcards/generate",
                query={"count": 5},
            )
            flashcards_payload = (
                flashcards_result.payload
                if isinstance(flashcards_result.payload, dict)
                else {}
            )
            record(
                "syllabus topic flashcards",
                flashcards_result,
                valid=(
                    isinstance(flashcards_payload.get("created"), int)
                    and isinstance(flashcards_payload.get("cards"), list)
                    and all(
                        card.get("syllabus_topic_id")
                        for card in flashcards_payload.get("cards", [])
                    )
                ),
            )
            summary_result = api.request(
                "POST",
                f"/documents/{args.document_id}/key-points",
                query={
                    "engine": "extractive",
                    "length": "short",
                    "scope": "unit",
                    "unit": scope_term,
                    "pages": str(page_number),
                    "regenerate": "true",
                },
            )
            summary_payload = (
                summary_result.payload
                if isinstance(summary_result.payload, dict)
                else {}
            )
            job_id = summary_payload.get("job_id")
            for _ in range(120):
                if summary_payload.get("status") in {"complete", "failed"}:
                    break
                if not isinstance(job_id, str):
                    break
                time.sleep(0.5)
                poll = api.request(
                    "GET",
                    f"/documents/{args.document_id}/key-points",
                    query={"job_id": job_id},
                )
                if isinstance(poll.payload, dict):
                    summary_payload = poll.payload
                if poll.status >= 400:
                    summary_result = poll
                    break
            summary_ready = summary_payload.get("status") == "complete"
            if summary_ready:
                summary_result = Result(
                    summary_result.status,
                    "study sheet generated",
                    summary_result.request_id,
                    summary_payload,
                )
            elif summary_payload.get("status") == "failed":
                summary_result = Result(
                    500,
                    _safe_detail(summary_payload.get("error", "study sheet failed")),
                    summary_result.request_id,
                    summary_payload,
                )
            record(
                "syllabus topic summary",
                summary_result,
                valid=(
                    summary_ready
                    and isinstance(summary_payload.get("result"), dict)
                    and bool(summary_payload["result"].get("crux"))
                ),
            )
        else:
            prerequisite = syllabus_result
            for feature in (
                "syllabus map",
                "syllabus coverage",
                "syllabus topic quiz",
                "syllabus topic flashcards",
                "syllabus topic summary",
            ):
                blocked(feature, prerequisite)

    ai_status = api.request("GET", "/system/ai-status")
    record("/system/ai-status", ai_status)

    print("Feature | Result | HTTP | Error detail | request_id")
    for feature, status, result in rows:
        print(
            f"{feature} | {status} | {result.status} | "
            f"{result.detail} | {result.request_id}"
        )
    return 0 if all(status == "PASS" for _, status, _ in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
