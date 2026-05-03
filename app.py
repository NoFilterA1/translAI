import os
import json
import httpx
from collections import deque
from datetime import datetime
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")
MODEL = os.getenv("TRANSLAI_MODEL", "qwen2.5:1.5b")

LANG_NAMES = {
    "en": "English", "nl": "Dutch", "de": "German",
    "fr": "French", "es": "Spanish", "pl": "Polish",
    "it": "Italian", "pt": "Portuguese", "zh": "Chinese",
    "ru": "Russian",
}

app = FastAPI()

# ── SERVER-SIDE PERF LOG ──
_log_buf: deque = deque(maxlen=1000)

class LogEntry(BaseModel):
    type: str        # trigger | first | replace | done | abort
    lang: str
    msg: str
    ms: float | None = None

@app.post("/log")
async def post_log(entry: LogEntry):
    _log_buf.append({
        "ts": datetime.now().strftime("%H:%M:%S.%f")[:-3],
        **entry.model_dump(),
    })
    return {}

@app.get("/logs")
async def get_logs(n: int = 200):
    return list(_log_buf)[-n:]

@app.delete("/logs")
async def clear_logs():
    _log_buf.clear()
    return {}


class TranslateRequest(BaseModel):
    text: str
    target_lang: str
    source_lang: str = "Russian"


class DeltaRequest(BaseModel):
    delta: str            # only new RU words to translate
    context_ru: str = ""  # already translated RU text (committed)
    context_tr: str = ""  # its translation
    target_lang: str
    source_lang: str = "Russian"


class SummarizeRequest(BaseModel):
    text: str
    target_lang: str = "ru"


async def ollama_stream(prompt: str, system: str):
    async with httpx.AsyncClient(timeout=60.0) as client:
        async with client.stream(
            "POST",
            f"{OLLAMA_URL}/api/generate",
            json={
                "model": MODEL,
                "prompt": prompt,
                "system": system,
                "stream": True,
                "options": {"temperature": 0.1, "num_predict": 512},
            },
        ) as response:
            async for line in response.aiter_lines():
                if line:
                    data = json.loads(line)
                    if not data.get("done"):
                        yield data.get("response", "")


@app.post("/translate")
async def translate(req: TranslateRequest, request: Request):
    target = LANG_NAMES.get(req.target_lang, req.target_lang)
    source = LANG_NAMES.get(req.source_lang, req.source_lang)
    system = (
        f"You are a translator. Translate the given text from {source} to {target}. "
        f"Output ONLY the translation. No explanations, no notes, no alternatives."
    )

    async def generate():
        async for chunk in ollama_stream(req.text, system):
            if await request.is_disconnected():
                break
            yield chunk.encode("utf-8")

    return StreamingResponse(generate(), media_type="text/plain; charset=utf-8")


@app.post("/translate-delta")
async def translate_delta(req: DeltaRequest):
    target = LANG_NAMES.get(req.target_lang, req.target_lang)
    source = LANG_NAMES.get(req.source_lang, req.source_lang)

    if req.context_ru and req.context_tr:
        system = (
            f"You are translating {source} to {target} word by word in real time. "
            f"The text «{req.context_ru}» has already been translated as «{req.context_tr}». "
            f"Now translate ONLY the next part: «{req.delta}». "
            f"Output ONLY the {target} translation of «{req.delta}». "
            f"It must flow naturally after «{req.context_tr}». "
            f"Do NOT repeat the previous translation."
        )
    else:
        system = (
            f"Translate this {source} text to {target}. "
            f"Output ONLY the translation, nothing else."
        )

    async def generate():
        async for chunk in ollama_stream(req.delta, system):
            yield chunk.encode("utf-8")

    return StreamingResponse(generate(), media_type="text/plain; charset=utf-8")


@app.post("/summarize")
async def summarize(req: SummarizeRequest):
    target = LANG_NAMES.get(req.target_lang, req.target_lang)
    system = (
        f"Translate the following text to {target} and compress it to the essential "
        f"meaning only. Remove filler words, greetings, and repetitions. "
        f"Be very concise — one or two sentences maximum. "
        f"Output ONLY the compressed translation."
    )

    async def generate():
        async for chunk in ollama_stream(req.text, system):
            yield chunk.encode("utf-8")

    return StreamingResponse(generate(), media_type="text/plain; charset=utf-8")


@app.get("/status")
async def status():
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            r = await client.get(f"{OLLAMA_URL}/api/tags")
            models = [m["name"] for m in r.json().get("models", [])]
            model_ready = any(MODEL in m for m in models)
            return {"ollama": True, "model": MODEL, "ready": model_ready, "models": models}
    except Exception as e:
        return {"ollama": False, "error": str(e)}


app.mount("/static", StaticFiles(directory="static"), name="static")


@app.get("/", response_class=HTMLResponse)
async def index():
    with open("static/index.html", encoding="utf-8") as f:
        return f.read()
