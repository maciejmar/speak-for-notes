"""
Zmiany istniejących notatek na polecenie głosowe: usuń, przenieś, popraw, zaplanuj.

Agent odpowiedzi tylko proponuje akcje (NoteAction). Wykonuje je ten moduł,
a treść potwierdzenia budujemy z faktycznego wyniku – asystent nie może więc
powiedzieć „usunąłem”, jeśli nic się nie stało.

Usunięcie wymaga potwierdzenia („tak”) – reszta wykonuje się od razu.
"""

import logging

from backend.agents.tools_registry import get_tool
from backend.graph.state import NoteAction
from backend.mcp.tools import calendar_tool, notes_tool

logger = logging.getLogger(__name__)

_CATEGORY_SINGULAR = {
    "address": "adres",
    "thought": "myśl",
    "task": "zadanie",
    "event": "wydarzenie",
    "general": "notatkę",
}
_CATEGORY_TARGET = {
    "address": "Adresy",
    "thought": "Myśli",
    "task": "Zadania",
    "event": "Wydarzenia",
    "general": "Ogólne",
}


def _find(note_id: str) -> dict | None:
    for items in notes_tool._load_notes().values():
        for n in items:
            if n.get("id") == note_id:
                return n
    return None


def _short(text: str, words: int = 8) -> str:
    parts = text.split()
    return " ".join(parts[:words]) + ("…" if len(parts) > words else "")


def describe(note: dict) -> str:
    """„zadanie „Chciałbym przećwiczyć.””"""
    kind = _CATEGORY_SINGULAR.get(note.get("category", ""), "notatkę")
    return f"{kind} „{_short(note.get('content', ''))}”"


def validate(actions: list[NoteAction]) -> tuple[list[NoteAction], list[str]]:
    """Odrzuć akcje na nieistniejących notatkach (model mógł pomylić ID)."""
    valid, missing = [], []
    for a in actions:
        a.note_id = a.note_id.lstrip("#").strip()
        if _find(a.note_id):
            valid.append(a)
        else:
            missing.append(a.note_id)
    return valid, missing


def confirmation_question(actions: list[NoteAction]) -> str:
    parts = []
    for a in actions:
        note = _find(a.note_id)
        if not note:
            continue
        if a.op == "delete":
            parts.append(f"usunąć {describe(note)}")
        elif a.op == "move":
            parts.append(f"przenieść {describe(note)} do {_CATEGORY_TARGET.get(a.category, a.category)}")
        elif a.op == "update":
            parts.append(f"zmienić {describe(note)} na „{_short(a.content)}”")
        elif a.op == "schedule":
            parts.append(f"wpisać {describe(note)} do kalendarza na {a.date} {a.time}".strip())
    return "Czy na pewno " + ", a także ".join(parts) + "?"


async def _call(tool_name: str, fallback, args: dict) -> str:
    """Przez MCP (jak zapis notatek), a gdy klient MCP niedostępny – bezpośrednio."""
    tool = get_tool(tool_name)
    if tool:
        return str(await tool.ainvoke(args))
    result = fallback(**args)
    return await result if hasattr(result, "__await__") else result


async def execute(actions: list[NoteAction]) -> tuple[str, bool]:
    """Wykonaj akcje. Zwraca (tekst odpowiedzi, czy coś się zmieniło)."""
    done, failed = [], []
    for a in actions:
        note = _find(a.note_id)
        if not note:
            failed.append(f"nie znalazłem notatki #{a.note_id}")
            continue
        what = describe(note)
        try:
            if a.op == "delete":
                r = await _call("delete_note", notes_tool.delete_note, {"note_id": a.note_id})
                msg = f"usunąłem {what}"
            elif a.op == "move":
                r = await _call(
                    "move_note", notes_tool.move_note,
                    {"note_id": a.note_id, "category": a.category},
                )
                msg = f"przeniosłem {what} do {_CATEGORY_TARGET.get(a.category, a.category)}"
            elif a.op == "update":
                r = await _call(
                    "update_note", notes_tool.update_note,
                    {"note_id": a.note_id, "content": a.content},
                )
                msg = f"poprawiłem {what} na „{_short(a.content)}”"
            elif a.op == "schedule":
                if not a.date:
                    failed.append(f"brak daty dla {what}")
                    continue
                r = await _call(
                    "add_calendar_event", calendar_tool.add_calendar_event,
                    {"title": note.get("content", ""), "date": a.date, "time": a.time,
                     "description": "", "location": "", "is_task": note.get('category') == 'task'},
                )
                if r.startswith("✅"):
                    await _call("delete_note", notes_tool.delete_note, {"note_id": a.note_id})
                msg = f"wpisałem {what} do kalendarza na {a.date} {a.time}".strip()
            else:
                continue
        except Exception as e:
            logger.error("Akcja %s na %s nie powiodła się: %s", a.op, a.note_id, e)
            failed.append(f"nie udało się: {what}")
            continue

        if r.startswith("✅"):
            done.append(msg)
        else:
            failed.append(r.lstrip("❌ "))

    text = ""
    if done:
        text = "Gotowe – " + ", ".join(done) + "."
    if failed:
        text += (" " if text else "") + "Nie wszystko się udało: " + "; ".join(failed) + "."
    return text or "Nic nie zmieniłem.", bool(done)
