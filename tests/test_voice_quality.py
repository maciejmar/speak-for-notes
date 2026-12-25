import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import tenant
from backend.config import settings
from backend.graph.state import NotebookState, CategoryResult
from backend.agents.categorization import note_update


class VoiceQuality(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        data = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(settings, 'data_dir', data))
        self.enterContext(tenant.scope('a' * 32))

    async def test_bound_vocabulary_and_cost(self):
        from backend import turn_usage as usage
        usage.write_terms(['Planimetria', 'planimetria', 'Łódź'])
        with usage.turn() as total:
            self.assertEqual(usage.vocabulary(), ['Planimetria', 'Łódź'])
            await asyncio.to_thread(usage.add_cost, .005)
            with tenant.scope('b' * 32), usage.turn() as other:
                self.assertEqual(usage.vocabulary(), [])
                usage.add_cost(.001)
                self.assertEqual(other.usd, .001)
            self.assertEqual(total.usd, .005)
        self.assertEqual(usage.vocabulary(), [])

    async def test_correction_preserves_numbers_and_negation(self):
        state = NotebookState(transcription='Nie kupić 17 jabłek')
        for text in ['Kupić 17 jabłek.', 'Nie kupować 7 jabłek.']:
            result = note_update(state, CategoryResult(content=text, category='task'))
            self.assertEqual(result['note_content'], state.transcription)
        fixed = CategoryResult(content='Nie kupować 17 jabłek.', category='task')
        self.assertEqual(note_update(state, fixed)['note_content'], fixed.content)
        self.assertEqual(note_update(NotebookState(transcription=state.transcription, correction=False), fixed)['note_content'], state.transcription)

    async def test_explicit_daily_series(self):
        from backend.agents.calendar_agent import add_to_calendar
        from backend.mcp.tools.calendar_tool import _load_events
        state = NotebookState(transcription='Matematyka codziennie przez trzy kolejne dni',
                              calendar_title='Matematyka', calendar_date='2026-12-31', calendar_time='12:30')
        result = await add_to_calendar(state)
        events = _load_events()
        self.assertEqual([e['date'] for e in events], ['2026-12-31', '2027-01-01', '2027-01-02'], result)
        self.assertEqual(len({e['series_id'] for e in events}), 1)
        self.assertEqual(len({e['id'] for e in events}), 3)
        self.assertIn('2027-01-02', result['response_text'])
        self.assertIn('calendar', result.get('changed', []))
        state.transcription = 'Matematyka za 3 dni'
        await add_to_calendar(state)
        self.assertEqual(len(_load_events()), 4)
        state.transcription = 'Matematyka codziennie przez 800 dni'
        await add_to_calendar(state)
        self.assertEqual(len(_load_events()), 4)

    async def test_thought_is_private_unless_research_requested(self):
        from backend.agents.research import research_topic
        from unittest.mock import AsyncMock
        state = NotebookState(note_category='thought', note_content='Prywatna myśl', transcription='Prywatna myśl')
        with patch('backend.agents.research.get_tool', return_value=AsyncMock()) as tool, patch('backend.agents.research.invoke_llm') as llm:
            await research_topic(state)
            tool.assert_not_called()
            llm.assert_not_called()
            state.transcription = 'Sprawdź w internecie: geometria'
            llm.side_effect = TimeoutError
            self.assertNotIn('error', await research_topic(state))
            llm.assert_awaited_once()
