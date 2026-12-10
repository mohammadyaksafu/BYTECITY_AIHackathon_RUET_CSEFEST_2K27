"""FastAPI application for the Night Watch service."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .night import ApiError
from .service import NightWatchService, parse_body

app = FastAPI(title="Night Watch", version="2.0.0")

service = NightWatchService()

# A request that waits for a missing seq blocks its thread, never the event
# loop: the other nights and the missing event itself keep flowing.
_pool = ThreadPoolExecutor(max_workers=512, thread_name_prefix="decide")


@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}


@app.post("/decide")
async def decide(request: Request) -> JSONResponse:
    raw = await request.body()
    try:
        event = parse_body(raw)
    except ApiError as error:
        return JSONResponse({"error": error.code}, status_code=error.status)

    loop = asyncio.get_running_loop()
    status, body = await loop.run_in_executor(_pool, service.decide, event)
    return JSONResponse(body, status_code=status)
