"""Wspólne wyszukiwanie tekstowe i semantyczne w notatkach."""

import asyncio
import logging
import time
from dataclasses import dataclass, field
from functools import lru_cache

from langchain_core.documents import Document
from qdrant_client import AsyncQdrantClient
from qdrant_client.models import FieldCondition, Filter, MatchValue

from backend.config import settings
from backend.rag.collection import collection_name
from backend.rag.embeddings import embed_text
from backend.rag.ranking import rank_notes, tokens

logger = logging.getLogger(__name__)

# Gdy Qdrant nie działa, nie próbujemy łączyć się przy każdym zapytaniu –
# nieudane połączenie kosztowało ~10 s na każdą odpowiedź.
_QDRANT_DOWN_TTL_S = 30.0
_client: AsyncQdrantClient | None = None


def _get_client() -> AsyncQdrantClient:
    global _client
    if _client is None:
        _client = AsyncQdrantClient(host=settings.qdrant_host, port=settings.qdrant_port, timeout=5)
    return _client


async def check_index() -> dict[str, str]:
    from backend.mcp.tools.notes_tool import _load_notes

    name = collection_name()
    client = _get_client()
    async with asyncio.timeout(5):
        if not await client.collection_exists(name):
            return {'qdrant': 'missing', 'coverage': 'unknown'}
        info = await client.get_collection(name)
        if getattr(info.config.params.vectors, 'size', None) != settings.embedding_size:
            return {'qdrant': 'dimension_mismatch', 'coverage': 'unknown'}
        notes = await asyncio.to_thread(_load_notes)
        pending = {n['id'] for items in notes.values() for n in items}
        if not pending:
            return {'qdrant': 'ok', 'coverage': 'empty'}
        offset = None
        while pending:
            page, offset = await client.scroll(name, offset=offset, limit=256,
                                               with_payload=['note_id'], with_vectors=False)
            pending.difference_update((p.payload or {}).get('note_id') for p in page)
            if offset is None:
                break
        return {'qdrant': 'ok', 'coverage': 'incomplete' if pending else 'complete'}


@dataclass
class _IndexState:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    health: dict[str, str] = field(default_factory=dict)
    expires: float = 0.0
    down_until: float = 0.0


@lru_cache(maxsize=512)
def _index_state(name: str) -> _IndexState:
    return _IndexState()


async def search_health() -> dict[str, str]:
    state = _index_state(collection_name())
    async with state.lock:
        if not state.health or time.monotonic() >= state.expires:
            try:
                state.health = await check_index()
            except Exception as exc:
                logger.warning('Kontrola indeksu: %s', type(exc).__name__)
                state.health = {'qdrant': 'unverified', 'coverage': 'unknown'}
            state.expires = time.monotonic() + 60
        return state.health.copy()


async def _semantic_scores(query: str, k: int, category: str, report: dict) -> dict[str, float]:
    name = collection_name()
    state = _index_state(name)
    if time.monotonic() < state.down_until:
        report['semantic'] = 'cooldown'
        return {}
    stage = 'qdrant'
    try:
        client = _get_client()
        async with asyncio.timeout(1):
            exists = await client.collection_exists(name)
            if not exists or (await client.get_collection(name)).points_count == 0:
                report.update(semantic='skipped', candidates=False)
                return {}
        stage = 'embedding'
        query_filter = None
        if category:
            query_filter = Filter(must=[FieldCondition(key="category", match=MatchValue(value=category))])
        # Osobne limity mieszczą się w 8 s klienta, również po starcie procesu.
        async with asyncio.timeout(4.5):
            vector = await embed_text(query)
        stage = 'qdrant'
        async with asyncio.timeout(1.5):
            result = await client.query_points(
                collection_name=name,
                query=vector,
                limit=max(12, 3 * k),
                query_filter=query_filter,
                with_payload=["note_id"],
            )
        scores = {}
        for point in result.points:
            note_id = (point.payload or {}).get("note_id")
            if note_id:
                scores[note_id] = max(scores.get(note_id, 0), point.score)
        report.update(semantic='ok', candidates=bool(scores))
        return scores
    except Exception as exc:
        report['semantic'] = stage + ('_timeout' if isinstance(exc, TimeoutError) else '_error')
        if stage == 'qdrant':
            state.down_until = time.monotonic() + _QDRANT_DOWN_TTL_S
        logger.warning("Wyszukiwanie lokalne bez wektorów (%s)", type(exc).__name__)
        return {}


