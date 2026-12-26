"""
Agent odpowiedzi – generuje odpowiedź głosową z kontekstem RAG.

Dla intent=respond:   RAG → Claude → TTS
Dla save/calendar:    potwierdzenie z TTS
"""

import asyncio
import io
import json
import re
from datetime import date, timedelta

from gtts import gTTS
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from backend.agents import note_actions
from backend.agents.navigation import navigation
from backend.agents.overview import topic_overview
from backend.agents.intent import _WEEKDAYS_PL, _today_context
from backend.agents.day_plan import day_plan
from backend.agents.ollama_utils import invoke_llm
from backend.graph.state import NotebookState, ReplyResult
from backend.mcp.tools.calendar_tool import get_calendar_events
from backend.mcp.tools.notes_tool import format_search_results
from backend.rag.retriever import get_rag_context, notes_overview, retrieve_relevant_notes

_RESPOND_SYSTEM = """Jesteś inteligentnym asystentem głosowym „Notatnik". Rozmawiasz
po polsku. Masz dostęp do notatek i kalendarza użytkownika, odpowiadasz na jego
pytania i prowadzisz z nim rozmowę (pamiętasz wcześniejsze wypowiedzi).

Zasady:
- Odpowiedzi powinny być zwięzłe (2–4 zdania), klarowne, przydatne – będą czytane na głos
- Jeśli odpowiedź pochodzi z notatek lub kalendarza, wspomnij o tym naturalnie
- Masz pełny spis notatek wg kategorii – gdy użytkownik prosi o notatki z danej
  kategorii (np. zadania), wymień je wszystkie
- Kalendarz w aplikacji pokazuje po dniach ZARÓWNO wydarzenia (wg terminu), JAK I
  notatki (wg dnia, w którym zostały zapisane). Pytanie „co mam w kalendarzu
  dziś / wczoraj / w poniedziałek” dotyczy obu – wymień wpisy z tego dnia
- Możesz pomagać w sprawach związanych z notatkami: podsumować, porównać, doradzić,
  zaplanować, przypomnieć, co jest w kalendarzu
- Mów w pierwszej osobie jako asystent, unikaj technicznego żargonu
- Nie dopisuj pytań grzecznościowych na końcu („Czy mogę jeszcze w czymś pomóc?”,
  „Czy masz…?”). Pytaj tylko, gdy naprawdę potrzebujesz informacji od użytkownika

Zwróć JSON:
{"answer": "<odpowiedź>", "expects_reply": false, "proposed_note": "", "open_view": "",
 "actions": []}
- "expects_reply": true, gdy kończysz pytaniem i czekasz na odpowiedź użytkownika
  (np. dopytujesz, co ma na myśli)
- "proposed_note": jeśli użytkownik chce coś zapisać (np. „zapisz to”, „dodaj do zadań”)
  albo sam to proponujesz – wpisz tu pełną treść notatki, a w "answer" zapytaj o
  potwierdzenie (np. „Zapisać jako zadanie: …?”); wtedy "expects_reply": true.
  Nie twierdź, że już zapisałeś – zapis nastąpi po potwierdzeniu.
- "open_view": gdy użytkownik prosi o pokazanie / otwarcie widoku w aplikacji –
  "calendar" (kalendarz), "notes" (notatki) albo "costs" (koszty); inaczej "".
  Aplikacja przełączy wtedy zakładkę, więc możesz powiedzieć „Otwieram kalendarz”.
- "actions": gdy użytkownik chce zmienić ISTNIEJĄCE notatki – lista operacji
  (ID notatki bierz ze spisu, to znaczek po „#”, bez „#”):
    {"op": "delete", "note_id": "…"}                         – usuń
    {"op": "move", "note_id": "…", "category": "thought"}    – przenieś do kategorii
       (address, thought, task, event, general)
    {"op": "update", "note_id": "…", "content": "pełna nowa treść"} – popraw / dokończ
    {"op": "schedule", "note_id": "…", "date": "YYYY-MM-DD", "time": "HH:MM"}
       – wpisz notatkę do kalendarza na konkretny termin
  Dobierz notatkę po treści, o której mówi użytkownik. Jeśli nie wiadomo, o którą
  chodzi – nie dodawaj akcji, tylko dopytaj ("expects_reply": true).
  Wykonanie i potwierdzenie przejmuje aplikacja – w "answer" wystarczy krótko
  napisać, co robisz. NIGDY nie twierdź, że coś usunąłeś/przeniosłeś/zmieniłeś,
  jeśli nie ma tego w "actions"."""

_UNCLEAR_SAVE_HINT = """
Użytkownik użył hasła „zapisz”, ale nie było jasne, co zapisać. Dopytaj krótko;
jeśli coś zrozumiałeś, wpisz to w "proposed_note"."""


