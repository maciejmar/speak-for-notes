"""Wspólne wyszukiwanie tekstowe i semantyczne w notatkach."""

import asyncio
import logging
import time

from langchain_core.documents import Document
from qdrant_client import AsyncQdrantClient
from qdrant_client.models import FieldCondition, Filter, MatchValue

from backend.config import settings
from backend.rag.embeddings import embed_text
from backend.rag.ranking import rank_notes, tokens

logger = logging.getLogger(__name__)

# Gdy Qdrant nie działa, nie próbujemy łączyć się przy każdym zapytaniu –
# nieudane połączenie kosztowało ~10 s na każdą odpowiedź.
_QDRANT_DOWN_TTL_S = 30.0
_qdrant_down_until: float = 0.0
_client: AsyncQdrantClient | None = None


def _get_client() -> AsyncQdrantClient:
    global _client
    if _client is None:
        _client = AsyncQdrantClient(host=settings.qdrant_host, port=settings.qdrant_port, timeout=5)
    return _client


async def check_index() -> dict[str, str]:
    from backend.mcp.tools.notes_tool import _load_notes

    client = _get_client()
    name = settings.qdrant_collection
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


_health_lock = asyncio.Lock()
_health_cache: dict[str, str] = {}
_expires = 0.0


async def search_health() -> dict[str, str]:
    global _expires, _health_cache
    async with _health_lock:
        if not _health_cache or time.monotonic() >= _expires:
            try:
                _health_cache = await check_index()
            except Exception as exc:
                logger.warning('Kontrola indeksu: %s', type(exc).__name__)
                _health_cache = {'qdrant': 'unverified', 'coverage': 'unknown'}
            _expires = time.monotonic() + 60
        return _health_cache.copy()


async def _semantic_scores(query: str, k: int, category: str, report: dict) -> dict[str, float]:
    global _qdrant_down_until
    if time.monotonic() < _qdrant_down_until:
        report['semantic'] = 'cooldown'
        return {}
    stage = 'embedding'
    try:
        query_filter = None
        if category:
            query_filter = Filter(must=[FieldCondition(key="category", match=MatchValue(value=category))])
        # Osobne limity mieszczą się w 8 s klienta, również po starcie procesu.
        async with asyncio.timeout(4.5):
            vector = await embed_text(query)
        stage = 'qdrant'
        async with asyncio.timeout(1.5):
            result = await _get_client().query_points(
                collection_name=settings.qdrant_collection,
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
            _qdrant_down_until = time.monotonic() + _QDRANT_DOWN_TTL_S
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
    scores = await _semantic_scores(query, k, category_filter, report) if semantic else {}
    # Indeks bywa niepełny po awarii lub nieaktualny po usunięciu notatki.
    matches = await asyncio.to_thread(lambda: rank_notes(_load_notes(), query, scores, category_filter, k))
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
    Zwięzły spis notatek wg kategorii (najnowsze najpierw) z data/notes.json.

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
