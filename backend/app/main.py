"""FastAPI application: API plus the built dashboard, served as one service."""
from __future__ import annotations

import logging
import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .config import settings
from .db import SessionLocal, init_db
from .routers import assist, auth, runs, tools, workspace, production as production_routes, workflow, catalog
from . import llm, production, runner
from .deps import UserDep, require_owner
from .security import ensure_seed_owner
from .skill_engine import registry

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s — %(message)s"
)
log = logging.getLogger("ecbt")
# WeasyPrint subsets fonts for every PDF inside capture_logs('fontTools'), which
# lowers that logger to DEBUG to catch warnings but leaves it propagating, so
# each export sent ~370 font-table lines to the app's log. Stop the propagation:
# WeasyPrint's handler still catches the warnings and re-logs them under its own
# 'weasyprint' logger, which does reach the app's log.
logging.getLogger("fontTools").propagate = False

FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    async with SessionLocal() as db:
        await ensure_seed_owner(db)

    skills = registry.available()
    log.info("skills loaded: %s", ", ".join(skills) or "NONE")
    if not settings.anthropic_api_key:
        log.warning("ANTHROPIC_API_KEY is unset — generation will fail until it is set.")
    await runner.recover()
    media_worker = asyncio.create_task(production.worker())
    try:
        yield
    finally:
        media_worker.cancel()
        for task in list(runner._running):
            task.cancel()
        await asyncio.gather(media_worker, *list(runner._running), return_exceptions=True)


app = FastAPI(title=settings.app_name, lifespan=lifespan, docs_url="/api/docs",
              openapi_url="/api/openapi.json")

app.include_router(auth.router)
# runs first: it registers POST /api/brands/{id}/assets, which workspace's
# generic POST /api/brands/{id}/{resource} would otherwise shadow.
app.include_router(runs.router)
app.include_router(production_routes.router)
app.include_router(workflow.router)
app.include_router(workspace.router)
app.include_router(tools.router)
app.include_router(assist.router)
app.include_router(catalog.router)


@app.get("/api/health")
async def health():
    return {
        "ok": True,
        "skills": registry.available(),
        "anthropic_key": bool(settings.anthropic_api_key),
        "models": {"deep": llm.model_for("deep"), "fast": llm.model_for("fast")},
    }


@app.post("/api/skills/reload")
async def reload_skills(user: UserDep):
    """Pick up edited Markdown without a restart (a redeploy does this anyway)."""
    await require_owner(user)
    registry.reload()
    return {"ok": True, "skills": registry.available()}


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    log.exception("unhandled error on %s", request.url.path)
    return JSONResponse({"detail": "حصل خطأ غير متوقع في السيرفر"}, status_code=500)


# --- Static dashboard ------------------------------------------------------
class HashedAssets(StaticFiles):
    """Vite names every built asset by its content hash, so a cached copy never goes stale."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if response.status_code == 200:
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


# The shell names the current bundle. A browser that kept an old copy after a
# deploy asks for a bundle that no longer exists and shows a blank page, so it
# must check back on every load (a cheap request; the bundle itself stays cached).
SHELL_HEADERS = {"Cache-Control": "no-cache"}


def mount_dashboard(app: FastAPI, dist: Path) -> None:
    if not dist.is_dir():
        @app.get("/", include_in_schema=False)
        async def no_build():
            return JSONResponse(
                {"detail": "الواجهة لسه مش مبنية. شغّل: cd frontend && npm install && npm run build"},
                status_code=503,
            )
        return

    app.mount("/assets", HashedAssets(directory=dist / "assets"), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa(full_path: str):
        """Single-page app: every non-API path resolves to the shell."""
        candidate = (dist / full_path).resolve()
        if full_path and candidate.is_relative_to(dist.resolve()) and candidate.is_file() \
                and candidate.name != "index.html":
            return FileResponse(candidate)
        return FileResponse(dist / "index.html", headers=SHELL_HEADERS)


mount_dashboard(app, FRONTEND_DIST)
