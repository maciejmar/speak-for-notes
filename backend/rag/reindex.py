"""
Ponowne indeksowanie notatek z data/notes.json w Qdrant.

Przydatne, gdy notatki trafiły do JSON, ale nie do bazy wektorowej
(np. Qdrant był niedostępny w chwili zapisu). Bezpieczne do wielokrotnego
uruchamiania: przed dodaniem usuwa istniejące wektory danej notatki.

Uruchomienie (w kontenerze backendu):
    python -m backend.rag.reindex
"""

import asyncio
import uuid

from qdrant_client.models import FieldCondition, Filter, FilterSelector, MatchValue, PointStruct

from backend.config import settings
from backend.mcp.tools.notes_tool import _embed, _ensure_collection, _load_notes, _qdrant


async def reindex_notes() -> int:
    notes = _load_notes()
    client = _qdrant()
    try:
        await _ensure_collection(client)
        count = 0
        for category, items in notes.items():
            for note in items:
                text = "\n".join(filter(None, [note.get("content", ""), note.get("enrichment", "")]))
                if not text:
                    continue
                embedding = await _embed(text)

                await client.delete(
                    collection_name=settings.qdrant_collection,
                    points_selector=FilterSelector(
                        filter=Filter(must=[FieldCondition(key="note_id", match=MatchValue(value=note["id"]))])
                    ),
                )
                await client.upsert(
                    collection_name=settings.qdrant_collection,
                    points=[
                        PointStruct(
                            id=str(uuid.uuid4()),
                            vector=embedding,
                            payload={
                                "note_id": note["id"],
                                "category": category,
                                "content": note.get("content", ""),
                                "raw_transcription": note.get("raw_transcription", ""),
                                "enrichment": note.get("enrichment", ""),
                                "created_at": note.get("created_at", ""),
                            },
                        )
                    ],
                )
                count += 1
        return count
    finally:
        await client.close()


if __name__ == "__main__":
    n = asyncio.run(reindex_notes())
    print(f"Zaindeksowano {n} notatek w kolekcji '{settings.qdrant_collection}'.")
