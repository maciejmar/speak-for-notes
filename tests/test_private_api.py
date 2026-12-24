import secrets
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend.config import settings
from backend.tenant import scope


class PrivateApiTest(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(settings, 'data_dir', Path(root)))
        from backend.main import app
        self.url = 'https://testserver'
        self.client = self.enterContext(TestClient(app, base_url=self.url,
                                                   headers={'origin': self.url}))

    def test_api_denies_anonymous_access(self):
        for path in ('notes', 'notes/search?q=abc', 'categories', 'costs', 'calendar', 'search-health', 'admin/users'):
            with self.subTest(path=path):
                self.assertEqual(self.client.get('/api/' + path).status_code, 401)
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect('wss://testserver/ws'):
                self.fail('unauthenticated socket opened')

    def register(self, email):
        response = self.client.post('/api/auth/register', json={
            'email': email, 'password': secrets.token_urlsafe(24),
        })
        self.assertIn(response.status_code, (200, 201))
        self.assertFalse(response.json()['is_admin'])
        return response.json()['id']

    def test_graph_uses_session_for_storage_and_costs(self):
        from backend.agents.ollama_utils import _record_cost

        async def classify(messages, schema, agent_name):
            _record_cost(agent_name, {'input_tokens': 100, 'output_tokens': 10})
            return SimpleNamespace(intent='save_note', calendar_title='', calendar_date='',
                                   calendar_time='', calendar_location='', calendar_description='')

        self.register('voice@example.org')
        self.enterContext(patch('backend.agents.intent.invoke_llm', classify))
        self.enterContext(patch('backend.agents.categorization.invoke_llm', return_value=SimpleNamespace(
            needs_clarification=False, category='general', content='Odbiór paczki')))
        self.enterContext(patch('backend.mcp.tools.notes_tool._embed', side_effect=TimeoutError))
        with self.client.websocket_connect('wss://testserver/ws') as ws:
            ws.send_json({'type': 'text', 'text': 'Odbiór paczki', 'wake_word': 'save', 'speak': False})
            result = ws.receive_json()
            while result['type'] == 'status':
                result = ws.receive_json()
            self.assertTrue(result.get('saved_id'), result)
        self.assertIn('paczki', self.client.get('/api/notes/search?q=paczki&semantic=false').text)
        self.assertEqual(self.client.get('/api/costs').json()['total_input_tokens'], 100)
        self.client.post('/api/auth/logout')
        self.register('new@example.org')
        self.assertNotIn('paczki', self.client.get('/api/notes/search?q=paczki&semantic=false').json()['results'])
        self.assertEqual(self.client.get('/api/costs').json()['total_input_tokens'], 0)

    def test_session_bound_to_notebook_and_socket(self):
        owner = self.register('owner@example.org')
        from backend.mcp.tools.notes_tool import _persist_notes
        with scope(owner):
            _persist_notes({'general': [{'content': 'Owner only', 'id': 'n1'}]})
        response = self.client.get('/api/notes')
        self.assertIn('Owner only', response.text)
        self.assertIn('no-store', response.headers['cache-control'])
        with self.client.websocket_connect('wss://testserver/ws') as ws:
            ws.send_json({'type': 'reset'})
            self.assertEqual(ws.receive_json()['type'], 'status')
            self.client.post('/api/auth/logout')
            ws.send_json({'type': 'reset'})
            with self.assertRaises(WebSocketDisconnect):
                ws.receive_json()
        self.assertEqual(self.client.get('/api/notes').status_code, 401)
        self.register('other@example.org')
        self.assertEqual(self.client.get('/api/admin/users').status_code, 403)
        response = self.client.get('/api/notes', params={'user_id': owner})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(any(response.json().values()))
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect('wss://testserver/ws', headers={'origin': 'https://elsewhere.test'}):
                self.fail('foreign origin accepted')
