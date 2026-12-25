import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from backend.agents.response import generate_response, spoken_reply
from backend.config import settings
from backend.graph.state import NotebookState
from backend.mcp.tools.calendar_tool import _persist_events
from backend.mcp.tools.notes_tool import _persist_notes
from backend.tenant import scope


class TopicOverview(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(settings, 'data_dir', Path(root)))
        self.enterContext(scope('a' * 32))
        self.options = {'context': True, 'recurrence': True}
        provider = SimpleNamespace(settings_for_voice=lambda: self.options)
        self.enterContext(patch.dict(sys.modules, {'backend.providers': provider}))
        for name in ('get_rag_context', 'retrieve_relevant_notes', 'invoke_llm'):
            self.enterContext(patch('backend.agents.response.' + name, side_effect=AssertionError))

    async def ask(self, command):
        state = NotebookState(transcription=command, wake_word_type='respond')
        result = await generate_response(state)
        self.assertEqual(result.get('open_view'), 'notes')
        self.assertEqual(spoken_reply(state.model_copy(update=result)), result['response_text'])
        return result

    async def test_complete_local_overview(self):
        with scope('b' * 32):
            _persist_notes({'task': [{'id': 'private', 'content': 'Algebra prywatna'}]})
        title = 'Powtórka z algebry'
        note = {'id': 'x', 'content': title, 'created_at': '2020-02-01T10:00'}
        _persist_notes({'task': [note, note, {'id': 'y', 'content': 'Zakupy'}],
                        'general': [{'id': str(i), 'content': f'Matematyka {i}'} for i in range(35)]})
        dates = ['2020-03-01', '2020-03-02', '2020-03-03']
        events = [{'id': day, 'title': title, 'date': day, 'time': '14:30'} for day in reversed(dates)]
        _persist_events(events + events[:1])
        result = await self.ask('Przedstaw przekrojowo wszystkie notatki związane z matematyką.')
        self.assertEqual(result['search_query'], 'matematyką')
        for field in ('response_text', 'search_results'):
            text = result[field]
            self.assertIn('36 notatek', text)
            self.assertIn('3 wydarzenia', text)
            self.assertIn('3 kolejne dni', text)
            self.assertEqual(text.count(title), 1)
            self.assertNotIn('prywatna', text)
            self.assertNotIn('Zakupy', text)
            self.assertEqual([text.count(d) for d in dates], [1, 1, 1])
        self.assertEqual(result['search_results'].count('Matematyka '), 35)
        self.assertIn('2020-02-01', result['search_results'])
