import asyncio
import base64
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.messages import HumanMessage
from pydantic import BaseModel

from backend import accounts, tenant
from backend.config import settings


class ProviderTests(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(settings, 'data_dir', root))
        self.enterContext(patch.object(settings, 'openai_api_key', 'fixture-only'))
        from backend import providers
        self.providers = providers
        app = FastAPI()
        app.include_router(providers.router)
        self.user = {'id': 'e'*32, 'is_admin': True}
        accounts.initialize()
        self.client = self.enterContext(TestClient(app, base_url='https://test', headers={'Origin':'https://test'}))
        self.assertEqual(self.client.get('/api/voice-settings').status_code, 401)
        self.enterContext(patch.object(accounts, '_session', return_value=self.user))
        self.enterContext(tenant.scope(self.user['id']))

    def test_admin_only_strict_settings(self):
        path = '/api/admin/models'
        self.user['is_admin'] = False
        self.assertEqual(self.client.get(path).status_code, 403)
        self.assertEqual(self.client.put(path, json={}).status_code, 403)
        self.assertEqual(self.client.post('/api/admin/compare', json={}).status_code, 403)
        self.user['is_admin'] = True
        catalog = self.client.get(path).json()
        self.assertNotIn('fixture-only', str(catalog))
        prefs = catalog['settings']
        self.assertTrue(prefs['server_audio'])
        self.assertEqual(prefs['analysis'], 'gpt-5.4-mini')
        self.assertEqual(prefs['stt'], 'gpt-transcribe')
        with patch.object(settings, 'groq_api_key', ''):
            for change in [{'server_audio': 'false'}, {'stt':'whisper-large-v3'}, {'api_key':'secret'}]:
                self.assertEqual(self.client.put(path, json=prefs | change).status_code, 422)
        prefs['server_audio'] = False
        self.assertEqual(self.client.put(path, json=prefs).status_code, 200)
        self.assertEqual(self.client.get('/api/voice-settings').json(), prefs)

    def test_upgrade_legacy_defaults_until_admin_selects_models(self):
        with patch.object(settings, 'whisper_model', 'whisper-1'), patch.object(settings, 'openai_model', 'gpt-4o-mini'):
            prefs = self.providers.settings_for_voice()
            self.assertEqual((prefs['stt'], prefs['simple']), ('gpt-transcribe', 'gpt-6-luna'))
            prefs.update(stt='whisper-1', simple='gpt-4o-mini')
            self.client.put('/api/admin/models', json=prefs).raise_for_status()
            self.assertEqual(self.providers.settings_for_voice(), prefs)

    def mock_network(self, handle):
        original = httpx.AsyncClient
        self.enterContext(patch('httpx.AsyncClient', side_effect=lambda **kw:
                               original(transport=httpx.MockTransport(handle), **kw)))

    def test_chat_routing_and_cache(self):
        from backend.agents.ollama_utils import invoke_llm, get_cost_summary
        from backend.turn_usage import turn
        class Answer(BaseModel):
            value: str

        seen = []
        def handle(req):
            body = json.loads(req.content)
            seen.append((req.url.host, body['model'], body['reasoning_effort']))
            self.assertEqual(req.headers['authorization'], 'Bearer fixture-only')
            return httpx.Response(200, json=dict(choices=[dict(message=dict(content='{"value":"ok"}'))],
                usage=dict(prompt_tokens=100, completion_tokens=20, prompt_tokens_details=dict(cached_tokens=50))))

        self.mock_network(handle)
        self.enterContext(patch.object(settings, 'groq_api_key', 'fixture-only'))
        prefs = self.providers.settings_for_voice()
        prefs['simple'] = 'openai/gpt-oss-20b'
        self.client.put('/api/admin/models', json=prefs).raise_for_status()
        with turn() as usage, patch('backend.agents.ollama_utils._invoke_ollama', side_effect=AssertionError):
            for name in ['intent', 'research', 'intent_complex', 'response']:
                self.assertEqual(asyncio.run(invoke_llm([HumanMessage(content='test')], schema=Answer,
                                                        agent_name=name)).value, 'ok')
        self.assertEqual(seen, [('api.groq.com', 'openai/gpt-oss-20b', 'low'),
                                ('api.openai.com', 'gpt-5.4-mini', 'none'),
                                ('api.openai.com', 'gpt-5.4-mini', 'low'),
                                ('api.openai.com', 'gpt-5.4-mini', 'low')])
        self.assertAlmostEqual(usage.usd, (50*(.17+.09+3*(.75+.075))+20*(.36+3*4.5))/1e6, places=10)
        self.assertEqual(get_cost_summary()['total_calls'], 4)
        with tenant.scope('b'*32):
            self.assertEqual(get_cost_summary()['total_calls'], 0)

    def test_compare_explicit_models_no_storage(self):
        from backend.turn_usage import write_terms
        write_terms(['Warszawa', '<bad>'])
        audio = b'RIFF0000WAVE' + b'private audio'
        data = base64.b64encode(audio).decode()
        for provider in ['groq', 'mistral', 'assemblyai']:
            self.enterContext(patch.object(settings, provider + '_api_key', 'fixture-only'))
        requests = []
        def handle(req):
            requests.append(req)
            if req.url.host == 'api.assemblyai.com':
                if req.url.path.endswith('upload'):
                    self.assertEqual(req.content, audio)
                    return httpx.Response(200, json={'upload_url': 'https://example.test/a'})
                if req.method == 'POST':
                    self.assertEqual(json.loads(req.content)['speech_models'], ['universal-2'])
                    return httpx.Response(200, json={'id':'test'})
                return httpx.Response(200, json={'status':'completed', 'text':'ok', 'audio_duration':3})
            self.assertIn(audio, req.content)
            self.assertIn(b'Warszawa', req.content)
            if req.url.host == 'api.openai.com':
                self.assertIn(b'languages[]', req.content)
                self.assertIn(b'keywords[]', req.content)
                self.assertNotIn(b'<bad>', req.content)
                return httpx.Response(200, json={'text':'ok','usage':{'type':'duration','seconds':3}})
            if req.url.host == 'api.mistral.ai':
                return httpx.Response(200, json={'text':'ok','segments':[{'end':3}]})
            return httpx.Response(200, json={'text':'ok', 'duration':3})
        self.mock_network(handle)
        path = '/api/admin/compare'
        names = ['gpt-transcribe', 'whisper-large-v3-turbo', 'voxtral-mini-transcribe-3-1', 'universal-2']
        for models in [[], names*2, ['unknown']]:
            self.assertEqual(self.client.post(path,json=dict(data=data, models=models)).status_code,422)
        self.assertFalse(requests)
        rows = self.client.post(path, json=dict(data=data, models=names)).json()['results']
        self.assertEqual([r['id'] for r in rows], names)
        self.assertTrue(any(r.method == 'DELETE' for r in requests))
        for row, amount in zip(rows, [.27*3, .04*10, .21*3, .15*3], strict=True):
            self.assertEqual(row['text'], 'ok', row)
            self.assertAlmostEqual(row['usd'], amount/3600, places=10)
        self.assertEqual(len(json.loads(settings.costs_file.read_text())),4)
        self.assertNotIn('private audio', settings.costs_file.read_text())

    def test_transcribe_turn(self):
        from backend.turn_usage import turn
        from backend.graph.state import NotebookState
        from backend.agents.transcription import transcribe_audio
        self.mock_network(lambda req: httpx.Response(200, json=dict(text='Notatnik, zapisz, próba', usage=dict(seconds=2))))
        with turn() as usage:
            result = asyncio.run(transcribe_audio(NotebookState(audio_data=b'ID3test')))
            self.assertEqual(result['transcription'], 'próba')
            self.assertAlmostEqual(usage.usd, .27*2/3600, places=10)

    def test_luna_cache_write(self):
        from backend.agents.ollama_utils import _record_cost
        from backend.turn_usage import turn
        with turn() as usage:
            _record_cost('test', {'prompt_tokens': 100, 'completion_tokens': 5,
                                  'prompt_tokens_details': {'cache_write_tokens': 50, 'cached_tokens': 30}}, 'gpt-6-luna')
            self.assertAlmostEqual(usage.usd, (20*.1+50*.125+30*.01+5*.5)/1e6, places=10)
