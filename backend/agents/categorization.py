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

from langchain_core.messages import HumanMessage, SystemMessage

from backend.agents.followup import CLARIFICATION_MARKER
from backend.agents.ollama_utils import invoke_llm
from backend.graph.state import CategoryResult, NotebookState

_SYSTEM_PROMPT = """Jesteś asystentem kategoryzującym notatki głosowe w języku polskim.

Analizuj treść i zwróć JSON:
{
  "category": "address" | "thought" | "task" | "event" | "general",
  "content": "<oczyszczona, sformatowana treść notatki>",
  "needs_clarification": false,
  "question": "",
  "reasoning": "<krótkie uzasadnienie>"
}

Zasady kategoryzacji:
- "address": ulica, numer domu, miasto, numer telefonu, email, strona www
- "thought": idea, myśl filozoficzna, obserwacja, coś do przemyślenia
- "task": coś co trzeba zrobić, kupić, załatwić, zadzwonić
- "event": coś co się stało lub wydarzy, spotkanie zapisane bez daty
- "general": wszystko inne

Dla "content": usuń słowa-zainicjatora (np. "zapisz", "notatka"), popraw
interpunkcję i sformatuj jako zwięzłą notatkę.

Jeśli użytkownik sam wskazał kategorię (np. „do zadań”, „jako adres”, „to myśl”),
użyj jej.

Jeśli tekst zawiera linię „Doprecyzowanie użytkownika:”, to odpowiedź na wcześniejsze
pytanie: połącz pierwotną treść z doprecyzowaniem (kategoria, brakujący szczegół,
poprawka) w jedną notatkę – nie przepisuj samego „tak” ani pytania.

"needs_clarification": true TYLKO gdy nie da się ustalić, CO zapisać (np. same słowa
„zapisz to” bez treści, urwane zdanie). Wtedy w "question" zadaj jedno krótkie
pytanie po polsku. Niepewność co do kategorii to nie powód – wybierz najbliższą.

Zwróć TYLKO JSON."""


async def categorize_note(state: NotebookState) -> dict:
    """
    Węzeł LangGraph: kategoryzuj notatkę i oczyść treść.

    Wejście:  state.transcription
    Wyjście:  state.note_category, state.note_content
    """
    if state.error:
        return {}

    try:
        messages = [
            SystemMessage(content=_SYSTEM_PROMPT),
            HumanMessage(content=f"Treść do skategoryzowania: {state.transcription}"),
        ]

        result: CategoryResult = await invoke_llm(
            messages, schema=CategoryResult, agent_name="categorization"
        )

        already_clarified = CLARIFICATION_MARKER in (state.transcription or "")
        if result.needs_clarification and result.question and not already_clarified:
            return {
                "response_text": result.question,
                "awaiting_reply": True,
                "pending_action": {
                    "type": "save_note",
                    "transcription": state.transcription,
                    "question": result.question,
                },
            }

        return {
            "note_category": result.category,
            "note_content": result.content,
        }

    except Exception as e:
        return {
            "note_category": "general",
            "note_content": state.transcription,
            "error": f"Błąd kategoryzacji: {e}",
        }


def route_category(state: NotebookState) -> str:
    """Routing po kategoryzacji – myśli trafiają do badań, dopytanie – do odpowiedzi."""
    if state.pending_action and state.response_text:
        return "clarify"
    return state.note_category or "general"
