"""Narzędzia MCP do zarządzania notatkami – zapis do JSON + Qdrant."""

import json
import sys
import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional

from openai import AsyncOpenAI
from qdrant_client import AsyncQdrantClient
from qdrant_client.models import Distance, PointStruct, VectorParams

from backend.config import settings

CATEGORIES = ["address", "thought", "task", "event", "general"]

CATEGORY_LABELS = {
    "address": "Adresy i kontakty",
    "thought": "Myśli do zapamiętania",
    "task": "Rzeczy do zrobienia",
    "event": "Wydarzenia",
    "general": "Ogólne",
}


def _load_notes() -> dict:
    if not settings.notes_file.exists():
        return {cat: [] for cat in CATEGORIES}
    return json.loads(settings.notes_file.read_text(encoding="utf-8"))


def _persist_notes(notes: dict) -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.notes_file.write_text(
        json.dumps(notes, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def _qdrant() -> AsyncQdrantClient:
    return AsyncQdrantClient(host=settings.qdrant_host, port=settings.qdrant_port)


async def _ensure_collection(client: AsyncQdrantClient) -> None:
    collections = await client.get_collections()
    names = [c.name for c in collections.collections]
    if settings.qdrant_collection not in names:
        await client.create_collection(
            collection_name=settings.qdrant_collection,
            vectors_config=VectorParams(
                size=settings.embedding_size, distance=Distance.COSINE
            ),
        )


async def _embed(text: str) -> list[float]:
    openai = AsyncOpenAI(api_key=settings.openai_api_key)
    response = await openai.embeddings.create(
        input=text, model=settings.embedding_model
    )
    return response.data[0].embedding


async def save_note(
    category: str,
    content: str,
    raw_transcription: str,
    enrichment: str = "",
) -> str:
    """
    Zapisz notatkę do bazy JSON i wektora Qdrant.

    Args:
        category: Kategoria notatki (address, thought, task, event, general).
        content: Przetworzona treść notatki.
        raw_transcription: Oryginalna transkrypcja głosu użytkownika.
        enrichment: Dodatkowe informacje wyszukane przez agenta badawczego.

    Returns:
        Potwierdzenie zapisu z ID notatki.
    """
    if category not in CATEGORIES:
        category = "general"

    note_id = str(uuid.uuid4())[:8]
    note = {
        "id": note_id,
        "created_at": datetime.now().isoformat(),
        "category": category,
        "content": content,
        "raw_transcription": raw_transcription,
        "enrichment": enrichment,
    }

    notes = _load_notes()
    notes[category].append(note)
    _persist_notes(notes)

    # Zapisz embedding do Qdrant
    try:
        text_to_embed = "\n".join(filter(None, [content, enrichment]))
        embedding = await _embed(text_to_embed)

        client = _qdrant()
        await _ensure_collection(client)
        await client.upsert(
            collection_name=settings.qdrant_collection,
            points=[
                PointStruct(
                    id=str(uuid.uuid4()),
                    vector=embedding,
                    payload={
                        "note_id": note_id,
                        "category": category,
                        "content": content,
                        "raw_transcription": raw_transcription,
                        "enrichment": enrichment,
                        "created_at": note["created_at"],
                    },
                )
            ],
        )
        await client.close()
    except Exception as e:
        # Notatka i tak jest w JSON. Log na stderr – stdout to kanał protokołu MCP.
        print(f"[save_note] Nie udało się zaindeksować notatki {note_id} w Qdrant: {e!r}", file=sys.stderr)

    label = CATEGORY_LABELS.get(category, category)
    return f"✅ Notatka zapisana (ID: {note_id}) w kategorii '{label}'"


async def search_notes_semantic(
    query: str, limit: int = 5, category: str = "", *, semantic: bool = True,
    report: dict | None = None,
) -> str:
    """Wyszukaj notatki po słowach kluczowych lub opisie, opcjonalnie w kategorii."""
    from backend.rag.retriever import retrieve_relevant_notes

    docs = await retrieve_relevant_notes(query, k=limit, category_filter=category,
                                         semantic=semantic, report=report)
    if not docs:
        return "Nie znaleziono pasujących notatek."
    results = []
    for doc in docs:
        cat = doc.metadata["category"]
        date = doc.metadata.get("created_at", "")[:10]
        results.append(f"[{CATEGORY_LABELS.get(cat, cat)}] {date}\n{doc.page_content}")
    return "\n\n---\n\n".join(results)


def get_notes(category: str = "", limit: int = 20) -> str:
    """
    Pobierz notatki z bazy JSON, opcjonalnie filtruj według kategorii.

    Args:
        category: Kategoria do filtrowania (opcjonalnie).
        limit: Maksymalna liczba notatek na kategorię.

    Returns:
        Notatki w formacie JSON.
    """
    notes = _load_notes()

    if category and category in notes:
        result = {category: notes[category][-limit:]}
    else:
        result = {cat: notes_list[-limit:] for cat, notes_list in notes.items()}

    return json.dumps(result, ensure_ascii=False, indent=2)


def list_categories() -> str:
    """
    Zwróć listę kategorii z liczbą notatek w każdej.

    Returns:
        JSON z kategoriami i liczbami notatek.
    """
    notes = _load_notes()
    result = {
        CATEGORY_LABELS.get(cat, cat): len(lst) for cat, lst in notes.items()
    }
    return json.dumps(result, ensure_ascii=False)


# ── Zmiany istniejących notatek (usuwanie, przenoszenie, poprawa treści) ─────


def _find_note(notes: dict, note_id: str) -> tuple[str, int] | None:
    for cat, items in notes.items():
        for i, n in enumerate(items):
            if n.get("id") == note_id:
                return cat, i
    return None


def _note_filter(note_id: str):
    from qdrant_client.models import FieldCondition, Filter, MatchValue

    return Filter(must=[FieldCondition(key="note_id", match=MatchValue(value=note_id))])


def _archive(note: dict) -> None:
    """Usunięte notatki trafiają do kosza (data/trash.json) – można je odtworzyć."""
    trash_file = settings.data_dir / "trash.json"
    trash = json.loads(trash_file.read_text(encoding="utf-8")) if trash_file.exists() else []
    trash.append({**note, "deleted_at": datetime.now().isoformat()})
    trash_file.write_text(json.dumps(trash, ensure_ascii=False, indent=2), encoding="utf-8")


async def delete_note(note_id: str) -> str:
    """
    Usuń notatkę (z JSON i z indeksu Qdrant). Kopia trafia do data/trash.json.

    Args:
        note_id: ID notatki (8 znaków, np. „c8192070”).

    Returns:
        Potwierdzenie albo komunikat o błędzie.
    """
    notes = _load_notes()
    found = _find_note(notes, note_id)
    if not found:
        return f"❌ Nie znaleziono notatki o ID {note_id}"
    cat, i = found
    note = notes[cat].pop(i)
    _archive(note)
    _persist_notes(notes)

    try:
        from qdrant_client.models import FilterSelector

        client = _qdrant()
        await client.delete(
            collection_name=settings.qdrant_collection,
            points_selector=FilterSelector(filter=_note_filter(note_id)),
        )
        await client.close()
    except Exception as e:
        print(f"[delete_note] Qdrant: {e!r}", file=sys.stderr)

    return f"✅ Usunięto notatkę {note_id}"


async def move_note(note_id: str, category: str) -> str:
    """
    Przenieś notatkę do innej kategorii.

    Args:
        note_id: ID notatki.
        category: Docelowa kategoria (address, thought, task, event, general).

    Returns:
        Potwierdzenie albo komunikat o błędzie.
    """
    if category not in CATEGORIES:
        return f"❌ Nieznana kategoria {category}"
    notes = _load_notes()
    found = _find_note(notes, note_id)
    if not found:
        return f"❌ Nie znaleziono notatki o ID {note_id}"
    cat, i = found
    if cat == category:
        return f"✅ Notatka {note_id} już jest w tej kategorii"
    note = notes[cat].pop(i)
    note["category"] = category
    notes.setdefault(category, []).append(note)
    notes[category].sort(key=lambda n: n.get("created_at", ""))
    _persist_notes(notes)

    try:
        client = _qdrant()
        await client.set_payload(
            collection_name=settings.qdrant_collection,
            payload={"category": category},
            points=_note_filter(note_id),
        )
        await client.close()
    except Exception as e:
        print(f"[move_note] Qdrant: {e!r}", file=sys.stderr)

    return f"✅ Przeniesiono notatkę {note_id} do kategorii '{CATEGORY_LABELS[category]}'"


async def update_note(note_id: str, content: str) -> str:
    """
    Zmień treść notatki (np. dokończ urwane zdanie) i zaktualizuj jej embedding.

    Args:
        note_id: ID notatki.
        content: Nowa, pełna treść notatki.

    Returns:
        Potwierdzenie albo komunikat o błędzie.
    """
    notes = _load_notes()
    found = _find_note(notes, note_id)
    if not found:
        return f"❌ Nie znaleziono notatki o ID {note_id}"
    cat, i = found
    note = notes[cat][i]
    note["content"] = content
    note["updated_at"] = datetime.now().isoformat()
    _persist_notes(notes)

    try:
        from qdrant_client.models import FilterSelector

        embedding = await _embed("\n".join(filter(None, [content, note.get("enrichment", "")])))
        client = _qdrant()
        await _ensure_collection(client)
        await client.delete(
            collection_name=settings.qdrant_collection,
            points_selector=FilterSelector(filter=_note_filter(note_id)),
        )
        await client.upsert(
            collection_name=settings.qdrant_collection,
            points=[
                PointStruct(
                    id=str(uuid.uuid4()),
                    vector=embedding,
                    payload={
                        "note_id": note_id,
                        "category": cat,
                        "content": content,
                        "raw_transcription": note.get("raw_transcription", ""),
                        "enrichment": note.get("enrichment", ""),
                        "created_at": note.get("created_at", ""),
                    },
                )
            ],
        )
        await client.close()
    except Exception as e:
        print(f"[update_note] Qdrant: {e!r}", file=sys.stderr)

    return f"✅ Zmieniono treść notatki {note_id}"
