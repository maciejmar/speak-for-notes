"""
Agent kategoryzacji – przypisuje notatkę do odpowiedniej kategorii
i oczyszcza treść.

Kategorie:
  address  – adres, kontakt, lokalizacja
  thought  – myśl, idea, obserwacja do przemyślenia
  task     – zadanie do zrobienia (TODO)
  event    – wydarzenie, wspomnienie, historia
  general  – nie pasuje do innych kategorii
"""

import re

from langchain_core.messages import HumanMessage, SystemMessage

from backend.agents.followup import CLARIFICATION_MARKER
from backend.agents.ollama_utils import invoke_llm
from backend.graph.state import CategoryResult, CombinedIntentResult, NotebookState

_SYSTEM_PROMPT = """Jesteś asystentem kategoryzującym notatki głosowe w języku polskim.

Analizuj treść i zwróć JSON:
{
  "category": "address" | "thought" | "task" | "event" | "general",
  "content": "<oczyszczona, sformatowana treść notatki>",
  "needs_clarification": false,
  "question": "",
  "reasoning": "<krótkie uzasadnienie>"
}"""

CATEGORY_RULES = """Zasady kategoryzacji:
- "address": ulica, numer domu, miasto, numer telefonu, email, strona www
- "thought": idea, myśl filozoficzna, obserwacja, coś do przemyślenia
- "task": coś co trzeba zrobić, kupić, załatwić, zadzwonić
- "event": coś co się stało lub wydarzy, spotkanie zapisane bez daty
- "general": wszystko inne

Dla "content": usuń słowa-zainicjatora (np. "zapisz", "notatka"), popraw
interpunkcję, oczywiste błędy dyktowania, polskie końcówki fleksyjne i zgodę
gramatyczną (np. „dla uczniowie” → „dla uczniów”). Nie streszczaj ani nie zmieniaj
sensu, nazw własnych, liczb, dat, jednostek, wzorów, negacji ani liczby gramatycznej.
Gdy są dwie różne interpretacje ważnego szczegółu, nie zgaduj – zadaj pytanie.

Jeśli użytkownik sam wskazał kategorię (np. „do zadań”, „jako adres”, „to myśl”),
użyj jej.

Jeśli tekst zawiera linię „Doprecyzowanie użytkownika:”, to odpowiedź na wcześniejsze
pytanie: połącz pierwotną treść z doprecyzowaniem (kategoria, brakujący szczegół,
poprawka) w jedną notatkę – nie przepisuj samego „tak” ani pytania.

"needs_clarification": true gdy nie da się ustalić treści lub kluczowego szczegółu (np. same słowa
„zapisz to” bez treści, urwane zdanie). Wtedy w "question" zadaj jedno krótkie
pytanie po polsku. Niepewność co do kategorii to nie powód – wybierz najbliższą."""


def note_update(state: NotebookState, result: CategoryResult | CombinedIntentResult) -> dict:
    """Pusty wynik oznacza konieczność osobnej kategoryzacji."""
    if getattr(result, "needs_clarification", False) and CLARIFICATION_MARKER not in (state.transcription or ""):
        question = result.question.strip()
        if not question:
            return {}
        return {
            "response_text": question,
            "awaiting_reply": True,
            "pending_action": {
                "type": "save_note",
                "transcription": state.transcription,
                "question": question,
            },
        }

    try:
        note = CategoryResult.model_validate(result, from_attributes=True)
    except ValueError:
        return {}
    if not note.content.strip():
        return {}
    raw = state.transcription or ''
    content = note.content
    if CLARIFICATION_MARKER not in raw:
        # Reject a rewrite that changes quantities, arithmetic signs or negation.
        def protected(text: str) -> list[str]:
            return re.findall(r'[-+−]?\d+(?:[.,:]\d+)*|[=<>%×÷]|\b(?:nie|bez|nigdy|żaden)\b', text.casefold())
        if not state.correction or protected(raw) != protected(content):
            content = raw
    return {"note_category": note.category, "note_content": content}


async def categorize_note(state: NotebookState) -> dict:
    """
    Węzeł LangGraph: kategoryzuj notatkę i oczyść treść.

    Wejście:  state.transcription
    Wyjście:  state.note_category, state.note_content
    """
    if state.error or (state.note_category and (state.note_content or "").strip()):
        return {}

    try:
        messages = [
            SystemMessage(content=f"{_SYSTEM_PROMPT}\n\n{CATEGORY_RULES}\n\nZwróć TYLKO JSON."),
            HumanMessage(content=f"Treść do skategoryzowania: {state.transcription}"),
        ]

        result: CategoryResult = await invoke_llm(
            messages, schema=CategoryResult, agent_name="categorization"
        )

        return note_update(state, result) or {
            "note_category": "general",
            "note_content": state.transcription,
        }

    except Exception:
        return {
            "note_category": "general",
            "note_content": state.transcription,
        }


def route_category(state: NotebookState) -> str:
    """Routing po kategoryzacji – myśli trafiają do badań, dopytanie – do odpowiedzi."""
    if state.pending_action and state.response_text:
        return "clarify"
    return state.note_category or "general"
