"""Notes of the user about a repository, for the review."""

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field


class Notes(BaseModel):
    notes: str = Field(max_length=4000)


def add_note_routes(router: APIRouter) -> None:
    @router.get("/repos/{owner}/{repo}/notes")
    def get_notes(owner: str, repo: str, request: Request) -> dict:
        return {"notes": request.app.state.store.get_notes(f"{owner}/{repo}")}

    @router.put("/repos/{owner}/{repo}/notes")
    def put_notes(owner: str, repo: str, body: Notes, request: Request) -> dict:
        request.app.state.store.set_notes(f"{owner}/{repo}", body.notes)
        return {"notes": body.notes}
