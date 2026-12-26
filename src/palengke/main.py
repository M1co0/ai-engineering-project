"""FastAPI application entry point."""

from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from palengke import __version__
from palengke.config import Settings, get_settings
from palengke.metrics import collect_metrics, render_prometheus


class HealthResponse(BaseModel):
    """Liveness payload."""

    status: str
    version: str


class VersionResponse(BaseModel):
    """Build metadata."""

    name: str
    version: str
    environment: str


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the ASGI application."""
    config = settings or get_settings()
    app = FastAPI(
        title=config.app_name,
        description="Daily Philippine food price monitor, SRP watch and forecast.",
        version=__version__,
    )
    app.state.settings = config

    @app.get("/health", response_model=HealthResponse, tags=["meta"])
    def health() -> HealthResponse:
        """Liveness probe. Never touches the database."""
        return HealthResponse(status="ok", version=__version__)

    @app.get("/version", response_model=VersionResponse, tags=["meta"])
    def version(request: Request) -> VersionResponse:
        """Return build and environment metadata."""
        active: Settings = request.app.state.settings
        return VersionResponse(
            name=active.app_name,
            version=__version__,
            environment=active.environment,
        )

    @app.get("/metrics", response_class=PlainTextResponse, tags=["meta"])
    def metrics(request: Request) -> PlainTextResponse:
        """Prometheus gauges: digest freshness, groundedness, DQ score and forecast WAPE."""
        active: Settings = request.app.state.settings
        return PlainTextResponse(
            render_prometheus(collect_metrics(active)),
            media_type="text/plain; version=0.0.4; charset=utf-8",
        )

    return app


app = create_app()
