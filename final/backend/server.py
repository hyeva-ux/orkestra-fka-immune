"""Compose the feature routers and render the shared shell."""
from html import escape

from fastapi import FastAPI
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from .realtime import router as realtime_router
from . import teach, check, work, regulations
from .runtime import FRONTEND, PREVIEW, STAGING, DESK_URL, flow, board, _key

web = FastAPI(title="Orkestra")
web.mount("/assets", StaticFiles(directory=FRONTEND / "assets"), name="assets")
for feature in (teach, check, work, regulations):
    web.include_router(feature.router)
web.include_router(realtime_router)


@web.get("/", response_class=HTMLResponse)
@web.get("/app", response_class=HTMLResponse)
@web.get("/agents", response_class=HTMLResponse)
@web.get("/claims", response_class=HTMLResponse)
def app_page():
    page = (FRONTEND / "index.html").read_text(encoding="utf-8")
    for name in ("teach", "check", "work", "workspace"):
        fragment = (FRONTEND / f"{name}.html").read_text(encoding="utf-8")
        page = page.replace(f"<!-- {name} -->", fragment)
    return HTMLResponse(page.replace("__PREVIEW__", "1" if PREVIEW else "0")
                        .replace("__STAGING__", "1" if STAGING else "0")
                        .replace("__DESK_URL__", escape(DESK_URL, quote=True)))


@web.get("/dashboard")
def old_link():
    return RedirectResponse("/app")


@web.get("/api/status")
def api_status():
    return {"db": flow["db"], "note": flow["note"], "model": "live" if _key() else "scripted", "desk": DESK_URL,
            "learned": flow["learned"] is not None, "running": board["running"]}
