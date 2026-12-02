"""Authenticated, owner-scoped quiz generation and attempt endpoints."""

import logging
from collections import Counter, defaultdict
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.dependencies.auth import DatabaseSession, get_current_user
from app.models import (
    AttemptAnswer,
    Chunk,
    ChunkTopic,
    Document,
    DocumentKeyTerm,
    DocumentPage,
    Question,
    Quiz,
    QuizAttempt,
    Syllabus,
    SyllabusTopic,
    TopicStat,
    User,
)
from app.services.quiz.exam_export import export_docx, export_pdf
from app.services.quiz.generation import (
    LLMEngine,
    StructuredOutputError,
    shuffle_multiple_choice_options,
)
from app.services.quiz.grading import grade_answer, weak_question_ids
from app.services.quiz.schemas import GenerationRequest, QuizQuestion
from app.services.rag.providers import (
    ProviderError,
    ProviderUnavailableError,
    RateLimitError,
    redact_secrets,
)
from app.services.syllabus import descendant_topic_ids, syllabus_note_document_ids

router = APIRouter(prefix="/quizzes", tags=["quizzes"])
AuthenticatedUser = Annotated[User, Depends(get_current_user)]
logger = logging.getLogger(__name__)


class AnswerItem(BaseModel):
    question_id: int = Field(gt=0)
    answer: str = Field(default="", max_length=2000)
    answer_index: int | None = Field(default=None, ge=0, le=3)


class SubmitAnswers(BaseModel):
    answers: list[AnswerItem] = Field(min_length=1, max_length=100)


def _quiz_or_404(db: Session, quiz_id: int, owner_id: int) -> Quiz:
    quiz = db.scalar(select(Quiz).where(Quiz.id == quiz_id, Quiz.owner_id == owner_id))
    if quiz is None:
        raise HTTPException(status_code=404, detail="Quiz not found.")
    return quiz


def _source_topic(
    question: Question,
    chunks: dict[int, Chunk],
    terms_by_document: dict[int, list[DocumentKeyTerm]],
) -> str:
    """Prefer a source section or key term to a generated topic label."""
    chunk = chunks.get(question.source_chunk_id)
    if chunk is not None:
        section = (chunk.section or "").strip()
        if section:
            return section
        matching_terms = [
            term.term
            for term in terms_by_document.get(chunk.doc_id, [])
            if chunk.page_start <= term.page <= chunk.page_end
            and term.term.casefold() in chunk.text.casefold()
        ]
        if matching_terms:
            return max(matching_terms, key=lambda value: (len(value), value.casefold()))
    return question.topic or "General"


def _provider(*, local_only: bool = False) -> Any:
    settings = get_settings()
    if not settings.allow_external_llm and not local_only:
        raise ProviderUnavailableError("External LLM use is disabled.")
    from app.services.feature_ai import feature_provider

    return feature_provider("quiz", local_only=local_only, settings=settings)


def _question_payload(
    question: Question, *, include_answer: bool = False
) -> dict[str, Any]:
    metadata = question.options if isinstance(question.options, dict) else {}
    options = metadata.get("choices") if metadata else question.options
    payload = {
        "id": question.id,
        "question": question.prompt,
        "type": question.type,
        "options": options,
        "explanation": (
            None if metadata.get("source_type") == "web" else question.explanation
        ),
        "evidence": (
            None
            if metadata.get("source_type") == "web"
            else metadata.get("evidence", question.explanation)
        ),
        "source_highlight": (
            None
            if metadata.get("source_type") == "web"
            else metadata.get("evidence", question.explanation)
        ),
        "source_chunk_id": question.source_chunk_id,
        "page": question.page,
        "difficulty": question.difficulty,
        "engine": question.engine,
        "topic": question.topic,
        "source_page_url": _question_source_url(question, metadata),
        "source_type": metadata.get("source_type", "notes"),
        "provider": metadata.get("provider"),
    }
    if include_answer:
        payload["correct_answer"] = question.answer
    return payload


