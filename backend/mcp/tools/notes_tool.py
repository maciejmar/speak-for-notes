"""Narzędzia MCP do zarządzania notatkami – zapis do JSON + Qdrant."""

import json
import logging
import uuid
from datetime import datetime

from openai import AsyncOpenAI
from qdrant_client import AsyncQdrantClient
from qdrant_client.models import Distance, PointStruct, VectorParams

from backend.config import settings
from backend.rag import index_queue
from backend.rag.collection import collection_name

log = logging.getLogger(__name__)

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
    settings.user_dir.mkdir(parents=True, exist_ok=True)
    temp = settings.notes_file.with_suffix(".json.tmp")
    temp.write_text(
        json.dumps(notes, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    temp.replace(settings.notes_file)


def _qdrant() -> AsyncQdrantClient:
    return AsyncQdrantClient(host=settings.qdrant_host, port=settings.qdrant_port)


async def _ensure_collection(client: AsyncQdrantClient) -> None:
    name = collection_name()
    if not await client.collection_exists(name):
        await client.create_collection(
            collection_name=name,
            vectors_config=VectorParams(
                size=settings.embedding_size, distance=Distance.COSINE
            ),
        )


async def _embed(text: str) -> list[float]:
    async with AsyncOpenAI(api_key=settings.openai_api_key) as openai:
        response = await openai.embeddings.create(input=text, model=settings.embedding_model)
        return response.data[0].embedding


def _current_note(note_id: str) -> dict | None:
    notes = _load_notes()
    found = _find_note(notes, note_id)
    if not found:
        return None
    cat, i = found
    return {**notes[cat][i], "category": cat}


async def _note_vector(note: dict) -> list[float]:
    return await _embed("\n".join(filter(None, [note["content"], note.get("enrichment")])))


async def _write_index(note_id: str, note: dict | None, vector: list[float] | None) -> None:
    from qdrant_client.models import FilterSelector

    name = collection_name()
    client = _qdrant()
    try:
        if note is not None:
            await _ensure_collection(client)
        elif not await client.collection_exists(name):
            return
        # Older entries and the manual reindexer use random point IDs.
        await client.delete(collection_name=name, points_selector=FilterSelector(filter=_note_filter(note_id)))
        if note is not None:
            payload = {key: note.get(key, "") for key in (
                "category", "content", "raw_transcription", "enrichment", "created_at"
            )}
            point = PointStruct(
                id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"{name}/{note_id}")),
                vector=vector, payload={"note_id": note_id, **payload},
            )
            await client.upsert(collection_name=name, points=[point])
    finally:
        await client.close()


async def _sync_index(note_id: str, note: dict | None) -> None:
    try:
        vector = await _note_vector(note) if note else None
        await _write_index(note_id, note, vector)
        index_queue.done(note_id)
    except Exception as exc:
        log.warning("Index update deferred: %s", type(exc).__name__)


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
    index_queue.enqueue(note_id)
    _persist_notes(notes)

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
    return format_search_results(docs)


def format_search_results(docs) -> str:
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
    """Usunięte notatki trafiają do kosza (trash.json użytkownika) – można je odtworzyć."""
    trash_file = settings.user_dir / "trash.json"
    trash = json.loads(trash_file.read_text(encoding="utf-8")) if trash_file.exists() else []
    trash.append({**note, "deleted_at": datetime.now().isoformat()})
    trash_file.write_text(json.dumps(trash, ensure_ascii=False, indent=2), encoding="utf-8")


async def delete_note(note_id: str) -> str:
    """
    Usuń notatkę (z JSON i z indeksu Qdrant). Kopia trafia do trash.json użytkownika.

    Args:
        note_id: ID notatki (8 znaków, np. „c8192070”).

    Returns:
        Potwierdzenie albo komunikat o błędzie.
    """
    async with index_queue.lock(note_id):
        notes = _load_notes()
        found = _find_note(notes, note_id)
        if not found:
            return f"❌ Nie znaleziono notatki o ID {note_id}"
        cat, i = found
        note = notes[cat].pop(i)
        _archive(note)
        index_queue.enqueue(note_id)
        _persist_notes(notes)
        await _sync_index(note_id, None)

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
    async with index_queue.lock(note_id):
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
            try:
                await client.set_payload(
                    collection_name=collection_name(),
                    payload={"category": category},
                    points=_note_filter(note_id),
                )
            finally:
                await client.close()
        except Exception as exc:
            index_queue.enqueue(note_id)
            log.warning("Index move deferred: %s", type(exc).__name__)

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
    async with index_queue.lock(note_id):
        notes = _load_notes()
        found = _find_note(notes, note_id)
        if not found:
            return f"❌ Nie znaleziono notatki o ID {note_id}"
        cat, i = found
        note = notes[cat][i]
        note["content"] = content
        note["updated_at"] = datetime.now().isoformat()
        index_queue.enqueue(note_id)
        _persist_notes(notes)
        await _sync_index(note_id, {**note, "category": cat})

    return f"✅ Zmieniono treść notatki {note_id}"
