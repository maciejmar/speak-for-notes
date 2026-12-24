import unittest
from unittest.mock import patch

from backend.agents.categorization import categorize_note, route_category
from backend.agents.intent import classify_intent, route_intent
from backend.graph.state import CategoryResult, NotebookState


class CombinedIntentTests(unittest.IsolatedAsyncioTestCase):
    async def classify(self, text, **fields):
        async def predict(messages, schema, agent_name):
            return schema(**fields)

        state = NotebookState(transcription=text)
        with patch("backend.agents.intent.invoke_llm", side_effect=predict) as call:
            update = await classify_intent(state)
        call.assert_awaited_once()
        return state.model_copy(update=update)

    async def test_complete_note_needs_no_second_call(self):
        state = await self.classify("Zapisz jako myśl: pomysł na ogród", intent="save_note",
                                    category="thought", content="Pomysł na ogród.")
        self.assertEqual(route_intent(state), "save_note")
        with patch("backend.agents.categorization.invoke_llm") as call:
            state = state.model_copy(update=await categorize_note(state))
        call.assert_not_awaited()
        self.assertEqual(route_category(state), "thought")
        self.assertEqual(state.note_content, "Pomysł na ogród.")
        self.assertEqual(state.transcription, "Zapisz jako myśl: pomysł na ogród")

    async def test_one_question_without_saving_or_repeating(self):
        from backend.agents.followup import CLARIFICATION_MARKER

        fields = dict(intent="save_note", needs_clarification=True, question="Co zapisać?")
        state = await self.classify("Zapisz to", **fields)
        self.assertEqual(route_intent(state), "respond")
        self.assertTrue(state.awaiting_reply)
        self.assertEqual(state.pending_action, {"type": "save_note", "transcription": "Zapisz to",
                                                "question": "Co zapisać?"})
        reply = f"Zapisz to\n{CLARIFICATION_MARKER} Kupić kwiaty"
        state = await self.classify(reply, **fields, category="task", content="Kupić kwiaty")
        self.assertEqual(route_intent(state), "save_note")
        self.assertEqual(state.note_content, "Kupić kwiaty")
        self.assertFalse(state.awaiting_reply)

    async def test_unparseable_result_retries_intent_before_categorization(self):
        from backend.graph.state import IntentResult

        state = NotebookState(transcription="Kup kawę")
        with patch("backend.agents.intent.invoke_llm", side_effect=[
            ValueError("bad JSON"), IntentResult(intent="save_note")
        ]) as call:
            state = state.model_copy(update=await classify_intent(state))
        self.assertEqual(route_intent(state), "save_note")
        self.assertIs(call.await_args.kwargs["schema"], IntentResult)
        self.assertIsNone(state.note_content)

    async def test_bad_note_fields_retry_only_category_and_keep_original(self):
        for fields in ({}, {"category": "bad", "content": "Kup"},
                       {"category": "task", "content": "  "}):
            with self.subTest(fields=fields):
                state = await self.classify("Kup kawę i mleko", intent="save_note", **fields)
                with patch("backend.agents.categorization.invoke_llm", return_value=CategoryResult(
                    category="task", content="  "
                )) as call:
                    update = await categorize_note(state)
                call.assert_awaited_once()
                self.assertEqual(update["note_content"], state.transcription)

    async def test_calendar_keeps_details_and_asks_for_missing_date(self):
        from backend.agents.calendar_agent import add_to_calendar

        state = await self.classify("Spotkanie w biurze o 15", intent="add_calendar",
                                    calendar_title="Spotkanie", calendar_location="biuro",
                                    calendar_time="15:00", category="event", content="Spotkanie")
        self.assertEqual(route_intent(state), "add_calendar")
        self.assertEqual((state.calendar_time, state.calendar_location), ("15:00", "biuro"))
        self.assertIsNone(state.note_content)
        question = await add_to_calendar(state)
        self.assertEqual(question["pending_action"]["transcription"], state.transcription)
        self.assertTrue(question["awaiting_reply"])
