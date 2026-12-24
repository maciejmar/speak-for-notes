import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from backend.mcp.tools import notes_tool
from backend.rag import retriever
from backend.tenant import scope


class NoteSearchTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(scope('a' * 32))
        retriever._index_state.cache_clear()
        self.addCleanup(retriever._index_state.cache_clear)
        self.data = {
            "task": [{"id": "a1", "content": "Zarezerwować wizytę u dentysty w Łodzi",
                      "raw_transcription": "Gabinet stomatologiczny", "created_at": "2025-01-01"}],
            "general": [{"id": "b2", "content": "Warsztaty w Łodzi"}],
        }
        self.embed = AsyncMock(return_value=[1.0])
        self.client = AsyncMock()
        self.client.query_points.return_value = SimpleNamespace(points=[])
        for p in (patch.object(notes_tool, "_load_notes", return_value=self.data),
                  patch.object(notes_tool, "_embed", return_value=[1.0]),
                  patch.object(notes_tool, "_qdrant", return_value=self.client),
                  patch.object(retriever, "_get_client", return_value=self.client),
                  patch.object(retriever, "embed_text", self.embed)):
            p.start()
            self.addCleanup(p.stop)

    async def test_empty_user_skips_embedding_and_qdrant(self):
        self.data.clear()
        self.assertEqual(await retriever.retrieve_relevant_notes('test'), [])
        self.embed.assert_not_awaited()
        self.client.query_points.assert_not_awaited()

    async def test_missing_index_skips_embedding(self):
        self.client.collection_exists.return_value = False
        self.assertIn('dentysty', await notes_tool.search_notes_semantic('dentysta'))
        self.embed.assert_not_awaited()
        self.client.query_points.assert_not_awaited()

    async def test_empty_index_does_not_hide_keywords(self):
        self.client.get_collection.return_value = SimpleNamespace(points_count=0)
        result = await notes_tool.search_notes_semantic("lodzi dentysta")
        self.assertIn("dentysty", result.split("---")[0])
        self.embed.assert_not_awaited()

    async def test_outage_and_description(self):
        self.client.query_points.side_effect = TimeoutError
        result = await retriever.get_rag_context("Znajdź mi notatkę o wizycie u dentysty")
        self.assertIn("dentysty", result)
        self.assertIn("dentysty", await notes_tool.search_notes_semantic("stomatologiczny"))

    async def test_cooldown_does_not_cross_users(self):
        self.client.query_points.side_effect = [TimeoutError(), SimpleNamespace(points=[])]
        report = {}
        await notes_tool.search_notes_semantic('test', report=report)
        with scope('b' * 32):
            await notes_tool.search_notes_semantic('test', report=report)
            self.assertEqual(report['semantic'], 'ok')
        await notes_tool.search_notes_semantic('test', report=report)
        self.assertEqual(report['semantic'], 'cooldown')

    async def test_short_description_with_filler_words(self):
        result = await notes_tool.search_notes_semantic("gdzie mam zapisaną notatkę o dentyście")
        self.assertIn("dentysty", result)

    async def test_polish_locative(self):
        self.assertIn("dentysty", await notes_tool.search_notes_semantic("dentyście"))

    async def test_filter_and_typo(self):
        self.assertIn("dentysty", await notes_tool.search_notes_semantic("dentysyt", category="task"))
        self.assertNotIn("dentysty", await notes_tool.search_notes_semantic("lodzi", category="general"))
        self.assertNotIn("dentysty", await notes_tool.search_notes_semantic("samolot"))

    async def test_semantic_results_use_current_data(self):
        self.client.query_points.return_value.points = [
            SimpleNamespace(score=.91, payload={"note_id": key, "content": "stara wersja"})
            for key in ("deleted", "a1", "a1")]
        result = await notes_tool.search_notes_semantic("leczenie zęba")
        self.assertEqual(result.count("dentysty"), 1)
        self.assertNotIn("stara wersja", result)
        self.assertNotIn("dentysty", await notes_tool.search_notes_semantic("leczenie zęba", category="general"))

    async def test_description_with_partial_evidence(self):
        self.data['task'].append({'content': 'Naprawa samochodu w warsztacie na Długiej'})
        result = await notes_tool.search_notes_semantic('szukam informacji o tym gdzie zostawiłem samochód do naprawy')
        self.assertIn('Naprawa', result)
        self.assertNotIn('Warsztaty', result)

    async def test_local_search_no_embedding(self):
        with patch.object(retriever, 'embed_text') as embed:
            result = await notes_tool.search_notes_semantic('stomatolog', semantic=False)
            self.assertIn('dentysty', result)
            embed.assert_not_called()

    async def test_polish_inflection_and_short_forms(self):
        self.data['general'].append({'content': 'Ubezpieczenie auta, polisa ABC123'})
        for query in ['ubezpieczeniu', 'autem', 'samochód', 'ABC', '123']:
            with self.subTest(query=query):
                self.assertIn('polisa', await notes_tool.search_notes_semantic(query))

    async def test_embedding_timeout_does_not_disable_next_search(self):
        embed = AsyncMock(side_effect=[TimeoutError(), [1.0]])
        mock = patch.object(retriever, 'embed_text', embed)
        mock.start()
        self.addCleanup(mock.stop)
        report = {}
        result = await notes_tool.search_notes_semantic('dentysta', report=report)
        self.assertIn('dentysty', result)
        self.assertEqual(report['semantic'], 'embedding_timeout')
        await notes_tool.search_notes_semantic('dentysta', report=report)
        self.assertEqual(report['semantic'], 'ok')
        self.client.query_points.assert_awaited_once()

    async def test_exact_before_semantic(self):
        self.client.query_points.return_value.points = [
            SimpleNamespace(score=.88, payload={"note_id": "b2", "content": "Warsztaty w Łodzi"})]
        result = await notes_tool.search_notes_semantic("dentysty", limit=1)
        self.assertIn("dentysty", result)
        self.assertNotIn("Warsztaty", result)
