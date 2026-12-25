"""
Agent dopytań – obsługuje odpowiedź użytkownika na pytanie agenta.

Gdy agent w poprzedniej turze dopytał (np. „Na kiedy mam wpisać spotkanie?”,
„Zapisać to jako zadanie?”), frontend nagrywa odpowiedź bez hasła aktywującego
(wake_word_type="followup"). Ten węzeł decyduje:

  complete  – odpowiedź uzupełnia niedokończoną akcję → łączymy ją z pierwotnym
              poleceniem i puszczamy dalej ścieżką zapisu,
  cancel    – użytkownik rezygnuje,
  new_topic – użytkownik mówi o czymś innym → zwykła rozmowa.

Bez niedokończonej akcji odpowiedź to po prostu dalszy ciąg rozmowy.
"""

import logging
import re

from langchain_core.messages import HumanMessage, SystemMessage

from backend.agents.ollama_utils import invoke_llm
from backend.graph.state import FollowupDecision, NotebookState

logger = logging.getLogger(__name__)

# Znacznik w transkrypcji łączonej – rozpoznają go agenci intencji i kategoryzacji
CLARIFICATION_MARKER = "Doprecyzowanie użytkownika:"

_CANCEL_RE = re.compile(
    r"^\s*nie\s*[.!]?\s*$|\b(anuluj|nieważne|niewazne|zapomnij|rezygnuj|nie zapisuj|daj spokój)\b",
    re.IGNORECASE,
)

_SYSTEM_PROMPT = """Asystent głosowy „Notatnik” zadał użytkownikowi pytanie, bo brakowało
mu informacji, żeby dokończyć zapis. Oceń odpowiedź użytkownika i zwróć JSON:
{"action": "complete" | "cancel" | "new_topic", "reasoning": ""}

- "complete": odpowiedź uzupełnia lub potwierdza zapis (np. „tak”, „do zadań”,
  „w piątek o 10”, „zapisz jako myśl”, poprawiona treść)
- "cancel": użytkownik rezygnuje (np. „nie”, „anuluj”, „nieważne”)
- "new_topic": użytkownik pyta lub mówi o czymś zupełnie innym
Zwróć TYLKO JSON."""


async def _decide(question: str, original: str, reply: str) -> str:
    try:
        result: FollowupDecision = await invoke_llm(
            [
                SystemMessage(content=_SYSTEM_PROMPT),
                HumanMessage(
                    content=(
                        f"Pierwotne polecenie: {original}\n"
                        f"Pytanie asystenta: {question}\n"
                        f"Odpowiedź użytkownika: {reply}"
                    )
                ),
            ],
            schema=FollowupDecision,
            agent_name="followup",
        )
        return result.action
    except Exception as e:
        logger.warning("Nie udało się ocenić odpowiedzi na dopytanie: %s", e)
        return "cancel" if _CANCEL_RE.search(reply) else "complete"


async def resolve_followup(state: NotebookState) -> dict:
    """Węzeł LangGraph: połącz odpowiedź z niedokończoną akcją albo kontynuuj rozmowę."""
    if state.error or state.wake_word_type != "followup":
        return {}

    reply = (state.transcription or "").strip()
    pending = state.pending_action

    if not pending:
        # Dalszy ciąg rozmowy („Notatnik, powiedz” bez hasła)
        return {"wake_word_type": "respond"}

    if not reply:
        # Nic nie usłyszeliśmy – akcja dalej czeka
        return {"wake_word_type": "respond"}

    if pending.get('type') == 'search':
        if _CANCEL_RE.search(reply):
            return {'intent': 'cancelled', 'response_text': 'Anulowano wyszukiwanie.', 'pending_action': None}
        return {'wake_word_type': 'respond', 'utterance': reply, 'transcription': 'Znajdź ' + reply,
                'pending_action': None}
    original = pending.get("transcription", "")
    action = await _decide(pending.get("question", ""), original, reply)

    if action == "cancel":
        return {
            "intent": "cancelled",
            "pending_action": None,
            "response_text": "Dobrze, niczego nie zapisuję.",
        }

    if action == "new_topic":
        return {"wake_word_type": "respond", "pending_action": None}

    if pending.get("type") == "note_actions":
        # Potwierdzone usunięcie / zmiana notatek – wykonaj zapamiętane akcje
        from backend.agents import note_actions
        from backend.graph.state import NoteAction

        actions = [NoteAction(**a) for a in pending.get("actions", [])]
        text, changed = await note_actions.execute(actions)
        return {
            "intent": "respond",
            "pending_action": None,
            "response_text": text,
            "changed": ["notes"] if changed else [],
        }

    return {
        "transcription": f"{original}\n{CLARIFICATION_MARKER} {reply}",
        "utterance": reply,
        "wake_word_type": "save",
        "pending_action": None,
    }
