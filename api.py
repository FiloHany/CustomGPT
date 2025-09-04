#!/usr/bin/env python3
"""
Production-Ready FastAPI server for Gold Trading Assistant using OpenAI API
- CORS configured for Streamlit Cloud (https://aitradingbot.streamlit.app) by default
- Optional Bearer auth via API_SECRET_KEY
- /trading/text-analysis  : text-only analysis
- /trading/chart-upload   : single image + text analysis (UI calls once per image)
- /health                 : quick status with uptime and OpenAI connectivity probe
"""

from __future__ import annotations

import base64
import os
import re
import time
from datetime import datetime, timezone
from typing import List, Optional, Literal

from fastapi import (
    FastAPI, HTTPException, File, UploadFile, Form, Depends, status
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel, Field

# OpenAI SDK (>=1.0)
try:
    from openai import OpenAI  # pip install openai
except Exception as e:
    OpenAI = None  # We'll raise in startup if used without package


# ------------------------------------------------------------------------------
# App & Config
# ------------------------------------------------------------------------------
APP_NAME = "Gold Trading API"
APP_VERSION = "1.0.0"

ALLOWED_ORIGINS = os.getenv(
    "ALLOWED_ORIGINS",
    "https://aitradingbot.streamlit.app,http://localhost:8501"
).split(",")

ALLOWED_HOSTS = os.getenv("ALLOWED_HOSTS", "*").split(",")

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
MODEL_NAME = os.getenv("MODEL_NAME", "gpt-4o-mini")

API_SECRET_KEY = os.getenv("API_SECRET_KEY")  # if set → require Bearer token
ENVIRONMENT = os.getenv("ENVIRONMENT", "production")
LOG_LEVEL = os.getenv("LOG_LEVEL", "info")

# Greeting fallback for very short prompts if backend validation is strict elsewhere
GREET_EN = (
    "Hi 👋 I’m Honest EGY Trader. "
    "Want a quick gold outlook, a chart read, or a full trade plan (entry/stop/targets)?"
)
GREET_AR = (
    "أهلاً 👋 أنا Honest EGY Trader. "
    "تحب نظرة سريعة على الذهب، قراءة الشارت، أو خطة صفقة (دخول/وقف/أهداف)؟"
)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def is_arabic(text: str) -> bool:
    return bool(re.search(r"[\u0600-\u06FF]", text or ""))


# ------------------------------------------------------------------------------
# Security (optional)
# ------------------------------------------------------------------------------
bearer = HTTPBearer(auto_error=False)

def require_auth(credentials: HTTPAuthorizationCredentials = Depends(bearer)) -> None:
    """If API_SECRET_KEY is set, enforce 'Authorization: Bearer <key>'."""
    if not API_SECRET_KEY:
        return
    token = (credentials.credentials if credentials else None)
    if token != API_SECRET_KEY:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing API key",
        )


# ------------------------------------------------------------------------------
# Pydantic Models
# ------------------------------------------------------------------------------
class TradingResponse(BaseModel):
    success: bool
    response: str
    analysis_type: Optional[str] = "general"
    timestamp: str = Field(default_factory=now_iso)
    confidence_score: Optional[float] = None
    trade_ideas: Optional[List[dict]] = []
    error: Optional[str] = None


class TextAnalysisRequest(BaseModel):
    prompt: str = Field(..., min_length=1)  # allow short greetings; UI also handles 422 gracefully
    analysis_type: Optional[str] = "general"
    max_tokens: Optional[int] = 1500
    model: Optional[str] = MODEL_NAME
    store: Optional[bool] = True


# ------------------------------------------------------------------------------
# App init
# ------------------------------------------------------------------------------
app = FastAPI(title=APP_NAME, version=APP_VERSION)

# Trusted hosts (optional but good hygiene)
app.add_middleware(
    TrustedHostMiddleware,
    allowed_hosts=ALLOWED_HOSTS  # e.g. "your-api.onrender.com,localhost"
)

# CORS for Streamlit Cloud + localhost preview
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in ALLOWED_ORIGINS if o.strip()],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

client: Optional[OpenAI] = None


