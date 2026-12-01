"""B-15: serve the production frontend build from the API.

Page and API then share one origin: a public tunnel needs a single hostname, and the visitor
cookie is first-party, which Safari on iPhone requires. API routes are registered first and
always win. Of the remaining GET paths:

- a file inside the build (for example /assets/index-abc123.js) is served as that file;
- "/" and any single-segment path without a dot (/direction, /review, /review/) return
  index.html, so reloading a page of the single-page app works;
- everything else is a plain 404, so a mistyped API path never answers with the page.
"""

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse


def mount_frontend(app: FastAPI, dist: Path) -> None:
    root = dist.resolve()
    index = root / "index.html"

    @app.get("/{path:path}", include_in_schema=False)
    def frontend(path: str) -> FileResponse:
        candidate = (root / path).resolve()
        if path and candidate.is_relative_to(root) and candidate.is_file():
            return FileResponse(candidate)
        page = path.rstrip("/")
        if "/" not in page and "." not in page:
            return FileResponse(index, headers={"Cache-Control": "no-cache"})
        raise HTTPException(status_code=404, detail="Not Found")
