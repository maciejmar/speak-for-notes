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
import secrets
from typing import Literal
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from time import perf_counter
from weakref import WeakValueDictionary

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from datetime import date as CalendarDate
from pydantic import BaseModel, ConfigDict, Field

from backend import accounts, tenant, turn_usage
from backend.providers import router as provider_router, settings_for_voice
from backend.agents.ollama_utils import get_cost_summary
from backend.agents.research import wants_research
from backend.agents.response import spoken_reply, text_to_speech
from backend.agents.transcription import close_transcriber
from backend.graph.notebook_graph import notebook_graph
from backend.graph.state import NotebookState
from backend.rag.index_queue import worker as index_worker
from backend.mcp.tools.calendar_tool import add_calendar_event, get_calendar_events
from backend.mcp.tools.notes_tool import delete_note, get_notes, list_categories, search_notes_semantic

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    accounts.initialize()
    indexing = asyncio.create_task(index_worker(), name='notebook-index')
    try:
        yield
    finally:
        indexing.cancel()
        with suppress(asyncio.CancelledError):
            await indexing
        await close_transcriber()


# ── Aplikacja ─────────────────────────────────────────────────────────────────

app = FastAPI(
    title="Notatnik Głosowy API",
    description="Inteligentny asystent głosowy z LangGraph, MCP i Qdrant RAG",
    version="1.0.0",
    lifespan=lifespan,
)

app.include_router(accounts.router)
app.include_router(provider_router)


@app.middleware('http')
async def private_responses(request: Request, call_next):
    response = await call_next(request)
    if request.url.path.startswith('/api/'):
        response.headers['Cache-Control'] = 'private, no-store'
    return response


async def notebook_owner(user: dict = Depends(accounts.current_user)):
    with tenant.scope(user['id']):
        yield


notebook = APIRouter(dependencies=[Depends(notebook_owner)])
_writers: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()


@asynccontextmanager
async def metered_turn(audio: bool):
    with turn_usage.turn(audio) as usage:
        yield usage


class Vocabulary(BaseModel):
    terms: list[str] = Field(max_length=50)


@notebook.get('/api/vocabulary')
async def vocabulary():
    return {'terms': turn_usage.read_terms()}


@notebook.put('/api/vocabulary')
async def save_vocabulary(body: Vocabulary):
    if any(len(term) > 60 for term in body.terms) or sum(map(len, body.terms)) > 800:
        raise HTTPException(422, 'Maksymalnie 60 znaków na frazę i 800 łącznie.')
    return {'terms': turn_usage.write_terms(body.terms)}


# ── WebSocket ─────────────────────────────────────────────────────────────────

@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    try:
        user = accounts.socket_user(websocket)
    except HTTPException:
        await websocket.close(code=4401)
        return
    with tenant.scope(user['id']):
        await _conversation(websocket, is_admin=user['is_admin'])


class VoiceRequest(BaseModel):
    type: Literal['text', 'audio']
    wake_word: Literal['save', 'respond', 'followup']
    speak: bool = True
    text: str = Field(default='', max_length=8000)
    data: str = Field(default='', max_length=8_000_000)
    continuation: str = Field(default='', max_length=64)
    account: str


class HttpReply:
    """HTTPS delivers only the final message, including speech, in one response."""
    result: dict | None = None

    async def send_json(self, message: dict):
        if message['type'] != 'status':
            self.result = message

    async def send_text(self, message: str):
        await self.send_json(json.loads(message))


# Only server-generated pending actions can be resumed. One short-lived slot per owner.
_pending_http: dict[str, tuple[str, dict]] = {}


@notebook.post('/api/voice')
async def voice_http(command: VoiceRequest, user: dict = Depends(accounts.current_user)):
    uid = tenant.user_id()
    if command.account != uid:
        raise HTTPException(401, 'Zmieniono konto.')
    if command.type == 'audio':
        try:
            if command.text or not base64.b64decode(command.data, validate=True):
                raise ValueError
        except ValueError:
            raise HTTPException(422, 'Nieprawidłowe nagranie.')
    elif command.data:
        raise HTTPException(422, 'Nieprawidłowe polecenie.')
    pending = None
    if command.wake_word == 'followup':
        slot = _pending_http.get(uid)
        if not slot or slot[0] != command.continuation:
            raise HTTPException(409, 'Powtórz całe polecenie.')
        pending = _pending_http.pop(uid)[1]
    reply = HttpReply()
    await _conversation(reply, command.model_dump(), pending, is_admin=user['is_admin'])
    if reply.result is None:
        raise HTTPException(500, 'Brak potwierdzenia.')
    return reply.result