def _question_source_url(question: Question, metadata: dict[str, Any]) -> str | None:
    if metadata.get("source_type") == "web":
        return metadata.get("source_url")
    if metadata.get("document_id"):
        return f"/documents/{metadata['document_id']}/pages/{question.page}"
    return None


def _top_rejections(rejects: Counter[str]) -> dict[str, int]:
    return dict(rejects.most_common(5))


def _generate_mcq_batch(
    engine: LLMEngine,
    chunks: list[Any],
    *,
    count: int,
    topic: str,
    subject: str,
    difficulty: str | None,
) -> tuple[list[QuizQuestion], list[Exception], Counter[str]]:
    """Make one batch request and at most one top-up request."""
    accepted: list[QuizQuestion] = []
    errors: list[Exception] = []
    rejections: Counter[str] = Counter()
    for _ in range(2):
        missing = count - len(accepted)
        if missing <= 0:
            break
        try:
            generated = engine.generate_multiple_choice(
                chunks,
                count=missing,
                topic=topic,
                subject=subject,
                difficulty=difficulty,
                prior_questions=[item.question for item in accepted],
            )
            accepted.extend(generated)
            rejections.update(engine.last_rejections)
        except StructuredOutputError as error:
            errors.append(error)
            if _ == 0:
                continue
            break
        except (
            RateLimitError,
            ProviderError,
            ProviderUnavailableError,
            ValueError,
            OSError,
        ) as error:
            errors.append(error)
            break
    return accepted[:count], errors, rejections


