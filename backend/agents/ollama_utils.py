"""Cloud routing for notebook agents, local Ollama fallback and tenant usage."""
import asyncio
import threading
import json
import logging
import time
from datetime import datetime
from typing import Any, TypeVar

from langchain_core.messages import AIMessage, BaseMessage, convert_to_openai_messages
from langchain_core.runnables import Runnable
from langchain_ollama import ChatOllama
from backend.providers import LLM, api_key, settings_for_voice
from backend.turn_usage import add_cost
from pydantic import BaseModel
import httpx

from backend.config import settings

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

_ledger_lock = threading.Lock()

_resolved_model: str | None = None

# Gdy Ollama nie odpowiada, zapamiętujemy to na chwilę – inaczej każde wywołanie
# LLM czeka kilka sekund na nieudane połączenie (na Windows ~2 s na próbę),
# a w jednym przebiegu grafu takich wywołań jest kilka.
_OLLAMA_DOWN_TTL_S = 60.0
_ollama_down_until: float = 0.0


def _ollama_is_down() -> bool:
    return time.monotonic() < _ollama_down_until


def _mark_ollama_down() -> None:
    global _ollama_down_until
    _ollama_down_until = time.monotonic() + _OLLAMA_DOWN_TTL_S


async def get_ollama_model() -> str:
    """Zwraca nazwę modelu do użycia z Ollamą – wynik cache'owany na cały proces."""
    global _resolved_model
    if _resolved_model is not None:
        return _resolved_model
    if _ollama_is_down():
        return settings.ollama_model

    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(f"{settings.ollama_base_url}/api/tags")
            resp.raise_for_status()
            models = resp.json().get("models", [])
    except Exception:
        _mark_ollama_down()
        logger.warning(
            "Nie udało się pobrać listy modeli z Ollamy (%s) – używam skonfigurowanego '%s'",
            settings.ollama_base_url,
            settings.ollama_model,
        )
        return settings.ollama_model

    names = [m["name"] for m in models]

    if settings.ollama_model in names:
        _resolved_model = settings.ollama_model
        return _resolved_model

    fallback = next(
        (m["name"] for m in models if "completion" in m.get("capabilities", [])),
        names[0] if names else settings.ollama_model,
    )
    logger.warning(
        "Model '%s' niedostępny w Ollamie. Dostępne: %s. Używam zamiast tego: '%s'",
        settings.ollama_model,
        names,
        fallback,
    )
    _resolved_model = fallback
    return _resolved_model


def _ollama_chat(model: str, temperature: float, schema: type[BaseModel] | None) -> Runnable:
    chat = ChatOllama(model=model, base_url=settings.ollama_base_url, temperature=temperature)
    return chat.with_structured_output(schema, method="json_schema") if schema else chat


async def _invoke_ollama(
    messages: list[BaseMessage], schema: type[T] | None, temperature: float
) -> Any:
    if _ollama_is_down():
        raise ConnectionError("Ollama oznaczona jako niedostępna")
    llm = _ollama_chat(await get_ollama_model(), temperature, schema)
    try:
        return await asyncio.wait_for(llm.ainvoke(messages), timeout=settings.ollama_timeout)
    except (asyncio.TimeoutError, ConnectionError, httpx.TransportError):
        _mark_ollama_down()
        raise


async def _invoke_cloud(
    messages: list[BaseMessage], schema: type[T] | None, temperature: float, agent_name: str
) -> Any:
    reason = agent_name in {"response", "intent_complex"}
    role = "analysis" if reason or agent_name in {"analysis", "research", "overview", "topic_overview"} else "simple"
    model = settings_for_voice()[role]
    provider = LLM[model].provider
    key = api_key(provider)
    if not key:
        raise ValueError("Brak klucza API dla wybranego modelu.")
    url = "https://api.openai.com/v1" if provider == "openai" else "https://api.groq.com/openai/v1"
    payload = dict(model=model, messages=convert_to_openai_messages(messages))
    if provider == "openai":
        payload["store"] = False
    if model == "gpt-4o-mini":
        payload["temperature"] = temperature
    else:
        payload["reasoning_effort"] = "low" if provider == "groq" or (reason and model == 'gpt-5.4-mini') else "none"
    if schema:
        payload["response_format"] = {"type": "json_schema", "json_schema": {
            "name": schema.__name__, "schema": schema.model_json_schema(), "strict": False}}
    async with httpx.AsyncClient(timeout=settings.openai_timeout) as client:
        response = await client.post(url + "/chat/completions", json=payload,
                                     headers={"Authorization": f"Bearer {key}"})
        data = response.raise_for_status().json()
    # Account for provider usage even when schema validation fails.
    _record_cost(agent_name, data.get("usage"), model)
    content = data["choices"][0]["message"]["content"]
    return schema.model_validate_json(content) if schema else AIMessage(content=content)


