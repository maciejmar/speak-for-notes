"""Server-wide, administrator-selected models. Credentials stay in the environment."""
import asyncio
import base64
import json
import time
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

from fastapi import APIRouter, Depends, HTTPException

from backend import accounts, tenant
from backend.config import settings
from backend.turn_usage import turn

router = APIRouter(prefix="/api")


@dataclass(frozen=True)
class Speech:
    provider: str
    label: str
    usd_hour: float


@dataclass(frozen=True)
class Chat:
    provider: str
    label: str
    input: float
    output: float
    cached: float


STT = {
    "gpt-transcribe": Speech("openai", "OpenAI GPT-Transcribe", 0.27),
    "whisper-large-v3-turbo": Speech("groq", "Groq Whisper Large V3 Turbo", 0.04),
    "whisper-large-v3": Speech("groq", "Groq Whisper Large V3", 0.111),
    "voxtral-mini-transcribe-3-1": Speech("mistral", "Mistral Voxtral Mini 3.1 (preview)", 0.21),
    "universal-2": Speech("assemblyai", "AssemblyAI Universal-2", 0.15),
    "whisper-1": Speech("openai", "OpenAI Whisper (do 26.02.2027)", 0.36),
}
LLM = {
    "gpt-6-luna": Chat("openai", "OpenAI GPT-6 Luna", 0.10, 0.50, 0.01),
    "gpt-5.4-mini": Chat("openai", "OpenAI GPT-5.4 mini", 0.75, 4.50, 0.075),
    "openai/gpt-oss-20b": Chat("groq", "Groq GPT-OSS 20B", 0.17, 0.36, 0.09),
    "gpt-4o-mini": Chat("openai", "OpenAI GPT-4o mini (do 14.01.2027)", 0.15, 0.60, 0.075),
}
_FLAGS = dict(correction=True, original=True, context=True, recurrence=True,
              show_cost=True, server_audio=True)
_MODELS = {"stt": STT, "simple": LLM, "analysis": LLM}


def api_key(provider: str) -> str:
    return getattr(settings, provider + "_api_key").strip()


def _validate(data: dict, require_keys: bool) -> None:
    if set(data) != _FLAGS.keys() | _MODELS.keys() or any(type(data[k]) is not bool for k in _FLAGS):
        raise HTTPException(422, "Nieprawidłowe ustawienia głosu.")
    for field, models in _MODELS.items():
        name = data[field]
        if not isinstance(name, str) or name not in models:
            raise HTTPException(422, "Nieznany model.")
        if require_keys and not api_key(models[name].provider):
            raise HTTPException(422, "Brak klucza API dla wybranego modelu.")


def settings_for_voice() -> dict:
    path = settings.data_dir / "voice-settings.json"
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        _validate(data, require_keys=False)
        return data
    # Migrate old deployment defaults only until an administrator saves a choice.
    return dict(_FLAGS, stt=settings.whisper_model if settings.whisper_model in STT.keys() - {'whisper-1'} else "gpt-transcribe",
                simple=settings.openai_model if settings.openai_model in LLM.keys() - {'gpt-4o-mini'} else "gpt-6-luna",
                analysis="gpt-5.4-mini")


def _admin(user: dict = Depends(accounts.current_user)) -> dict:
    if not user["is_admin"]:
        raise HTTPException(403, "Brak uprawnień administratora.")
    return user


@router.get("/voice-settings")
def voice_settings(user: dict = Depends(accounts.current_user)):
    return settings_for_voice()


@router.get("/admin/models")
def catalog(user: dict = Depends(_admin)):
    def item(name, model):
        return dict(id=name, label=model.label, available=bool(api_key(model.provider)))

    return {"settings": settings_for_voice(),
            "stt": [dict(item(k, v), usd_hour=v.usd_hour) for k, v in STT.items()],
            "llm": [dict(item(k, v), input=v.input, output=v.output) for k, v in LLM.items()]}


@router.put("/admin/models")
def save_models(body: dict, user: dict = Depends(_admin)):
    _validate(body, require_keys=True)
    with NamedTemporaryFile(dir=settings.data_dir, mode="w", delete=False) as tmp:
        json.dump(body, tmp)
    Path(tmp.name).replace(settings.data_dir / "voice-settings.json")
    return settings_for_voice()

_AUDIO_LIMIT = 5 * 1024 * 1024


@router.post("/admin/compare")
async def compare(body: dict, user: dict = Depends(_admin)):
    names = body.get("models")
    if (not isinstance(names, list) or not 1 <= len(names) <= len(STT)
            or any(not isinstance(n, str) or n not in STT or not api_key(STT[n].provider) for n in names)
            or len(set(names)) != len(names)):
        raise HTTPException(422, "Wybierz dostępne modele bez powtórzeń.")
    data = body.get("data")
    if not isinstance(data, str) or not data:
        raise HTTPException(422, "Brak nagrania.")
    if len(data) > 4 * ((_AUDIO_LIMIT + 2) // 3):
        raise HTTPException(413, "Maksymalny rozmiar nagrania: 5 MiB.")
    try:
        audio = base64.b64decode(data, validate=True)
    except ValueError:
        raise HTTPException(422, "Nieprawidłowe nagranie.") from None
    if len(audio) > _AUDIO_LIMIT:
        raise HTTPException(413, "Maksymalny rozmiar nagrania: 5 MiB.")
    from backend.agents.transcription import audio_format, transcribe
    if not audio_format(audio):
        raise HTTPException(422, "Wybierz WebM, WAV, MP3 lub M4A/MP4.")

    async def one(name):
        started = time.monotonic()
        result = dict(id=name, text="", usd=0.0)
        try:
            result["text"], result["usd"] = await transcribe(audio, name, "compare")
        except Exception:
            result["error"] = "Transkrypcja nie powiodła się. Sprawdź nagranie i dostęp do modelu."
        result["ms"] = round((time.monotonic() - started) * 1000)
        return result

    with tenant.scope(user["id"]):
        if not tenant.allow_request("compare", 6):
            raise HTTPException(429, "Za dużo porównań. Spróbuj za minutę.")
        with turn():
            return {"results": await asyncio.gather(*(one(n) for n in names))}
