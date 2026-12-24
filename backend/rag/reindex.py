"""
Ponowne indeksowanie notatek z notes.json użytkownika w Qdrant.

Przydatne, gdy notatki trafiły do JSON, ale nie do bazy wektorowej
(np. Qdrant był niedostępny w chwili zapisu). Bezpieczne do wielokrotnego
uruchamiania: przed dodaniem usuwa istniejące wektory danej notatki.

Uruchomienie (w kontenerze backendu):
    python -m backend.rag.reindex USER_ID
"""

import argparse
import asyncio
import uuid

from qdrant_client.models import FieldCondition, Filter, FilterSelector, MatchValue, PointStruct

from backend.rag.collection import collection_name
from backend.tenant import scope
from backend.mcp.tools.notes_tool import _embed, _ensure_collection, _load_notes, _qdrant


async def reindex_notes() -> int:
    name = collection_name()
    notes = _load_notes()
    if not any(notes.values()):
        return 0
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
                    collection_name=name,
                    points_selector=FilterSelector(
                        filter=Filter(must=[FieldCondition(key="note_id", match=MatchValue(value=note["id"]))])
                    ),
                )
                await client.upsert(
                    collection_name=name,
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
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("user_id")
    with scope(parser.parse_args().user_id):
        n = asyncio.run(reindex_notes())
        print(f"Zaindeksowano {n} notatek w kolekcji '{collection_name()}'.")
