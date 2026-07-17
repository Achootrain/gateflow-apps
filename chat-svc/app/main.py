"""Small Gemini-backed HTTP service; infrastructure owns all credentials."""
import json
import logging
import os
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger("chat-svc")
app = FastAPI()

# Overridable per env so a model bump is a deployment change, not a code change.
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite")
GEMINI_URL = (
    "https://generativelanguage.googleapis.com/v1beta/"
    f"models/{GEMINI_MODEL}:generateContent"
)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=8_000)


def log(event: str, **fields: Any) -> None:
    """Keep stdout machine-readable for Loki and platform log collectors."""
    logger.info(json.dumps({"event": event, **fields}))


def reply_from(payload: dict[str, Any]) -> str:
    try:
        return payload["candidates"][0]["content"]["parts"][0]["text"]
    except (IndexError, KeyError, TypeError) as error:
        raise ValueError("Gemini returned no reply text") from error


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/chat")
async def chat(request: ChatRequest) -> dict[str, str]:
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        log("chat_configuration_error", reason="missing_gemini_api_key")
        raise HTTPException(status_code=502, detail="chat provider unavailable")

    body = {"contents": [{"parts": [{"text": request.message}]}]}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(10.0)) as client:
            # Header, not query param: keys in URLs leak into proxy/access logs.
            response = await client.post(
                GEMINI_URL, headers={"x-goog-api-key": api_key}, json=body
            )
            response.raise_for_status()
        reply = reply_from(response.json())
    except (httpx.HTTPError, ValueError) as error:
        log("chat_provider_error", error_type=type(error).__name__)
        raise HTTPException(status_code=502, detail="chat provider unavailable") from error

    log("chat_completed", message_length=len(request.message), reply_length=len(reply))
    return {"reply": reply}
