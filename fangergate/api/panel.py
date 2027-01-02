"""The web panel: public static files. All data stays behind /api/v1."""

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

_STATIC = Path(__file__).parent / "static"
_RESERVED = ("api", "health", "panel", "webhooks")

# Trusted Types makes the browser refuse innerHTML: audited data is hostile.
_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self';"
        " base-uri 'none'; form-action 'none'; frame-ancestors 'none';"
        " require-trusted-types-for 'script'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


class _Files(StaticFiles):
    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers.update(_HEADERS)
        return response


def add_panel(app: FastAPI) -> None:
    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(_STATIC / "index.html", headers=_HEADERS)

    app.mount("/panel", _Files(directory=_STATIC), name="panel")

    # The page of one file, /<name>/<id>. Last, so that it never takes a route
    # from the API, health, panel or webhook. The name is only for reading.
    @app.get("/{name}/{file_id:uuid}", include_in_schema=False)
    def file_page(name: str) -> FileResponse:
        if name in _RESERVED:
            raise HTTPException(404, "Not Found")
        return index()