async def _conversation(websocket: WebSocket | HttpReply, single: dict | None = None,
                        pending_action: dict | None = None, *, is_admin: bool = False):
    protocol = None
    if isinstance(websocket, WebSocket):
        protocol = 'notebook.webm.v1' if 'notebook.webm.v1' in websocket.scope.get('subprotocols', []) else None
        await websocket.accept(subprotocol=protocol)
    uid = tenant.user_id()
    writer = _writers.setdefault(uid, asyncio.Lock())
    conversation_messages: list = []

    try:
        while isinstance(websocket, WebSocket) or single is not None:
            binary = None
            payload = single
            single = None
            if isinstance(websocket, WebSocket):
                frame = await websocket.receive()
                if frame['type'] == 'websocket.disconnect':
                    return
                try:
                    if accounts.socket_user(websocket)['id'] != uid:
                        raise HTTPException(401)
                except HTTPException:
                    await websocket.close(code=4401)
                    return
                binary = frame.get('bytes')
                if binary is None:
                    payload = json.loads(frame['text'])
            if binary is not None:
                # Jeden bajt opcji, potem oryginalny WebM (bez konwersji do Base64).
                if not protocol or not 1 < len(binary) <= 6_000_001 or binary[0] > 5:
                    await websocket.send_json({'type': 'error', 'message': 'Nieprawidłowe nagranie.'})
                    continue
                payload = {'type': 'audio', 'split_audio': True, 'speak': bool(binary[0] & 1),
                           'wake_word': ('save', 'respond', 'followup')[binary[0] >> 1]}
            if not isinstance(payload, dict):
                await websocket.send_json({'type': 'error', 'message': 'Nieprawidłowe polecenie.'})
                continue
            msg_type = payload.get("type")

            # ── Przetwarzanie audio ──────────────────────────────────────────
            # „text” – krótkie polecenie rozpoznane już w przeglądarce (Web Speech API)
            if msg_type in ("audio", "text"):
                if not tenant.allow_request('voice', 30):
                    await websocket.send_json({'type': 'error', 'message': 'Limit poleceń. Spróbuj za minutę.'})
                    continue
                wake_word = payload.get("wake_word", "save")
                audio_b64 = payload.get("data", "")
                text = (payload.get("text") or "").strip()
                if len(text) > 8000 or len(audio_b64) > 8_000_000:
                    await websocket.send_json({'type': 'error', 'message': 'Za długa wiadomość.'})
                    continue

                if msg_type == "audio" and not audio_b64 and binary is None:
                    await websocket.send_text(
                        json.dumps({"type": "error", "message": "Brak danych audio."})
                    )
                    continue
                if msg_type == "text" and not text:
                    await websocket.send_text(
                        json.dumps({"type": "error", "message": "Puste polecenie."})
                    )
                    continue

                if binary is not None:
                    audio_bytes = binary[1:]
                else:
                    audio_bytes = base64.b64decode(audio_b64) if audio_b64 else None

                # Statusy pośrednie
                await _send_status(websocket, 'Rozpoznaję mowę…' if audio_bytes else 'Analizuję polecenie…', text)

                # Uruchom graf LangGraph
                if wake_word not in ("save", "respond", "followup"):
                    wake_word = "save"
                options = settings_for_voice()
                initial_state = NotebookState(
                    audio_data=audio_bytes,
                    correction=options.get('correction', True),
                    keep_original=options.get('original', True),
                    speak=payload.get("speak") is not False,
                    transcription=text or None,
                    wake_word_type=wake_word,
                    messages=conversation_messages if options.get('context', True) else [],
                    # Nowe polecenie z hasłem porzuca niedokończoną akcję
                    pending_action=pending_action if wake_word == "followup" else None,
                )

                try:
                    final_state: dict = {}
                    timings = {}
                    queued = perf_counter()
                    async with asyncio.timeout(60.0), writer, metered_turn(bool(audio_bytes)) as usage:
                        previous = perf_counter()
                        timings['queue'] = round((previous - queued) * 1000)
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
                                status = _NEXT_STEP_STATUS.get(node)
                                if node == 'categorize_note' and isinstance(update, dict):
                                    if update.get('awaiting_reply'):
                                        status = 'Przygotowuję pytanie…'
                                    elif update.get('note_category', final_state.get('note_category')) == 'thought' and wants_research(final_state.get('transcription') or ''):
                                        status = 'Sprawdzam źródła…'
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
                    logger.error('Błąd grafu: %s', type(e).__name__)
                    await websocket.send_text(
                        json.dumps({"type": "error", "message": "Nie udało się przetworzyć polecenia."})
                    )
                    continue

                # LangGraph zwraca dict (AddableValuesDict), nie obiekt NotebookState
                fs = final_state if isinstance(final_state, dict) else final_state.__dict__
                if fs.get('open_view') == 'admin' and not is_admin:
                    fs = {**fs, 'open_view': None, 'ui_action': None,
                          'response_text': 'Panel jest dostępny tylko dla administratora.'}

                # Zaktualizuj historię konwersacji (ostatnie 20 wypowiedzi)
                conversation_messages = list(fs.get("messages", []))[-20:] if options.get('context', True) else []
                pending_action = fs.get("pending_action")
                cost = round(usage.usd, 8) if options.get('show_cost', True) else None

                # Odpowiedź
                if fs.get('error'):
                    message = 'Nie rozpoznałem nagrania. Powtórz po pojawieniu się czerwonej fali.'
                    if fs.get('transcription'):
                        message = 'Nie udało się zapisać notatki.' if fs.get('intent') == 'save_note' else 'Nie udało się dokończyć polecenia.'
                    await websocket.send_json({'type': 'error', 'message': message, 'transcription': fs.get('transcription'), 'cost_usd': cost})
                    continue
                result = {
                    "type": "result",
                    "timings": timings,
                    "transcription": fs.get("transcription"),
                    "intent": fs.get("intent"),
                    "category": fs.get("note_category"),
                    "response_text": fs.get("response_text"),
                    "saved_id": fs.get("saved_id"),
                    "saved_content": fs.get('note_content') if fs.get('saved_id') and fs.get('intent') == 'save_note' else None,
                    "cost_usd": cost,
                    "enrichment": fs.get("enrichment"),
                    "awaiting_reply": bool(fs.get("awaiting_reply")),
                    "open_view": fs.get("open_view"),
                    "view_filter": fs.get('view_filter'),
                    "view_date": fs.get('view_date'),
                    "ui_action": fs.get('ui_action'),
                    "search_query": fs.get("search_query"),
                    "search_results": fs.get("search_results"),
                    "changed": _changed_views(fs),
                    "audio": None,
                    "error": fs.get("error"),
                }
                if initial_state.speak and result['response_text']:
                    speech_state = NotebookState.model_validate(fs)
                    result['speech_text'] = spoken_reply(speech_state)
                    if payload.get('split_audio') is True:
                        await websocket.send_json({**result, 'audio_pending': True})
                        result = {'type': 'speech', 'timings': timings, 'awaiting_reply': result['awaiting_reply']}
                    started = perf_counter()
                    try:
                        async with asyncio.timeout(15):
                            audio = (await text_to_speech(speech_state)).get('tts_audio')
                    except (TimeoutError, ValueError):
                        audio = None
                    timings['text_to_speech'] = round((perf_counter() - started) * 1000)
                    result['audio'] = base64.b64encode(audio).decode() if audio else None
                if isinstance(websocket, HttpReply) and pending_action and result.get('awaiting_reply'):
                    token = secrets.token_urlsafe(24)
                    _pending_http[uid] = (token, pending_action)
                    def expire():
                        if _pending_http.get(uid, (None,))[0] == token:
                            _pending_http.pop(uid, None)
                    asyncio.get_running_loop().call_later(120, expire)
                    result['continuation'] = token
                await websocket.send_json(result)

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
    "transcribe_audio": "Analizuję treść…",
    "classify_intent": "Przygotowuję odpowiedź…",
    "categorize_note": "Zapisuję notatkę...",
    "research_topic": "Zapisuję notatkę...",
    "save_note_node": "Przygotowuję odpowiedź...",
    "add_to_calendar": "Przygotowuję odpowiedź...",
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


