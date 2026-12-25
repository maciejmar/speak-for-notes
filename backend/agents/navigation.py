"""Exact UI commands only: leave searches, dates and dictation to their own handlers."""
import re
import unicodedata


_NAMES = {
    'calendar': 'Kalendarz', 'notes': 'Notatki', 'costs': 'Koszty', 'admin': 'Admin',
    'all': 'Wszystko', 'event': 'Wydarzenia', 'note': 'Notatki', 'task': 'Zadania',
    'thought': 'Myśli', 'general': 'Ogólne', 'address': 'Adresy',
}
_TARGETS = {
    'calendar': 'kalendarz kalendarza kalendarzu', 'notes': 'notatki notatek notatkach notatnik',
    'costs': 'koszt koszty kosztow kosztach', 'admin': 'admin administrator administratora uzytkownicy uzytkownikow',
    'event': 'wydarzenia wydarzen wydarzeniach', 'task': 'zadania zadan zadaniach',
    'address': 'adresy adresow kontakty kontaktow', 'thought': 'mysli myslach',
    'general': 'ogolne ogolnych', 'all': 'wszystko wszystkie wszystkich',
}
_KEYS = {word: key for key, words in _TARGETS.items() for word in words.split()}
_VERBS = {'pokaz', 'otworz', 'otworzy', 'przejdz', 'przelacz', 'idz', 'wybierz', 'wyswietl', 'ustaw'}
_FILLER = set('mi moje moich do z na w i tylko prosze zakladce zakladke zakladki zakladka karcie karte sekcji sekcje panel panelu widok widoku kategorie kategorii kategoria filtr filtra'.split())
_OPTIONS = {
    'wyczysc wyszukiwanie': ('clear', 'Czyszczę wyszukiwanie.'),
    'wyczysc filtry': ('clear_filters', 'Czyszczę filtry.'),
    'wlacz lektora': ('speech_on', 'Włączam lektora.'),
    'wylacz lektora': ('speech_off', 'Wyłączam lektora.'),
    'wlacz tryb ciemny': ('dark', 'Włączam tryb ciemny.'),
    'wlacz tryb jasny': ('light', 'Włączam tryb jasny.'),
    'wylacz tryb ciemny': ('light', 'Włączam tryb jasny.'),
    'nie wygaszaj ekranu': ('awake', 'Proszę o utrzymanie aktywnego ekranu.'),
    'zezwol na wygaszenie ekranu': ('sleep', 'Ekran może się wygasić.'),
    'wylacz mikrofon': ('mic_off', 'Wyłączam mikrofon.'),
}


def navigation(text: str) -> tuple[str, dict] | None:
    plain = unicodedata.normalize('NFKD', text.lower().replace('ł', 'l')).encode('ascii', 'ignore').decode()
    words = re.findall(r'[a-z0-9]+', plain)
    for prefix in ({'notatnik', 'notatniku'}, {'powiedz'}, {'prosze'}):
        if words and words[0] in prefix:
            words.pop(0)
    command = ' '.join(words)
    if command in _OPTIONS:
        action, answer = _OPTIONS[command]
        return answer, {'ui_action': action}
    pause = re.fullmatch(r'ustaw (?:czas )?(?:cisze|ciszy|pauze) (?:na )?(0 7|1 2|2|dwie)(?: s| sekundy| sekund)?', command)
    if pause:
        ms = {'0 7': 700, '1 2': 1200, '2': 2000, 'dwie': 2000}[pause[1]]
        return f'Ustawiam czas ciszy na {ms} milisekund.', {'ui_action': f'pause_{ms}'}
    if not words or words[0] not in _VERBS | {'odswiez'}:
        return None
    if re.fullmatch(r'(?:do |na )?(?:nastepna|nastepnej|kolejna|kolejnej) (?:zakladke|zakladki|karte|karty)', ' '.join(words[1:])):
        return 'Otwieram następną zakładkę.', {'ui_action': 'next_tab'}
    if re.fullmatch(r'(?:do |na )?(?:poprzednia|poprzedniej) (?:zakladke|zakladki|karte|karty)', ' '.join(words[1:])):
        return 'Otwieram poprzednią zakładkę.', {'ui_action': 'prev_tab'}
    if words[1:] in (['filtr', 'na', 'notatki'], ['tylko', 'notatki']):
        return 'Kalendarz — Notatki.', {'ui_action': 'calendar_notes'}
    refresh = words[0] == 'odswiez'
    targets = [_KEYS.get(w, '') for w in words[1:] if w not in _FILLER and w not in _VERBS]
    if refresh and not targets:
        return 'Odświeżam widok.', {'ui_action': 'refresh'}
    if not targets or '' in targets:
        return None
    # An explicit calendar wins over its sub-tab labelled “Notatki”.
    if 'calendar' in targets:
        view = 'calendar'
        targets.remove(view)
        targets = ['note' if t == 'notes' else t for t in targets]
        allowed = {'note', 'event', 'task', 'all'}
    elif targets in (['costs'], ['admin']):
        view = targets.pop()
        allowed = set()
    else:
        view = 'notes'
        if 'notes' in targets:
            targets.remove('notes')
        elif targets == ['event']:
            view = 'calendar'
        elif targets == ['all']:
            return 'Pokazuję wszystko.', {'ui_action': 'clear_filters'}
        allowed = {'address', 'thought', 'task', 'event', 'general', 'all'}
    if 'all' in targets and len(targets) > 1:
        targets.remove('all')
    if len(targets) > 1 or not set(targets) <= allowed:
        return None
    fields = {'open_view': view}
    if refresh:
        fields['ui_action'] = 'refresh'
    label = _NAMES[view]
    if targets:
        fields['view_filter'] = targets[0]
        label += ' — ' + _NAMES[targets[0]]
    return ('Odświeżam ' if refresh else 'Otwieram ') + label + '.', fields
