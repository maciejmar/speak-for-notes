"""Local topic reports over the current account, without an LLM shortlist."""
import re
from collections import defaultdict
from datetime import date

from backend.mcp.tools.calendar_tool import _load_events
from backend.mcp.tools.notes_tool import _load_notes
from backend.rag.ranking import rank_notes, tokens

_REPORT = re.compile(
    r'^(?:notatniku?[, ]+)?(?:powiedz[, ]+)?(?:proszę )?'
    r'(?:przedstaw|podsumuj|zbierz|pokaż|wylicz|wymień|znajdź|wyszukaj) '
    r'(?:mi )?(?:(?:przekrojowo|wszystkie|moje|całe) )*notatki '
    r'(?:związane z|o|na temat|dotyczące|z) (.+)$', re.I)


def _count(n, one, few, many):
    form = one if n == 1 else few if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else many
    return f'{n} {form}'


def topic_overview(text: str) -> dict | None:
    match = _REPORT.match(' '.join(text.split()).rstrip('.?!'))
    if not match or not re.search(r'\b(przekrojowo|wszystkie|podsumuj|zbierz|wylicz|wymień|przedstaw)\b', text, re.I):
        return None
    query = match[1]
    terms = [query]
    if len(tokens(query)) == 1 and tokens(query)[0].startswith('matematyk'):
        terms += ['matematyk', 'algebr', 'geometr', 'trygonometr', 'arytmetyk', 'równani', 'ułamk']

    notes = _load_notes()
    events = [{'content': e['title'], **e} for e in _load_events()]
    def matches(store):
        limit = sum(map(len, store.values()))
        found = {}
        for term in terms:
            for row in rank_notes(store, term, {}, '', limit):
                found.setdefault(row['id'], row)
        return found.values()

    selected = matches(notes)
    calendar = matches({'calendar': events})
    groups = defaultdict(list)
    for event in calendar:
        groups[event['title']].append(event['date'] + (' ' + event['time'] if event.get('time') else ''))
    lines = []
    def schedule(title):
        slots = sorted(groups.pop(title, []))
        if not slots:
            return ''
        days = sorted({slot[:10] for slot in slots})
        prefix = ''
        try:
            if len(days) > 1 and (date.fromisoformat(days[-1]) - date.fromisoformat(days[0])).days == len(days)-1:
                prefix = _count(len(days), 'dzień', 'kolejne dni', 'kolejnych dni') + ': '
        except ValueError:
            pass
        return ' — ' + prefix + ', '.join(slots)

    for note in selected:
        title = note['content']
        lines.append((note.get('created_at', '')[:10] + ' ' + title).strip() + schedule(title))
    lines.extend(title + schedule(title) for title in list(groups))
    summary = (f'Temat: {query}. ' + _count(len(selected), 'notatka', 'notatki', 'notatek') + ', '
               + _count(len(calendar), 'wydarzenie', 'wydarzenia', 'wydarzeń') + '.')
    spoken = [line for line in lines if ' — ' in line] + [line for line in lines if ' — ' not in line]
    answer = summary + ' ' + '. '.join(spoken[:5])
    if len(lines) > 5:
        answer += '. Pełna lista jest na ekranie.'
    return dict(answer=answer, open_view='notes', search_query=query, search_results='\n'.join([summary, *lines]))
