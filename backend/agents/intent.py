"""
Agent intencji – klasyfikuje transkrypcję i wyciąga szczegóły kalendarza.

Możliwe intencje:
  save_note    – użytkownik chce zapisać notatkę
  add_calendar – użytkownik chce dodać wydarzenie do kalendarza
  respond      – użytkownik zadaje pytanie (Notatnik, powiedz...)
  unknown      – niejasne polecenie
"""

import re
from datetime import date, timedelta

from langchain_core.messages import HumanMessage, SystemMessage

from backend.agents.categorization import CATEGORY_RULES, note_update
from backend.agents.ollama_utils import invoke_llm
from backend.graph.state import CombinedIntentResult, IntentResult, NotebookState

_SYSTEM_PROMPT = """Jesteś asystentem klasyfikującym polecenia głosowe w języku polskim.

Analizuj transkrypcję i zwróć JSON zgodny ze schematem:
{
  "intent": "save_note" | "add_calendar" | "respond" | "unknown",
  "calendar_title": "",
  "calendar_date": "",
  "calendar_time": "",
  "calendar_location": "",
  "calendar_description": "",

  "reasoning": "<krótkie uzasadnienie>"
}

Zasady:
- "save_note": użytkownik podaje adres, myśl, zadanie, obserwację do zapisania
- "add_calendar": wzmianka o spotkaniu, wydarzeniu, terminie (np. „jutro o 15", „w środę meeting")
- "respond": pytanie lub prośba o informację (zaczyna się od „powiedz", „co to", „wyjaśnij", „dlaczego" itp.)
- "unknown": niejasne lub brak sensownej treści
- Polecenia dotyczące ISTNIEJĄCYCH notatek (usuń, przenieś, popraw, zmień) oraz
  aplikacji („pokaż kalendarz”, „przejdź do kosztów”) to "respond"
- Tekst z linią „Doprecyzowanie użytkownika:” to uzupełnienie wcześniejszego
  polecenia zapisu – wybierz "save_note" albo "add_calendar" (wydarzenie z terminem)
  i weź pod uwagę obie części

Dla "add_calendar" wyekstrahuj dostępne pola kalendarza.
Zadanie z terminem wykonania (np. „jutro o 9:15 zadzwoń do banku”) to add_calendar,
is_task=true. Spotkanie lub wizyta to add_calendar, is_task=false. Czas zapisuj
jako HH:MM; bez godziny zostaw pusty. Zadanie bez terminu to save_note, task.
Pytanie o plan nie jest zapisem. Nie traktuj daty wspomnianej w opowieści jako terminu.
Przy codziennych zajęciach podaj datę PIERWSZEGO wystąpienia. Datę „od jutra”
licz od dzisiaj. Nie wymyślaj dodatkowych terminów ani nie zmieniaj godziny.
Data powinna być w formacie YYYY-MM-DD jeśli możliwa, inaczej jako opis słowny.
Nie zgaduj brakującego terminu – pozostaw calendar_date puste."""

_COMBINED_PROMPT = _SYSTEM_PROMPT + """
Rozszerz powyższy JSON o category, content, needs_clarification i question.
Tylko dla "save_note" wypełnij te pola
według poniższych zasad. Dla innych intencji pozostaw je puste i false.
""" + CATEGORY_RULES


_WEEKDAYS_PL = ["poniedziałek", "wtorek", "środa", "czwartek", "piątek", "sobota", "niedziela"]


def _today_context() -> str:
    """Dzisiejsza data – bez niej model zgaduje rok i dzień tygodnia („w środę”, „jutro”)."""
    today = date.today()
    # Gotowa lista dat – model gorzej liczy daty, niż odczytuje je z tabeli.
    upcoming = "\n".join(
        f"- {d.isoformat()}: {_WEEKDAYS_PL[d.weekday()]}"
        for d in (today + timedelta(days=i) for i in range(1, 8))
    )
    return (
        f"Dzisiaj jest {today.isoformat()} ({_WEEKDAYS_PL[today.weekday()]}).\n"
        f"Najbliższe dni (dzień tygodnia bez innych wskazówek = najbliższy taki dzień z tej listy):\n"
        f"{upcoming}"
    )


