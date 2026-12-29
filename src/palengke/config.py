"""Runtime settings, read from environment variables or a local .env file."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# The one place that holds the repository URL. Rename the repo, edit this value,
# and the crawler user agent follows. The dashboard base path comes from the
# repository name in .github/workflows/pages.yml and needs no edit at all.
REPO_URL = "https://github.com/M1co0/palengke-ph"


class Settings(BaseSettings):
    """Application settings.

    Every variable uses the PALENGKE_ prefix, for example PALENGKE_ENVIRONMENT.
    """

    model_config = SettingsConfigDict(
        env_prefix="PALENGKE_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Palengke"
    environment: str = "local"
    database_url: str = "postgresql://palengke:palengke@127.0.0.1:5432/palengke"
    data_dir: Path = Path("data")
    user_agent: str = f"palengke/0.1 (+{REPO_URL}; public data research project)"

    # Crawling limits. The sources are public services, so stay slow and polite.
    crawl_min_delay_seconds: float = 2.0
    crawl_timeout_seconds: float = 30.0
    crawl_max_retries: int = 3
    crawl_backoff_seconds: float = 1.5

    @property
    def price_cache_dir(self) -> Path:
        """Folder for the cached DA price PDFs."""
        return self.data_dir / "raw" / "da"

    @property
    def manifest_path(self) -> Path:
        """JSON file that lists every downloaded PDF."""
        return self.data_dir / "manifest.json"

    @property
    def psa_cache_dir(self) -> Path:
        """Folder for the cached PSA OpenSTAT JSON answers."""
        return self.data_dir / "raw" / "psa"

    @property
    def dti_cache_dir(self) -> Path:
        """Folder for the cached DTI SRP bulletin PDFs."""
        return self.data_dir / "raw" / "dti"

    @property
    def warehouse_path(self) -> Path:
        """DuckDB file that holds the price warehouse."""
        return self.data_dir / "palengke.duckdb"

    @property
    def checkpoint_path(self) -> Path:
        """SQLite file that holds the LangGraph pipeline checkpoints."""
        return self.data_dir / "checkpoints" / "pipeline.sqlite"

    @property
    def rag_cache_dir(self) -> Path:
        """Folder for the cached RA 7581 and DA advisory source files."""
        return self.data_dir / "raw" / "rag"

    @property
    def rag_corpus_path(self) -> Path:
        """Committed JSON Lines file that holds the RAG corpus chunks."""
        return self.data_dir / "rag" / "corpus.jsonl"

    @property
    def rag_questions_path(self) -> Path:
        """Committed JSON file that holds the sample explanation questions."""
        return self.data_dir / "rag" / "questions.json"

    @property
    def digest_path(self) -> Path:
        """Committed JSON file that holds the weekly digest and its evidence."""
        return self.data_dir / "digest" / "digest.json"


@lru_cache
def get_settings() -> Settings:
    """Return the cached settings object."""
    return Settings()
