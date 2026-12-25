import unittest
from unittest.mock import AsyncMock, patch
from types import SimpleNamespace
from backend.agents.response import generate_response, text_to_speech
from backend.agents.intent import classify_intent
from backend.graph.state import NotebookState


class Feedback(unittest.IsolatedAsyncioTestCase):
    def test_ui_shortcuts(self):
        from backend.agents.navigation import navigation
        for text, action in [('Włącz lektora', 'speech_on'), ('Wyłącz lektora', 'speech_off'),
                             ('Ustaw ciszę na 1,2 sekundy', 'pause_1200'), ('Włącz tryb ciemny', 'dark'),
                             ('Wyczyść wyszukiwanie', 'clear'), ('Odśwież kalendarz', 'refresh'),
                             ('Nie wygaszaj ekranu', 'awake'), ('Wyczyść filtry', 'clear_filters')]:
            result = navigation(text)
            assert result is not None, text
            self.assertEqual(result[1]['ui_action'], action)
        for text, action in [('Przejdź do następnej zakładki', 'next_tab'),
                             ('Otwórz poprzednią kartę', 'prev_tab'),
                             ('Przełącz filtr na notatki', 'calendar_notes')]:
            result = navigation(text)
            assert result is not None, text
            self.assertEqual(result[1]['ui_action'], action)
        for text in ['Pokaż notatki o urlopie', 'Pokaż wydarzenia na jutro', 'Nie otwieraj kalendarza',
                     'Zapisz otwórz kalendarz', 'Znajdź moje myśli']:
            self.assertIsNone(navigation(text))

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
