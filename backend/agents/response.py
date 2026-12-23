"""
Agent odpowiedzi – generuje odpowiedź głosową z kontekstem RAG.

Dla intent=respond:   RAG → Claude → TTS
Dla save/calendar:    potwierdzenie z TTS
"""

import io
import json
from datetime import date

from gtts import gTTS
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from backend.agents.ollama_utils import invoke_llm
from backend.graph.state import NotebookState, ReplyResult
from backend.mcp.tools.calendar_tool import get_calendar_events
from backend.rag.retriever import get_rag_context, notes_overview

_RESPOND_SYSTEM = """Jesteś inteligentnym asystentem głosowym „Notatnik". Rozmawiasz
po polsku. Masz dostęp do notatek i kalendarza użytkownika, odpowiadasz na jego
pytania i prowadzisz z nim rozmowę (pamiętasz wcześniejsze wypowiedzi).

Zasady:
- Odpowiedzi powinny być zwięzłe (2–4 zdania), klarowne, przydatne – będą czytane na głos
- Jeśli odpowiedź pochodzi z notatek lub kalendarza, wspomnij o tym naturalnie
- Masz pełny spis notatek wg kategorii – gdy użytkownik prosi o notatki z danej
  kategorii (np. zadania), wymień je wszystkie
- Możesz pomagać w sprawach związanych z notatkami: podsumować, porównać, doradzić,
  zaplanować, przypomnieć, co jest w kalendarzu
- Mów w pierwszej osobie jako asystent, unikaj technicznego żargonu
- Nie dopisuj pytań grzecznościowych na końcu („Czy mogę jeszcze w czymś pomóc?”,
  „Czy masz…?”). Pytaj tylko, gdy naprawdę potrzebujesz informacji od użytkownika

Zwróć JSON:
{"answer": "<odpowiedź>", "expects_reply": false, "proposed_note": ""}
- "expects_reply": true, gdy kończysz pytaniem i czekasz na odpowiedź użytkownika
  (np. dopytujesz, co ma na myśli)
- "proposed_note": jeśli użytkownik chce coś zapisać (np. „zapisz to”, „dodaj do zadań”)
  albo sam to proponujesz – wpisz tu pełną treść notatki, a w "answer" zapytaj o
  potwierdzenie (np. „Zapisać jako zadanie: …?”); wtedy "expects_reply": true.
  Nie twierdź, że już zapisałeś – zapis nastąpi po potwierdzeniu."""

_UNCLEAR_SAVE_HINT = """
Użytkownik użył hasła „zapisz”, ale nie było jasne, co zapisać. Dopytaj krótko;
jeśli coś zrozumiałeś, wpisz to w "proposed_note"."""


def _calendar_overview(limit: int = 15) -> str:
    """Najbliższe wydarzenia z kalendarza – kontekst dla rozmowy."""
    try:
        events = json.loads(get_calendar_events())
    except Exception:
        return "(kalendarz niedostępny)"
    if not events:
        return "(brak wydarzeń)"
    today = date.today().isoformat()
    upcoming = [e for e in events if e.get("date", "") >= today] or events[-limit:]
    lines = []
    for e in upcoming[:limit]:
        when = " ".join(filter(None, [e.get("date"), e.get("time")]))
        where = f" ({e['location']})" if e.get("location") else ""
        lines.append(f"- {when}: {e.get('title', '')}{where}")
    return "\n".join(lines)


def _turn(state: NotebookState, answer: str, **extra) -> dict:
    """Wynik tury + dopisanie wypowiedzi do historii rozmowy."""
    said = state.utterance or state.transcription or ""
    history = [HumanMessage(content=said)] if said else []
    history.append(AIMessage(content=answer))
    return {"response_text": answer, "messages": history, **extra}


async def generate_response(state: NotebookState) -> dict:
    """
    Węzeł LangGraph: wygeneruj odpowiedź tekstową.

    - Dla intent=respond: RAG + kalendarz + historia rozmowy
    - Gdy poprzedni węzeł ustawił już odpowiedź (potwierdzenie zapisu,
      dopytanie, anulowanie) – tylko dopisz ją do historii
    """
    if state.response_text and not state.error:
        return _turn(state, state.response_text)

    if state.error:
        return _turn(state, f"Przepraszam, wystąpił błąd: {state.error}. Spróbuj ponownie.")

    if not state.transcription:
        return _turn(state, "Nie usłyszałem, powtórz proszę.")

    try:
        rag_context = await get_rag_context(state.transcription, k=4)

        unclear_save = state.wake_word_type == "save" and state.intent == "unknown"
        hint = _UNCLEAR_SAVE_HINT if unclear_save else ""
        system_msg = SystemMessage(
            content=f"{_RESPOND_SYSTEM}{hint}\n\n"
            f"Dzisiaj jest {date.today().isoformat()}.\n\n"
            f"Spis notatek użytkownika wg kategorii:\n{notes_overview()}\n\n"
            f"Kalendarz (najbliższe wydarzenia):\n{_calendar_overview()}\n\n"
            f"Notatki najbardziej związane z pytaniem (wyszukiwanie semantyczne):\n{rag_context}"
        )

        history = list(state.messages[-10:]) if state.messages else []
        messages = [system_msg, *history, HumanMessage(content=state.transcription)]
        reply: ReplyResult = await invoke_llm(
            messages, schema=ReplyResult, temperature=0.7, agent_name="response"
        )

        answer = reply.answer.strip()
        proposed = reply.proposed_note.strip()
        extra: dict = {"awaiting_reply": reply.expects_reply or bool(proposed)}
        if proposed or (unclear_save and reply.expects_reply):
            # Przy niejasnym „zapisz” odpowiedź użytkownika uzupełni pierwotne polecenie
            extra["awaiting_reply"] = True
            extra["pending_action"] = {
                "type": "save_note",
                "transcription": proposed or state.transcription,
                "question": answer,
            }
        return _turn(state, answer, **extra)

    except Exception as e:
        return _turn(state, f"Przepraszam, nie mogę teraz odpowiedzieć. ({e})")


async def text_to_speech(state: NotebookState) -> dict:
    """
    Węzeł LangGraph: konwertuj response_text na audio MP3 (gTTS).

    Wejście:  state.response_text
    Wyjście:  state.tts_audio (bytes MP3)
    """
    text = state.response_text
    if not text:
        return {}

    try:
        tts = gTTS(text=text, lang="pl", slow=False)
        buffer = io.BytesIO()
        tts.write_to_fp(buffer)
        buffer.seek(0)
        return {"tts_audio": buffer.read()}

    except Exception as e:
        return {"error": f"Błąd TTS: {e}"}
