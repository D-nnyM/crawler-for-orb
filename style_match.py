"""Tag a page with the visual styles and moods its own words name (the vocabulary is styles.py).

Rules (see the design doc):
- a strong alias in the title, description or a heading scores 3; a weak alias scores 1 in each of them, so it needs two
  signals (for example the title and a heading); weak words joined by a hyphen ("pop-up", "K-pop") never count;
- in the body, a style counts when its strong aliases appear twice or more (score 2); a weak alias such as "folk" only
  counts in the body when a second, different alias of the same style is on the page;
- phrases listed in a style's not_when switch off its body-only matches;
- a hit needs a score of 2; a page keeps at most 3 styles and 2 moods, strongest first.
Japanese and Chinese aliases have no spaces around them, so those are matched as plain substrings.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

from styles import Style

MAX_STYLES, MAX_MOODS = 3, 2
_CJK = re.compile("[぀-ヿ㐀-鿿가-힯]")


@dataclass(frozen=True)
class PageText:
    title: str
    description: str
    headings: tuple[str, ...]
    body: str


@dataclass(frozen=True)
class StyleHit:
    name: str
    mood: bool
    score: int
    matched: tuple[str, ...]


class StyleMatcher:
    def __init__(self, styles: list[Style]):
        self.styles = list(styles)
        self._owners: dict[str, list[int]] = {}
        for i, s in enumerate(self.styles):
            for a in s.aliases:
                self._owners.setdefault(a, []).append(i)
        words = sorted((a for a in self._owners if not _CJK.search(a)), key=len, reverse=True)
        self._words = re.compile(r"(?<!\w)(?:" + "|".join(re.escape(a) for a in words) + r")(?!\w)", re.I) if words else None
        self._cjk = [a for a in self._owners if _CJK.search(a)]
        self._weak = {a for s in self.styles for a in s.weak}

    def _count(self, text: str) -> Counter:
        text = text.lower()
        found: Counter = Counter()
        if self._words:
            for m in self._words.finditer(text):
                alias = m.group(0).lower()
                if alias in self._weak and "-" in (text[max(0, m.start() - 1):m.start()] + text[m.end():m.end() + 1]):
                    continue  # "pop-up", "k-pop": not the style
                found[alias] += 1
        for a in self._cjk:
            n = text.count(a)
            if n:
                found[a] = n
        return found

    def match(self, page: PageText) -> list[StyleHit]:
        fields = [self._count(page.title), self._count(page.description), self._count(" \n ".join(page.headings))]
        body = self._count(page.body)
        body_lower = page.body.lower()
        hits: list[StyleHit] = []
        for s in self.styles:
            score, matched = 0, []
            for found in fields:
                present = [a for a in s.aliases if found.get(a)]
                if present:
                    score += 1 if all(a in s.weak for a in present) else 3
                    matched += present
            strong = sum(body.get(a, 0) for a in s.aliases if a not in s.weak)
            weak = sum(body.get(a, 0) for a in s.aliases if a in s.weak)
            distinct = {a for a in s.aliases if body.get(a)} | {a for f in fields for a in s.aliases if f.get(a)}
            blocked = any(p.lower() in body_lower for p in s.not_when)
            if not blocked and (strong >= 2 or (weak >= 1 and len(distinct) >= 2)):
                score += 2
                matched += [a for a in s.aliases if body.get(a)]
            if score >= 2:
                hits.append(StyleHit(s.name, s.mood, score, tuple(dict.fromkeys(matched))))
        hits.sort(key=lambda h: (-h.score, h.name))
        return [h for h in hits if not h.mood][:MAX_STYLES] + [h for h in hits if h.mood][:MAX_MOODS]
