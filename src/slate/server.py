"""The local web server: a small JSON API and the page itself. It only
writes its own config (adding and removing repos) and, when the user adds an item, a
repo's backlog.md."""

from __future__ import annotations

import argparse
from datetime import date, timedelta
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import config, files, scan

STATIC = Path(__file__).parent / "static"
# Everything lives under this path, so Slate can share a host name with other apps
# (`tailscale serve --set-path`). app.js and index.html use the same path.
BASE = "/slate"
# Nothing may be loaded from, or sent to, another site, whatever a document contains.
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
       "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


class NewProject(BaseModel):
    folder: str
    name: str = ""


class NewItem(BaseModel):
    project: str
    text: str
    group: str = ""


def create_app(config_path: Path) -> FastAPI:
    app = FastAPI(title="Slate", docs_url=None, redoc_url=None, openapi_url=None)
    # Refuse other host names, so a website can't reach this server through DNS tricks.
    app.add_middleware(TrustedHostMiddleware,
                       allowed_hosts=["localhost", "127.0.0.1", "testserver",
                                      *config.hosts(config_path)])

    @app.middleware("http")
    async def headers(request, call_next):
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = CSP
        response.headers["Cache-Control"] = "no-cache"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.exception_handler(config.ConfigError)
    async def bad_config(_request, error):
        return JSONResponse({"detail": str(error)}, status_code=500)

    @app.exception_handler(files.Refused)
    async def refused(_request, error):
        return JSONResponse({"detail": str(error)}, status_code=400)

    def from_page(x_slate: str | None) -> None:
        # Another website can't send this header here, so it can't change anything.
        if x_slate is None:
            raise HTTPException(403, "This change didn't come from the Slate page.")

    def find(name: str) -> tuple[config.Project, list[config.Project], list[str]]:
        projects, warnings = config.load(config_path)
        project = next((p for p in projects if p.name == name), None)
        if project is None:
            raise HTTPException(404, f"There is no project called {name} in {config_path}")
        return project, projects, warnings

    def on_board(chosen: config.Project, everything: list[config.Project]):
        """(project it is stored in, idea) for the project's own ideas, and for ideas
        stored in another project that name this one in their repos."""
        for p in [chosen, *(p for p in everything if p != chosen)]:
            for idea in scan.scan(p.path)["ideas"]:
                if p == chosen or chosen.name.lower() in (r.lower() for r in idea["repos"]):
                    yield p, idea

    @app.get(BASE + "/api/projects")
    def projects():
        return [{"name": p.name, "folder": config.tilde(p.path), "found": p.path.is_dir(),
                 "waiting": sum(bool(i["waiting"]) for i in scan.scan(p.path)["ideas"])}
                for p in config.load(config_path)[0]]

    @app.post(BASE + "/api/projects")
    def add_project(new: NewProject, x_slate: str | None = Header(None)):
        from_page(x_slate)
        return {"name": config.add(config_path, new.folder, new.name)}

    @app.delete(BASE + "/api/projects")
    def remove_project(name: str, x_slate: str | None = Header(None)):
        from_page(x_slate)
        config.remove(config_path, name)
        return {}

    @app.get(BASE + "/api/nearby")
    def nearby():
        return [{"name": p.name, "folder": config.tilde(p), "ideas": (p / config.IDEAS).is_dir()}
                for p in config.nearby(config.load(config_path)[0])]

    @app.get(BASE + "/api/board")
    def board(project: str):
        chosen, everything, problems = find(project)
        backlog = scan.backlog(chosen.path)
        ideas = [{**idea, "home": p.name} for p, idea in on_board(chosen, everything)]
        extra = sorted({i["status"] for i in ideas} - set(scan.STATUSES))
        return {"project": chosen.name, "folder": str(chosen.path),
                "columns": extra + scan.STATUSES, "ideas": ideas, "backlog": backlog,
                "problems": problems + scan.scan(chosen.path)["problems"] + backlog["problems"]}

    @app.post(BASE + "/api/backlog")
    def add_item(new: NewItem, x_slate: str | None = Header(None)):
        from_page(x_slate)
        return {"group": files.add_to_backlog(find(new.project)[0].path, new.text, new.group)}

    @app.get(BASE + "/api/search")
    def search(project: str, q: str):
        if len(q.strip()) < 2:
            return {}
        chosen, everything, _ = find(project)
        found = {f"{p.name}/{idea['name']}": scan.search(p.path, idea, q)
                 for p, idea in on_board(chosen, everything)}
        return {key: hit for key, hit in found.items() if hit}

    @app.get(BASE + "/api/activity")
    def activity(days: int = 14):
        """The log lines of all projects, newest first, back to `days` days ago."""
        entries = [{"project": p.name, "idea": idea["name"], "status": idea["status"], **line}
                   for p in config.load(config_path)[0] for idea in scan.scan(p.path)["ideas"]
                   for line in idea["log"]]
        since = (date.today() - timedelta(days=min(max(days, 1), 36500))).isoformat()
        recent = [e for e in entries if e["date"] > since]
        recent.sort(key=lambda e: e["date"], reverse=True)   # stable: ideas stay together
        return {"entries": recent, "more": len(recent) < len(entries)}

    @app.get(BASE + "/api/doc")
    def doc(project: str, idea: str, kind: str):
        found = scan.document(find(project)[0].path, idea, kind)
        if found is None:
            raise HTTPException(404, f"{idea} has no {kind} document in {project}")
        return found

    app.mount(BASE + "/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/")
    def root():
        return RedirectResponse(BASE + "/")

    @app.get(BASE)
    @app.get(BASE + "/")
    @app.get(BASE + "/p/{rest:path}")
    def page(rest: str = ""):
        return FileResponse(STATIC / "index.html")

    return app


def main() -> None:
    parser = argparse.ArgumentParser(description="A local board for your markdown ideas")
    parser.add_argument("--config", type=Path, default=Path("config.yaml"))
    parser.add_argument("--port", type=int, default=8420)
    args = parser.parse_args()
    path = args.config.expanduser().resolve()
    print(f"Slate: http://localhost:{args.port}{BASE}  (folders from {path})", flush=True)
    uvicorn.run(create_app(path), host="127.0.0.1", port=args.port, log_level="warning")