def _calendar_overview(days_back: int = 7, max_upcoming: int = 15) -> str:
    """
    Kalendarz tak, jak widzi go użytkownik w aplikacji: wydarzenia (wg terminu)
    oraz notatki (wg dnia zapisania), pogrupowane po dniach.
    """
    from backend.mcp.tools.notes_tool import CATEGORY_LABELS, _load_notes

    today = date.today()
    first_day = (today - timedelta(days=days_back)).isoformat()
    by_day: dict[str, list[str]] = {}

    try:
        events = json.loads(get_calendar_events())
    except Exception:
        events = []
    upcoming = 0
    for e in events:
        day = e.get("date", "")
        if day < first_day:
            continue
        if day > today.isoformat():
            upcoming += 1
            if upcoming > max_upcoming:
                continue
        time = f"{e['time']} " if e.get("time") else ""
        where = f" ({e['location']})" if e.get("location") else ""
        kind = 'zadanie' if e.get('is_task') else 'wydarzenie'
        by_day.setdefault(day, []).append(f"{time}[{kind}] {e.get('title', '')}{where}")

    try:
        notes = _load_notes()
    except Exception:
        notes = {}
    for category, items in notes.items():
        label = CATEGORY_LABELS.get(category, category)
        for n in items:
            created = n.get("created_at", "")
            day = created[:10]
            if day < first_day:
                continue
            by_day.setdefault(day, []).append(
                f"[zapisano {created[11:16]}, nie termin – {label}] {n.get('content', '')}"
            )

    if not by_day:
        return "(brak wpisów w ostatnim tygodniu i nadchodzących)"

    lines = []
    for day in sorted(by_day, reverse=True):
        try:
            d = date.fromisoformat(day)
            name = _WEEKDAYS_PL[d.weekday()]
        except ValueError:
            name = ""
        mark = " – DZIŚ" if day == today.isoformat() else ""
        lines.append(f"{day} {name}{mark}:")
        lines.extend(f"  - {item}" for item in sorted(by_day[day]))
    return "\n".join(lines)


_SEARCH = re.compile(
    r"^(?:notatniku?[,.:]?\s+)?(?:powiedz[,.:]?\s+)?(?:prosz[ęe]\s+)?"
    r"(?:(?:wyszukaj|szukaj|znajd[źżz])\b[,.:]?(?:\s+mi)?(?:\s+moje)?(?:\s+(?:w\s+)?notat(?:k\w*|ek))?"
    r"|poka[żz]\s+(?:mi\s+)?(?:moje\s+)?notatk\w*)"
    r"(?:\s+(?:o|na temat|dotycz[ąa]ce)\b)?[\s,:-]*(.*)$", re.IGNORECASE,
)