async def _send_status(websocket: WebSocket | HttpReply, message: str, transcription: str | None = None) -> None:
    if isinstance(websocket, HttpReply):
        return
    payload = {"type": "status", "message": message}
    if transcription:
        payload["transcription"] = transcription
    await websocket.send_text(json.dumps(payload))


# ── REST API ──────────────────────────────────────────────────────────────────

@notebook.get("/api/notes")
async def api_get_notes(
    category: str = Query("", description="Filtruj według kategorii"),
    limit: int = Query(20, ge=1, le=100),
    day: str = Query('', pattern=r'^($|\d{4}-\d{2}-\d{2})$'),
):
    """Pobierz notatki z JSON (paginacja, filtrowanie)."""
    if day:
        from backend.mcp.tools.notes_tool import _load_notes
        return {key: [n for n in rows if n.get('created_at', '')[:10] == day]
                for key, rows in _load_notes().items() if not category or key == category}
    raw = get_notes(category=category, limit=limit)
    return json.loads(raw)


@notebook.get("/api/notes/search")
async def api_search_notes(
    q: str = Query(..., min_length=1, max_length=500, description="Słowa kluczowe lub opis"),
    category: str = Query("", description="Filtruj według kategorii"),
    limit: int = Query(5, ge=1, le=20),
    semantic: bool = Query(True, description="Dołącz wyniki wektorowe po zatwierdzeniu opisu"),
):
    """Wyszukiwanie tekstowe i semantyczne w aktualnych notatkach."""
    report = {"semantic": "skipped"}
    if semantic and not tenant.allow_request('semantic', 60):
        raise HTTPException(429, 'Limit wyszukiwań. Spróbuj za minutę.')
    result = await search_notes_semantic(query=q, limit=limit, category=category,
                                         semantic=semantic, report=report)
    return {"query": q, "results": result, "search": report}