# ------------------------------------------------------------------------------
# Utilities
# ------------------------------------------------------------------------------
def build_messages(system_prompt: Optional[str], user_text: str) -> List[dict]:
    msgs: List[dict] = []
    if system_prompt:
        msgs.append({"role": "system", "content": system_prompt})
    msgs.append({"role": "user", "content": user_text})
    return msgs


def encode_image_to_data_url(image_bytes: bytes, content_type: str) -> str:
    # Default to png if unknown
    ct = content_type or "image/png"
    b64 = base64.b64encode(image_bytes).decode("utf-8")
    return f"data:{ct};base64,{b64}"


def friendly_small_talk(prompt: str) -> str:
    return GREET_AR if is_arabic(prompt) else GREET_EN


def extract_fields(text: str) -> tuple[Optional[float], List[dict]]:
    """
    (Optional) Try to extract confidence and trade ideas if the model returned
    structured hints. Safe to be no-op if plain text.
    """
    # Very light heuristic — you can upgrade to JSON schema prompting in system_prompt.py
    conf = None
    ideas: List[dict] = []
    m = re.search(r"confidence[:\s]+(\d{1,3})(?:%?)", text, re.I)
    if m:
        try:
            conf = float(m.group(1))
        except Exception:
            pass
    return conf, ideas


# ------------------------------------------------------------------------------
# System prompts
# ------------------------------------------------------------------------------
def load_system_prompts() -> tuple[Optional[str], Optional[str]]:
    """Load Arabic/English prompts if system_prompt.py present, else None."""
    try:
        import importlib.util, sys
        sp_path = os.path.join(os.getcwd(), "system_prompt.py")
        if not os.path.exists(sp_path):
            # Also try current module dir (e.g., when deployed)
            sp_path = os.path.join(os.path.dirname(__file__), "system_prompt.py")
        if not os.path.exists(sp_path):
            return (None, None)
        spec = importlib.util.spec_from_file_location("system_prompt", sp_path)
        sp = importlib.util.module_from_spec(spec)  # type: ignore
        assert spec is not None and spec.loader is not None
        spec.loader.exec_module(sp)  # type: ignore
        # Expect variables like System_prompt_1/2; keep flexible:
        sys_en = getattr(sp, "System_prompt_1", None)
        sys_ar = getattr(sp, "System_prompt_2", None)
        return (sys_en, sys_ar)
    except Exception:
        return (None, None)


SYSTEM_PROMPT_EN, SYSTEM_PROMPT_AR = load_system_prompts()


# ------------------------------------------------------------------------------
# Routes
# ------------------------------------------------------------------------------
@app.get("/health")
async def health():
    """Lightweight health check; probes OpenAI key presence and minimal request."""
    ok = bool(OPENAI_API_KEY and OpenAI)
    latency_ms = None
    err = None

    if ok:
        try:
            global client
            if client is None:
                client = OpenAI(api_key=OPENAI_API_KEY)
            t0 = time.time()
            # super tiny probe (avoid heavy usage)
            client.chat.completions.create(
                model=MODEL_NAME,
                messages=[{"role": "user", "content": "ok"}],
                max_tokens=1,
                temperature=0,
                timeout=10,  # type: ignore (supported in >=1.0)
            )
            latency_ms = int((time.time() - t0) * 1000)
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
            ok = False

    return {
        "name": APP_NAME,
        "version": APP_VERSION,
        "time": now_iso(),
        "api_connection": "healthy" if ok else "unavailable",
        "latency_ms": latency_ms,
        "error": err,
        "environment": ENVIRONMENT,
    }


