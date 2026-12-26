"""Narzędzia MCP do zarządzania kalendarzem."""

import json
import uuid
from datetime import datetime, timedelta

from backend.config import settings


def _load_events() -> list:
    if not settings.calendar_file.exists():
        return []
    return json.loads(settings.calendar_file.read_text(encoding="utf-8"))


def _persist_events(events: list) -> None:
    settings.user_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    staging = settings.calendar_file.with_suffix('.tmp')
    staging.write_text(
        json.dumps(events, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    staging.replace(settings.calendar_file)


def add_calendar_event(
    title: str,
    date: str,
    time: str = "",
    description: str = "",
    location: str = "",
    daily_count: int = 1,
    is_task: bool = False,
) -> str:
    """
    Dodaj wydarzenie do kalendarza.

    Args:
        title: Tytuł wydarzenia.
        date: Data w formacie YYYY-MM-DD lub opis słowny (np. „jutro", „w piątek").
        time: Godzina w formacie HH:MM (opcjonalnie).
        description: Opis wydarzenia (opcjonalnie).
        location: Miejsce wydarzenia (opcjonalnie).
        daily_count: Liczba kolejnych dni w jednoznacznej serii (1–31).

    Returns:
        Potwierdzenie dodania z ID wydarzenia.
    """
    events = _load_events()

    if time:
        time = datetime.strptime(time.replace('.', ':'), '%H:%M').strftime('%H:%M')
    event = {
        "is_task": is_task,
        "id": str(uuid.uuid4())[:8],
        "created_at": datetime.now().isoformat(),
        "title": title,
        "date": date,
        "time": time,
        "description": description,
        "location": location,
    }

    if not 1 <= daily_count <= 31:
        raise ValueError('Nieprawidłowa długość serii')
    time_str = f" o {time}" if time else ""
    loc_str = f" w {location}" if location else ""
    if daily_count > 1:
        start = datetime.strptime(date, '%Y-%m-%d').date()
        dates = [(start + timedelta(days=i)).isoformat() for i in range(daily_count)]
        series_id = str(uuid.uuid4())
        events.extend({**event, 'date': day, 'id': uuid.uuid4().hex[:8], 'series_id': series_id}
                      for day in dates)
        _persist_events(events)
        return f'Zapisano „{title}” codziennie od {date} do {dates[-1]}{time_str}{loc_str}. Liczba terminów: {daily_count}.'
    events.append(event)
    _persist_events(events)
    kind = 'Zadanie' if is_task else 'Wydarzenie'
    return f"✅ {kind} '{title}' dodane na {date}{time_str}{loc_str} (ID: {event['id']})"


def get_calendar_events(date_from: str = "", date_to: str = "") -> str:
    """
    Pobierz wydarzenia z kalendarza, opcjonalnie filtruj według daty.

    Args:
        date_from: Data początkowa YYYY-MM-DD (opcjonalnie).
        date_to: Data końcowa YYYY-MM-DD (opcjonalnie).

    Returns:
        Lista wydarzeń w formacie JSON.
    """
    events = _load_events()

    if date_from or date_to:
        filtered = []
        for event in events:
            event_date = event.get("date", "")
            if date_from and event_date < date_from:
                continue
            if date_to and event_date > date_to:
                continue
            filtered.append(event)
        events = filtered

    # Sortuj wg daty
    events.sort(key=lambda e: (e.get("date", ""), e.get("time", "")))

    return json.dumps(events, ensure_ascii=False, indent=2)
