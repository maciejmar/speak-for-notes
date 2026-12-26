import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from backend.agents.response import generate_response
from backend.agents.calendar_agent import add_to_calendar
from backend.config import settings
from backend.graph.state import NotebookState
from backend.mcp.tools.calendar_tool import _load_events
from backend.tenant import scope


class DayPlan(unittest.IsolatedAsyncioTestCase):
    async def test_daily_tasks(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(settings, 'data_dir', Path(root)))
        self.enterContext(scope('a'*32))
        tomorrow = (date.today() + timedelta(days=1)).isoformat()
        await add_to_calendar(NotebookState(transcription='Zadanie na jutro o 9:15 zadzwoń',
            calendar_date=tomorrow, calendar_time='9:15', calendar_title='Zadzwoń'))
        await add_to_calendar(NotebookState(transcription='Wizyta', calendar_date=tomorrow, calendar_title='Dentysta'))
        self.assertTrue(_load_events()[0]['is_task'])
        for command, kind in [('Co mam jutro do zrobienia?', 'task'), ('Pokaż wydarzenia na jutro', 'event'),
                              ('Jaki mam plan na jutro?', 'all'), ('Otwórz kalendarz na jutro', 'all')]:
            result = await generate_response(NotebookState(wake_word_type='respond', transcription=command))
            self.assertEqual((result['open_view'], result['view_date'], result['view_filter']), ('calendar', tomorrow, kind))
            self.assertEqual('09:15' in result['response_text'], kind != 'event')
            self.assertEqual('Dentysta' in result['response_text'], kind != 'task')
            follow = await generate_response(NotebookState(wake_word_type='respond', transcription='A pojutrze?',
                                                            messages=result['messages']))
            self.assertEqual(follow['view_filter'], kind)
            self.assertEqual(follow['view_date'], (date.today() + timedelta(days=2)).isoformat())
            self.assertNotIn('Dentysta', follow['response_text'])