@app.post("/trading/text-analysis", response_model=TradingResponse)
async def text_analysis(req: TextAnalysisRequest, _: None = Depends(require_auth)):
    prompt = (req.prompt or "").strip()

    # Friendly greeting path for short small-talk (fast, no OpenAI call)
    if len(prompt) < 5:
        return TradingResponse(
            success=True,
            response=friendly_small_talk(prompt),
            analysis_type=req.analysis_type or "general",
            confidence_score=None,
            trade_ideas=[],
            error=None,
        )

    # Choose system prompt by language if present
    system_prompt = SYSTEM_PROMPT_AR if is_arabic(prompt) and SYSTEM_PROMPT_AR else SYSTEM_PROMPT_EN

    if not OPENAI_API_KEY or not OpenAI:
        raise HTTPException(status_code=500, detail="OpenAI not configured")

    try:
        global client
        if client is None:
            client = OpenAI(api_key=OPENAI_API_KEY)

        messages = build_messages(system_prompt, prompt)

        completion = client.chat.completions.create(
            model=req.model or MODEL_NAME,
            messages=messages,
            max_tokens=req.max_tokens or 1500,
            temperature=0.4,
            timeout=60,  # type: ignore
        )
        text = completion.choices[0].message.content or ""
        conf, ideas = extract_fields(text)

        return TradingResponse(
            success=True,
            response=text,
            analysis_type=req.analysis_type or "general",
            confidence_score=conf,
            trade_ideas=ideas,
            error=None,
        )
    except Exception as e:
        return TradingResponse(
            success=False,
            response="Failed to analyze text",
            analysis_type=req.analysis_type or "general",
            confidence_score=None,
            trade_ideas=[],
            error=f"{type(e).__name__}: {e}",
        )


@app.post("/trading/chart-upload", response_model=TradingResponse)
async def chart_upload(
    image: UploadFile = File(...),
    prompt: Optional[str] = Form(""),
    model: Optional[str] = Form(None),
    max_tokens: Optional[int] = Form(1500),
    store: Optional[bool] = Form(True),
    _: None = Depends(require_auth),
):
    # Validate content type and size
    if not image.content_type or not image.content_type.startswith("image/"):
        raise HTTPException(status_code=400, detail="File must be an image")

    # Read bytes and enforce 10MB limit robustly
    image_bytes = await image.read()
    if len(image_bytes) > 10 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Image too large (max 10MB)")

    # If user typed nothing, provide a reasonable default prompt
    prompt = (prompt or "").strip()
    if not prompt:
        prompt = "Analyze this chart and explain trend, key levels, and a possible trade plan."

    if not OPENAI_API_KEY or not OpenAI:
        raise HTTPException(status_code=500, detail="OpenAI not configured")

    try:
        global client
        if client is None:
            client = OpenAI(api_key=OPENAI_API_KEY)

        system_prompt = SYSTEM_PROMPT_AR if is_arabic(prompt) and SYSTEM_PROMPT_AR else SYSTEM_PROMPT_EN

        data_url = encode_image_to_data_url(image_bytes, image.content_type or "image/png")

        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({
            "role": "user",
            "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": data_url}},
            ],
        })

        completion = client.chat.completions.create(
            model=model or MODEL_NAME,
            messages=messages,
            max_tokens=max_tokens or 1500,
            temperature=0.4,
            timeout=90,  # type: ignore
        )
        text = completion.choices[0].message.content or ""
        conf, ideas = extract_fields(text)

        return TradingResponse(
            success=True,
            response=text,
            analysis_type="chart",
            confidence_score=conf,
            trade_ideas=ideas,
            error=None,
        )
    except Exception as e:
        return TradingResponse(
            success=False,
            response="Failed to analyze image",
            analysis_type="chart",
            confidence_score=None,
            trade_ideas=[],
            error=f"{type(e).__name__}: {e}",
        )


@app.get("/")
async def root():
    return {
        "name": APP_NAME,
        "version": APP_VERSION,
        "time": now_iso(),
        "docs": "/docs",
        "health": "/health",
    }


# ------------------------------------------------------------------------------
# Startup log
# ------------------------------------------------------------------------------
@app.on_event("startup")
async def on_startup():
    app.state.start_time = time.time()
    if not OPENAI_API_KEY:
        print("[WARN] OPENAI_API_KEY not set — endpoints will 500 if invoked.")
    print(f"[STARTED] {APP_NAME} v{APP_VERSION} at {now_iso()} (env={ENVIRONMENT})")


# ------------------------------------------------------------------------------
# Local run
# ------------------------------------------------------------------------------
if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        app,  # run the object directly (safe if file/module name changes)
        host=os.getenv("HOST", "0.0.0.0"),
        port=int(os.getenv("PORT", "8000")),
        reload=(ENVIRONMENT != "production"),
        log_level=LOG_LEVEL,
        workers=int(os.getenv("WORKERS", "1")) if ENVIRONMENT == "production" else 1,
    )
