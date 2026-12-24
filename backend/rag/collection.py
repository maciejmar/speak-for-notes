"""Nazwa prywatnego indeksu Qdrant. Nie używamy dawnej wspólnej kolekcji."""

from backend.config import settings
from backend.tenant import user_id


def collection_name() -> str:
    # scope() dopuszcza wyłącznie 32 małe znaki szesnastkowe.
    return f"{settings.qdrant_collection}_{user_id()}"
