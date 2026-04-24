"""REST API for News Pulse.

FastAPI-based HTTP API for:
- Source management
- Article and cluster queries
- Alert management and review
- Real-time stream (SSE)
"""

from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse

from news_pulse.api.routes import alerts, articles, clusters, decisions, sources, stream, system

DASHBOARD_PATH = Path(__file__).with_name("static") / "dashboard.html"
DASHBOARD_HTML = DASHBOARD_PATH.read_text(encoding="utf-8")


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    app = FastAPI(
        title="News Pulse API",
        description="OSINT news ingestion, scoring, and alerting platform",
        version="0.1.0",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(sources.router)
    app.include_router(articles.router)
    app.include_router(clusters.router)
    app.include_router(alerts.router)
    app.include_router(decisions.router)
    app.include_router(system.router)
    app.include_router(stream.router)

    @app.get("/")
    async def root() -> dict[str, str]:
        return {"name": "News Pulse API", "version": "0.1.0"}

    @app.get("/dashboard", response_class=HTMLResponse, include_in_schema=False)
    async def dashboard() -> HTMLResponse:
        return HTMLResponse(DASHBOARD_HTML)

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
