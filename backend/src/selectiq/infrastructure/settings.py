from pathlib import Path

from pydantic import AliasChoices, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# The largest gallery the batched Groq review has been benchmarked for (B-01). The default
# max_gallery_size stays at the Alpha kiosk size; raise it deliberately, up to this ceiling.
MAX_SUPPORTED_GALLERY_SIZE = 300


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SELECTIQ_", env_file=".env", extra="ignore"
    )

    data_root: Path = Path("var")
    fixture_root: Path = Path("private-fixtures")
    sample_gallery_root: Path | None = None
    database_url: str = "sqlite:///var/selectiq.sqlite3"
    max_gallery_size: int = Field(default=30, ge=1)
    min_gallery_size: int = Field(default=10, ge=2)
    max_file_size_bytes: int = Field(default=25 * 1024 * 1024, ge=1)
    max_decoded_pixels: int = Field(default=60_000_000, ge=1)
    comparison_budget: int = 5
    model_adapter: str = "openclip"
    embedding_model: str = "ViT-B-32"
    embedding_checkpoint: str = "laion2b_s34b_b79k"
    embedding_batch_size: int = Field(default=8, ge=1)
    embedding_device: str = "auto"
    feature_version: str = "1"
    reasoner: str = "groq"
    groq_api_key: str | None = Field(
        default=None, validation_alias=AliasChoices("GROQ_API_KEY", "SELECTIQ_GROQ_API_KEY")
    )
    groq_model: str = "qwen/qwen3.8-27b"
    reasoner_timeout_seconds: float = Field(default=45, gt=0)
    reasoner_max_requests_per_project: int = Field(default=20, ge=1)
    # B-12: how long one analysis request may wait out Groq's per-minute rate limit before its
    # batch is marked failed (partial). The brief screener never waits this long.
    reasoner_rate_limit_max_wait_seconds: float = Field(default=120, ge=0)
    # B-12: the most photographs one Groq request may carry (contact sheets of 12, at most 3).
    # A free-tier request with three full sheets was refused as larger than the whole 7,000
    # input-tokens-per-minute allowance; 30 keeps a 30-photo kiosk gallery in one request.
    # Raise to 36 on a paid tier. Galleries above this size are reviewed in batches.
    reasoner_photos_per_request: int = Field(default=30, ge=1, le=36)
    # Ask the generative model to screen each new brief before it is saved.
    brief_screening: bool = True
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    # B-13: mark the visitor cookie Secure. Turn on whenever the app is served over HTTPS.
    visitor_cookie_secure: bool = False
    # B-15: serve this production frontend build (frontend/dist) from the API itself, so a
    # public tunnel needs one hostname and the visitor cookie stays first-party.
    frontend_dist: Path | None = None
    # B-15: per-visitor allowances on a shared public server; 0 turns a limit off. AI requests
    # are the endpoints that may call Groq: saving a brief, analysis, and a retried interpretation.
    visitor_projects_per_hour: int = Field(default=0, ge=0)
    visitor_ai_requests_per_hour: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _gallery_limits_are_consistent(self) -> "Settings":
        if self.max_gallery_size > MAX_SUPPORTED_GALLERY_SIZE:
            raise ValueError(
                f"SELECTIQ_MAX_GALLERY_SIZE cannot exceed {MAX_SUPPORTED_GALLERY_SIZE}, the largest "
                "gallery benchmarked for batched Groq review."
            )
        if self.min_gallery_size > self.max_gallery_size:
            raise ValueError(
                "SELECTIQ_MIN_GALLERY_SIZE cannot exceed SELECTIQ_MAX_GALLERY_SIZE."
            )
        if self.frontend_dist is not None and not (self.frontend_dist / "index.html").is_file():
            raise ValueError(
                f"SELECTIQ_FRONTEND_DIST={self.frontend_dist} has no index.html. Build the frontend "
                "first with `npm --prefix frontend run build`."
            )
        return self

    @property
    def allowed_origins(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    def ensure_runtime_directories(self) -> None:
        self.data_root.mkdir(parents=True, exist_ok=True)
        for directory in ("projects", "cache", "exports"):
            (self.data_root / directory).mkdir(parents=True, exist_ok=True)

