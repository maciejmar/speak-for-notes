"""Definicja stanu grafu LangGraph dla notatnika głosowego."""

from typing import Annotated, Literal, Optional

from langchain_core.messages import BaseMessage
from langgraph.graph.message import add_messages
from pydantic import BaseModel


class NotebookState(BaseModel):
    """Stan grafu – przekazywany między węzłami agentów."""

    # ── Wejście ─────────────────────────────────────────────────────────────
    audio_data: Optional[bytes] = None
    speak: bool = True
    correction: bool = True
    keep_original: bool = True
    # "followup" – odpowiedź na pytanie agenta (nagrana bez hasła aktywującego)
    wake_word_type: Literal["save", "respond", "followup"] = "save"

    # ── Rozmowa wieloetapowa ─────────────────────────────────────────────────
    # Niedokończona akcja z poprzedniej tury (agent dopytał), np.
    # {"type": "save_note", "transcription": "...", "question": "..."}
    pending_action: Optional[dict] = None
    # To, co użytkownik faktycznie powiedział w tej turze (do historii rozmowy);
    # transcription może zostać rozszerzone o kontekst niedokończonej akcji.
    utterance: Optional[str] = None
    # Agent zadał pytanie i czeka na odpowiedź – frontend otworzy mikrofon bez hasła
    awaiting_reply: bool = False
    # Zakładka, którą frontend ma otworzyć („pokaż mi kalendarz”)
    open_view: Optional[Literal["calendar", "notes", "costs", "admin"]] = None
    view_date: str = ""
    is_task: bool = False
    view_filter: Optional[Literal['all', 'event', 'note', 'task', 'address', 'thought', 'general']] = None
    ui_action: Optional[str] = None
    search_query: Optional[str] = None
    search_results: Optional[str] = None
    # Co się zmieniło w danych – frontend odświeży tylko te widoki
    changed: list[str] = []

    # ── Transkrypcja ─────────────────────────────────────────────────────────
    transcription: Optional[str] = None

    # ── Klasyfikacja intencji ────────────────────────────────────────────────
    intent: Optional[
        Literal["save_note", "add_calendar", "respond", "unknown", "cancelled"]
    ] = None

    # ── Szczegóły kalendarza (wyekstrahowane przez agenta intencji) ──────────
    calendar_title: str = ""
    calendar_date: str = ""
    calendar_time: str = ""
    calendar_location: str = ""
    calendar_description: str = ""

    # ── Notatka ──────────────────────────────────────────────────────────────
    note_category: Optional[
        Literal["address", "thought", "task", "event", "general"]
    ] = None
    note_content: Optional[str] = None  # Przetworzona treść
    enrichment: Optional[str] = None    # Wyniki badań agenta

    # ── Wyjście ──────────────────────────────────────────────────────────────
    response_text: Optional[str] = None
    tts_audio: Optional[bytes] = None
    saved_id: Optional[str] = None

    # ── Historia konwersacji (RAG + dialog) ──────────────────────────────────
    messages: Annotated[list[BaseMessage], add_messages] = []

    # ── Błędy ────────────────────────────────────────────────────────────────
    error: Optional[str] = None


class IntentResult(BaseModel):
    """Wynik klasyfikacji intencji przez LLM."""

    is_task: bool = False

    intent: Literal["save_note", "add_calendar", "respond", "unknown"]
    calendar_title: str = ""
    calendar_date: str = ""
    calendar_time: str = ""
    calendar_location: str = ""
    calendar_description: str = ""
    reasoning: str = ""


class CombinedIntentResult(IntentResult):
    """Pola notatki sprawdzamy osobno, by nie odrzucać poprawnej intencji."""

    category: str = ""
    content: str = ""
    needs_clarification: bool = False
    question: str = ""


class CategoryResult(BaseModel):
    """Wynik kategoryzacji notatki przez LLM."""

    category: Literal["address", "thought", "task", "event", "general"]
    content: str  # Oczyszczona, sformatowana treść
    needs_clarification: bool = False
    question: str = ""
    reasoning: str = ""


class NoteAction(BaseModel):
    """Zmiana istniejącej notatki na polecenie użytkownika."""

    op: Literal["delete", "move", "update", "schedule"]
    note_id: str                 # ID z listy notatek (np. „c8192070”)
    category: str = ""           # move: docelowa kategoria
    content: str = ""            # update: nowa, pełna treść
    date: str = ""               # schedule: YYYY-MM-DD
    time: str = ""               # schedule: HH:MM (opcjonalnie)


class ReplyResult(BaseModel):
    """Odpowiedź agenta rozmowy."""

    view_date: str = ""
    view_filter: Literal['', 'all', 'task', 'event', 'note'] = ''

    answer: str
    expects_reply: bool = False  # odpowiedź kończy się pytaniem do użytkownika
    proposed_note: str = ""      # treść, którą agent proponuje zapisać (czeka na „tak”)
    open_view: Literal["", "calendar", "notes", "costs"] = ""  # przełącz zakładkę w aplikacji
    actions: list[NoteAction] = []  # usunięcie / przeniesienie / poprawa / zaplanowanie notatek


class FollowupDecision(BaseModel):
    """Jak potraktować odpowiedź użytkownika na pytanie agenta."""

    action: Literal["complete", "cancel", "new_topic"]
    reasoning: str = ""
