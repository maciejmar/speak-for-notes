import unittest
from unittest.mock import AsyncMock, patch
from types import SimpleNamespace
from backend.agents.response import generate_response, text_to_speech
from backend.agents.intent import classify_intent
from backend.graph.state import NotebookState


class Feedback(unittest.IsolatedAsyncioTestCase):
    async def test_search_reads_matches(self):
        for command in ('Znajdż mi notatkę o rowerze.', 'Znajdź, w notatkach rowerze', 'Powiedz, znajdz rowerze', 'Pokaż notatki o rowerze'):
            with self.subTest(command=command), patch('backend.agents.response.retrieve_relevant_notes', new_callable=AsyncMock) as fetch, patch('backend.agents.response.get_rag_context', side_effect=AssertionError):
                fetch.return_value = [SimpleNamespace(page_content='Naprawa roweru', metadata={'category':'task'})]
                state = NotebookState(transcription=command,wake_word_type='respond')
                result = await generate_response(state)
                self.assertEqual(result['search_query'], 'rowerze')
                self.assertIn('Naprawa roweru', result['response_text'])
                self.assertIn('Naprawa roweru', result['search_results'])
                self.assertIn('rowerze', result['response_text'])

    async def test_save_degrades_to_verbatim(self):
        state = NotebookState(transcription='Naprawić rower. Numer 0123.', wake_word_type='save')
        with patch('backend.agents.intent.invoke_llm', side_effect=TimeoutError()):
            update = await classify_intent(state)
        self.assertEqual(update.get('note_content'), state.transcription)
        self.assertEqual(update.get('intent'), 'save_note')

    async def test_reader_repeats_query(self):
        state = NotebookState(transcription='Ile kosztował rower?', wake_word_type='respond', response_text='Sto złotych.')
        with patch('backend.agents.response.gTTS') as tts:
            await text_to_speech(state)
            self.assertIn(state.transcription, tts.call_args.kwargs['text'])
            self.assertIn(state.response_text, tts.call_args.kwargs['text'])