@router.post("", status_code=200)
def create_quiz(
    request: GenerationRequest, db: DatabaseSession, user: AuthenticatedUser
) -> dict[str, Any]:
    """Generate a topic-based MCQ quiz using a hosted language model."""
    scoped_topic_names: dict[int, str] = {}
    selected_topics: list[SyllabusTopic] = []
    syllabus_chunk_ids: set[int] | None = None
    if request.syllabus_id is not None:
        syllabus = db.scalar(
            select(Syllabus).where(
                Syllabus.id == request.syllabus_id, Syllabus.owner_id == user.id
            )
        )
        if syllabus is None:
            raise HTTPException(status_code=404, detail="Syllabus not found.")
        topic_query = select(SyllabusTopic).where(
            SyllabusTopic.syllabus_id == syllabus.id
        )
        if request.topic_ids:
            topic_query = topic_query.where(SyllabusTopic.id.in_(request.topic_ids))
        selected_topics = list(db.scalars(topic_query))
        if request.topic_ids and len(selected_topics) != len(set(request.topic_ids)):
            raise HTTPException(
                status_code=404, detail="One or more syllabus topics were not found."
            )
        scoped_ids = descendant_topic_ids(
            db, syllabus.id, [topic.id for topic in selected_topics]
        )
        all_topics = list(
            db.scalars(select(SyllabusTopic).where(SyllabusTopic.id.in_(scoped_ids)))
        )
        scoped_topic_names = {topic.id: topic.title for topic in all_topics}
        note_document_ids = syllabus_note_document_ids(syllabus)
        if note_document_ids and scoped_topic_names:
            syllabus_chunk_ids = set(
                db.scalars(
                    select(ChunkTopic.chunk_id)
                    .join(Chunk, ChunkTopic.chunk_id == Chunk.id)
                    .where(
                        ChunkTopic.topic_id.in_(scoped_topic_names),
                        ChunkTopic.source.in_(["auto", "manual"]),
                        Chunk.doc_id.in_(note_document_ids),
                    )
                )
            )
        else:
            syllabus_chunk_ids = set()
        if not syllabus_chunk_ids:
            raise HTTPException(
                status_code=422,
                detail=(
                    "No notes are mapped to this syllabus topic. Attach notes and "
                    "run mapping."
                ),
            )

    document_ids = request.document_ids
    if syllabus_chunk_ids:
        document_ids = list(
            db.scalars(
                select(Chunk.doc_id).where(Chunk.id.in_(syllabus_chunk_ids)).distinct()
            )
        )
    documents = list(
        db.scalars(
            select(Document).where(
                Document.id.in_(document_ids),
                Document.owner_id == user.id,
                Document.status == "ready",
            )
        )
    )
    if len(documents) != len(set(document_ids)):
        raise HTTPException(
            status_code=404, detail="One or more ready documents were not found."
        )
    if any(document.is_private for document in documents):
        raise HTTPException(
            status_code=403,
            detail="Make this document non-private to generate a quiz.",
        )
    if user.local_models_only:
        raise HTTPException(
            status_code=503,
            detail="Hosted quiz generation is unavailable in local-only mode.",
        )

    chunks_query = select(Chunk).where(Chunk.doc_id.in_([doc.id for doc in documents]))
    if syllabus_chunk_ids is not None:
        chunks_query = chunks_query.where(Chunk.id.in_(syllabus_chunk_ids))
    if request.chunk_ids:
        chunks_query = chunks_query.where(Chunk.id.in_(request.chunk_ids))
    if request.page_start:
        chunks_query = chunks_query.where(Chunk.page_end >= request.page_start)
    if request.page_end:
        chunks_query = chunks_query.where(Chunk.page_start <= request.page_end)
    chunks = list(
        db.scalars(chunks_query.order_by(Chunk.doc_id, Chunk.chunk_index).limit(250))
    )
    if request.chunk_ids and len(chunks) != len(set(request.chunk_ids)):
        raise HTTPException(
            status_code=404,
            detail="One or more chunks were not found in the selected documents.",
        )
    if not chunks:
        raise HTTPException(
            status_code=422, detail="No source chunks match the quiz selection."
        )

    if request.chapter:
        pages = list(
            db.scalars(
                select(DocumentPage)
                .where(DocumentPage.document_id.in_([doc.id for doc in documents]))
                .order_by(DocumentPage.document_id, DocumentPage.page_number)
            )
        )
        matched_ranges: dict[int, tuple[int, int]] = {}
        for document in documents:
            document_pages = [page for page in pages if page.document_id == document.id]
            headings = [
                (page.page_number, str(heading["text"]).strip())
                for page in document_pages
                for heading in page.headings or []
                if isinstance(heading, dict)
                and isinstance(heading.get("text"), str)
                and heading["text"].strip()
            ]
            for index, (first_page, heading) in enumerate(headings):
                if heading.casefold() != request.chapter.strip().casefold():
                    continue
                next_heading_page = next(
                    (
                        page_number
                        for page_number, _ in headings[index + 1 :]
                        if page_number > first_page
                    ),
                    None,
                )
                last_page = (
                    next_heading_page - 1
                    if next_heading_page is not None
                    else max(
                        (page.page_number for page in document_pages),
                        default=first_page,
                    )
                )
                matched_ranges[document.id] = (first_page, last_page)
                break
        if not matched_ranges:
            raise HTTPException(status_code=404, detail="Chapter not found.")
        chunks = [
            chunk
            for chunk in chunks
            if chunk.doc_id in matched_ranges
            and chunk.page_end >= matched_ranges[chunk.doc_id][0]
            and chunk.page_start <= matched_ranges[chunk.doc_id][1]
        ]
        if not chunks:
            raise HTTPException(
                status_code=422, detail="No source chunks match the chapter scope."
            )

    syllabus_topic_by_chunk: dict[int, list[int]] = defaultdict(list)
    if request.syllabus_id is not None:
        for chunk_id, topic_id in db.execute(
            select(ChunkTopic.chunk_id, ChunkTopic.topic_id)
            .where(
                ChunkTopic.chunk_id.in_([chunk.id for chunk in chunks]),
                ChunkTopic.topic_id.in_(scoped_topic_names),
                ChunkTopic.source.in_(["auto", "manual"]),
            )
            .order_by(ChunkTopic.chunk_id, ChunkTopic.score.desc())
        ):
            syllabus_topic_by_chunk[chunk_id].append(topic_id)

    topic = (
        request.chapter
        or (request.topics[0] if request.topics else None)
        or (selected_topics[0].title if selected_topics else None)
        or next((chunk.section.strip() for chunk in chunks if chunk.section), None)
    )
    if not topic:
        raise HTTPException(
            status_code=422,
            detail="Provide a topic or heading, or select a syllabus topic.",
        )
    subject = request.subject.strip() or documents[0].title
    generation_chunks = [
        SimpleNamespace(
            id=chunk.id,
            page=chunk.page,
            text=chunk.text,
            section=chunk.section,
        )
        for chunk in chunks[:8]
    ]
    chunks_by_id = {chunk.id: chunk for chunk in chunks}
    db.close()

    try:
        provider = _provider()
    except ProviderUnavailableError as error:
        raise HTTPException(
            status_code=503,
            detail={
                "message": str(error),
                "requested": request.count,
                "produced": 0,
            },
        ) from error
    engine = LLMEngine(provider)
    questions, errors, rejections = _generate_mcq_batch(
        engine,
        generation_chunks,
        count=request.count,
        topic=topic,
        subject=subject,
        difficulty=request.difficulty.value if request.difficulty else None,
    )

    provider_error: str | None = None
    if errors:
        history = getattr(provider, "history", [])
        latest = next(
            (entry for entry in reversed(history) if isinstance(entry, dict)), None
        )
        raw_message = (
            latest.get("message")
            if latest and isinstance(latest.get("message"), str)
            else str(errors[-1])
        )
        api_keys = [
            item.api_key
            for item in getattr(provider, "providers", [])
            if isinstance(getattr(item, "api_key", None), str)
        ]
        provider_error = " ".join(
            redact_secrets(raw_message, api_keys).replace("\n", " ").split()
        )[:500]
        logger.warning(
            "Hosted quiz generation failed provider=%s exception_class=%s message=%s",
            getattr(provider, "last_provider", "unknown") or "unknown",
            type(errors[-1]).__name__,
            provider_error,
        )

    shuffled: list[QuizQuestion] = []
    for question in questions[: request.count]:
        if request.difficulty and question.difficulty != request.difficulty:
            rejections["difficulty_mismatch"] += 1
            continue
        try:
            shuffle_multiple_choice_options(question)
        except ValueError:
            rejections["invalid_options"] += 1
            continue
        shuffled.append(question)

    if not shuffled:
        reason = provider_error or (
            "; ".join(f"{name}: {amount}" for name, amount in rejections.most_common(5))
            or "Hosted provider returned no valid questions."
        )
        raise HTTPException(
            status_code=503,
            detail={
                "message": f"AI quiz generation failed: {reason}",
                "requested": request.count,
                "produced": 0,
                "top_reject_reasons": _top_rejections(rejections),
            },
        )

    provider_name = shuffled[0].provider or getattr(provider, "last_provider", "")
    provider_instance = next(
        (
            item
            for item in getattr(provider, "providers", [])
            if getattr(item, "name", None) == provider_name
        ),
        provider,
    )
    model_name = (
        getattr(provider_instance, "model_name", None)
        or getattr(provider, "last_model", None)
        or "unknown"
    )
    normalized_model = str(model_name).removeprefix("openai/")
    if provider_name not in {"groq", "gemini"}:
        raise HTTPException(
            status_code=503,
            detail=f"Unsupported hosted quiz provider: {provider_name or 'unknown'}.",
        )
    generator_label = f"{provider_name}:{normalized_model}"
    produced = len(shuffled)
    report = {
        "accepted": produced,
        "requested": request.count,
        "produced": produced,
        "rejected": _top_rejections(rejections),
        "top_reject_reasons": _top_rejections(rejections),
        "attempted": engine.questions_returned + sum(rejections.values()),
        "requested_engine": "ai",
        "engines_used": ["ai"],
        "fallback_reason": None,
        "difficulty_mix": dict(Counter(item.difficulty.value for item in shuffled)),
        "by_type": {
            "multiple_choice": {
                "requested": request.count,
                "produced": produced,
                "reject_reasons": _top_rejections(rejections),
            }
        },
        "sources": {
            "your_notes": [
                {"document_title": document.title, "document_id": document.id}
                for document in documents
            ]
        },
        "generator": generator_label,
    }
    if provider_error:
        report["provider_error"] = provider_error
    quiz = Quiz(
        owner_id=user.id,
        title=request.title,
        source_document_id=documents[0].id,
        engine="ai",
        generator=generator_label,
        generation_report=report,
    )
    db.add(quiz)
    db.flush()
    persisted_questions: list[Question] = []
    for item in shuffled:
        source_chunk = chunks_by_id[item.source_chunk_id]
        matching_topic_id = next(
            (
                topic_id
                for topic_id in syllabus_topic_by_chunk.get(item.source_chunk_id, [])
                if scoped_topic_names.get(topic_id, "").casefold()
                == item.topic.casefold()
            ),
            None,
        )
        question_record = Question(
            quiz_id=quiz.id,
            type="multiple_choice",
            difficulty=item.difficulty.value,
            prompt=item.question,
            options={
                "choices": item.options,
                "correct_index": item.correct_index,
                "provider": item.provider or provider_name,
                "evidence": None,
                "document_id": source_chunk.doc_id,
            },
            answer=item.correct_answer,
            explanation=item.explanation,
            source_chunk_id=source_chunk.id,
            engine="ai",
            topic=item.topic,
            syllabus_topic_id=matching_topic_id,
            page=source_chunk.page,
        )
        db.add(question_record)
        persisted_questions.append(question_record)
    db.commit()
    return {
        "id": quiz.id,
        "title": quiz.title,
        "engine": quiz.engine,
        "generator": quiz.generator,
        "requested": request.count,
        "produced": produced,
        "questions": produced,
        "question_items": [_question_payload(item) for item in persisted_questions],
        "report": report,
    }


