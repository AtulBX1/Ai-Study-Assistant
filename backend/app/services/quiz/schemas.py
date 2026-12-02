"""Validated quiz payloads shared by generation and API layers."""

import re
from enum import StrEnum

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

FORBIDDEN_QUESTION_REFERENCE = re.compile(
    r"\b(?:according\s+to\s+(?:the\s+)?(?:text|document|passage|page|author)"
    r"|the\s+document\s+states|as\s+mentioned\s+above"
    r"|in\s+the\s+given\s+sentence)\b",
    re.IGNORECASE,
)


class QuestionType(StrEnum):
    MULTIPLE_CHOICE = "multiple_choice"
    TRUE_FALSE = "true_false"
    FILL_BLANK = "fill_in_the_blank"
    SHORT_ANSWER = "short_answer"


class Difficulty(StrEnum):
    EASY = "easy"
    MEDIUM = "medium"
    HARD = "hard"


class QuizEngine(StrEnum):
    AI = "ai"


class QuizQuestion(BaseModel):
    """Question data validated before it is persisted or shown to a student."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=12, max_length=1000)
    type: QuestionType
    options: list[str] | None = None
    correct_index: int | None = Field(default=None, ge=0, le=3)
    correct_answer: str = Field(min_length=1, max_length=1000)
    evidence: str = Field(min_length=1, max_length=2000)
    explanation: str = Field(min_length=1, max_length=2000)
    source_chunk_id: int = Field(gt=0)
    page: int = Field(ge=1)
    difficulty: Difficulty
    engine: str = Field(pattern="^(classic|llm|offline|ai)$")
    topic: str = Field(default="General", max_length=255)
    provider: str | None = Field(default=None, max_length=64)
    source_page_url: str | None = None

    @field_validator("question")
    @classmethod
    def reject_document_references(cls, value: str) -> str:
        if FORBIDDEN_QUESTION_REFERENCE.search(value):
            raise ValueError("Question refers to unseen document context.")
        return value

    @model_validator(mode="after")
    def validate_options(self) -> "QuizQuestion":
        if self.type == QuestionType.MULTIPLE_CHOICE:
            if self.options is None or len(self.options) != 4:
                raise ValueError("Multiple choice requires exactly four options.")
            if any(not option.strip() for option in self.options):
                raise ValueError("Options must not be empty.")
            normalized = [
                " ".join(option.split()).casefold() for option in self.options
            ]
            if len(set(normalized)) != len(normalized):
                raise ValueError("Options must be unique.")
            if (
                sum(
                    option.casefold() == self.correct_answer.casefold()
                    for option in self.options
                )
                != 1
            ):
                raise ValueError("Exactly one option must match the correct answer.")
            if self.correct_index is not None and (
                len(self.options) != 4
                or self.options[self.correct_index].casefold()
                != self.correct_answer.casefold()
            ):
                raise ValueError("correct_index must identify the correct option.")
        elif self.options is not None and self.type != QuestionType.TRUE_FALSE:
            raise ValueError("Only multiple choice and true/false accept options.")
        if self.type == QuestionType.TRUE_FALSE and self.options != ["True", "False"]:
            raise ValueError("True/false options must be True and False.")
        return self


class GenerationRequest(BaseModel):
    """Bounded quiz-generation request."""

    title: str = Field(default="Study quiz", min_length=1, max_length=255)
    subject: str = Field(default="General", min_length=1, max_length=255)
    document_ids: list[int] = Field(default_factory=list, max_length=10)
    syllabus_id: int | None = Field(default=None, gt=0)
    topic_ids: list[int] = Field(default_factory=list, max_length=50)
    page_start: int | None = Field(default=None, ge=1)
    page_end: int | None = Field(default=None, ge=1)
    chapter: str | None = Field(
        default=None,
        min_length=1,
        max_length=255,
        validation_alias=AliasChoices("chapter", "chapter_scope"),
    )
    topics: list[str] = Field(default_factory=list, max_length=30)
    chunk_ids: list[int] = Field(default_factory=list, max_length=100)
    question_types: list[QuestionType] = Field(
        default_factory=lambda: [QuestionType.MULTIPLE_CHOICE],
        min_length=1,
        max_length=1,
    )
    count: int = Field(
        default=10,
        ge=1,
        le=50,
        validation_alias=AliasChoices("count", "question_count"),
    )
    engine: QuizEngine = QuizEngine.AI
    difficulty: Difficulty | None = None
    use_web_search: bool = False

    @model_validator(mode="after")
    def valid_range(self) -> "GenerationRequest":
        if not self.document_ids and self.syllabus_id is None:
            raise ValueError("Provide document_ids or syllabus_id.")
        if self.topic_ids and self.syllabus_id is None:
            raise ValueError("topic_ids require syllabus_id.")
        if self.question_types != [QuestionType.MULTIPLE_CHOICE]:
            raise ValueError("Hosted quizzes support multiple-choice questions only.")
        if self.use_web_search:
            raise ValueError("Quiz generation does not use web search.")
        if self.page_start and self.page_end and self.page_end < self.page_start:
            raise ValueError("page_end must be at least page_start.")
        if self.chapter and (self.page_start or self.page_end):
            raise ValueError("Use either chapter or page range, not both.")
        return self
