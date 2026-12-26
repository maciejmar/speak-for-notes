"""Read a complete day without relying on the model's truncated calendar."""
import re
from datetime import date, timedelta

from backend.mcp.tools.calendar_tool import _load_events
from backend.mcp.tools.notes_tool import _load_notes

_RELATIVE = {'wczoraj': -1, 'dziś': 0, 'dzisiaj': 0, 'jutro': 1, 'pojutrze': 2}
_DAYS = ['poniedziałek', 'wtorek', 'środę', 'czwartek', 'piątek', 'sobotę', 'niedzielę']


def day_plan(text: str, previous_filter: str = '') -> dict | None:
    words = re.findall(r'\w+', text.casefold())
    dates = [w for w in words if w in _RELATIVE or w in _DAYS]
    if len(dates) != 1:
        return None
    when = dates[0]
    phrase = ' '.join(w for w in words if w != when and w not in {
        'notatnik', 'notatniku', 'powiedz', 'proszę', 'mi', 'na', 'w', 'we', 'moje', 'mój', 'tylko', 'wszystkie'})
    phrase = re.sub(r'^(?:otwórz|pokaż|wyświetl|przeczytaj|przedstaw|jakie mam|przejdź do) ', '', phrase)
    phrase = phrase.removeprefix('kalendarz ').removeprefix('zakładce ')
    kinds = {'zadania': 'task', 'co mam do zrobienia': 'task', 'co mam zrobić': 'task',
             'wydarzenia': 'event', 'notatki': 'note', 'kalendarz': 'all', 'kalendarza': 'all',
             'co mam': 'all', 'co mam zaplanowane': 'all', 'co mnie czeka': 'all',
             'plan': 'all', 'plan dnia': 'all', 'jaki mam plan': 'all', 'jak wygląda dzień': 'all'}
    if phrase in ('a', '') and previous_filter in ('event', 'task', 'all', 'note'):
        kinds[phrase] = previous_filter
    if phrase not in kinds:
        return None
    kind = kinds[phrase]
    today = date.today()
    offset = _RELATIVE[when] if when in _RELATIVE else ((_DAYS.index(when) - today.weekday()) % 7 or 7)
    day = (today + timedelta(days=offset)).isoformat()
    entries = [(e.get('time') or '', e['title']) for e in _load_events() if e.get('date') == day
               and kind in ('all', 'task' if e.get('is_task') else 'event')]
    if kind in ('task', 'note', 'all'):
        for category, notes in _load_notes().items():
            if kind == 'task' and category != 'task':
                continue
            for note in notes:
                if note.get('created_at', '')[:10] == day:
                    prefix = 'Zadanie bez terminu' if category == 'task' else 'Notatka'
                    entries.append(('', prefix + ': ' + note['content']))
    entries.sort(key=lambda item: item[0] or '99')
    answer = f'{day}. ' + (f'Liczba wpisów: {len(entries)}. ' if entries else 'Brak wpisów w tym widoku.')
    answer += '. '.join(f'{time} {title}'.strip() for time, title in entries[:5])
    if len(entries) > 5:
        answer += '. Pozostałe wpisy pokazuję w kalendarzu.'
    return dict(answer=answer, open_view='calendar', view_filter=kind, view_date=day)
