"""Environment-backed application configuration."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file="../.env", extra="ignore", env_ignore_empty=True
    )

    backend: Literal["local", "prod"] = "local"
    backend_host: str = "0.0.0.0"
    backend_port: int = 8000
    backend_log_level: str = "INFO"
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    database_url: str = "sqlite:///./data/study_assistant.db"
    redis_url: str = "redis://localhost:6379/0"
    jwt_secret_key: str = "local-development-key-change-before-deploying"
    jwt_algorithm: Literal["HS256"] = "HS256"
    access_token_minutes: int = 15
    refresh_token_days: int = 7
    rate_limit_ip_per_minute: int = 120
    rate_limit_user_per_minute: int = 60
    public_test_pool_minimum: int = Field(default=10, ge=1)
    public_test_min_seconds_per_question: int = Field(default=3, ge=1)
    public_test_daily_submission_cap: int = Field(default=20, ge=1)
    public_test_start_limit_per_minute: int = Field(default=10, ge=1)
    public_test_report_limit_per_minute: int = Field(default=5, ge=1)
    qdrant_url: str | None = None
    qdrant_api_key: str | None = None
    qdrant_local_path: str = str(PROJECT_ROOT / "data" / "qdrant")
    qdrant_collection: str = "document_chunks"
    storage_path: str = "../storage"
    hf_home: str = str(PROJECT_ROOT / "models" / "hf")
    embedding_model_name: str = "sentence-transformers/all-MiniLM-L6-v2"
    reranker_model_name: str = "cross-encoder/ms-marco-MiniLM-L-6-v2"
    embedding_device: str = "cpu"
    embedding_batch_size: int = Field(default=16, ge=1, le=256)
    syllabus_mapping_threshold: float = Field(default=0.35, ge=-1, le=1)
    hybrid_dense_weight: float = Field(default=0.5, ge=0, le=1)
    rrf_k: int = Field(default=60, ge=1)
    max_pdf_size_bytes: int = Field(default=20 * 1024 * 1024, gt=0)
    max_pdf_pages: int = Field(default=500, gt=0)
    max_multi_document_count: int = Field(default=5, ge=1, le=20)
    page_image_cache_size: int = Field(default=32, gt=0)
    skip_model_warmup: bool = False
    transformer_no_answer_threshold: float = Field(default=0.05, ge=0, le=1)
    quiz_round_trip_f1_threshold: float = Field(default=0.65, ge=0, le=1)
    s3_endpoint_url: str | None = None
    s3_region: str = "us-east-1"
    s3_bucket: str = "study-documents"
    s3_access_key_id: str | None = None
    s3_secret_access_key: str | None = None
    minio_bucket: str = "study-documents"
    llm_provider: str = "gemini"
    llm_provider_chain: str = "gemini,extractive"
    llm_model: str = "gemini-3.5-flash"
    gemini_api_key: str | None = None
    groq_api_key: str | None = None
    groq_model: str | None = None
    groq_quiz_model: str | None = None
    groq_quiz_max_output_tokens: int = Field(default=1800, ge=1)
    groq_quiz_input_token_limit: int = Field(default=1500, ge=1)
    groq_base_url: str = "https://api.groq.com/openai/v1"
    groq_requests_per_minute: int = Field(default=25, ge=1)
    groq_tokens_per_minute: int = Field(default=5000, ge=1)
    feature_chat_provider: Literal["groq", "gemini", "openai_compat"] | None = None
    feature_chat_api_key: str | None = None
    feature_chat_model: str | None = None
    feature_chat_base_url: str | None = None
    feature_chat_rpm: int | None = Field(default=None, ge=1)
    feature_chat_tpm: int | None = Field(default=None, ge=1)
    feature_quiz_provider: Literal["groq", "gemini", "openai_compat"] | None = "groq"
    feature_quiz_api_key: str | None = None
    feature_quiz_model: str | None = None
    feature_quiz_base_url: str | None = None
    feature_quiz_groq_api_key: str | None = None
    feature_quiz_groq_model: str = "openai/gpt-oss-120b"
    feature_quiz_rpm: int | None = Field(default=None, ge=1)
    feature_quiz_tpm: int | None = Field(default=None, ge=1)
    feature_flashcards_provider: Literal["groq", "gemini", "openai_compat"] | None = (
        None
    )
    feature_flashcards_api_key: str | None = None
    feature_flashcards_model: str | None = None
    feature_flashcards_base_url: str | None = None
    feature_flashcards_rpm: int | None = Field(default=None, ge=1)
    feature_flashcards_tpm: int | None = Field(default=None, ge=1)
    feature_summary_provider: Literal["groq", "gemini", "openai_compat"] | None = None
    feature_summary_api_key: str | None = None
    feature_summary_model: str | None = None
    feature_summary_base_url: str | None = None
    feature_summary_rpm: int | None = Field(default=None, ge=1)
    feature_summary_tpm: int | None = Field(default=None, ge=1)
    feature_syllabus_provider: Literal["groq", "gemini", "openai_compat"] | None = None
    feature_syllabus_api_key: str | None = None
    feature_syllabus_model: str | None = None
    feature_syllabus_base_url: str | None = None
    feature_syllabus_rpm: int | None = Field(default=None, ge=1)
    feature_syllabus_tpm: int | None = Field(default=None, ge=1)
    llm_max_output_tokens: int = Field(default=1024, ge=1)
    llm_context_token_budget: int = Field(default=6000, ge=1)
    quiz_llm_min_delay_seconds: float = Field(default=1.0, ge=0)
    quiz_llm_backoff_cap_seconds: float = Field(default=8.0, ge=0)
    allow_external_llm: bool = True
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.2:1b"
    rag_rate_limit_per_minute: int = Field(default=15, ge=1)
    rag_request_budget_per_day: int = Field(default=1000, ge=1)
    rag_request_timeout_seconds: float = Field(default=30.0, gt=0)
    web_search_api_key: str | None = None
    web_search_max_per_day: int = Field(default=0, ge=0)
    web_search_provider: Literal["tavily", "custom"] = "tavily"
    rag_retrieval_confidence_threshold: float = Field(default=0.0, ge=-100, le=100)
    rag_grounding_sentence_threshold: float = Field(default=0.45, ge=0, le=1)
    langfuse_public_key: str | None = None
    langfuse_secret_key: str | None = None
    langfuse_host: str = "https://cloud.langfuse.com"
    rag_playground_model: Literal["distilgpt2", "gpt2"] = "distilgpt2"

    @property
    def cors_origin_list(self) -> list[str]:
        """Return configured CORS origins as a normalized list."""
        return [
            origin.strip() for origin in self.cors_origins.split(",") if origin.strip()
        ]

    def validate_database_backend(self) -> None:
        """Prevent production configuration from silently using a local database."""
        if self.backend == "prod" and self.database_url.startswith("sqlite"):
            raise ValueError("BACKEND=prod requires a non-SQLite DATABASE_URL.")

    def validate_auth_settings(self) -> None:
        """Reject unsafe production signing keys and invalid token lifetimes."""
        if self.backend == "prod" and (
            len(self.jwt_secret_key) < 32
            or self.jwt_secret_key == "local-development-key-change-before-deploying"
        ):
            raise ValueError(
                "JWT_SECRET_KEY must be a non-default secret of at least 32 characters."
            )
        if self.access_token_minutes <= 0 or self.refresh_token_days <= 0:
            raise ValueError("JWT token lifetimes must be positive.")

    def validate_vector_backend(self) -> None:
        """Require a Qdrant server URL for production vector search."""
        if self.backend == "prod" and not self.qdrant_url:
            raise ValueError("QDRANT_URL is required when BACKEND=prod.")

    def validate_file_storage_backend(self) -> None:
        """Require an S3 bucket for production file storage."""
        if self.backend == "prod" and not self.s3_bucket:
            raise ValueError("S3_BUCKET is required when BACKEND=prod.")


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide settings instance."""
    return Settings()
