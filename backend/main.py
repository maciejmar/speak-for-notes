"""
FastAPI – backend notatnika głosowego.

Endpointy:
  WebSocket  /ws                    – real-time audio ↔ odpowiedź
  GET        /api/notes             – pobierz notatki (JSON)
  GET        /api/notes/search      – semantyczne wyszukiwanie (RAG)
  GET        /api/calendar          – pobierz wydarzenia
  GET        /api/categories        – statystyki kategorii
  GET        /health                – status serwisu
  static     /                      – serwuje zbudowany Angular PWA (opcjonalnie)
"""

import asyncio
import base64
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from time import perf_counter

from fastapi import FastAPI, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.agents.ollama_utils import get_cost_summary
from backend.agents.tools_registry import close_mcp_client, init_mcp_tools
from backend.agents.transcription import close_transcriber
from backend.config import settings
from backend.graph.notebook_graph import notebook_graph
from backend.graph.state import NotebookState
from backend.mcp.tools.calendar_tool import get_calendar_events
from backend.mcp.tools.notes_tool import get_notes, list_categories, search_notes_semantic

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


# ── Lifespan – inicjalizacja MCP ─────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Inicjalizuję klienta MCP...")
    try:
        await init_mcp_tools()
        logger.info("MCP gotowy.")
    except Exception as e:
        logger.warning(f"MCP niedostępny: {e} – kontynuuję bez narzędzi MCP.")
    try:
        yield
    finally:
        await close_transcriber()
        await close_mcp_client()
    logger.info("MCP zamknięty.")


# ── Aplikacja ─────────────────────────────────────────────────────────────────

