from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from selectiq.api.dependencies import get_analysis_runner, get_settings
from selectiq.api.frontend import mount_frontend
from selectiq.api.routes import comparisons, feedback, projects, recommendations, sample_galleries
from selectiq.api.visitor import VisitorMiddleware


def create_app() -> FastAPI:
    settings = get_settings()

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        if get_analysis_runner.cache_info().currsize:
            get_analysis_runner().shutdown()

    app = FastAPI(title="SelectIQ Alpha API", version="0.1.0", lifespan=lifespan)
    # B-13: each browser acts as its own anonymous visitor (see selectiq.api.visitor).
    app.add_middleware(VisitorMiddleware, secure=settings.visitor_cookie_secure)
    # Added last, so CORS runs first. Credentials are allowed so the configured frontend
    # origins can send the visitor cookie; the origin list is explicit, never "*".
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Content-Type"],
        expose_headers=["Content-Disposition", "Retry-After"],
    )
    app.include_router(projects.router)
    app.include_router(sample_galleries.router)
    app.include_router(comparisons.router)
    app.include_router(comparisons.preferences_router)
    app.include_router(recommendations.router)
    app.include_router(feedback.router)

    @app.get("/health", tags=["system"])
    def health() -> dict[str, str]:
        return {"status": "ok"}

    # B-15: registered last, so every API route above takes precedence over the pages.
    if settings.frontend_dist is not None:
        mount_frontend(app, settings.frontend_dist)

    return app


app = create_app()

