"""The style vocabulary: a cleaned list of visual styles and moods that sites can be tagged with (see style_match.py).

The source is data/styles.csv (columns: style, aliases, not_when, family, note). Loading it
- strips "German:"-style language prefixes and bracketed notes from the aliases and lowercases them,
- gives each alias to one style only (the style it names, else ALIAS_OWNER, else nobody),
- merges Film Noir into Noir and renames one oddly named style,
- marks common single words as weak (they only count in titles, descriptions and headings).
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from pathlib import Path

DEFAULT_PATH = Path(__file__).parent / "data" / "styles.csv"

RENAMED = {"Arts-and-Crafts Medievalism": "Medievalism"}
MERGED = {"Film Noir": "Noir"}  # row name -> the style that takes over its aliases
ALIAS_OWNER = {
    "gótico": "Gothic",
    "modernismo": "Modernist",
    "moderne": "Modernist",
    "anti-fashion": "Normcore",
    "playful": "Playful",
    "wistful": "Nostalgic",
    "desert modern": "Desert Modern",
    "mid-century illustration": "Mid-century Illustration",
    "nordic design": "Scandinavian",
    "outsider illustration": "Outsider Illustration",
}
WEAK_WORDS = frozenset(
    "folk pop minimal vintage retro western industrial rustic playful moody earthy dreamy nostalgic whimsical "
    "doodle scribble handmade heritage woodland eclectic experimental documentary rural airy boho deco aero mcm pomo "
    "lolita noir camp memphis romantic punk handcrafted かわいい".split()
)
_PREFIX = re.compile(r"^(german|french|spanish|japanese|italian|portuguese|dutch|russian|chinese|korean)\s*:\s*", re.I)
_NOTE = re.compile(r"\([^)]*\)")


@dataclass(frozen=True)
class Style:
    name: str
    family: str
    mood: bool
    aliases: tuple[str, ...]
    weak: frozenset[str]
    not_when: tuple[str, ...]
    note: str


def _aliases(name: str, raw: str) -> list[str]:
    out = [name.lower()]
    for part in raw.split(";"):
        part = _PREFIX.sub("", _NOTE.sub("", part).strip()).strip().lower()
        if part and part not in out:
            out.append(part)
    return out


def _is_weak(alias: str) -> bool:
    return alias in WEAK_WORDS or (alias.isascii() and len(alias) <= 3)


def load_styles(path: Path = DEFAULT_PATH) -> list[Style]:
    with open(path, encoding="utf-8-sig", newline="") as handle:
        rows = [r for r in csv.DictReader(handle) if (r.get("style") or "").strip()]
    aliases: dict[str, list[str]] = {}
    for r in rows:
        name = RENAMED.get(r["style"].strip(), r["style"].strip())
        target = MERGED.get(name, name)
        aliases.setdefault(target, [])
        for a in _aliases(name, r["aliases"]):
            if a not in aliases[target]:
                aliases[target].append(a)
    claims: dict[str, list[str]] = {}
    for name, items in aliases.items():
        for a in items:
            claims.setdefault(a, []).append(name)
    names = set(aliases)
    keep: dict[str, list[str]] = {name: [] for name in aliases}
    for a, owners in claims.items():
        if len(owners) == 1:
            winner = owners[0]
        else:
            named = [o for o in owners if o.lower() == a]
            winner = named[0] if named else ALIAS_OWNER.get(a)
            if winner not in names or winner not in owners:
                continue
        keep[winner].append(a)
    styles = []
    for r in rows:
        original = r["style"].strip()
        name = RENAMED.get(original, original)
        if name in MERGED:
            continue
        mine = tuple(keep[name])
        not_when = tuple(x.strip() for x in (r.get("not_when") or "").split(";") if x.strip())
        styles.append(Style(
            name=name,
            family=(r.get("family") or "").strip(),
            mood="mood" in (r.get("family") or "").lower(),
            aliases=mine,
            weak=frozenset(a for a in mine if _is_weak(a)),
            not_when=not_when,
            note=(r.get("note") or "").strip(),
        ))
    return styles