app = FastAPI(
    title="Notatnik Głosowy API",
    description="Inteligentny asystent głosowy z LangGraph, MCP i Qdrant RAG",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── WebSocket ─────────────────────────────────────────────────────────────────

@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    conversation_messages: list = []
    # Niedokończona akcja (agent dopytał) – czeka na odpowiedź „followup”
    pending_action: dict | None = None

    try:
        while True:
            raw = await websocket.receive_text()
            payload = json.loads(raw)

            msg_type = payload.get("type")

            # ── Przetwarzanie audio ──────────────────────────────────────────
            # „text” – krótkie polecenie rozpoznane już w przeglądarce (Web Speech API)
            if msg_type in ("audio", "text"):
                wake_word = payload.get("wake_word", "save")
                audio_b64 = payload.get("data", "")
                text = (payload.get("text") or "").strip()

                if msg_type == "audio" and not audio_b64:
                    await websocket.send_text(
                        json.dumps({"type": "error", "message": "Brak danych audio."})
                    )
                    continue
                if msg_type == "text" and not text:
                    await websocket.send_text(
                        json.dumps({"type": "error", "message": "Puste polecenie."})
                    )
                    continue

                audio_bytes = base64.b64decode(audio_b64) if audio_b64 else None

                # Statusy pośrednie
                await _send_status(
                    websocket,
                    "Transkrybuję nagranie..." if audio_bytes else "Rozpoznaję intencję...",
                )

                # Uruchom graf LangGraph
                if wake_word not in ("save", "respond", "followup"):
                    wake_word = "save"
                initial_state = NotebookState(
                    audio_data=audio_bytes,
                    speak=payload.get("speak") is not False,
                    transcription=text or None,
                    wake_word_type=wake_word,
                    messages=conversation_messages,
                    # Nowe polecenie z hasłem porzuca niedokończoną akcję
                    pending_action=pending_action if wake_word == "followup" else None,
                )

                try:
                    final_state: dict = {}
                    timings = {}
                    previous = perf_counter()
                    async with asyncio.timeout(60.0):
                        # Strumieniuj graf, żeby użytkownik widział, na jakim
                        # etapie jest przetwarzanie (a nie tylko „Transkrybuję...”).
                        async for mode, chunk in notebook_graph.astream(
                            initial_state, stream_mode=["updates", "values"]
                        ):
                            if mode == "values":
                                final_state = chunk
                                continue
                            for node, update in chunk.items():
                                now = perf_counter()
                                timings[node] = round((now - previous) * 1000)
                                previous = now
                                if node == "generate_response" and not initial_state.speak:
                                    continue
                                status = _NEXT_STEP_STATUS.get(node)
                                if status:
                                    preview = None
                                    if node == "transcribe_audio" and isinstance(update, dict):
                                        preview = update.get("transcription")
                                    await _send_status(websocket, status, preview)
                except TimeoutError:
                    logger.error("Graf przekroczył limit czasu 60s.")
                    await websocket.send_text(
                        json.dumps({"type": "error", "message": "Przekroczono limit czasu przetwarzania (60s). Spróbuj ponownie."})
                    )
                    continue
                except Exception as e:
                    logger.error(f"Błąd grafu: {e}", exc_info=True)
                    await websocket.send_text(
                        json.dumps({"type": "error", "message": str(e)})
                    )
                    continue

                # LangGraph zwraca dict (AddableValuesDict), nie obiekt NotebookState
                fs = final_state if isinstance(final_state, dict) else final_state.__dict__

                # Zaktualizuj historię konwersacji (ostatnie 20 wypowiedzi)
                conversation_messages = list(fs.get("messages", []))[-20:]
                pending_action = fs.get("pending_action")

                # Odpowiedź
                tts_audio = fs.get("tts_audio")
                result = {
                    "type": "result",
                    "timings": timings,
                    "transcription": fs.get("transcription"),
                    "intent": fs.get("intent"),
                    "category": fs.get("note_category"),
                    "response_text": fs.get("response_text"),
                    "saved_id": fs.get("saved_id"),
                    "enrichment": fs.get("enrichment"),
                    "awaiting_reply": bool(fs.get("awaiting_reply")),
                    "open_view": fs.get("open_view"),
                    "search_query": fs.get("search_query"),
                    "changed": _changed_views(fs),
                    "audio": base64.b64encode(tts_audio).decode() if tts_audio else None,
                    "error": fs.get("error"),
                }
                await websocket.send_text(json.dumps(result))

            # ── Reset konwersacji ────────────────────────────────────────────
            elif msg_type == "reset":
                conversation_messages = []
                pending_action = None
                await websocket.send_text(
                    json.dumps({"type": "status", "message": "Rozmowa zresetowana."})
                )

            else:
                await websocket.send_text(
                    json.dumps({"type": "error", "message": f"Nieznany typ: {msg_type}"})
                )

    except WebSocketDisconnect:
        logger.info("Klient WebSocket rozłączony.")
    except Exception as e:
        logger.error(f"Błąd WebSocket: {e}", exc_info=True)


# Status wysyłany po zakończeniu danego węzła – opisuje następny krok.
_NEXT_STEP_STATUS: dict[str, str] = {
    "transcribe_audio": "Rozpoznaję intencję...",
    "resolve_followup": "Rozpoznaję intencję...",
    "classify_intent": "Przetwarzam polecenie...",
    "categorize_note": "Zapisuję notatkę...",
    "research_topic": "Zapisuję notatkę...",
    "save_note_node": "Przygotowuję odpowiedź...",
    "add_to_calendar": "Przygotowuję odpowiedź...",
    "generate_response": "Generuję mowę...",
}


def _changed_views(fs: dict) -> list[str]:
    """Które widoki frontend ma odświeżyć (bez przeładowania całej strony)."""
    changed = set(fs.get("changed") or [])
    if fs.get("saved_id"):
        changed.add("notes")
    if fs.get("intent") == "add_calendar" and str(fs.get("response_text", "")).startswith("✅"):
        changed.add("calendar")
    if "notes" in changed:
        changed.add("calendar")  # kalendarz pokazuje też notatki
    changed.add("costs")  # każda tura może dopisać koszt wywołania modelu
    return sorted(changed)


async def _send_status(websocket: WebSocket, message: str, transcription: str | None = None) -> None:
    payload = {"type": "status", "message": message}
    if transcription:
        payload["transcription"] = transcription
    await websocket.send_text(json.dumps(payload))


# ── REST API ──────────────────────────────────────────────────────────────────

@app.get("/api/notes")
async def api_get_notes(
    category: str = Query("", description="Filtruj według kategorii"),
    limit: int = Query(20, ge=1, le=100),
):
    """Pobierz notatki z JSON (paginacja, filtrowanie)."""
    raw = get_notes(category=category, limit=limit)
    return json.loads(raw)


@app.get("/api/notes/search")
async def api_search_notes(
    q: str = Query(..., min_length=1, max_length=500, description="Słowa kluczowe lub opis"),
    category: str = Query("", description="Filtruj według kategorii"),
    limit: int = Query(5, ge=1, le=20),
    semantic: bool = Query(True, description="Dołącz wyniki wektorowe po zatwierdzeniu opisu"),
):
    """Wyszukiwanie tekstowe i semantyczne w aktualnych notatkach."""
    report = {"semantic": "skipped"}
    result = await search_notes_semantic(query=q, limit=limit, category=category,
                                         semantic=semantic, report=report)
    return {"query": q, "results": result, "search": report}


@app.get("/api/calendar")
async def api_get_calendar(
    date_from: str = Query("", description="Data od YYYY-MM-DD"),
    date_to: str = Query("", description="Data do YYYY-MM-DD"),
):
    """Pobierz wydarzenia kalendarza."""
    raw = get_calendar_events(date_from=date_from, date_to=date_to)
    return json.loads(raw)


@app.get("/api/categories")
async def api_get_categories():
    """Statystyki kategorii notatek."""
    raw = list_categories()
    return json.loads(raw)


@app.get("/api/costs")
async def api_get_costs():
    """Koszty wywołań fallbackowego LLM (API), gdy lokalna Ollama zawiedzie."""
    return get_cost_summary()


@app.get("/health")
async def health():
    from backend.rag.retriever import search_health

    index = await search_health()
    healthy = index['qdrant'] == 'ok' and index['coverage'] in ('complete', 'empty')
    return {'status': 'ok' if healthy else 'degraded', **index}


# ── Serwowanie Angular PWA (production build) ────────────────────────────────
# Montowane na końcu żeby nie nadpisywać /api/* endpointów.
# Używaj tego zamiast osobnego ng serve gdy chcesz wszystko na jednym porcie.
_ANGULAR_DIST = Path(__file__).parents[1] / "frontend" / "dist" / "speak-for-notes" / "browser"

if _ANGULAR_DIST.exists():
    # manifest.webmanifest wymaga poprawnego MIME type
    @app.get("/manifest.webmanifest")
    async def manifest():
        return FileResponse(
            _ANGULAR_DIST / "manifest.webmanifest",
            media_type="application/manifest+json",
        )

    # Service Worker musi być serwowany z root scope
    @app.get("/ngsw-worker.js")
    async def ngsw_worker():
        return FileResponse(
            _ANGULAR_DIST / "ngsw-worker.js",
            media_type="application/javascript",
            headers={"Service-Worker-Allowed": "/"},
        )

    # Statyczne pliki Angular
    app.mount("/", StaticFiles(directory=str(_ANGULAR_DIST), html=True), name="angular")
