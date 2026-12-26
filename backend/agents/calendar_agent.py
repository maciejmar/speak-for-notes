"""Agent kalendarza – dodaje wydarzenie przez narzędzie MCP add_calendar_event."""

import re

from backend.agents.followup import CLARIFICATION_MARKER
from backend.agents.tools_registry import get_tool
from backend.graph.state import NotebookState


async def add_to_calendar(state: NotebookState) -> dict:
    """
    Węzeł LangGraph: dodaj wydarzenie do kalendarza przez MCP.

    Wejście:  state.calendar_title, state.calendar_date, state.calendar_time,
              state.calendar_location, state.calendar_description
    Wyjście:  state.saved_id, state.response_text (potwierdzenie)
    """
    if state.error:
        return {}

    title = state.calendar_title or state.transcription or "Wydarzenie"

    # Brak terminu – dopytaj (raz), zamiast wpisywać „do ustalenia”
    already_clarified = CLARIFICATION_MARKER in (state.transcription or "")
    if not state.calendar_date and not already_clarified:
        question = f"Na kiedy mam wpisać „{title}”?"
        return {
            "response_text": question,
            "awaiting_reply": True,
            "pending_action": {
                "type": "add_calendar",
                "transcription": state.transcription,
                "question": question,
            },
        }

    try:
        calendar_tool = get_tool("add_calendar_event")
        if not calendar_tool:
            return {"error": "Narzędzie add_calendar_event niedostępne."}

        date = state.calendar_date or "do ustalenia"
        text = (state.transcription or '').casefold()
        repetitions = 1
        series = re.search(r'\b(?:przez|na)\s+(?:(?:kolejne|następne)\s+)?(\d{1,5}|dwa|trzy|cztery|pięć|sześć|siedem)\s+(?:(?:kolejne|następne)\s+)?dni\b', text)
        if series and re.search(r'\b(?:codziennie|cyklicznie|każdego dnia|kolejne|następne|dzień po dniu)\b', text):
            count = series[1]
            repetitions = int(count) if count.isdigit() else ('dwa', 'trzy', 'cztery', 'pięć', 'sześć', 'siedem').index(count) + 2
            if not 1 <= repetitions <= 31 or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', date):
                return {'response_text': 'Nie zapisano serii. Podaj datę początkową i od 1 do 31 dni.'}

        result: str = await calendar_tool.ainvoke(
            {
                "title": title,
                "date": date,
                "time": state.calendar_time or "",
                "description": state.calendar_description or state.transcription or "",
                "location": state.calendar_location or "",
                "daily_count": repetitions,
                "is_task": state.is_task or bool(re.match(r'^(?:zapisz |dodaj )?(?:jako )?zadanie\b', text)),
            }
        )

        return {
            "saved_id": "",
            "changed": ["calendar"],
            "response_text": result,
        }

    except Exception as e:
        return {"error": f"Błąd kalendarza: {e}"}