# Rdzenie polskich nazw dni tygodnia (odmiana: „w środę”, „we wtorek”, „w niedzielę”…)
_WEEKDAY_STEMS = ["poniedział", "wtor", "środ", "czwart", "piąt", "sobot", "niedziel"]


def _fix_weekday_date(transcription: str, llm_date: str) -> str:
    """
    Popraw datę, gdy w treści pada dokładnie jeden dzień tygodnia, a data
    od modelu wypada w inny dzień (modele mylą się w arytmetyce dat).
    Zwraca najbliższy przyszły taki dzień; w pozostałych przypadkach – datę modelu.
    """
    text = transcription.lower()
    mentioned = {i for i, stem in enumerate(_WEEKDAY_STEMS) if re.search(rf"\b{stem}", text)}
    if len(mentioned) != 1:
        return llm_date
    weekday = mentioned.pop()

    try:
        if date.fromisoformat(llm_date).weekday() == weekday:
            return llm_date
    except ValueError:
        pass

    today = date.today()
    days_ahead = (weekday - today.weekday() - 1) % 7 + 1
    return (today + timedelta(days=days_ahead)).isoformat()


async def classify_intent(state: NotebookState) -> dict:
    """
    Węzeł LangGraph: klasyfikuj intencję użytkownika.

    Wejście:  state.transcription
    Wyjście:  state.intent + pola kalendarza lub gotowa notatka
    """
    if state.error or state.intent:  # intencję mógł już ustalić agent dopytań
        return {}

    if not state.transcription:
        return {"intent": "unknown"}

    # Jeśli użytkownik użył hasła "Notatnik, powiedz" → od razu respond
    if state.wake_word_type == "respond":
        return {"intent": "respond"}

    try:
        messages = [
            SystemMessage(content=f"{_COMBINED_PROMPT}\n\n{_today_context()}\nZwróć TYLKO JSON."),
            HumanMessage(content=f"Transkrypcja: {state.transcription}"),
        ]

        try:
            complex_request = re.search(r'\b(?:jutro|pojutrze|dzisiaj|dziś|codziennie|oprócz|zamiast|doprecyzowanie|przenieś|kolejne|za tydzień|o \d{1,2})\b', state.transcription, re.I)
            agent = 'intent_complex' if complex_request or len(state.transcription.split()) > 18 else 'intent'
            result = await invoke_llm(messages, schema=CombinedIntentResult, agent_name=agent)
        except ValueError:
            # Zachowaj starszą ścieżkę, gdy model nie zwróci pełnego JSON.
            intent_prompt = SystemMessage(content=f"{_SYSTEM_PROMPT}\n\n{_today_context()}\nZwróć TYLKO JSON.")
            result = await invoke_llm([intent_prompt, messages[-1]], schema=IntentResult, agent_name="intent")

        update = {
            "intent": result.intent,
            "is_task": result.is_task,
            "calendar_title": result.calendar_title,
            "calendar_date": _fix_weekday_date(state.transcription, result.calendar_date),
            "calendar_time": result.calendar_time,
            "calendar_location": result.calendar_location,
            "calendar_description": result.calendar_description,
        }
        if result.intent == "save_note" and isinstance(result, CombinedIntentResult):
            update.update(note_update(state, result))
        return update

    except Exception as e:
        if state.wake_word_type == 'save' and state.transcription.strip():
            # Wyraźne „zapisz”: w razie awarii analizy zachowaj tekst bez zmian.
            return {'intent': 'save_note', 'note_category': 'general', 'note_content': state.transcription}
        return {"intent": "unknown", "error": f"Błąd klasyfikacji: {e}"}


def route_intent(state: NotebookState) -> str:
    """Warunkowe krawędzie grafu – routing według intencji."""
    if state.error or state.response_text:  # odpowiedź już gotowa (np. anulowanie)
        return "respond"
    return state.intent or "unknown"