@notebook.delete('/api/notes/{note_id}')
async def remove_note(note_id: str):
    async with _writers.setdefault(tenant.user_id(), asyncio.Lock()):
        result = await delete_note(note_id)
    if not result.startswith('✅'):
        raise HTTPException(404, 'Nie znaleziono notatki.')
    return {'deleted': note_id}


class CalendarEntry(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=250)
    date: str = Field(pattern=r'^\d{4}-\d{2}-\d{2}$')
    time: str = Field(default='', pattern=r'^($|([01]\d|2[0-3]):[0-5]\d)$')
    location: str = Field(default='', max_length=250)
    description: str = Field(default='', max_length=2000)


@notebook.post('/api/calendar', status_code=201)
async def create_event(entry: CalendarEntry):
    try:
        CalendarDate.fromisoformat(entry.date)
    except ValueError:
        raise HTTPException(422, 'Nieprawidłowa data.') from None
    async with _writers.setdefault(tenant.user_id(), asyncio.Lock()):
        add_calendar_event(**entry.model_dump())
    return {'date': entry.date}


@notebook.get("/api/calendar")
async def api_get_calendar(
    date_from: str = Query("", description="Data od YYYY-MM-DD"),
    date_to: str = Query("", description="Data do YYYY-MM-DD"),
):
    """Pobierz wydarzenia kalendarza."""
    raw = get_calendar_events(date_from=date_from, date_to=date_to)
    return json.loads(raw)


@notebook.get("/api/categories")
async def api_get_categories():
    """Statystyki kategorii notatek."""
    raw = list_categories()
    return json.loads(raw)


@notebook.get("/api/costs")
async def api_get_costs():
    """Koszty wywołań fallbackowego LLM (API), gdy lokalna Ollama zawiedzie."""
    return get_cost_summary()


@app.get("/health")
async def health():
    return {'status': 'ok'}


@notebook.get('/api/search-health')
async def index_health():
    from backend.rag.retriever import search_health

    index = await search_health()
    healthy = index['qdrant'] == 'ok' and index['coverage'] in ('complete', 'empty')
    return {'status': 'ok' if healthy else 'degraded', **index}


app.include_router(notebook)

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
