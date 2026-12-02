"""Feature routing tests use only in-memory providers and fake credentials."""

from datetime import UTC, datetime, timedelta

from app.core.config import Settings
from app.services.feature_ai import (
    _caches,
    _clients,
    _limiters,
    ai_status,
    feature_provider,
)
from app.services.rag.providers import (
    ExtractiveProvider,
    ProviderChain,
    ProviderUnavailableError,
)


def setup_function() -> None:
    _clients.clear()
    _limiters.clear()
    _caches.clear()


def test_feature_clients_and_state_are_isolated() -> None:
    settings = Settings(
        feature_chat_provider="groq",
        feature_chat_api_key="fake",
        feature_chat_model="fake-model",
    )
    chat = feature_provider("chat", settings=settings)
    quiz = feature_provider("quiz", settings=settings)
    assert chat is not quiz
    assert _caches["chat"] is not _caches["quiz"]
    assert _limiters["chat"] is not _limiters["quiz"]


def test_quiz_provider_ignores_global_local_fallbacks() -> None:
    settings = Settings(
        feature_quiz_provider="groq",
        feature_quiz_api_key="fake",
        llm_provider_chain="ollama,extractive",
    )
    provider = feature_provider("quiz", settings=settings)
    assert isinstance(provider, ProviderChain)
    assert [item.name for item in provider.providers] == ["groq", "gemini"]


def test_quiz_is_groq_first_with_request_scoped_gemini_fallback() -> None:
    settings = Settings(
        feature_quiz_provider="groq",
        feature_quiz_api_key="gemini-test-key",
        feature_quiz_model="gemini-test-model",
        feature_quiz_groq_api_key="quiz-groq-test-key",
        llm_provider_chain="extractive",
    )

    provider = feature_provider("quiz", settings=settings)
    second_request_provider = feature_provider("quiz", settings=settings)

    assert [item.name for item in provider.providers] == [
        "groq",
        "gemini",
    ]
    assert provider.providers[0].api_key == "quiz-groq-test-key"
    assert provider.providers[0].model_name == "openai/gpt-oss-120b"
    assert provider.providers[1].model_name == "gemini-test-model"
    assert provider.providers[0].timeout_seconds == 30.0
    assert provider.providers[1].timeout_seconds == 30.0
    assert provider is not second_request_provider
    assert "quiz-groq-test-key" not in str(ai_status(settings))


def test_local_only_returns_local_provider_and_status_never_contains_keys() -> None:
    settings = Settings(
        feature_chat_provider="groq",
        feature_chat_api_key="secret-test-key",
        llm_provider_chain="extractive",
    )
    provider = feature_provider("chat", local_only=True, settings=settings)
    assert isinstance(provider, ExtractiveProvider)
    assert not provider.is_external
    assert "secret-test-key" not in str(ai_status(settings))


def test_quiz_local_only_mode_has_no_local_fallback() -> None:
    settings = Settings(llm_provider_chain="ollama,extractive")

    try:
        feature_provider("quiz", local_only=True, settings=settings)
    except ProviderUnavailableError as error:
        assert "Hosted quiz generation is required" in str(error)
    else:
        raise AssertionError("Local-only mode must not create a quiz fallback.")


def test_feature_limits_and_cooldowns_do_not_cross_features() -> None:
    settings = Settings(
        feature_quiz_provider="groq",
        feature_quiz_api_key="quiz-test",
        feature_quiz_rpm=2,
        feature_flashcards_provider="groq",
        feature_flashcards_api_key="cards-test",
        feature_flashcards_rpm=5,
    )
    quiz = feature_provider("quiz", settings=settings)
    flashcards = feature_provider("flashcards", settings=settings)
    quiz_provider = quiz.providers[0]
    flashcard_provider = flashcards.providers[0]
    quiz_provider.cooldown_until = datetime.now(UTC) + timedelta(minutes=1)

    assert quiz_provider is not flashcard_provider
    assert quiz_provider.rpm_limit == 2
    assert flashcard_provider.rpm_limit == 5
    assert flashcard_provider.cooldown_until is None


def test_flashcards_without_feature_provider_use_global_chain() -> None:
    settings = Settings(
        feature_flashcards_provider=None,
        llm_provider_chain="groq,extractive",
        groq_api_key="global-test",
    )

    provider = feature_provider("flashcards", settings=settings)

    assert [item.name for item in provider.providers] == ["groq", "extractive"]
