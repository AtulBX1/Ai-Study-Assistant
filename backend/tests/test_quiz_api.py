"""Fake-only quiz API routing, quotas, and owner-isolation tests."""

from types import SimpleNamespace

from app.models import Chunk, Document, Question, Quiz, User
from app.routers import quizzes
from app.services.quiz.generation import StructuredOutputError
from app.services.quiz.schemas import QuizQuestion
from app.services.rag.providers import ProviderUnavailableError
from tests.conftest import access_token_for


def _user(db, email: str) -> User:
    user = User(email=email, full_name=email, password_hash="unused")
    db.add(user)
    db.flush()
    return user


def _headers(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {access_token_for(user.id)}"}


def _source_question(chunk: Chunk, *, answer: str, evidence: str, question: str):
    return QuizQuestion(
        question=question,
        type="short_answer",
        correct_answer=answer,
        evidence=evidence,
        explanation=evidence,
        source_chunk_id=chunk.id,
        page=chunk.page,
        difficulty="medium",
        engine="offline",
    )


def test_quiz_ownership_isolation(client, db_session):
    owner = _user(db_session, "quiz-owner@example.test")
    other = _user(db_session, "quiz-other@example.test")
    quiz = Quiz(owner_id=owner.id, title="Owned quiz", engine="offline")
    db_session.add(quiz)
    db_session.commit()

    response = client.get(f"/quizzes/{quiz.id}", headers=_headers(other))

    assert response.status_code == 404


def test_private_auto_routes_to_offline_without_provider(
    client, db_session, monkeypatch
):
    user = _user(db_session, "quiz-private@example.test")
    document = Document(
        owner_id=user.id,
        title="Private notes",
        status="ready",
        is_private=True,
    )
    db_session.add(document)
    db_session.flush()
    chunk = Chunk(
        doc_id=document.id,
        page=4,
        page_start=4,
        page_end=4,
        text="The Python Software Foundation maintains the Python language.",
        token_count=9,
        chunk_index=0,
    )
    db_session.add(chunk)
    db_session.commit()
    question = _source_question(
        chunk,
        answer="Python Software Foundation",
        evidence="The Python Software Foundation maintains the Python language.",
        question="Which foundation maintains the Python language?",
    )

    class FakeOffline:
        qa_model = staticmethod(lambda *_: "Python Software Foundation")

        def generate(self, *_args, **_kwargs):
            return [question]

    def forbidden_provider():
        raise AssertionError("Private source reached an AI provider")

    monkeypatch.setattr(quizzes, "ClassicEngine", FakeOffline)
    monkeypatch.setattr(quizzes, "_provider", forbidden_provider)
    search_calls = []
    monkeypatch.setattr(
        "app.services.web_search.search_web",
        lambda *args, **kwargs: search_calls.append(args) or ([], None),
    )
    response = client.post(
        "/quizzes",
        headers=_headers(user),
        json={
            "title": "Private quiz",
            "document_ids": [document.id],
            "engine": "auto",
            "question_types": ["short_answer"],
            "count": 1,
            "use_web_search": True,
        },
    )

    assert response.status_code == 201, response.text
    result = response.json()
    assert result["engine"] == "auto"
    assert result["report"]["fallback_reason"] == "private_document"
    assert search_calls == []
    assert result["report"]["by_type"]["short_answer"] == {
        "requested": 1,
        "produced": 1,
        "reject_reasons": {},
    }
    quiz_id = result["id"]
    headers = _headers(user)
    quiz_response = client.get(f"/quizzes/{quiz_id}", headers=headers)
    item = quiz_response.json()["questions"][0]
    assert item["engine"] == "offline"
    assert "correct_answer" not in item
    attempt = client.post(f"/quizzes/{quiz_id}/attempts", headers=headers).json()
    submission = client.post(
        f"/quizzes/{quiz_id}/attempts/{attempt['attempt_id']}/submit",
        headers=headers,
        json={"answers": [{"question_id": item["id"], "answer": "incorrect"}]},
    )
    assert submission.status_code == 200
    assert submission.json()["score"] == 0


def test_ai_engine_rejects_private_documents_without_calling_provider(
    client, db_session, monkeypatch
):
    user = _user(db_session, "quiz-private-ai@example.test")
    document = Document(
        owner_id=user.id,
        title="Private notes",
        status="ready",
        is_private=True,
    )
    db_session.add(document)
    db_session.flush()
    db_session.add(
        Chunk(
            doc_id=document.id,
            page=1,
            page_start=1,
            page_end=1,
            text="Python language supports indentation in its standard code syntax.",
            token_count=10,
            chunk_index=0,
        )
    )
    db_session.commit()

    def forbidden_provider():
        raise AssertionError("Private source reached an AI provider")

    monkeypatch.setattr(quizzes, "_provider", forbidden_provider)
    response = client.post(
        "/quizzes",
        headers=_headers(user),
        json={
            "document_ids": [document.id],
            "engine": "ai",
            "question_types": ["short_answer"],
            "count": 1,
        },
    )

    assert response.status_code == 422
    assert "private documents" in response.json()["detail"]["message"].lower()


def test_offline_quiz_reports_round_robin_type_quotas(client, db_session, monkeypatch):
    user = _user(db_session, "quiz-quotas@example.test")
    document = Document(owner_id=user.id, title="NLP notes", status="ready")
    db_session.add(document)
    db_session.flush()
    chunk = Chunk(
        doc_id=document.id,
        page=1,
        page_start=1,
        page_end=1,
        text=(
            "Python language supports indentation in its standard code syntax. "
            "Java language compiles many source files into portable bytecode. "
            "Ruby language provides concise syntax for dynamic applications."
        ),
        token_count=28,
        chunk_index=0,
    )
    db_session.add(chunk)
    db_session.commit()
    items = [
        _source_question(
            chunk,
            answer="Python language",
            evidence=(
                "Python language supports indentation in its standard code syntax."
            ),
            question="Which language supports indentation in its standard code syntax?",
        ),
        _source_question(
            chunk,
            answer="Java language",
            evidence=(
                "Java language compiles many source files into portable bytecode."
            ),
            question=(
                "Which language compiles many source files into portable bytecode?"
            ),
        ),
        QuizQuestion(
            question=(
                "Fill in the blank: The _____ provides concise syntax "
                "for dynamic applications."
            ),
            type="fill_in_the_blank",
            correct_answer="Ruby language",
            evidence="Ruby language provides concise syntax for dynamic applications.",
            explanation=(
                "Ruby language provides concise syntax for dynamic applications."
            ),
            source_chunk_id=chunk.id,
            page=1,
            difficulty="medium",
            engine="offline",
        ),
    ]

    class FakeOffline:
        qa_model = staticmethod(
            lambda question, _: (
                "Python language"
                if "supports indentation" in question
                else "Java language"
            )
        )

        def generate(self, *_args, **_kwargs):
            return items

    monkeypatch.setattr(quizzes, "ClassicEngine", FakeOffline)
    monkeypatch.setattr(quizzes, "embedding_similarity", lambda *_args: 0.0)
    monkeypatch.setattr(
        quizzes,
        "_provider",
        lambda: (_ for _ in ()).throw(AssertionError("Offline requested provider")),
    )
    response = client.post(
        "/quizzes",
        headers=_headers(user),
        json={
            "document_ids": [document.id],
            "engine": "offline",
            "question_types": ["short_answer", "fill_in_the_blank"],
            "count": 3,
        },
    )

    assert response.status_code == 201, response.text
    report = response.json()["report"]
    assert report["by_type"]["short_answer"]["requested"] == 2
    assert report["by_type"]["short_answer"]["produced"] == 2
    assert report["by_type"]["fill_in_the_blank"]["requested"] == 1
    assert report["by_type"]["fill_in_the_blank"]["produced"] == 1
    assert response.json()["questions"] == 3


def test_all_question_types_survive_offline_and_fake_ai_api_batches(
    client, db_session, monkeypatch
):
    user = _user(db_session, "all-types@example.test")
    document = Document(owner_id=user.id, title="Types", status="ready")
    db_session.add(document)
    db_session.flush()
    sentences = [
        "The Python language supports indentation for clear code blocks.",
        "Java compiles source files into portable bytecode for applications.",
        "Ruby provides concise syntax for dynamic web applications.",
        "Kotlin supports interoperable development on the JVM platform.",
    ]
    chunk = Chunk(
        doc_id=document.id,
        page=1,
        page_start=1,
        page_end=1,
        text=" ".join(sentences),
        token_count=40,
        chunk_index=0,
    )
    db_session.add(chunk)
    db_session.commit()
    candidates = {
        "multiple_choice": QuizQuestion(
            question="Which language supports indentation for clear code blocks?",
            type="multiple_choice",
            options=["Python language", "Java", "Ruby", "Kotlin"],
            correct_answer="Python language",
            evidence=sentences[0],
            explanation=sentences[0],
            source_chunk_id=chunk.id,
            page=1,
            difficulty="medium",
            engine="offline",
        ),
        "true_false": QuizQuestion(
            question=(
                "True or false: The Python language supports indentation "
                "for clear code blocks."
            ),
            type="true_false",
            options=["True", "False"],
            correct_answer="True",
            evidence=sentences[0],
            explanation=sentences[0],
            source_chunk_id=chunk.id,
            page=1,
            difficulty="medium",
            engine="offline",
        ),
        "fill_in_the_blank": QuizQuestion(
            question=(
                "Fill in the blank: _____ provides concise syntax for "
                "dynamic web applications."
            ),
            type="fill_in_the_blank",
            correct_answer="Ruby",
            evidence=sentences[2],
            explanation=sentences[2],
            source_chunk_id=chunk.id,
            page=1,
            difficulty="medium",
            engine="offline",
        ),
        "short_answer": QuizQuestion(
            question="Which language compiles source files into portable bytecode?",
            type="short_answer",
            correct_answer="Java",
            evidence=sentences[1],
            explanation=sentences[1],
            source_chunk_id=chunk.id,
            page=1,
            difficulty="medium",
            engine="offline",
        ),
    }
    monkeypatch.setattr(quizzes, "embedding_similarity", lambda *_args: 0.0)
    monkeypatch.setattr("app.nlp.preprocessing._spacy_model", lambda: None)

    class FakeEngine:
        qa_model = staticmethod(
            lambda question, _source: (
                "Python language" if "indentation" in question else "Java"
            )
        )

        def __init__(self, provider=None):
            self.provider = provider

        def generate(self, _chunk, *, type_cycle, **_kwargs):
            return [candidates[kind].model_copy(deep=True) for kind in type_cycle]

    monkeypatch.setattr(quizzes, "ClassicEngine", FakeEngine)
    monkeypatch.setattr(quizzes, "LLMEngine", FakeEngine)
    monkeypatch.setattr(
        quizzes, "_provider", lambda: SimpleNamespace(name="fake-provider")
    )
    for engine in ("offline", "ai"):
        response = client.post(
            "/quizzes",
            headers=_headers(user),
            json={
                "document_ids": [document.id],
                "engine": engine,
                "count": 4,
                "question_types": list(candidates),
            },
        )
        assert response.status_code == 201, response.text
        report = response.json()["report"]["by_type"]
        assert set(report) == set(candidates)
        assert all(row["requested"] == row["produced"] == 1 for row in report.values())
        assert all(row["reject_reasons"] == {} for row in report.values())
        detail = client.get(f"/quizzes/{response.json()['id']}", headers=_headers(user))
        assert detail.status_code == 200
        assert {question["type"] for question in detail.json()["questions"]} == set(
            candidates
        )


def test_auto_uses_ai_then_offline_for_shortfall(client, db_session, monkeypatch):
    user = _user(db_session, "quiz-auto-topup@example.test")
    document = Document(owner_id=user.id, title="NLP notes", status="ready")
    db_session.add(document)
    db_session.flush()
    chunk = Chunk(
        doc_id=document.id,
        page=1,
        page_start=1,
        page_end=1,
        text=(
            "Python language supports indentation in its standard code syntax. "
            "Java language compiles many source files into portable bytecode."
        ),
        token_count=20,
        chunk_index=0,
    )
    db_session.add(chunk)
    db_session.commit()
    ai_question = _source_question(
        chunk,
        answer="Python language",
        evidence="Python language supports indentation in its standard code syntax.",
        question="Which language supports indentation in its standard code syntax?",
    )
    ai_question.engine = "ai"
    ai_question.provider = "fake-provider"
    offline_question = _source_question(
        chunk,
        answer="Java language",
        evidence="Java language compiles many source files into portable bytecode.",
        question="Which language compiles many source files into portable bytecode?",
    )
    calls = []

    class FakeAI:
        def __init__(self, _provider):
            self.provider = _provider

        def generate(self, *_args, **_kwargs):
            calls.append("ai")
            return [ai_question]

    class FakeOffline:
        qa_model = staticmethod(
            lambda question, _: (
                "Python language"
                if "supports indentation" in question
                else "Java language"
            )
        )

        def generate(self, *_args, **_kwargs):
            calls.append("offline")
            return [offline_question]

    monkeypatch.setattr(quizzes, "_provider", lambda: object())
    monkeypatch.setattr(quizzes, "LLMEngine", FakeAI)
    monkeypatch.setattr(quizzes, "ClassicEngine", FakeOffline)
    monkeypatch.setattr(quizzes, "embedding_similarity", lambda *_args: 0.0)
    response = client.post(
        "/quizzes",
        headers=_headers(user),
        json={
            "document_ids": [document.id],
            "engine": "auto",
            "question_types": ["short_answer"],
            "count": 2,
        },
    )

    assert response.status_code == 201, response.text
    assert calls == ["ai", "offline"]
    assert response.json()["report"]["by_type"]["short_answer"]["produced"] == 2
    questions = (
        db_session.query(Question).filter_by(quiz_id=response.json()["id"]).all()
    )
    assert {item.engine for item in questions} == {"ai", "offline"}
    assert {item.options["provider"] for item in questions} == {
        "fake-provider",
        None,
    }


def test_ai_only_non_private_does_not_fall_back_offline(
    client, db_session, monkeypatch
):
    user = _user(db_session, "quiz-ai-only@example.test")
    document = Document(owner_id=user.id, title="NLP notes", status="ready")
    db_session.add(document)
    db_session.flush()
    chunk = Chunk(
        doc_id=document.id,
        page=1,
        page_start=1,
        page_end=1,
        text="Python language supports indentation in its standard code syntax.",
        token_count=10,
        chunk_index=0,
    )
    db_session.add(chunk)
    db_session.commit()
    ai_question = _source_question(
        chunk,
        answer="Python language",
        evidence="Python language supports indentation in its standard code syntax.",
        question="Which language supports indentation in its standard code syntax?",
    )
    ai_question.engine = "ai"
    ai_question.provider = "fake-provider"
    calls = []

    class FakeAI:
        def __init__(self, _provider):
            self.provider = _provider

        def generate(self, *_args, **_kwargs):
            calls.append("ai")
            return [ai_question]

    class ForbiddenOffline:
        qa_model = staticmethod(lambda *_: "Python language")

        def generate(self, *_args, **_kwargs):
            raise AssertionError("AI-only generation called the offline engine")

    monkeypatch.setattr(quizzes, "_provider", lambda: object())
    monkeypatch.setattr(quizzes, "LLMEngine", FakeAI)
    monkeypatch.setattr(quizzes, "ClassicEngine", ForbiddenOffline)
    monkeypatch.setattr(quizzes, "embedding_similarity", lambda *_args: 0.0)
    response = client.post(
        "/quizzes",
        headers=_headers(user),
        json={
            "document_ids": [document.id],
            "engine": "ai",
            "question_types": ["short_answer"],
            "question_count": 1,
        },
    )

    assert response.status_code == 201, response.text
    assert response.json()["engine"] == "ai"
    assert calls == ["ai"]
    question = db_session.query(Question).filter_by(quiz_id=response.json()["id"]).one()
    assert question.engine == "ai"
    assert question.options["provider"] == "fake-provider"


def test_ai_provider_failure_falls_back_offline_and_reports_exact_reason(
    client, db_session, monkeypatch
):
    user = _user(db_session, "quiz-ai-provider-failure@example.test")
    document = Document(owner_id=user.id, title="NLP notes", status="ready")
    db_session.add(document)
    db_session.flush()
    chunk = Chunk(
        doc_id=document.id,
        page=1,
        page_start=1,
        page_end=1,
        text="Python language supports indentation in its standard code syntax.",
        token_count=10,
        chunk_index=0,
    )
    db_session.add(chunk)
    db_session.commit()
    offline_question = _source_question(
        chunk,
        answer="Python language",
        evidence="Python language supports indentation in its standard code syntax.",
        question="Which language supports indentation in its standard code syntax?",
    )
    calls = []

    class FakeProvider:
        history = []

    class FailedAI:
        def __init__(self, provider):
            self.provider = provider

        def generate(self, *_args, **_kwargs):
            calls.append("ai")
            self.provider.history.append(
                {"provider": "gemini", "message": "Gemini server error: 503"}
            )
            raise StructuredOutputError("Invalid provider output.", parse_failures=1)

    class FakeOffline:
        qa_model = staticmethod(lambda *_: "Python language")

        def generate(self, *_args, **_kwargs):
            calls.append("offline")
            return [offline_question]

    monkeypatch.setattr(quizzes, "_provider", lambda: FakeProvider())
    monkeypatch.setattr(quizzes, "LLMEngine", FailedAI)
    monkeypatch.setattr(quizzes, "ClassicEngine", FakeOffline)
    monkeypatch.setattr(quizzes, "embedding_similarity", lambda *_args: 0.0)

    response = client.post(
        "/quizzes",
        headers=_headers(user),
        json={
            "document_ids": [document.id],
            "engine": "ai",
            "question_types": ["short_answer"],
            "count": 1,
        },
    )

    assert response.status_code == 201, response.text
    result = response.json()
    assert result["report"]["provider_error"] == "Gemini server error: 503"
    assert result["report"]["fallback_reason"] == "ai_generation_failed"
    assert result["report"]["by_type"]["short_answer"]["produced"] == 1
    assert calls == ["ai", "offline"]
    detail = client.get(f"/quizzes/{result['id']}", headers=_headers(user))
    assert detail.status_code == 200
    assert detail.json()["questions"][0]["engine"] == "offline"


def test_ai_rate_limit_cooldown_falls_back_with_last_provider_reason(
    client, db_session, monkeypatch
):
    user = _user(db_session, "quiz-ai-rate-limit-cooldown@example.test")
    document = Document(owner_id=user.id, title="NLP notes", status="ready")
    db_session.add(document)
    db_session.flush()
    chunk = Chunk(
        doc_id=document.id,
        page=1,
        page_start=1,
        page_end=1,
        text="Python language supports indentation in its standard code syntax.",
        token_count=10,
        chunk_index=0,
    )
    db_session.add(chunk)
    db_session.commit()
    offline_question = _source_question(
        chunk,
        answer="Python language",
        evidence="Python language supports indentation in its standard code syntax.",
        question="Which language supports indentation in its standard code syntax?",
    )

    class CoolingProvider:
        history = []
        skipped = [{"provider": "gemini", "reason": "cooldown"}]
        last_error_type = "RateLimitError"
        last_error_message = "Gemini rate limit (429) encountered."

    class FailedAI:
        def __init__(self, provider):
            self.provider = provider

        def generate(self, *_args, **_kwargs):
            raise ProviderUnavailableError("All configured providers are unavailable.")

    class FakeOffline:
        qa_model = staticmethod(lambda *_: "Python language")

        def generate(self, *_args, **_kwargs):
            return [offline_question]

    monkeypatch.setattr(quizzes, "_provider", lambda: CoolingProvider())
    monkeypatch.setattr(quizzes, "LLMEngine", FailedAI)
    monkeypatch.setattr(quizzes, "ClassicEngine", FakeOffline)
    monkeypatch.setattr(quizzes, "embedding_similarity", lambda *_args: 0.0)

    response = client.post(
        "/quizzes",
        headers=_headers(user),
        json={
            "document_ids": [document.id],
            "engine": "ai",
            "question_types": ["short_answer"],
            "count": 1,
        },
    )

    assert response.status_code == 201, response.text
    result = response.json()
    assert result["report"]["provider_error"] == "Gemini rate limit (429) encountered."
    assert result["report"]["fallback_reason"] == "ai_generation_failed"
    assert result["report"]["by_type"]["short_answer"]["produced"] == 1


def test_auto_builds_ten_mixed_questions_with_ai_first_then_offline(
    client, db_session, monkeypatch
):
    user = _user(db_session, "quiz-ten-mixed@example.test")
    document = Document(
        owner_id=user.id,
        title="Twenty-page NLP notes",
        status="ready",
        is_private=False,
    )
    db_session.add(document)
    db_session.flush()
    chunks = [
        Chunk(
            doc_id=document.id,
            page=page,
            page_start=page,
            page_end=page,
            text=("The Python language supports indentation for clear code blocks."),
            token_count=10,
            chunk_index=page - 1,
        )
        for page in range(1, 21)
    ]
    db_session.add_all(chunks)
    db_session.commit()

    def candidate(kind, chunk, engine):
        evidence = "The Python language supports indentation for clear code blocks."
        common = {
            "source_chunk_id": chunk.id,
            "page": chunk.page,
            "difficulty": "medium",
            "engine": engine,
            "evidence": evidence,
            "explanation": evidence,
        }
        data = {
            "multiple_choice": {
                "question": (
                    "Which language supports indentation for clear code blocks?"
                ),
                "options": [
                    "Python language",
                    "Java language",
                    "Ruby language",
                    "Kotlin language",
                ],
                "correct_answer": "Python language",
            },
            "true_false": {
                "question": (
                    "True or false: The Python language supports indentation "
                    "for clear code blocks."
                ),
                "options": ["True", "False"],
                "correct_answer": "True",
            },
            "fill_in_the_blank": {
                "question": (
                    "Fill in the blank: The Python language supports _____ "
                    "for clear code blocks."
                ),
                "correct_answer": "indentation",
            },
            "short_answer": {
                "question": (
                    "Which language supports indentation for clear code blocks?"
                ),
                "correct_answer": "Python language",
            },
        }[kind]
        return QuizQuestion(type=kind, **common, **data)

    class FakeAI:
        def __init__(self, provider):
            self.provider = provider
            self.calls = 0

        def generate(self, chunk, *, type_cycle, **_kwargs):
            self.calls += 1
            if self.calls > 8:
                return []
            return [candidate(type_cycle[0], chunk, "ai")]

    class FakeOffline:
        qa_model = staticmethod(lambda *_args: "Python language")

        def generate(self, chunk, *, type_cycle, question_quota, **_kwargs):
            return [
                candidate(kind, chunk, "offline")
                for kind in type_cycle[:question_quota]
            ]

    monkeypatch.setattr(quizzes, "_provider", lambda: SimpleNamespace(name="fake"))
    monkeypatch.setattr(quizzes, "LLMEngine", FakeAI)
    monkeypatch.setattr(quizzes, "ClassicEngine", FakeOffline)
    monkeypatch.setattr(
        quizzes,
        "validate_generated",
        lambda *_args, **_kwargs: (True, "valid"),
    )
    monkeypatch.setattr(quizzes, "embedding_similarity", lambda *_args: 0.0)

    response = client.post(
        "/quizzes",
        headers=_headers(user),
        json={
            "document_ids": [document.id],
            "engine": "auto",
            "count": 10,
            "question_types": [
                "multiple_choice",
                "true_false",
                "fill_in_the_blank",
                "short_answer",
            ],
        },
    )

    assert response.status_code == 201, response.text
    result = client.get(
        f"/quizzes/{response.json()['id']}", headers=_headers(user)
    ).json()
    questions = result["questions"]
    assert len(questions) == 10
    assert sum(question["engine"] == "ai" for question in questions) >= 8
    assert {question["type"] for question in questions} == {
        "multiple_choice",
        "true_false",
        "fill_in_the_blank",
        "short_answer",
    }
    assert all(question["page"] >= 1 for question in questions)
    assert all(question["evidence"] for question in questions)
    for question in questions:
        if question["type"] == "multiple_choice":
            assert len(set(question["options"])) == len(question["options"])


def test_public_web_quiz_items_are_saved_with_matching_quotes_and_urls(
    client, db_session, monkeypatch
):
    user = _user(db_session, "quiz-web@example.test")
    document = Document(
        owner_id=user.id,
        title="Public notes",
        status="ready",
        is_private=False,
    )
    db_session.add(document)
    db_session.flush()
    chunk = Chunk(
        doc_id=document.id,
        page=1,
        page_start=1,
        page_end=1,
        text="The Python Software Foundation maintains the Python language.",
        token_count=9,
        chunk_index=0,
    )
    db_session.add(chunk)
    db_session.commit()
    note_question = _source_question(
        chunk,
        answer="Python Software Foundation",
        evidence="The Python Software Foundation maintains the Python language.",
        question="Which foundation maintains the Python language?",
    )

    class FakeOffline:
        qa_model = staticmethod(lambda *_: "Python Software Foundation")

        def generate(self, *_args, **_kwargs):
            return [note_question]

    source = {
        "title": "Python reference",
        "url": "https://example.test/python",
        "domain": "example.test",
        "snippet": "The Python Foundation supports open source language development.",
    }
    monkeypatch.setattr(quizzes, "ClassicEngine", FakeOffline)
    monkeypatch.setattr(
        "app.services.web_search.search_web", lambda *_args: ([source], None)
    )
    response = client.post(
        "/quizzes",
        headers=_headers(user),
        json={
            "document_ids": [document.id],
            "engine": "offline",
            "question_types": ["short_answer"],
            "count": 1,
            "use_web_search": True,
        },
    )
    assert response.status_code == 201, response.text
    quiz_id = response.json()["id"]
    quiz = client.get(f"/quizzes/{quiz_id}", headers=_headers(user)).json()
    web_question = next(
        item for item in quiz["questions"] if item["source_type"] == "web"
    )
    assert web_question["source_page_url"] == source["url"]
    assert web_question["explanation"] is None
    assert web_question["evidence"] is None
    assert quiz["report"]["web_questions"][0]["url"] == source["url"]
    assert "quote" not in quiz["report"]["web_questions"][0]
    attempt = client.post(f"/quizzes/{quiz_id}/attempts", headers=_headers(user)).json()
    submitted = client.post(
        f"/quizzes/{quiz_id}/attempts/{attempt['attempt_id']}/submit",
        headers=_headers(user),
        json={
            "answers": [
                {"question_id": web_question["id"], "answer": source["snippet"]}
            ]
        },
    )
    assert submitted.status_code == 200
    result = submitted.json()["results"][0]
    assert result["source_page_url"] == source["url"]
    assert result["source_quote"] == source["snippet"]
