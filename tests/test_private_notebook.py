import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.config import settings


class PrivateNotebookTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.enterContext(patch.object(settings, 'data_dir', self.root))

    def test_no_anonymous_or_legacy_storage(self):
        for name in ('notes_file', 'costs_file', 'calendar_file'):
            with self.subTest(name=name), self.assertRaises(RuntimeError):
                getattr(settings, name)

    def test_paid_request_limits_are_per_account(self):
        from backend.tenant import allow_request, scope
        with scope('c' * 32):
            self.assertTrue(allow_request('voice', 1))
            self.assertFalse(allow_request('voice', 1))
        with scope('d' * 32):
            self.assertTrue(allow_request('voice', 1))

    async def test_parallel_notebooks(self):
        from backend.tenant import scope
        from backend.agents.ollama_utils import _record_cost, get_cost_summary
        from backend.agents.tools_registry import get_tool
        from backend.mcp.tools.calendar_tool import _load_events
        from backend.mcp.tools.notes_tool import _load_notes, _persist_notes

        for name in ('notes', 'calendar', 'costs'):
            (self.root / (name + '.json')).write_text('legacy')

        async def use(label, tokens):
            with scope(label * 32):
                self.assertFalse(any(_load_notes().values()))
                self.assertEqual(_load_events(), [])
                self.assertEqual(get_cost_summary()['total_calls'], 0)
                _persist_notes({'general': [{'id': '001', 'content': label}]})
                _record_cost('test', {'input_tokens': tokens})
                calendar = get_tool('add_calendar_event')
                assert calendar is not None
                await calendar.ainvoke({'title': label, 'date': '2027-01-01'})
                await asyncio.sleep(0)
                self.assertEqual(_load_events()[0]['title'], label)
                self.assertEqual(get_cost_summary()['total_input_tokens'], tokens)
                self.assertEqual((await asyncio.to_thread(_load_notes))['general'][0]['content'], label)
        await asyncio.gather(use('a', 13), use('b', 42))
        for path in self.root.glob('*.json'):
            self.assertEqual(path.read_text(), 'legacy')