async def invoke_llm(
    messages: list[BaseMessage],
    *,
    schema: type[T] | None = None,
    temperature: float = 0,
    agent_name: str = "",
) -> Any:
    async def cloud() -> Any:
        return await _invoke_cloud(messages, schema, temperature, agent_name)

    async def ollama() -> Any:
        return await _invoke_ollama(messages, schema, temperature)

    providers = [("ollama", ollama), ("cloud", cloud)]
    if settings.llm_primary != "ollama":
        providers.reverse()

    (first_name, first), (second_name, second) = providers
    try:
        return await first()
    except Exception as e:
        logger.warning(
            "%s zawiódł w '%s' (%s) – przełączam na %s",
            first_name, agent_name, type(e).__name__, second_name,
        )
    return await second()


def _record_cost(agent_name: str, usage: dict | None, model: str | None = None) -> None:
    if not usage:
        return
    model = model or settings_for_voice()["simple"]
    price = LLM[model]
    inputs = usage.get("prompt_tokens", usage.get("input_tokens", 0))
    outputs = usage.get("completion_tokens", usage.get("output_tokens", 0))
    details = usage.get("prompt_tokens_details") or {}
    cached = details.get("cached_tokens") or 0
    writes = details.get("cache_write_tokens") or 0
    surcharge = writes * 0.025 if model == "gpt-6-luna" else 0
    long = model == "gpt-6-luna" and inputs > 272_000
    cost = (((inputs - cached) * price.input + cached * price.cached + surcharge) * (2 if long else 1)
            + outputs * price.output * (1.5 if long else 1)) / 1_000_000
    record_usage(agent_name, model, cost, input_tokens=inputs, output_tokens=outputs, cached_tokens=cached,
                 cache_write_tokens=writes)


def record_usage(agent: str, model: str, usd: float, *, input_tokens=0, output_tokens=0, **details):
    entry = dict(timestamp=datetime.now().isoformat(), agent=agent, model=model,
                 input_tokens=input_tokens, output_tokens=output_tokens, cost_usd=usd, **details)
    path = settings.costs_file
    # One Uvicorn process; calls can arrive concurrently via workers and comparisons.
    with _ledger_lock:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        entries = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
        entries.append(entry)
        staging = path.with_suffix(".tmp")
        staging.write_text(json.dumps(entries, ensure_ascii=False), encoding="utf-8")
        staging.replace(path)
    add_cost(usd)


def get_cost_summary() -> dict:
    """Zagregowane statystyki kosztów wywołań LLM i transkrypcji."""
    if not settings.costs_file.exists():
        return {
            "total_cost_usd": 0.0,
            "total_calls": 0,
            "total_input_tokens": 0,
            "total_output_tokens": 0,
            "by_agent": {},
            "recent": [],
            "model": settings_for_voice()["simple"],
        }

    entries: list[dict] = json.loads(settings.costs_file.read_text(encoding="utf-8"))

    by_agent: dict[str, dict] = {}
    for e in entries:
        stats = by_agent.setdefault(e["agent"], {"calls": 0, "cost_usd": 0.0})
        stats["calls"] += 1
        stats["cost_usd"] += e["cost_usd"]
    for stats in by_agent.values():
        stats["cost_usd"] = round(stats["cost_usd"], 6)

    return {
        "total_cost_usd": round(sum(e["cost_usd"] for e in entries), 6),
        "total_calls": len(entries),
        "total_input_tokens": sum(e["input_tokens"] for e in entries),
        "total_output_tokens": sum(e["output_tokens"] for e in entries),
        "by_agent": by_agent,
        "recent": list(reversed(entries[-20:])),
        "model": settings_for_voice()["simple"],
    }
