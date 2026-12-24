"""Per-notebook write-ahead markers. Only notes.json determines desired state."""

import asyncio
import logging
import re
from pathlib import Path
from weakref import WeakValueDictionary

from backend import tenant
from backend.config import settings

log = logging.getLogger(__name__)
_locks = WeakValueDictionary()
_wakeup: asyncio.Event | None = None
_POLL_SECONDS = 30


def _marker(note_id: str) -> Path:
    if not re.fullmatch(r'[a-zA-Z0-9_-]+', note_id):
        raise ValueError('Invalid note ID')
    return settings.user_dir / 'index-pending' / note_id


def lock(note_id: str) -> asyncio.Lock:
    # The application runs on one event loop. Serialize only the same owner's note.
    return _locks.setdefault((tenant.user_id(), note_id), asyncio.Lock())


def enqueue(note_id: str) -> None:
    # No await between marking and atomically replacing notes.json. A crash
    # before replacement just reconciles the previous state on startup.
    marker = _marker(note_id)
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.touch()
    if _wakeup is not None:
        _wakeup.set()


def done(note_id: str) -> None:
    _marker(note_id).unlink(missing_ok=True)
    from backend.rag.retriever import _index_state
    from backend.rag.collection import collection_name
    _index_state(collection_name()).expires = 0


async def _reconcile(note_id: str) -> None:
    from backend.mcp.tools import notes_tool as notes

    marker = _marker(note_id)
    if not marker.is_file() or marker.is_symlink():
        return
    async with lock(note_id):
        if not marker.exists():
            return
        snapshot = notes._current_note(note_id)
    # Let an edit or deletion finish even while the provider is slow.
    vector = await notes._note_vector(snapshot) if snapshot else None
    async with lock(note_id):
        if not marker.exists():
            return
        current = notes._current_note(note_id)
        # Category and transcript changes don't affect the embedding.
        if current and (not snapshot or any(current.get(k) != snapshot.get(k)
                                            for k in ('content', 'enrichment'))):
            return
        await notes._write_index(note_id, current, vector)
        done(note_id)


def _pending():
    for owner in (settings.data_dir / 'users').glob('*'):
        if owner.is_symlink() or not re.fullmatch('[0-9a-f]{32}', owner.name):
            continue
        directory = owner / 'index-pending'
        if not directory.is_symlink():
            for marker in directory.glob('*'):
                yield owner.name, marker.name


async def drain_once(retries=None) -> None:
    """Replay outstanding IDs, backing off failures independently per tenant."""
    if retries is None:
        retries = {}
    clock = asyncio.get_running_loop().time
    pending = await asyncio.to_thread(lambda: list(_pending()))
    for key in retries.keys() - set(pending):
        del retries[key]
    for key in pending:
        due, delay = retries.get(key, (0, 2))
        if due > clock():
            continue
        uid, note_id = key
        try:
            with tenant.scope(uid):
                async with asyncio.timeout(30):
                    await _reconcile(note_id)
        except Exception as exc:
            log.warning('Index retry: %s', type(exc).__name__)
            retries[key] = (clock() + delay, min(delay * 2, 300))
        else:
            retries.pop(key, None)


async def worker() -> None:
    """Start once in lifespan. Cancellation leaves unacknowledged IDs on disk."""
    global _wakeup
    _wakeup = wakeup = asyncio.Event()
    retries = {}
    try:
        while True:
            wakeup.clear()
            try:
                await drain_once(retries)
            except Exception as exc:
                log.warning('Index scan: %s', type(exc).__name__)
            delay = _POLL_SECONDS
            if retries:
                deadline = min(due for due, _ in retries.values())
                delay = min(delay, max(0.1, deadline - asyncio.get_running_loop().time()))
            try:
                await asyncio.wait_for(wakeup.wait(), delay)
            except TimeoutError:
                pass
    finally:
        _wakeup = None
