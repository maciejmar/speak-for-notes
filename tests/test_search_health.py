import unittest
from unittest.mock import patch

from qdrant_client import AsyncQdrantClient, models

from backend.rag import retriever
from backend.config import settings


class SearchHealthTest(unittest.IsolatedAsyncioTestCase):
    async def test_real_collection_coverage_and_query(self):
        client = AsyncQdrantClient(':memory:')
        self.addAsyncCleanup(client.close)
        name = settings.qdrant_collection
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
