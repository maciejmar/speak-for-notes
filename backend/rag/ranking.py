"""Ranking aktualnych notatek: tekst i opcjonalne podobieństwo wektorowe."""

import re
import unicodedata
from difflib import SequenceMatcher
from functools import lru_cache


_IGNORE = set((
    "a i z w u o ze do na od po mi sie jest co to czy jak dla mam prosze pokaz wyszukaj znajdz "
    "szukaj notatki notatka notatke notatkach dotyczace temat moje moja moich gdzie ktore "
    "zapisana zapisane zapisany zapisalem zapisalam kiedy powiedz przypomnij tresci zwiazane "
    "szukam informacji informacje tym tam byl byla bylo byly ktora ktory ten ta tej moje "
    "notatek notatce wpis wpisu wpisy dotyczacy dotyczaca chodzi cos jakies prosilbym"
).split())

_ALIASES = {
    word: group[0]
    for group in (
        ('samochod', 'samochodzie', 'auto', 'auta', 'autem', 'aucie', 'aut'),
        ('dentyst', 'stomatolog', 'stomatologiczny'),
        ('telefon', 'tel', 'komorka'),
        ('lekarz', 'doktor'),
    )
    for word in group
}


def tokens(value: str) -> list[str]:
    folded = unicodedata.normalize("NFKD", (value or "").casefold().replace("ł", "l"))
    return re.findall(r"[a-z0-9]+", "".join(c for c in folded if not unicodedata.combining(c)))


@lru_cache(maxsize=8192)
def _stem(word: str) -> str:
    # Np. „dentyście” / „dentysta”, „wizycie” / „wizyta”.
    if len(word) >= 7 and word.endswith("cie"):
        return word[:-3] + "t"
    return re.sub(r"(?<=.{4})(?:ami|ach|owi|iego|ego|ow|em|ie|om|ym|ej|y|a|u|i|e)$", "", word)


@lru_cache(maxsize=8192)
def _concept(word: str) -> str:
    root = _stem(word)
    return _ALIASES.get(word, _ALIASES.get(root, root))


def _match(term: str, word: str) -> float:
    if term == word:
        return 1.0
    if not term.isalpha() or not word.isalpha():
        return .8 if len(term) >= 3 and term in word and not word.isdigit() else 0.0
    if len(term) >= 3 and word.startswith(term):
        return .85
    if min(len(term), len(word)) >= 4 and _stem(term) == _stem(word):
        return .88
    if _concept(term) == _concept(word):
        return .78
    if len(term) >= 5 and term in word:
        return .72
    if min(len(term), len(word)) >= 5 and abs(len(term) - len(word)) <= 1:
        if term[:2] == word[:2] and SequenceMatcher(None, term, word, autojunk=False).ratio() >= .8:
            return .68
    return 0.0


def rank_notes(notes: dict, query: str, scores: dict[str, float], category: str, limit: int) -> list[dict]:
    words = tokens(query)
    terms = list(dict.fromkeys(t for t in words if t not in _IGNORE)) or words
    if not terms or limit < 1:
        return []
    phrase_text = " " + " ".join(terms) + " "
    ranked = []
    for cat, items in notes.items():
        if category and cat != category:
            continue
        for note in items:
            content = tokens(note.get("content", ""))
            fields = [(set(content), 1.0), (set(tokens(note.get("raw_transcription", ""))), .86),
                      (set(tokens(note.get("enrichment", ""))), .55)]
            hits = []
            for term in terms:
                best = 0.0
                for field, weight in fields:
                    if best >= weight:
                        break
                    if term in field:
                        best = weight
                    else:
                        best = max(best, weight * max((_match(term, w) for w in field), default=0))
                hits.append(best)
            coverage = sum(h > 0 for h in hits) / len(hits)
            lexical = sum(hits) / len(hits)
            semantic = scores.get(note.get("id"), 0.0)
            # Dłuższy opis może zawierać wiele słów spoza treści notatki.
            strong = sum(hit >= .65 for hit in hits)
            if coverage < .5 and strong < 2 and semantic < .32:
                continue
            phrase = phrase_text in f" {' '.join(content)} "
            score = 2 * lexical + coverage + phrase + semantic
            ranked.append((score, note.get("created_at", ""), {**note, "category": cat}))
    ranked.sort(key=lambda hit: hit[:2], reverse=True)
    return [note for _, _, note in ranked[:limit]]
