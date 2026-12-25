"""Per-turn state shared with child tasks but never shared across users."""
import json
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path

from backend.config import settings


@dataclass
class Usage:
    terms: list[str]
    usd: float = 0.0


_current: ContextVar[Usage | None] = ContextVar('voice_turn', default=None)


def read_terms() -> list[str]:
    path = settings.user_dir / 'vocabulary.json'
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding='utf-8'))


def write_terms(terms: list[str]) -> list[str]:
    unique = {}
    for term in terms:
        clean = ' '.join(term.split())
        if clean:
            unique.setdefault(clean.casefold(), clean)
    settings.user_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp: Path = settings.user_dir / 'vocabulary.tmp'
    tmp.write_text(json.dumps(list(unique.values()), ensure_ascii=False), encoding='utf-8')
    tmp.replace(settings.user_dir / 'vocabulary.json')
    return list(unique.values())


@contextmanager
def turn(audio: bool = True):
    usage = Usage(read_terms() if audio else [])
    token = _current.set(usage)
    try:
        yield usage
    finally:
        _current.reset(token)


def vocabulary() -> list[str]:
    current = _current.get()
    return current.terms.copy() if current else []


def add_cost(usd: float) -> None:
    current = _current.get()
    if current is not None:
        current.usd += float(usd)
