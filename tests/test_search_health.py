import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from qdrant_client import AsyncQdrantClient, models

from backend.mcp.tools import notes_tool
from backend.rag import index_queue, reindex, retriever
from backend.rag.collection import collection_name
from backend.tenant import scope
from backend.config import settings


class SearchHealthTest(unittest.IsolatedAsyncioTestCase):
    async def test_unscoped_health_cannot_probe_legacy(self):
        with patch.object(retriever, '_get_client') as get_client:
            with self.assertRaises(RuntimeError):
                await retriever.search_health()
            get_client.assert_not_called()
        with self.assertRaises(RuntimeError):
            await reindex.reindex_notes()

    async def test_real_collection_coverage_and_query(self):
        client = AsyncQdrantClient(':memory:')
        self.addAsyncCleanup(client.close)
        self.enterContext(scope('a' * 32))
        name = collection_name()
        await client.create_collection(name, vectors_config=models.VectorParams(
            size=settings.embedding_size, distance=models.Distance.COSINE))
        vector = [1.0] + [0.0] * (settings.embedding_size - 1)
        notes = {'task': [{'id': 'private-id'}]}
        with patch.object(retriever, '_get_client', return_value=client), \
             patch('backend.mcp.tools.notes_tool._load_notes', return_value=notes), \
             patch.object(retriever, 'embed_text', return_value=vector):
            self.assertTrue(hasattr(retriever, 'check_index'))
            self.assertEqual((await retriever.check_index())['coverage'], 'incomplete')
            await client.upsert(name, [models.PointStruct(id=1, vector=vector, payload={'note_id': 'private-id'})])
            self.assertEqual(await retriever.check_index(), {'qdrant': 'ok', 'coverage': 'complete'})
            report = {}
            await retriever.retrieve_relevant_notes('test', report=report)
            self.assertEqual(report, {'semantic': 'ok', 'candidates': True})
            await client.delete_collection(name)
            self.assertEqual((await retriever.check_index())['qdrant'], 'missing')

    async def test_isolated_note_lifecycle_and_health_cache(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(settings, 'data_dir', root))
        client = AsyncQdrantClient(':memory:')
        self.addAsyncCleanup(client.close)
        vector = [1.0] * settings.embedding_size
        legacy = settings.qdrant_collection
        await client.create_collection(legacy, vectors_config=models.VectorParams(
            size=settings.embedding_size, distance=models.Distance.COSINE))
        retriever._index_state.cache_clear()
        self.addCleanup(retriever._index_state.cache_clear)
        with patch.object(client, 'close'), \
             patch.object(retriever, '_get_client', return_value=client), \
             patch.object(notes_tool, '_qdrant', return_value=client), \
             patch.object(notes_tool, '_embed', return_value=vector) as embed, \
             patch.object(reindex, '_qdrant', return_value=client), \
             patch.object(reindex, '_embed', return_value=vector):
            with scope('a' * 32):
                first = collection_name()
                await notes_tool.save_note('task', 'first', '')
                embed.assert_not_awaited()
                note_id = notes_tool._load_notes()['task'][0]['id']
                self.assertEqual((await retriever.search_health())['qdrant'], 'missing')
                await index_queue.drain_once()
                self.assertEqual((await retriever.search_health())['coverage'], 'complete')
            with scope('b' * 32):
                second = collection_name()
                self.assertNotEqual(first, second)
                self.assertEqual((await retriever.search_health())['qdrant'], 'missing')
                self.assertEqual(await reindex.reindex_notes(), 0)
                notes_tool._persist_notes({'task': [{'id': note_id, 'content': 'second'}]})
                self.assertEqual(await reindex.reindex_notes(), 1)
                await notes_tool.update_note(note_id, 'edited')
                await notes_tool.move_note(note_id, 'general')
                point = (await client.scroll(second))[0][0]
                self.assertEqual(point.payload['content'], 'edited')
                self.assertEqual(point.payload['category'], 'general')
                await notes_tool.delete_note(note_id)
                self.assertEqual((await client.count(second)).count, 0)
                self.assertTrue((settings.user_dir / 'trash.json').exists())
            with scope('a' * 32):
                self.assertEqual((await retriever.search_health())['coverage'], 'complete')
                self.assertFalse((settings.user_dir / 'trash.json').exists())
                point = (await client.scroll(first))[0][0]
                self.assertEqual(point.payload['content'], 'first')
                self.assertEqual(point.payload['category'], 'task')
            self.assertEqual((await client.count(legacy)).count, 0)
            self.assertFalse((root / 'trash.json').exists())
