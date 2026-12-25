"""Polish speech recognition. Audio is sent from memory only to the selected API."""
import asyncio
import io
import logging
import math
import re

from typing import Any

import httpx
from openai import AsyncOpenAI

from backend.agents.ollama_utils import record_usage
from backend.graph.state import NotebookState
from backend.providers import STT, api_key, settings_for_voice
from backend.turn_usage import vocabulary

logger = logging.getLogger(__name__)

_client: AsyncOpenAI | None = None  # optional pre-authenticated SDK client
_ENDPOINTS = {
    "openai": "https://api.openai.com/v1/audio/transcriptions",
    "groq": "https://api.groq.com/openai/v1/audio/transcriptions",
    "mistral": "https://api.mistral.ai/v1/audio/transcriptions",
}
_ASSEMBLY = "https://api.assemblyai.com/v2"
_STRIP_WAKE_PATTERN = re.compile(
    r"^\s*notatni[ku]+[,.]?\s*(zapisz|powiedz)[,.]?\s*",
    flags=re.IGNORECASE,
)


async def close_transcriber() -> None:
    """Compatibility with application shutdown; clients close per request."""


def audio_format(audio: bytes) -> tuple[str, str] | None:
    if audio.startswith(b"\x1aE\xdf\xa3"):
        return "webm", "audio/webm"
    if audio.startswith(b"RIFF") and audio[8:12] == b"WAVE":
        return "wav", "audio/wav"
    if audio[4:8] == b"ftyp":
        return "mp4", "audio/mp4"
    if audio.startswith(b"ID3") or (len(audio) > 1 and audio[0] == 255 and audio[1] & 224 == 224):
        return "mp3", "audio/mpeg"
    return None


async def _assembly(client, audio, model, terms):
    upload = await client.post(_ASSEMBLY + "/upload", content=audio,
                               headers={"Content-Type": "application/octet-stream"})
    payload = dict(audio_url=upload.raise_for_status().json()["upload_url"],
                   speech_models=[model], language_code="pl")
    if terms:
        payload["keyterms_prompt"] = terms
    job = await client.post(_ASSEMBLY + "/transcript", json=payload)
    url = _ASSEMBLY + "/transcript/" + job.raise_for_status().json()["id"]
    try:
        async with asyncio.timeout(45):
            while True:
                result = (await client.get(url)).raise_for_status().json()
                if result["status"] == "completed":
                    return result
                if result["status"] == "error":
                    raise ValueError("Nie udało się rozpoznać mowy.")
                await asyncio.sleep(1)
    finally:
        try:
            (await client.delete(url, timeout=4)).raise_for_status()
        except httpx.HTTPError:
            logger.warning("AssemblyAI: nie potwierdzono usunięcia transkrypcji.")


async def _upload(client, audio, model, terms):
    provider = STT[model].provider
    ext, mime = audio_format(audio) or ("webm", "audio/webm")
    fields = {"model": model}
    if model == "gpt-transcribe":
        fields["languages[]"] = ["pl"]
        fields["keywords[]"] = terms
    elif provider == "mistral":
        fields.update(language="pl", context_bias=terms, timestamp_granularities="segment")
    else:
        fields.update(language="pl", response_format="verbose_json")
        if terms:
            fields["prompt"] = ", ".join(terms)[:220]
    response = await client.post(_ENDPOINTS[provider], data=fields,
                                 files={"file": ("audio." + ext, audio, mime)})
    return response.raise_for_status().json()


async def transcribe(audio: bytes, model: str, agent: str) -> tuple[str, float]:
    config = STT[model]
    provider = config.provider
    key = api_key(provider)
    terms = [t for t in vocabulary() if t and not re.search(r"[<>\r\n]", t)][:50]
    hourly = config.usd_hour
    assembly = provider == "assemblyai"
    auth = key if assembly else "Bearer " + key
    if _client is not None and provider == "openai":
        file = io.BytesIO(audio)
        file.name = "audio." + (audio_format(audio) or ("webm",))[0]
        options: dict[str, Any] = ({"extra_body": {"languages": ["pl"], "keywords": terms}}
                   if model == "gpt-transcribe" else {"language": "pl", "response_format": "verbose_json"})
        reply = await _client.audio.transcriptions.create(model=model, file=file, **options)
        if isinstance(reply, str):  # legacy text-only SDK response, usage unavailable
            return reply.strip(), 0.0
        data = reply.model_dump()
    else:
        if not key:
            raise ValueError("Brak klucza API dla wybranego modelu.")
        async with httpx.AsyncClient(headers={"Authorization": auth}, timeout=30) as client:
            if assembly:
                terms = [t for t in terms if len(t.split()) <= 6][:30]
                data = await _assembly(client, audio, model, terms)
            else:
                data = await _upload(client, audio, model, terms)
    usage = data.get("usage") or {}
    seconds = (usage.get("seconds") or usage.get("prompt_audio_seconds")
               or data.get("duration") or data.get("audio_duration"))
    if seconds is None and data.get("segments"):
        seconds = data["segments"][-1]["end"]
    seconds = float(seconds or 0)
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError("Nieprawidłowa długość nagrania.")
    if not seconds:
        logger.warning("Brak informacji o długości nagrania: %s", model)
    billed = max(10, seconds) if provider == "groq" else seconds
    usd = hourly * billed / 3600
    record_usage(agent, model, usd, audio_seconds=seconds, billed_seconds=billed, usd_hour=hourly)
    return data["text"].strip(), usd


async def transcribe_audio(state: NotebookState) -> dict:
    if not state.audio_data:
        if state.transcription:
            return {}
        return {"error": "Brak danych audio do transkrypcji."}
    try:
        raw, _ = await transcribe(state.audio_data, settings_for_voice()["stt"], "transcription")
        cleaned = _STRIP_WAKE_PATTERN.sub("", raw).strip()
        return {"transcription": cleaned if len(cleaned) > 3 else raw, "error": None}
    except Exception as exc:
        logger.warning("Błąd transkrypcji: %s", type(exc).__name__)
        return {"error": "Nie udało się rozpoznać mowy. Spróbuj ponownie lub wpisz tekst."}