async def retrieve_relevant_notes(
    query: str, k: int = 4, category_filter: str = "", *, semantic: bool = True,
    report: dict | None = None,
) -> list[Document]:
    from backend.mcp.tools.notes_tool import _load_notes

    if not tokens(query):
        return []
    if report is None:
        report = {}
    notes = await asyncio.to_thread(_load_notes)
    if not any(notes.values()):
        report.update(semantic='skipped', candidates=False)
        return []
    scores = await _semantic_scores(query, k, category_filter, report) if semantic else {}
    # Indeks bywa niepełny po awarii lub nieaktualny po usunięciu notatki.
    matches = await asyncio.to_thread(rank_notes, notes, query, scores, category_filter, k)
    return [Document(page_content=n.get("content", ""), metadata=n) for n in matches]


def format_context(documents: list[Document]) -> str:
    """
    Formatuj pobrane dokumenty jako kontekst dla LLM.

    Args:
        documents: Lista dokumentów z Qdrant.

    Returns:
        Sformatowany blok kontekstowy.
    """
    if not documents:
        return "Brak powiązanych notatek w bazie wiedzy."

    parts = []
    for i, doc in enumerate(documents, 1):
        meta = doc.metadata
        category = meta.get("category", "general")
        created = meta.get("created_at", "")[:10]
        enrichment = meta.get("enrichment", "")

        note_text = f"{i}. #{meta.get('id', '')} [{category.upper()}] ({created})\n   {doc.page_content}"
        if enrichment:
            note_text += f"\n   Kontekst: {enrichment[:200]}..."
        parts.append(note_text)

    return "\n\n".join(parts)


async def get_rag_context(query: str, k: int = 4) -> str:
    """
    Pełny pipeline RAG: pobierz dokumenty i zwróć sformatowany kontekst.

    Args:
        query: Zapytanie użytkownika.
        k: Liczba dokumentów.

    Returns:
        Kontekst gotowy do przekazania do LLM.
    """
    docs = await retrieve_relevant_notes(query, k=k)
    return format_context(docs)


def notes_overview(max_per_category: int = 10) -> str:
    """
    Zwięzły spis notatek wg kategorii (najnowsze najpierw) z notes.json użytkownika.

    Uzupełnia RAG: wyszukiwanie semantyczne zwraca tylko k najbardziej
    podobnych notatek, a pytania typu „przeczytaj moje zadania” wymagają
    pełnej listy z danej kategorii.
    """
    # Import lokalny – moduł narzędzi MCP ciągnie klientów OpenAI/Qdrant
    from backend.mcp.tools.notes_tool import CATEGORY_LABELS, _load_notes

    try:
        notes = _load_notes()
    except Exception as e:
        logger.warning("Nie udało się wczytać notatek: %s", e)
        return "Brak dostępu do listy notatek."

    sections = []
    for category, label in CATEGORY_LABELS.items():
        items = sorted(notes.get(category, []), key=lambda n: n.get("created_at", ""), reverse=True)
        if not items:
            continue
        lines = [
            f"- #{n.get('id', '')} ({n.get('created_at', '')[:10]}) {n.get('content', '')}"
            for n in items[:max_per_category]
        ]
        more = len(items) - max_per_category
        if more > 0:
            lines.append(f"- … oraz {more} starszych")
        sections.append(f"{label} [{category}] – {len(items)}:\n" + "\n".join(lines))

    return "\n\n".join(sections) if sections else "Użytkownik nie ma jeszcze żadnych notatek."