@router.get("")
def list_quizzes(
    db: DatabaseSession,
    user: AuthenticatedUser,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[dict[str, Any]]:
    quizzes = db.scalars(
        select(Quiz)
        .where(Quiz.owner_id == user.id)
        .order_by(Quiz.id.desc())
        .offset(offset)
        .limit(limit)
    )
    return [
        {
            "id": item.id,
            "title": item.title,
            "engine": item.engine,
            "generator": item.generator or item.generation_report.get("generator"),
            "generation_report": item.generation_report,
        }
        for item in quizzes
    ]


@router.get("/{quiz_id}")
def get_quiz(
    quiz_id: int, db: DatabaseSession, user: AuthenticatedUser
) -> dict[str, Any]:
    quiz = _quiz_or_404(db, quiz_id, user.id)
    questions = db.scalars(
        select(Question).where(Question.quiz_id == quiz.id).order_by(Question.id)
    )
    return {
        "id": quiz.id,
        "title": quiz.title,
        "engine": quiz.engine,
        "generator": quiz.generator or quiz.generation_report.get("generator"),
        "report": quiz.generation_report,
        "questions": [_question_payload(item) for item in questions],
    }


@router.get("/{quiz_id}/questions/{question_id}/explanation")
def question_explanation(
    quiz_id: int,
    question_id: int,
    db: DatabaseSession,
    user: AuthenticatedUser,
) -> dict[str, Any]:
    """Return the explanation and owner-scoped source page link."""
    quiz = _quiz_or_404(db, quiz_id, user.id)
    question = db.scalar(
        select(Question).where(
            Question.id == question_id,
            Question.quiz_id == quiz.id,
        )
    )
    if question is None:
        raise HTTPException(status_code=404, detail="Question not found.")
    metadata = question.options if isinstance(question.options, dict) else {}
    return {
        "question_id": question.id,
        "explanation": (
            None if metadata.get("source_type") == "web" else question.explanation
        ),
        "source_chunk_id": question.source_chunk_id,
        "page": question.page,
        "source_page_url": _question_source_url(question, metadata),
        "source_type": metadata.get("source_type", "notes"),
    }


@router.post("/{quiz_id}/attempts", status_code=201)
def start_attempt(
    quiz_id: int, db: DatabaseSession, user: AuthenticatedUser
) -> dict[str, int]:
    quiz = _quiz_or_404(db, quiz_id, user.id)
    attempt = QuizAttempt(quiz_id=quiz.id, user_id=user.id)
    db.add(attempt)
    db.commit()
    db.refresh(attempt)
    return {"attempt_id": attempt.id, "quiz_id": quiz.id}


@router.post("/{quiz_id}/attempts/{attempt_id}/submit")
def submit_answers(
    quiz_id: int,
    attempt_id: int,
    request: SubmitAnswers,
    db: DatabaseSession,
    user: AuthenticatedUser,
) -> dict[str, Any]:
    quiz = _quiz_or_404(db, quiz_id, user.id)
    attempt = db.scalar(
        select(QuizAttempt).where(
            QuizAttempt.id == attempt_id,
            QuizAttempt.quiz_id == quiz.id,
            QuizAttempt.user_id == user.id,
        )
    )
    if attempt is None:
        raise HTTPException(status_code=404, detail="Attempt not found.")
    questions = {
        item.id: item
        for item in db.scalars(select(Question).where(Question.quiz_id == quiz.id))
    }
    if any(item.question_id not in questions for item in request.answers):
        raise HTTPException(
            status_code=422, detail="Answer contains a question outside this quiz."
        )
    if len({item.question_id for item in request.answers}) != len(request.answers):
        raise HTTPException(
            status_code=422, detail="Each question may be answered only once."
        )
    existing = {item.question_id: item for item in attempt.answers}
    chunk_ids = {
        item.source_chunk_id
        for item in questions.values()
        if item.source_chunk_id is not None
    }
    source_chunks = (
        {
            chunk.id: chunk
            for chunk in db.scalars(select(Chunk).where(Chunk.id.in_(chunk_ids)))
        }
        if chunk_ids
        else {}
    )
    document_ids = {chunk.doc_id for chunk in source_chunks.values()}
    terms_by_document: dict[int, list[DocumentKeyTerm]] = defaultdict(list)
    if document_ids:
        for term in db.scalars(
            select(DocumentKeyTerm).where(DocumentKeyTerm.document_id.in_(document_ids))
        ):
            terms_by_document[term.document_id].append(term)
    if attempt.completed_at is not None:
        stored_results = []
        previous_by_topic: dict[str, list[bool]] = defaultdict(list)
        for item in attempt.answers:
            question = questions.get(item.question_id)
            if question is None or item.is_correct is None:
                continue
            metadata = question.options if isinstance(question.options, dict) else {}
            stored_results.append(
                {
                    "question_id": item.question_id,
                    "is_correct": item.is_correct,
                    "correct_answer": question.answer,
                    "explanation": question.explanation,
                    "source_page_url": _question_source_url(question, metadata),
                    "source_type": metadata.get("source_type", "notes"),
                    "source_quote": metadata.get("quote"),
                }
            )
            previous_by_topic[
                _source_topic(question, source_chunks, terms_by_document)
            ].append(item.is_correct)
        return {
            "attempt_id": attempt.id,
            "score": attempt.score,
            "correct": sum(item["is_correct"] for item in stored_results),
            "total": len(stored_results),
            "topic_breakdown": {
                topic: {"correct": sum(outcomes), "total": len(outcomes)}
                for topic, outcomes in previous_by_topic.items()
            },
            "results": stored_results,
        }
    results = []
    by_topic: dict[str, list[bool]] = defaultdict(list)
    rubric_provider = None
    if not any(
        isinstance(item.options, dict) and item.options.get("source_type") == "web"
        for item in questions.values()
    ) and not any(
        (
            db.get(Chunk, item.source_chunk_id).document.is_private
            if item.source_chunk_id and db.get(Chunk, item.source_chunk_id)
            else False
        )
        for item in questions.values()
    ):
        try:
            rubric_provider = _provider()
        except ProviderUnavailableError:
            pass
    for submitted in request.answers:
        question = questions[submitted.question_id]
        metadata = question.options if isinstance(question.options, dict) else {}
        submitted_answer = submitted.answer
        is_correct: bool
        choices = metadata.get("choices")
        correct_index = metadata.get("correct_index")
        if question.type == "multiple_choice" and isinstance(choices, list):
            if submitted.answer_index is not None:
                if submitted.answer_index >= len(choices):
                    raise HTTPException(
                        status_code=422,
                        detail="Answer index is outside the question options.",
                    )
                submitted_answer = str(choices[submitted.answer_index])
                is_correct = (
                    submitted.answer_index == correct_index
                    if isinstance(correct_index, int)
                    else grade_answer(
                        submitted_answer,
                        question.answer,
                        question_type=question.type,
                    )
                )
            else:
                normalized_answer = " ".join(submitted.answer.casefold().split())
                selected_index = next(
                    (
                        index
                        for index, option in enumerate(choices)
                        if isinstance(option, str)
                        and " ".join(option.casefold().split()) == normalized_answer
                    ),
                    None,
                )
                is_correct = (
                    selected_index == correct_index
                    if selected_index is not None and isinstance(correct_index, int)
                    else grade_answer(
                        submitted.answer,
                        question.answer,
                        question_type=question.type,
                    )
                )
        else:
            is_correct = grade_answer(
                submitted.answer,
                question.answer,
                question_type=question.type,
            )
        rubric = None
        if question.type == "short_answer" and rubric_provider is not None:

            def score_with_rubric(response: str, expected: str) -> float | None:
                rubric_prompt = (
                    "Score the student response from 0 to 1 against "
                    "the expected answer. "
                    'Return JSON {"score": number}.\n'
                    f"Expected: {expected}\nStudent: {response}"
                )
                try:
                    raw = rubric_provider.generate(
                        rubric_prompt,
                        "Use only answer equivalence and factual coverage. JSON only.",
                    )
                    import json

                    return float(json.loads(raw)["score"])
                except (
                    ProviderError,
                    ProviderUnavailableError,
                    RateLimitError,
                    ValueError,
                ):
                    return None

            rubric = score_with_rubric
            is_correct = grade_answer(
                submitted.answer,
                question.answer,
                question_type=question.type,
                rubric=rubric,
            )
        record = existing.get(question.id)
        if record is None:
            record = AttemptAnswer(attempt_id=attempt.id, question_id=question.id)
            db.add(record)
        record.answer, record.is_correct = submitted_answer, is_correct
        by_topic[_source_topic(question, source_chunks, terms_by_document)].append(
            is_correct
        )
        results.append(
            {
                "question_id": question.id,
                "is_correct": is_correct,
                "correct_answer": question.answer,
                "explanation": question.explanation,
                "source_page_url": _question_source_url(question, metadata),
                "source_type": metadata.get("source_type", "notes"),
                "source_quote": metadata.get("quote"),
            }
        )
    total = len(request.answers)
    score = sum(item["is_correct"] for item in results) / total if total else 0
    attempt.score = score
    attempt.completed_at = datetime.now(UTC)
    for topic, outcomes in by_topic.items():
        stat = db.scalar(
            select(TopicStat).where(
                TopicStat.owner_id == user.id, TopicStat.topic == topic
            )
        )
        if stat is None:
            stat = TopicStat(owner_id=user.id, topic=topic, attempts=0, correct=0)
            db.add(stat)
        stat.attempts += len(outcomes)
        stat.correct += sum(outcomes)
        stat.accuracy = stat.correct / stat.attempts
        stat.last_seen = attempt.completed_at
    db.commit()
    return {
        "attempt_id": attempt.id,
        "score": score,
        "correct": sum(item["is_correct"] for item in results),
        "total": total,
        "topic_breakdown": {
            topic: {"correct": sum(outcomes), "total": len(outcomes)}
            for topic, outcomes in by_topic.items()
        },
        "results": results,
    }


@router.get("/{quiz_id}/results/{attempt_id}")
def results(
    quiz_id: int, attempt_id: int, db: DatabaseSession, user: AuthenticatedUser
) -> dict[str, Any]:
    quiz = _quiz_or_404(db, quiz_id, user.id)
    attempt = db.scalar(
        select(QuizAttempt).where(
            QuizAttempt.id == attempt_id,
            QuizAttempt.quiz_id == quiz.id,
            QuizAttempt.user_id == user.id,
        )
    )
    if attempt is None:
        raise HTTPException(status_code=404, detail="Attempt not found.")
    rows = db.execute(
        select(AttemptAnswer, Question)
        .join(Question)
        .where(AttemptAnswer.attempt_id == attempt.id)
    ).all()
    by_topic: dict[str, list[bool]] = defaultdict(list)
    for answer, question in rows:
        by_topic[question.topic].append(bool(answer.is_correct))
    return {
        "attempt_id": attempt.id,
        "score": attempt.score,
        "topic_breakdown": {
            key: {"correct": sum(value), "total": len(value)}
            for key, value in by_topic.items()
        },
        "answers": [
            {
                "question_id": answer.question_id,
                "is_correct": answer.is_correct,
                "explanation": question.explanation,
                "source_page_url": _question_source_url(
                    question,
                    question.options if isinstance(question.options, dict) else {},
                ),
                "source_type": (
                    question.options.get("source_type", "notes")
                    if isinstance(question.options, dict)
                    else "notes"
                ),
                "source_quote": (
                    question.options.get("quote")
                    if isinstance(question.options, dict)
                    else None
                ),
            }
            for answer, question in rows
        ],
    }


@router.post("/{quiz_id}/retake", status_code=201)
def retake(
    quiz_id: int, attempt_id: int, db: DatabaseSession, user: AuthenticatedUser
) -> dict[str, Any]:
    quiz = _quiz_or_404(db, quiz_id, user.id)
    attempt = db.scalar(
        select(QuizAttempt).where(
            QuizAttempt.id == attempt_id,
            QuizAttempt.quiz_id == quiz.id,
            QuizAttempt.user_id == user.id,
        )
    )
    if attempt is None:
        raise HTTPException(status_code=404, detail="Attempt not found.")
    ids = [item.question_id for item in attempt.answers]
    answers = {item.question_id: bool(item.is_correct) for item in attempt.answers}
    weak = set(weak_question_ids(ids, answers))
    rows = (
        list(
            db.scalars(
                select(Question).where(Question.id.in_(weak)).order_by(Question.id)
            )
        )
        if weak
        else []
    )
    retry = Quiz(
        owner_id=user.id,
        title=f"{quiz.title} — retake",
        source_document_id=quiz.source_document_id,
        engine=quiz.engine,
        generation_report={"retake_of": quiz.id, "weak_question_count": len(rows)},
    )
    db.add(retry)
    db.flush()
    for item in rows:
        db.add(
            Question(
                quiz_id=retry.id,
                type=item.type,
                difficulty=item.difficulty,
                prompt=item.prompt,
                options=item.options,
                answer=item.answer,
                explanation=item.explanation,
                source_chunk_id=item.source_chunk_id,
                engine=item.engine,
                topic=item.topic,
                page=item.page,
            )
        )
    db.commit()
    db.refresh(retry)
    return {
        "id": retry.id,
        "source_quiz_id": quiz.id,
        "title": retry.title,
        "questions": [_question_payload(item) for item in retry.questions],
    }


@router.get("/{quiz_id}/exam.{format}")
def exam(
    quiz_id: int,
    format: str,
    db: DatabaseSession,
    user: AuthenticatedUser,
    marks_per_question: Annotated[int, Query(ge=1, le=100)] = 1,
) -> Response:
    quiz = _quiz_or_404(db, quiz_id, user.id)
    if format not in {"pdf", "docx"}:
        raise HTTPException(
            status_code=404, detail="Exam export format must be pdf or docx."
        )
    questions = db.scalars(
        select(Question).where(Question.quiz_id == quiz.id).order_by(Question.id)
    )
    sections: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in questions:
        options = item.options if isinstance(item.options, dict) else {}
        sections[item.type.replace("_", " ").title()].append(
            {
                "question": item.prompt,
                "options": options.get(
                    "choices", item.options if isinstance(item.options, list) else None
                ),
                "correct_answer": item.answer,
                "explanation": item.explanation or "",
            }
        )
    content = (
        export_pdf(quiz.title, sections, marks_per_question)
        if format == "pdf"
        else export_docx(quiz.title, sections, marks_per_question)
    )
    media = (
        "application/pdf"
        if format == "pdf"
        else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    return Response(
        content,
        media_type=media,
        headers={
            "Content-Disposition": f'attachment; filename="quiz-{quiz.id}.{format}"'
        },
    )
