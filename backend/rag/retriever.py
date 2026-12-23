"""
RAG Retriever – pobieranie kontekstu z Qdrant do generowania odpowiedzi.

Pipeline:
  zapytanie użytkownika → embedding → Qdrant search → formatowanie kontekstu
"""

import asyncio
import logging
import time

from langchain_core.documents import Document
from langchain_qdrant import QdrantVectorStore
from qdrant_client import QdrantClient

from backend.config import settings
from backend.rag.embeddings import get_embeddings

logger = logging.getLogger(__name__)

# Gdy Qdrant nie działa, nie próbujemy łączyć się przy każdym zapytaniu –
# nieudane połączenie kosztowało ~10 s na każdą odpowiedź.
_QDRANT_DOWN_TTL_S = 30.0
_qdrant_down_until: float = 0.0
_store: QdrantVectorStore | None = None


def _create_vector_store() -> QdrantVectorStore:
    """Utwórz połączenie z kolekcją Qdrant przez LangChain (blokujące)."""
    client = QdrantClient(host=settings.qdrant_host, port=settings.qdrant_port, timeout=5)
    return QdrantVectorStore(
        client=client,
        collection_name=settings.qdrant_collection,
        embedding=get_embeddings(),
        content_payload_key="content",
        metadata_payload_key="metadata",
    )


async def _get_vector_store() -> QdrantVectorStore | None:
    """Zwróć (cache'owany) vector store albo None, gdy Qdrant jest niedostępny."""
    global _store, _qdrant_down_until
    if _store is not None:
        return _store
    if time.monotonic() < _qdrant_down_until:
        return None
    try:
        # Konstruktor łączy się synchronicznie z Qdrant – nie blokuj pętli zdarzeń.
        _store = await asyncio.to_thread(_create_vector_store)
        return _store
    except Exception as e:
        _qdrant_down_until = time.monotonic() + _QDRANT_DOWN_TTL_S
        logger.warning("Qdrant niedostępny (%s) – RAG pominięty na %.0fs", e, _QDRANT_DOWN_TTL_S)
        return None


async def retrieve_relevant_notes(
    query: str,
    k: int = 4,
    category_filter: str = "",
) -> list[Document]:
    """
    Pobierz k najistotniejszych notatek dla zapytania (RAG retrieval).

    Args:
        query: Pytanie lub temat do wyszukania.
        k: Liczba dokumentów do pobrania.
        category_filter: Opcjonalne filtrowanie według kategorii.

    Returns:
        Lista dokumentów LangChain z treścią i metadanymi.
    """
    store = await _get_vector_store()
    if store is None:
        return []

    try:

        if category_filter:
            docs = await store.asimilarity_search(
                query,
                k=k,
                filter={"category": category_filter},
            )
        else:
            docs = await store.asimilarity_search(query, k=k)

        return docs

    except Exception as e:
        logger.warning("Błąd wyszukiwania RAG: %s", e)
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
