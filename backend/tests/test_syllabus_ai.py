"""Fake-provider coverage for PDF syllabus parsing and unit quiz generation."""

import json
import re

from conftest import access_token_for

from app.models import ParsedSyllabus, Question, Quiz, SyllabusUnit, User

PDF_TEXT = """Natural Language Processing
Unit I: Text Processing
Tokenization, stemming, TF-IDF
Unit II: Word Representations
Word2Vec, GloVe
Unit III: Recurrent Models
RNN, LSTM, GRU
Unit IV: Sequence Models
Seq2seq, attention
Unit V: Transformers
BERT, T5, self-attention
"""

UNIT_DATA = [
    {
        "number": f"{number}",
        "title": title,
        "topics": topics,
    }
    for number, title, topics in [
        ("I", "Unit I: Text Processing", ["Tokenization", "stemming", "TF-IDF"]),
        ("II", "Unit II: Word Representations", ["Word2Vec", "GloVe"]),
        ("III", "Unit III: Recurrent Models", ["RNN", "LSTM", "GRU"]),
        ("IV", "Unit IV: Sequence Models", ["Seq2seq", "attention"]),
        ("V", "Unit V: Transformers", ["BERT", "T5", "self-attention"]),
    ]
]


class FakeSyllabusProvider:
    name = "groq"
    model_name = "openai/gpt-oss-120b"
    last_provider = "groq"
    last_model = "openai/gpt-oss-120b"

    def __init__(self, outputs=None):
        self.outputs = list(outputs or [])
        self.calls = 0
        self.prompts = []

    def generate_json(self, prompt, **_kwargs):
        self.calls += 1
        self.prompts.append(prompt)
        value = (
            self.outputs.pop(0)
            if self.outputs
            else {
                "course_title": "Natural Language Processing",
                "units": UNIT_DATA,
            }
        )
        return value if isinstance(value, str) else json.dumps(value)


class FakeQuizProvider:
    name = "groq"
    model_name = "openai/gpt-oss-120b"
    last_provider = "groq"
    last_model = "openai/gpt-oss-120b"
    history = []
    skipped = []

    def __init__(self, chunk_id):
        self.chunk_id = chunk_id
        self.providers = [self]
        self.calls = 0

    def generate_json(self, prompt, **_kwargs):
        self.calls += 1
        requested = int(re.search(r"Create exactly (\d+)", prompt).group(1))
        questions = []
        for index in range(requested):
            correct_index = index % 4
            options = [
                f"Concept {index} misconception A",
                f"Concept {index} misconception B",
                f"Concept {index} misconception C",
            ]
            options.insert(correct_index, f"Concept {index} correct")
            questions.append(
                {
                    "question": f"What does concept {index} describe?",
                    "options": options,
                    "correct_index": correct_index,
                    "source_chunk_id": self.chunk_id,
                    "explanation": "It describes a core syllabus concept.",
                    "difficulty": "medium",
                    "topic": "Unit I: Text Processing",
                }
            )
        return json.dumps({"questions": questions})


def _owner(db_session):
    user = User(
        email="syllabus-ai@example.test",
        full_name="Syllabus AI",
        password_hash="unused",
    )
    db_session.add(user)
    db_session.commit()
    return user


def _upload(client, user, *, is_private=False):
    return client.post(
        "/syllabi",
        headers={"Authorization": f"Bearer {access_token_for(user.id)}"},
        files={"file": ("course.pdf", b"fake pdf bytes", "application/pdf")},
        data={"is_private": str(is_private).lower()},
    )


def test_upload_stores_five_ordered_units_and_drops_hallucinations(
    client, db_session, monkeypatch
):
    user = _owner(db_session)
    units = [
        *UNIT_DATA,
        {"number": "VI", "title": "Hallucinated Unit", "topics": ["not in PDF"]},
        {**UNIT_DATA[0]},
    ]
    provider = FakeSyllabusProvider(
        [{"course_title": "Natural Language Processing", "units": units}]
    )
    monkeypatch.setattr(
        "app.routers.syllabus.extract_pdf_text", lambda *_args, **_kwargs: PDF_TEXT
    )
    monkeypatch.setattr(
        "app.routers.syllabus.get_syllabus_provider", lambda *_: provider
    )

    response = _upload(client, user)

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["course_title"] == "Natural Language Processing"
    assert payload["generator"] == "groq:gpt-oss-120b"
    assert len(payload["units"]) == 5
    assert payload["units"][0]["topics"] == ["Tokenization", "stemming", "TF-IDF"]
    assert [unit["position"] for unit in payload["units"]] == list(range(5))
    assert provider.calls == 1
    assert len(provider.prompts[0].split("PDF TEXT:\n", 1)[1]) <= 15_000
    stored = db_session.query(ParsedSyllabus).one()
    assert (
        len(db_session.query(SyllabusUnit).filter_by(syllabus_id=stored.id).all()) == 5
    )


def test_parse_retries_once_for_invalid_json(client, db_session, monkeypatch):
    user = _owner(db_session)
    provider = FakeSyllabusProvider(
        [
            "not JSON",
            {"course_title": "Natural Language Processing", "units": UNIT_DATA},
        ]
    )
    monkeypatch.setattr(
        "app.routers.syllabus.extract_pdf_text", lambda *_args, **_kwargs: PDF_TEXT
    )
    monkeypatch.setattr(
        "app.routers.syllabus.get_syllabus_provider", lambda *_: provider
    )

    response = _upload(client, user)

    assert response.status_code == 200, response.text
    assert provider.calls == 2
    assert "previous response was invalid" in provider.prompts[1]


