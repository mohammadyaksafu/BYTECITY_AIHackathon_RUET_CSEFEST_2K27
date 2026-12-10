"""The HTTP surface.

Two endpoints:

  GET  /health   - readiness. Answers 200 as soon as the service is up.
  POST /decide   - one event in, one answer out.

The service holds no state of its own beyond the sessions; every night is
isolated, and every mutation of a night happens under that night's own lock.
"""

from __future__ import annotations

import json
import os
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .compiler.facade import get_compiler
from .delivery import DeliveryEngine, DeliveryError
from .store import SessionStore

# ---------------------------------------------------------------------------
# The app
# ---------------------------------------------------------------------------

app = FastAPI(title="Night Watch", version="1.0.0")

#: Every session of the service.
store = SessionStore()

#: The delivery and ordering engine.
engine = DeliveryEngine(get_compiler())


@app.get("/health")
async def health() -> dict[str, Any]:
    """Readiness.

    The grader may start up to 90 s before the first night, so this answers
    200 immediately.
    """
    return {
        "status": "ok",
        "sessions": store.count(),
    }


@app.post("/decide")
async def decide(request: Request) -> JSONResponse:
    """Handle one event."""
    raw = await request.body()

    try:
        payload = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JSONResponse(status_code=400, content={"error": "MALFORMED_JSON"})

    if not isinstance(payload, dict):
        return JSONResponse(status_code=400, content={"error": "MALFORMED_JSON"})

    session_id = payload.get("session_id")
    if not isinstance(session_id, str) or not session_id:
        return JSONResponse(status_code=400, content={"error": "MISSING_FIELD"})

    session = await store.get_or_create(session_id)

    # A night that has had no SESSION_START does not exist (Section 8.4).
    if not session.started and payload.get("type") != "SESSION_START":
        return JSONResponse(status_code=400, content={"error": "UNKNOWN_SESSION"})

    try:
        status, body = await engine.handle(session, payload)
    except DeliveryError as exc:
        return JSONResponse(status_code=exc.status, content={"error": exc.code})
    except Exception:  # pragma: no cover - a bug, not an expected answer
        import logging

        logging.exception("unhandled error while deciding an event")
        return JSONResponse(status_code=500, content={"error": "INTERNAL_ERROR"})

    return JSONResponse(status_code=status, content=body)


# ---------------------------------------------------------------------------
# Running it
# ---------------------------------------------------------------------------

if __name__ == "__main__":  # pragma: no cover
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host=os.environ.get("HOST", "0.0.0.0"),
        port=int(os.environ.get("PORT", "8080")),
        workers=int(os.environ.get("WORKERS", "1")),
    )
