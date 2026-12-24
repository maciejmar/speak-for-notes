import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from qdrant_client import AsyncQdrantClient

from backend import tenant
from backend.config import settings
from backend.mcp.tools import notes_tool as notes
from backend.rag import index_queue
from backend.rag.collection import collection_name


class IndexQueueTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(settings, 'data_dir', root))
        self.client = AsyncQdrantClient(':memory:')
        self.addAsyncCleanup(self.client.close)
        self.enterContext(patch.object(self.client, 'close'))
        self.enterContext(patch.object(notes, '_qdrant', return_value=self.client))
        self.vector = [1.0] * settings.embedding_size
        self.embed = self.enterContext(patch.object(notes, '_embed', return_value=self.vector))

    async def save(self, text):
        await notes.save_note('task', text, 'raw', 'context')
        return notes._load_notes()['task'][-1]['id']

    async def points(self):
        return (await self.client.scroll(collection_name()))[0]

    async def test_restart_replays_only_failed_owner_with_identical_ids(self):
        async def fail_one(text):
            if tenant.user_id() == 'a' * 32:
                raise TimeoutError
            return self.vector

        with patch.object(notes.uuid, 'uuid4', return_value='12345678'):
            for owner in ('a', 'b'):
                with tenant.scope(owner * 32):
                    await self.save(owner)
        self.embed.side_effect = fail_one
        await index_queue.drain_once()
        with self.assertRaises(RuntimeError):
            tenant.user_id()
        self.embed.side_effect = None
        self.embed.reset_mock()
        await index_queue.drain_once()
        await index_queue.drain_once()
        self.embed.assert_awaited_once_with('a\ncontext')
        for owner in ('a', 'b'):
            with tenant.scope(owner * 32):
                point, = await self.points()
                self.assertEqual(point.payload['content'], owner)

    async def test_delete_while_embedding_cannot_resurrect(self):
        with tenant.scope('a' * 32):
            note_id = await self.save('test')

            async def concurrent_delete(text):
                await notes.delete_note(note_id)
                return self.vector

            self.embed.side_effect = concurrent_delete
            await asyncio.wait_for(index_queue.drain_once(), 2)
            self.assertFalse(await self.client.collection_exists(collection_name()))
            self.assertFalse(notes._load_notes()['task'])
            self.assertFalse(list(index_queue._pending()))

    async def test_move_during_embedding_uses_latest_category_without_reembedding(self):
        with tenant.scope('a' * 32):
            note_id = await self.save('test')

            async def concurrent_move(text):
                await notes.move_note(note_id, 'general')
                return self.vector

            self.embed.side_effect = concurrent_move
            await asyncio.wait_for(index_queue.drain_once(), 2)
            self.assertFalse(list(index_queue._pending()))
            point, = await self.points()
            self.assertEqual(point.payload['category'], 'general')
            self.embed.assert_awaited_once()

    async def test_worker_recovers_on_start_then_wakes_for_new_writes(self):
        async def wait_empty():
            async with asyncio.timeout(2):
                while list(index_queue._pending()):
                    await asyncio.sleep(.01)

        with tenant.scope('a' * 32):
            await self.save('first')
        task = asyncio.create_task(index_queue.worker())
        try:
            await wait_empty()
            with tenant.scope('a' * 32):
                await self.save('second')
                await wait_empty()
                self.assertEqual(len(await self.points()), 2)
        finally:
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
