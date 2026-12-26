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

    def test_manual_changes(self):
        import json
        from backend.mcp.tools.notes_tool import _persist_notes
        path = '/api/notes/abc12345'
        event = dict(title='  Kino ', date='2028-02-29', time='18:15', location='Sala 1', description='Bilety')
        self.assertEqual(self.client.delete(path).status_code, 401)
        self.assertEqual(self.client.post('/api/calendar', json=event).status_code, 401)
        owner = self.register('manual@example.org')
        with scope(owner):
            _persist_notes({'general': [{'id': 'abc12345', 'content': 'Do kosza'}]})
            trash = settings.user_dir / 'trash.json'
        for bad in [dict(title=' '), dict(date='2027-02-29'), dict(time='24:00'), dict(user_id='other')]:
            self.assertEqual(self.client.post('/api/calendar', json=event | bad).status_code, 422)
        self.assertEqual(self.client.delete(path, headers={'origin':'https://other.invalid'}).status_code, 403)
        self.assertEqual(self.client.post('/api/calendar', json=event).status_code, 201)
        self.assertEqual(self.client.post('/api/calendar', json={'title':'Urlop','date':event['date']}).status_code, 201)
        rows = self.client.get('/api/calendar').json()
        self.assertEqual({(row['title'], row['time']) for row in rows}, {('Kino','18:15'),('Urlop','')})
        with patch('backend.mcp.tools.notes_tool._sync_index'):
            self.assertEqual(self.client.delete(path).status_code, 200)
            self.assertEqual(self.client.delete(path).status_code, 404)
        self.assertEqual(len(json.loads(trash.read_text())), 1)
        self.assertNotIn('abc12345', self.client.get('/api/notes').text)
        self.client.post('/api/auth/logout')
        self.register('manual2@example.org')
        self.assertEqual(self.client.get('/api/calendar').json(), [])
        self.assertEqual(self.client.delete(path).status_code, 404)

    def test_private_vocabulary(self):
        path = '/api/vocabulary'
        self.assertEqual(self.client.get(path).status_code, 401)
        self.register('terms@example.org')
        self.assertEqual(self.client.put(path, json={'terms':['Łódź','łódź']}).json()['terms'], ['Łódź'])
        self.assertEqual(self.client.put(path, json={'terms':['x'] * 51}).status_code, 422)
        self.assertEqual(self.client.get(path).json()['terms'], ['Łódź'])
        self.client.post('/api/auth/logout')
        self.register('terms2@example.org')
        self.assertEqual(self.client.get(path).json()['terms'], [])

    def test_metered_turn_and_private_original(self):
        from backend.turn_usage import add_cost
        from backend.graph.state import CombinedIntentResult
        self.register('meter@example.org')
        uid = self.client.get('/api/auth/me').json()['id']
        command = dict(account=uid, type='text', wake_word='save', speak=False, text='Dla uczniowie klasy 8')
        async def predict(*args, **kwargs):
            add_cost(0.000321)
            return CombinedIntentResult(intent='save_note', content='Dla uczniów klasy 8.', category='general')
        with patch('backend.agents.intent.invoke_llm', predict), patch('backend.rag.index_queue.enqueue'), \
             patch('backend.main.settings_for_voice', create=True, return_value={'correction':True,'original':False,'show_cost':True}):
            result = self.client.post('/api/voice', json=command).json()
            self.assertEqual(result.get('cost_usd'), 0.000321)
            self.assertEqual(result['saved_content'], 'Dla uczniów klasy 8.')
            self.assertEqual(self.client.get('/api/notes').json()['general'][0]['raw_transcription'], '')
            view = self.client.post('/api/voice', json={**command,'wake_word':'respond','text':'Otwórz kalendarz'}).json()
            self.assertEqual(view['cost_usd'], 0)

    def test_voice_without_socket(self):
        path = '/api/voice'
        command = {'type':'text', 'wake_word':'respond', 'text':'Znajdź', 'speak':False, 'account':'other'}
        self.assertEqual(self.client.post(path, json=command).status_code, 401)
        self.register('fallback@example.org')
        self.assertEqual(self.client.post(path, json=command).status_code, 401)
        command['account'] = self.client.get('/api/auth/me').json()['id']
        self.assertEqual(self.client.post(path, json=command, headers={'origin':'https://other.example'}).status_code, 403)
        with patch('backend.agents.intent.invoke_llm', side_effect=TimeoutError()), \
             patch('backend.rag.index_queue.enqueue'), \
             patch('backend.rag.retriever._semantic_scores', return_value={}):
            saved = self.client.post(path, json={**command, 'wake_word':'save', 'text':'Czerwona parasolka'})
            self.assertTrue(saved.json().get('saved_id'), saved.status_code)
            found = self.client.post(path, json={**command, 'text':'Znajdź parasolkę'})
            self.assertIn('Czerwona parasolka', found.json()['search_results'])
        reply = self.client.post(path, json=command).json()
        self.assertTrue(reply['awaiting_reply'])
        with patch('backend.agents.transcription._client') as client, \
             patch('backend.rag.retriever._semantic_scores', return_value={}):
            from unittest.mock import AsyncMock
            client.audio.transcriptions.create = AsyncMock(return_value='parasolka')
            follow = {'type':'audio', 'wake_word':'followup', 'data':'YWJj', 'speak':False,
                      'continuation':reply['continuation'], 'account':command['account']}
            result = self.client.post(path, json=follow).json()
            self.assertEqual(result['search_query'], 'parasolka')
            self.assertEqual(self.client.post(path, json=follow).status_code, 409)

    def test_index_worker_lifetime(self):
        import asyncio
        import threading
        from backend.main import app

        started = threading.Event()
        stopped = threading.Event()

        async def service():
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

        with patch('backend.main.index_worker', service, create=True):
            with TestClient(app):
                self.assertTrue(started.wait(0.5))
            self.assertTrue(stopped.is_set())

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
            return SimpleNamespace(intent='save_note', is_task=False, calendar_title='', calendar_date='',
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
            with patch('backend.rag.retriever._semantic_scores', return_value={}):
                for wake, command in [('respond', 'Znajdź paczki'), ('respond', 'Znajdź'), ('followup', 'paczki')]:
                    ws.send_json({'type': 'text', 'text': command, 'wake_word': wake, 'speak': False})
                    result = ws.receive_json()
                    while result['type'] == 'status':
                        result = ws.receive_json()
                    if command == 'Znajdź':
                        self.assertTrue(result.get('awaiting_reply'), result)
                    else:
                        self.assertIn('Odbiór paczki', result.get('search_results') or '', result)
                        self.assertIn('Odbiór paczki', result['response_text'])
        self.assertIn('paczki', self.client.get('/api/notes/search?q=paczki&semantic=false').text)
        self.assertEqual(self.client.get('/api/costs').json()['total_input_tokens'], 100)
        self.client.post('/api/auth/logout')
        self.register('new@example.org')
        self.assertNotIn('paczki', self.client.get('/api/notes/search?q=paczki&semantic=false').json()['results'])
        self.assertEqual(self.client.get('/api/costs').json()['total_input_tokens'], 0)

    def test_day_transport(self):
        from datetime import date, timedelta
        from backend.mcp.tools.notes_tool import _persist_notes
        owner = self.register('plan@example.org')
        day = (date.today() + timedelta(days=1)).isoformat()
        with scope(owner):
            _persist_notes({'general': [{'id': 'early', 'created_at': day, 'content': 'Na jutro'}] + [
                {'id': str(i), 'created_at': '2020-03-01', 'content': 'Inny dzień'} for i in range(101)]})
        self.assertEqual(len(self.client.get('/api/notes?day=' + day).json()['general']), 1)
        def predict(messages, schema, agent_name):
            return schema(intent='add_calendar', is_task=True, calendar_title='Telefon',
                          calendar_date=day, calendar_time='09:15')
        with self.client.websocket_connect('wss://testserver/ws') as ws, \
             patch('backend.agents.intent.invoke_llm', side_effect=predict) as llm:
            for wake, command in [('save', 'Jutro o 09:15 zadzwoń'), ('respond', 'Co mam jutro do zrobienia?'),
                                  ('respond', 'A pojutrze?')]:
                ws.send_json(dict(type='text', text=command, wake_word=wake, speak=False))
                result = ws.receive_json()
                while result['type'] == 'status':
                    result = ws.receive_json()
                if wake == 'respond':
                    self.assertEqual(result['view_filter'], 'task')
                    self.assertEqual('Telefon' in result['response_text'], result['view_date'] == day)
            llm.assert_awaited_once()
            self.assertEqual(llm.await_args_list[0].kwargs['agent_name'], 'intent_complex')
        self.assertTrue(self.client.get('/api/calendar?date_from=' + day + '&date_to=' + day).json()[0]['is_task'])
        self.client.post('/api/auth/logout')
        self.register('second@example.org')
        self.assertFalse(any(self.client.get('/api/notes?day=' + day).json().values()))

    def test_voice_views_and_filters(self):
        self.register('views@example.org')
        uid = self.client.get('/api/auth/me').json()['id']
        denied = self.client.post('/api/voice', json=dict(account=uid, type='text',
            wake_word='respond', speak=False, text='Otwórz panel administratora')).json()
        self.assertIsNone(denied.get('open_view'))
        self.assertIn('tylko dla administratora', denied['response_text'])
        cases = [
            ('Notatnik powiedz... Otwórzy kalendarz na zakładce Wydarzenia', 'calendar', 'event'),
            ('Otwórz kalendarz i pokaż tylko notatki.', 'calendar', 'note'),
            ('Pokaż notatki w kalendarzu', 'calendar', 'note'),
            ('Otwórz kalendarz na zakładce Zadania', 'calendar', 'task'),
            ('Pokaż zadania w kalendarzu', 'calendar', 'task'),
            ('Przełącz kalendarz na wszystko', 'calendar', 'all'),
            ('Przejdź do notatek na zakładkę Wydarzenia', 'notes', 'event'),
            ('Pokaż notatki z kategorii Myśli', 'notes', 'thought'),
            ('Pokaż moje zadania', 'notes', 'task'),
            ('Otworz notatki adresy', 'notes', 'address'),
            ('Pokaż ogólne', 'notes', 'general'),
            ('Pokaż wszystkie notatki', 'notes', 'all'),
            ('Przejdź do kosztów', 'costs', None),
        ]
        with patch('backend.agents.response.get_rag_context', side_effect=AssertionError), \
             patch('backend.agents.response.retrieve_relevant_notes', side_effect=AssertionError):
            for text, view, kind in cases:
                with self.subTest(text=text):
                    result = self.client.post('/api/voice', json=dict(account=uid, type='text',
                        wake_word='respond', speak=False, text=text)).json()
                    self.assertEqual((result.get('open_view'), result.get('view_filter')), (view, kind))

    def test_lossless_audio_transport(self):
        from unittest.mock import AsyncMock

        self.register('audio@example.org')
        body = bytes(range(256)) * 32
        create = AsyncMock(return_value='Otwórzy kalendarz na zakładce Wydarzenia')
        client = SimpleNamespace(audio=SimpleNamespace(transcriptions=SimpleNamespace(create=create)))
        with patch('backend.agents.transcription._client', client), self.client.websocket_connect(
            'wss://testserver/ws', subprotocols=['notebook.webm.v1']
        ) as ws:
            self.assertEqual(ws.accepted_subprotocol, 'notebook.webm.v1')
            ws.send_bytes(b'\x02' + body)  # respond bez lektora
            packet = ws.receive_json()
            while packet['type'] == 'status':
                packet = ws.receive_json()
            self.assertEqual(packet['open_view'], 'calendar')
            self.assertEqual(packet['view_filter'], 'event')
            assert create.await_args is not None
            self.assertEqual(create.await_args.kwargs['file'].getvalue(), body)
            self.assertFalse(packet['audio'])
            ws.send_bytes(b'\xff')
            self.assertEqual(ws.receive_json()['type'], 'error')
            create.assert_awaited_once()

    def test_answer_before_speech_and_no_duplicate_result(self):
        import threading

        release = threading.Event()
        timed_out = threading.Event()

        def delayed_voice(*args):
            if not release.wait(1.5):
                timed_out.set()

        self.register('speech@example.org')
        synth = self.enterContext(patch('backend.agents.response.gTTS'))
        synth.return_value.write_to_fp.side_effect = delayed_voice
        with self.client.websocket_connect('wss://testserver/ws') as ws:
            request = {'type': 'text', 'text': 'Pokaż kalendarz', 'wake_word': 'respond', 'speak': True}

            def receive():
                message = ws.receive_json()
                while message['type'] == 'status':
                    message = ws.receive_json()
                return message

            ws.send_json({**request, 'split_audio': True})
            first = receive()
            release.set()
            self.assertFalse(timed_out.is_set(), 'navigation blocked on speech')
            self.assertEqual(first['open_view'], 'calendar')
            self.assertTrue(first['audio_pending'])
            self.assertEqual(receive()['type'], 'speech')
            ws.send_json({**request, 'speak': False, 'split_audio': True})
            self.assertFalse(receive().get('audio_pending'))
            self.assertEqual(synth.call_count, 1)
            ws.send_json(request)  # starsza aplikacja PWA
            self.assertEqual(receive()['type'], 'result')
            self.assertEqual(synth.call_count, 2)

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
