"""Generated study content must never expose preprocessing-only number masks."""

import json
from collections.abc import Iterator
from typing import Any

from app.models import Document, DocumentPage, Question, User
from app.nlp.preprocessing import normalize_text
from app.routers import quizzes
from app.services.chunking import rebuild_document_chunks
from app.services.quiz.schemas import QuizQuestion
from tests.conftest import access_token_for


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def test_original_numbers_survive_chunks_and_generated_study_items(
    client, db_session, monkeypatch
) -> None:
    user = User(
        email="number-fidelity@example.test",
        full_name="Number Fidelity",
        password_hash="unused",
    )
    db_session.add(user)
    db_session.flush()
    document = Document(owner_id=user.id, title="NLP notes", status="ready")
    db_session.add(document)
    db_session.flush()
    text = (
        "Transformer models use 42 dimensions for each embedding representation. "
        "Attention weights describe token relationships across a complete input "
        "sequence. Positional encodings provide order information before the "
        "transformer computes contextual vector representations. The encoder "
        "combines self attention with feed forward layers to produce contextual "
        "representations. Those representations support language understanding "
        "and downstream classification tasks."
    )
    page = DocumentPage(
        document_id=document.id,
        page_number=1,
        text=text,
        cleaned_text=normalize_text(text),
        headings=[],
    )
    db_session.add(page)
    db_session.flush()
    chunks = rebuild_document_chunks(db_session, document.id)
    db_session.commit()

    assert chunks
    assert all("<num>" not in chunk.text.lower() for chunk in chunks)
    assert "42 dimensions" in " ".join(chunk.text for chunk in chunks)

    headers = {"Authorization": f"Bearer {access_token_for(user.id)}"}
    summary = client.post(
        f"/study/documents/{document.id}/summaries",
        headers=headers,
        json={"summary_type": "short", "engine": "extractive"},
    )
    assert summary.status_code == 201, summary.text
    assert "<num>" not in " ".join(_strings(summary.json())).lower()
    assert "42" in summary.json()["content"]

    source_chunk = chunks[0]
    question = QuizQuestion(
        question="What does the <num> transformer model use?",
        type="short_answer",
        correct_answer="42 <num> dimensions",
        evidence=(
            "Transformer models use 42 dimensions for each embedding representation."
        ),
        explanation="The model uses <num> dimensions for each embedding.",
        source_chunk_id=source_chunk.id,
        page=1,
        difficulty="medium",
        engine="offline",
    )

    class FakeOfflineEngine:
        qa_model = staticmethod(lambda *_args: "42 dimensions")
        last_rejections: dict[str, int] = {}

        def generate(self, *_args, **_kwargs):
            return [question]

    monkeypatch.setattr(quizzes, "ClassicEngine", FakeOfflineEngine)
    monkeypatch.setattr(
        quizzes, "validate_generated", lambda *_args, **_kwargs: (True, None)
    )
    quiz_response = client.post(
        "/quizzes",
        headers=headers,
        json={
            "title": "Number fidelity",
            "document_ids": [document.id],
            "question_types": ["short_answer"],
            "count": 1,
            "engine": "offline",
        },
    )
    assert quiz_response.status_code == 201, quiz_response.text
    quiz = client.get(f"/quizzes/{quiz_response.json()['id']}", headers=headers)
    assert quiz.status_code == 200
    assert "<num>" not in " ".join(_strings(quiz.json())).lower()
    db_session.expire_all()
    stored_question = (
        db_session.query(Question).filter_by(quiz_id=quiz_response.json()["id"]).one()
    )
    assert (
        "<num>"
        not in " ".join(
            _strings(
                {
                    "prompt": stored_question.prompt,
                    "answer": stored_question.answer,
                    "explanation": stored_question.explanation,
                    "options": stored_question.options,
                }
            )
        ).lower()
    )

    class FakeProvider:
        name = "fake"

        def generate(self, *_args, **_kwargs):
            return json.dumps(
                [
                    {
                        "question": "What does the <num> model process?",
                        "answer": "attention",
                        "evidence": (
                            "Attention weights describe token relationships across "
                            "a complete input sequence."
                        ),
                    }
                ]
            )

    monkeypatch.setattr(
        "app.services.feature_ai.feature_provider",
        lambda *_args, **_kwargs: FakeProvider(),
    )
    monkeypatch.setattr(
        "app.services.study.flashcards.is_short_noun_phrase", lambda _value: True
    )
    monkeypatch.setattr(
        "app.services.study.flashcards.has_symbols_or_clutter", lambda _value: False
    )
    cards = client.post(
        f"/study/documents/{document.id}/flashcards/generate",
        headers=headers,
        params={"count": 1},
    )
    assert cards.status_code == 201, cards.text
    assert cards.json()["created"] == 1
    assert "<num>" not in " ".join(_strings(cards.json())).lower()