def test_scanned_pdf_returns_422_without_calling_provider(
    client, db_session, monkeypatch
):
    user = _owner(db_session)
    provider_calls = []

    def reject_scanned(*_args, **_kwargs):
        from app.services.syllabus.ai_parser import ScannedSyllabusError

        raise ScannedSyllabusError("Scanned PDF, no readable text.")

    monkeypatch.setattr("app.routers.syllabus.extract_pdf_text", reject_scanned)
    monkeypatch.setattr(
        "app.routers.syllabus.get_syllabus_provider",
        lambda *_: provider_calls.append("called"),
    )

    response = _upload(client, user)

    assert response.status_code == 422
    assert response.json()["detail"] == "Scanned PDF, no readable text."
    assert provider_calls == []


def test_private_upload_returns_403_before_extraction_or_provider_call(
    client, db_session, monkeypatch
):
    user = _owner(db_session)
    calls = []
    monkeypatch.setattr(
        "app.routers.syllabus.extract_pdf_text",
        lambda *_args, **_kwargs: calls.append("extract"),
    )
    monkeypatch.setattr(
        "app.routers.syllabus.get_syllabus_provider",
        lambda *_: calls.append("provider"),
    )

    response = _upload(client, user, is_private=True)

    assert response.status_code == 403
    assert (
        response.json()["detail"]
        == "Make this syllabus non-private to parse it with AI."
    )
    assert calls == []


def test_syllabus_unit_can_be_corrected_and_deleted(client, db_session):
    user = _owner(db_session)
    syllabus = ParsedSyllabus(
        user_id=user.id,
        course_title="Natural Language Processing",
        filename="course.pdf",
        generator="groq:gpt-oss-120b",
    )
    syllabus.units = [
        SyllabusUnit(
            position=0,
            number="I",
            title="Wrong title",
            topics=["Wrong topic"],
        )
    ]
    db_session.add(syllabus)
    db_session.commit()
    unit = syllabus.units[0]
    unit_id = unit.id
    headers = {"Authorization": f"Bearer {access_token_for(user.id)}"}
    url = f"/syllabi/ai-{syllabus.id}/units/{unit_id}"

    updated = client.patch(
        url,
        headers=headers,
        json={"title": "Correct title", "topics": ["Correct topic"]},
    )

    assert updated.status_code == 200
    assert updated.json()["title"] == "Correct title"
    assert updated.json()["topics"] == ["Correct topic"]
    removed = client.patch(url, headers=headers, json={"delete": True})
    assert removed.status_code == 200
    assert removed.json()["deleted"] is True
    db_session.expire_all()
    assert db_session.get(SyllabusUnit, unit_id) is None


def test_unit_quiz_returns_ten_questions_and_repeat_generates_new_quiz(
    client, db_session, monkeypatch
):
    user = _owner(db_session)
    syllabus = ParsedSyllabus(
        user_id=user.id,
        course_title="Natural Language Processing",
        filename="course.pdf",
        generator="groq:gpt-oss-120b",
    )
    syllabus.units = [
        SyllabusUnit(
            position=0,
            number="I",
            title="Unit I: Text Processing",
            topics=["Tokenization", "stemming", "TF-IDF"],
        )
    ]
    db_session.add(syllabus)
    db_session.commit()
    unit = syllabus.units[0]
    provider = FakeQuizProvider(unit.id)
    monkeypatch.setattr("app.routers.quizzes._provider", lambda: provider)
    headers = {"Authorization": f"Bearer {access_token_for(user.id)}"}
    url = f"/syllabi/ai-{syllabus.id}/units/{unit.id}/quiz"

    first = client.post(url, headers=headers)
    second = client.post(url, headers=headers)

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert first.json()["produced"] == second.json()["produced"] == 10
    assert first.json()["generator"] == "groq:gpt-oss-120b"
    assert first.json()["id"] != second.json()["id"]
    quizzes = db_session.query(Quiz).order_by(Quiz.id).all()
    assert len(quizzes) == 2
    questions = (
        db_session.query(Question).filter(Question.quiz_id == quizzes[0].id).all()
    )
    assert len(questions) == 10
    assert all(
        question.options["choices"][question.options["correct_index"]]
        == question.answer
        for question in questions
    )
    assert provider.calls == 2
    quiz_page = client.get(f"/quizzes/{first.json()['id']}", headers=headers)
    assert quiz_page.status_code == 200


def test_provider_failure_returns_sanitized_real_reason(
    client, db_session, monkeypatch
):
    user = _owner(db_session)
    monkeypatch.setattr(
        "app.routers.syllabus.extract_pdf_text", lambda *_args, **_kwargs: PDF_TEXT
    )

    class FailedProvider:
        history = [
            {
                "provider": "groq",
                "reason": "provider_error",
                "message": "Groq returned HTTP 503",
            }
        ]
        skipped = []

        def generate_json(self, *_args, **_kwargs):
            from app.services.rag.providers import ProviderUnavailableError

            raise ProviderUnavailableError("All configured providers are unavailable.")

    monkeypatch.setattr(
        "app.routers.syllabus.get_syllabus_provider", lambda *_: FailedProvider()
    )

    response = _upload(client, user)

    assert response.status_code == 503
    assert "Groq returned HTTP 503" in response.json()["detail"]
