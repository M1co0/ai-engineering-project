"""Runtime settings, read from environment variables or a local .env file."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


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
    user_agent: str = (
        "palengke/0.1 (+https://github.com/M1co0/ai-engineering-project; "
        "public data research project)"
    )


@lru_cache
def get_settings() -> Settings:
    """Return the cached settings object."""
    return Settings()