def _turn(state: NotebookState, answer: str, **extra) -> dict:
    """Wynik tury + dopisanie wypowiedzi do historii rozmowy."""
    said = state.utterance or state.transcription or ""
    history = [HumanMessage(content=said)] if said else []
    metadata = {}
    if extra.get('open_view') == 'calendar' and extra.get('view_date'):
        metadata['day_filter'] = extra.get('view_filter', 'all')
    history.append(AIMessage(content=answer, response_metadata=metadata))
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
        return _turn(state, "Nie udało się dokończyć polecenia. Spróbuj ponownie.")

    if not state.transcription:
        return _turn(state, "Nie usłyszałem, powtórz proszę.")

    if state.wake_word_type == 'respond':
        previous = state.messages[-1].response_metadata if state.messages else {}
        plan = day_plan(state.transcription, previous.get('day_filter', ''))
        if plan:
            return _turn(state, **plan)
        overview = topic_overview(state.transcription)
        if overview:
            return _turn(state, **overview)
        nav = navigation(state.transcription)
        if nav:
            answer, fields = nav
            return _turn(state, answer, **fields)

    search = _SEARCH.match(state.transcription.strip())
    if search and state.wake_word_type == "respond":
        query = search.group(1).rstrip(".?! ")
        if not query:
            if re.search(r'\b(?:wyszukaj|szukaj|znajd[źżz])\b', state.transcription, re.I):
                return _turn(state, 'Czego szukać w notatkach?', awaiting_reply=True,
                             pending_action={'type': 'search'})
            return _turn(state, 'Otwieram notatki.', open_view='notes', search_query='')
        docs = await retrieve_relevant_notes(query, k=20)
        answer = f'Szukam: {query}. '
        if docs:
            best = docs[0].page_content
            answer += 'Najlepsze dopasowanie: ' + (best[:300] + '…' if len(best) > 300 else best)
        else:
            answer += 'Nie znalazłem pasujących notatek.'
        return _turn(state, answer, open_view='notes', search_query=query,
                     search_results=format_search_results(docs))


    try:
        rag_context = await get_rag_context(state.transcription, k=4)

        unclear_save = state.wake_word_type == "save" and state.intent == "unknown"
        hint = _UNCLEAR_SAVE_HINT if unclear_save else ""
        system_msg = SystemMessage(
            content=f"{_RESPOND_SYSTEM}{hint}\n\n"
            f"{_today_context()}\n"
            "Rozróżnij pytanie, zmianę danych i nawigację. Uwzględnij negacje i poprawki. "
            "Przy kilku możliwych celach zmiany dopytaj bez wykonywania akcji. "
            "Dla pytań o jeden dzień ustaw open_view=calendar, view_date=YYYY-MM-DD, "
            "view_filter=all, task, event lub note. Dla przedziału zostaw view_date puste. "
            "Nie uznawaj braku wpisu w skrócie za dowód wolnego terminu.\n\n"
            f"Spis notatek użytkownika wg kategorii:\n{notes_overview(max_per_category=30)}\n\n"
            f"Kalendarz (ostatni tydzień i nadchodzące wpisy, wg dni):\n{_calendar_overview()}\n\n"
            f"Notatki najbardziej związane z pytaniem (wyszukiwanie tekstowe i semantyczne):\n{rag_context}"
        )

        history = list(state.messages[-10:]) if state.messages else []
        messages = [system_msg, *history, HumanMessage(content=state.transcription)]
        reply: ReplyResult = await invoke_llm(
            messages, schema=ReplyResult, temperature=0.7, agent_name="response"
        )

        answer = reply.answer.strip()
        proposed = reply.proposed_note.strip()
        extra: dict = {"awaiting_reply": reply.expects_reply or bool(proposed)}
        if reply.open_view:
            extra["open_view"] = reply.open_view
        if reply.open_view == 'calendar':
            extra['view_filter'] = reply.view_filter or 'all'
            if reply.view_date:
                try:
                    extra['view_date'] = date.fromisoformat(reply.view_date).isoformat()
                except ValueError:
                    return _turn(state, 'Który dzień mam otworzyć?', awaiting_reply=True)
        if proposed or (unclear_save and reply.expects_reply):
            # Przy niejasnym „zapisz” odpowiedź użytkownika uzupełni pierwotne polecenie
            extra["awaiting_reply"] = True
            extra["pending_action"] = {
                "type": "save_note",
                "transcription": proposed or state.transcription,
                "question": answer,
            }

        if reply.actions:
            return await _handle_actions(state, reply, extra)
        return _turn(state, answer, **extra)

    except Exception:
        return _turn(state, "Przepraszam, nie mogę teraz odpowiedzieć.")


async def _handle_actions(state: NotebookState, reply: ReplyResult, extra: dict) -> dict:
    """Wykonaj zmiany notatek – usunięcie dopiero po potwierdzeniu."""
    actions, missing = note_actions.validate(reply.actions)
    extra.pop("pending_action", None)
    if not actions:
        return _turn(
            state,
            "Nie znalazłem notatki, o którą chodzi. Powiedz proszę, jak się zaczyna.",
            awaiting_reply=True,
        )

    if any(a.op == "delete" for a in actions):
        question = note_actions.confirmation_question(actions)
        return _turn(
            state,
            question,
            **{**extra, "awaiting_reply": True, "pending_action": {
                "type": "note_actions",
                "actions": [a.model_dump() for a in actions],
                "transcription": state.transcription,
                "question": question,
            }},
        )

    text, changed = await note_actions.execute(actions)
    return _turn(
        state, text,
        **{**extra, "awaiting_reply": False, "changed": ["notes"] if changed else []},
    )


def spoken_reply(state: NotebookState) -> str:
    if state.intent == 'save_note' and state.saved_id and not state.error:
        return state.note_content or state.transcription or ''
    text = state.response_text or ''
    heard = state.utterance or state.transcription
    if heard and not state.search_query and state.wake_word_type == 'respond':
        return f'Rozumiem: {heard}. {text}'
    return text


async def text_to_speech(state: NotebookState) -> dict:
    """
    Węzeł LangGraph: konwertuj response_text na audio MP3 (gTTS).

    Wejście:  state.response_text
    Wyjście:  state.tts_audio (bytes MP3)
    """
    # Potwierdzenie z ID i kategorią pozostaje w historii, nie w nagraniu.
    text = spoken_reply(state)
    if not text or not state.speak:
        return {}

    try:
        tts = gTTS(text=text, lang="pl", slow=False, timeout=12)
        buffer = io.BytesIO()
        await asyncio.to_thread(tts.write_to_fp, buffer)
        buffer.seek(0)
        return {"tts_audio": buffer.read()}

    except Exception:
        # Brak audio nie unieważnia zapisu ani odpowiedzi tekstowej.
        return {}
