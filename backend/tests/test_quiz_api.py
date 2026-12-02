"""Fake-provider tests for hosted quiz generation and attempt submission."""

import json
import random
import re

import pytest
from sqlalchemy import select

from app.models import Chunk, Document, Question, Quiz, User
from app.routers import quizzes
from app.services.rag.providers import (
    ProviderChain,
    ProviderUnavailableError,
    RateLimitError,
)
from tests.conftest import access_token_for


def _user(db, email: str, *, local_models_only: bool = False) -> User:
    user = User(
        email=email,
        full_name=email,
        password_hash="unused",
        local_models_only=local_models_only,
    )
    db.add(user)
    db.flush()
    return user


def _headers(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {access_token_for(user.id)}"}


def _document(db, user: User, *, private: bool = False) -> tuple[Document, Chunk]:
    document = Document(
        owner_id=user.id,
        title="Natural Language Processing",
        status="ready",
        is_private=private,
    )
    db.add(document)
    db.flush()
    chunk = Chunk(
        doc_id=document.id,
        page=2,
        page_start=2,
        page_end=2,
        section="Self-attention",
        text=(
            "Self-attention relates tokens using learned query, key, and value "
            "representations. Positional encodings provide order information."
        ),
        token_count=18,
        chunk_index=0,
    )
    db.add(chunk)
    db.commit()
    return document, chunk


def _items(chunk_id: int, start: int, count: int) -> list[dict[str, object]]:
    result = []
    for index in range(start, start + count):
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
                    f"In a transformer encoder, what does self-attention compute "
                    f"for token {index}?"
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


class FakeGroq:
    name = "groq"
    model_name = "openai/gpt-oss-120b"
    last_provider = "groq"
    last_model = "openai/gpt-oss-120b"

    def __init__(self, responses=None):
        self.responses = list(responses or [])
        self.calls = 0
        self.last_prompt = ""

    def generate_json(self, prompt, **_kwargs):
        self.calls += 1
        self.last_prompt = prompt
        requested = int(re.search(r"Create exactly (\d+)", prompt).group(1))
        if self.responses:
            response = self.responses.pop(0)
        else:
            source_id = int(re.search(r'"source_chunk_id":\s*(\d+)', prompt).group(1))
            response = _items(source_id, 0, requested)
        return json.dumps({"questions": response})


def _create_request(document_id: int, *, count: int = 10) -> dict[str, object]:
    return {
        "title": "Self-attention practice",
        "subject": "Natural Language Processing",
        "document_ids": [document_id],
        "topics": ["Self-attention"],
        "question_types": ["multiple_choice"],
        "count": count,
        "difficulty": "medium",
    }


def test_hosted_batch_truncates_extras_shuffles_and_submits_idempotently(
    client, db_session, monkeypatch
):
    user = _user(db_session, "quiz-batch@example.test")
    document, chunk = _document(db_session, user)
    provider = FakeGroq([_items(chunk.id, 0, 12)])
    monkeypatch.setattr(quizzes, "_provider", lambda: provider)

    state = random.getstate()
    random.seed(472)
    try:
        response = client.post(
            "/quizzes",
            headers=_headers(user),
            json=_create_request(document.id),
        )
    finally:
        random.setstate(state)

    assert response.status_code == 200, response.text
    result = response.json()
    assert result["requested"] == 10
    assert result["produced"] == 10
    assert provider.calls == 1
    assert "Subject: Natural Language Processing" in provider.last_prompt
    assert "Topic or heading: Self-attention" in provider.last_prompt
    assert "Difficulty: medium" in provider.last_prompt

    stored = list(
        db_session.scalars(
            select(Question)
            .where(Question.quiz_id == result["id"])
            .order_by(Question.id)
        )
    )
    assert len(stored) == 10
    assert {question.options["correct_index"] for question in stored} == {0, 1, 2, 3}
    assert all(
        question.options["choices"][question.options["correct_index"]]
        == question.answer
        for question in stored
    )
    assert all(question.options["evidence"] is None for question in stored)

    quiz = db_session.get(Quiz, result["id"])
    assert quiz.generator == "groq:gpt-oss-120b"
    assert result["generator"] == quiz.generator
    detail = client.get(f"/quizzes/{quiz.id}", headers=_headers(user)).json()
    assert detail["generator"] == "groq:gpt-oss-120b"

    attempt = client.post(f"/quizzes/{quiz.id}/attempts", headers=_headers(user)).json()
    answers = [
        {
            "question_id": question.id,
            "answer_index": question.options["correct_index"],
        }
        for question in stored
    ]
    endpoint = f"/quizzes/{quiz.id}/attempts/{attempt['attempt_id']}/submit"
    first = client.post(endpoint, headers=_headers(user), json={"answers": answers})
    second = client.post(endpoint, headers=_headers(user), json={"answers": answers})
    assert first.status_code == second.status_code == 200
    assert first.json()["score"] == second.json()["score"] == 1
    assert first.json()["correct"] == second.json()["correct"] == 10
    assert first.json()["attempt_id"] == second.json()["attempt_id"]


@pytest.mark.parametrize(
    ("first_count", "top_up_count", "expected_calls"),
    [
        (6, 4, 2),
        (12, 0, 1),
    ],
)
def test_generation_uses_one_top_up_only(
    client,
    db_session,
    monkeypatch,
    first_count: int,
    top_up_count: int,
    expected_calls: int,
):
    user = _user(db_session, f"quiz-top-up-{first_count}@example.test")
    document, chunk = _document(db_session, user)
    provider = FakeGroq(
        [_items(chunk.id, 0, first_count)]
        + ([_items(chunk.id, first_count, top_up_count)] if top_up_count else [])
    )
    monkeypatch.setattr(quizzes, "_provider", lambda: provider)

    response = client.post(
        "/quizzes",
        headers=_headers(user),
        json=_create_request(document.id),
    )

    assert response.status_code == 200, response.text
    assert response.json()["produced"] == 10
    assert provider.calls == expected_calls


def test_private_document_is_blocked_before_provider_creation(
    client, db_session, monkeypatch
):
    user = _user(db_session, "quiz-private@example.test")
    document, _ = _document(db_session, user, private=True)
    calls = []

    def provider_must_not_be_created():
        calls.append(True)
        raise AssertionError("private content reached a hosted API")

    monkeypatch.setattr(quizzes, "_provider", provider_must_not_be_created)
    response = client.post(
        "/quizzes",
        headers=_headers(user),
        json=_create_request(document.id),
    )

    assert response.status_code == 403
    assert response.json()["detail"] == (
        "Make this document non-private to generate a quiz."
    )
    assert calls == []


def test_all_hosted_provider_failures_return_503_with_real_reason(
    client, db_session, monkeypatch
):
    user = _user(db_session, "quiz-unavailable@example.test")
    document, _ = _document(db_session, user)

    class BrokenProvider:
        name = "groq"
        model_name = "openai/gpt-oss-120b"
        last_provider = ""
        last_model = ""
        history = []
        providers = []

        def generate_json(self, *_args, **_kwargs):
            raise ProviderUnavailableError("Groq quota exhausted; Gemini unavailable.")

    monkeypatch.setattr(quizzes, "_provider", lambda: BrokenProvider())
    response = client.post(
        "/quizzes",
        headers=_headers(user),
        json=_create_request(document.id),
    )

    assert response.status_code == 503
    assert (
        "Groq quota exhausted; Gemini unavailable."
        in response.json()["detail"]["message"]
    )
    assert db_session.scalar(select(Quiz).where(Quiz.owner_id == user.id)) is None


def test_rate_limit_retries_groq_once_then_labels_gemini_fallback(
    client, db_session, monkeypatch
):
    user = _user(db_session, "quiz-gemini-fallback@example.test")
    document, chunk = _document(db_session, user)

    class RateLimitedGroq:
        name = "groq"
        model_name = "openai/gpt-oss-120b"
        is_external = False

        def __init__(self):
            self.calls = 0

        def generate_json(self, *_args, **_kwargs):
            self.calls += 1
            raise RateLimitError("simulated Groq 429")

    class FakeGemini:
        name = "gemini"
        model_name = "gemini-test-model"
        is_external = False

        def __init__(self):
            self.calls = 0

        def generate_json(self, prompt, **_kwargs):
            self.calls += 1
            return json.dumps({"questions": _items(chunk.id, 0, 10)})

    groq = RateLimitedGroq()
    gemini = FakeGemini()
    chain = ProviderChain(
        [groq, gemini],
        rate_limit_retries=1,
        rate_limit_retry_delay_seconds=0,
    )
    monkeypatch.setattr(quizzes, "_provider", lambda: chain)

    response = client.post(
        "/quizzes",
        headers=_headers(user),
        json=_create_request(document.id),
    )

    assert response.status_code == 200, response.text
    assert groq.calls == 2
    assert gemini.calls == 1
    assert response.json()["generator"] == "gemini:gemini-test-model"
    assert db_session.get(Quiz, response.json()["id"]).generator == (
        "gemini:gemini-test-model"
    )
