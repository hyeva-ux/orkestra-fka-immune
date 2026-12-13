"""Explicit, standalone lookup. No desk, workflow or handbook inputs."""
from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, StrictStr

from orkestra import activity
from orkestra.regulations import discover
from . import runtime

router = APIRouter()


class Lookup(BaseModel):
    model_config = ConfigDict(extra="forbid")
    jurisdiction: StrictStr | None = None
    walkthrough_id: StrictStr | None = None


@router.post("/api/regulations")
def regulations(request: Request, body: Lookup | None = None):
    if request.query_params:
        return {"status": "unsupported", "sources": []}
    if not body or not body.jurisdiction:
        return {"status": "needs_jurisdiction", "sources": []}
    if body.jurisdiction != "GB":
        return {"status": "unsupported", "sources": []}
    if runtime.PREVIEW:
        return {"status": "preview", "sources": []}
    scope = activity.walkthrough()
    if body.walkthrough_id is not None and body.walkthrough_id != scope.walkthrough_id:
        return {"status": "unavailable", "sources": []}
    # Bind all subsequent scrapes to the walkthrough that requested the search,
    # even if a different walkthrough is accepted while a request is in flight.
    with activity.bind(scope):
        return discover()
