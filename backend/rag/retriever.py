"""
RAG Retriever – pobieranie kontekstu z Qdrant do generowania odpowiedzi.

Pipeline:
  zapytanie użytkownika → embedding → Qdrant search → formatowanie kontekstu
"""

import logging
import time

from langchain_core.documents import Document
from qdrant_client import AsyncQdrantClient
from qdrant_client.models import FieldCondition, Filter, MatchValue

from backend.config import settings
from backend.rag.embeddings import embed_text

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


async def retrieve_relevant_notes(
    query: str,
    k: int = 4,
    category_filter: str = "",
) -> list[Document]:
    """
    Pobierz k najistotniejszych notatek dla zapytania (RAG retrieval).

    Notatki są zapisywane w Qdrant z płaskim payloadem (content, category,
    created_at, enrichment…) przez narzędzie MCP save_note – cały payload
    trafia do metadata dokumentu.
    """
    global _qdrant_down_until
    if time.monotonic() < _qdrant_down_until:
        return []

    try:
        query_filter = None
        if category_filter:
            query_filter = Filter(
                must=[FieldCondition(key="category", match=MatchValue(value=category_filter))]
            )

        vector = await embed_text(query)
        result = await _get_client().query_points(
            collection_name=settings.qdrant_collection,
            query=vector,
            limit=k,
            query_filter=query_filter,
            with_payload=True,
        )
        return [
            Document(page_content=(p.payload or {}).get("content", ""), metadata=dict(p.payload or {}))
            for p in result.points
        ]

    except Exception as e:
        _qdrant_down_until = time.monotonic() + _QDRANT_DOWN_TTL_S
        logger.warning("RAG niedostępny (%s: %s) – pomijam na %.0fs", type(e).__name__, e, _QDRANT_DOWN_TTL_S)
        return []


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

        note_text = f"{i}. [{category.upper()}] ({created})\n   {doc.page_content}"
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
