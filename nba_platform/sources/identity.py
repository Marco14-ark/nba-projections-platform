"""Provider player name -> NBA player id, without guessing (V23; same rules as the V21 results identification).

Order: exact/nickname match on the game roster (match_player), then the league directory (unique only), then the
same person written in another order (compound given name or family name first), exact keys, unique only.
Anything ambiguous or unknown returns None: an unidentified player is never assigned."""
from __future__ import annotations

from ..core.names import name_key, name_key_from_full
from ..odds.match import match_player


def identify(name: str, roster: dict[str, str], directory: dict[str, list[str]]) -> str | None:
    if not name:
        return None
    k = name_key_from_full(name)
    pid = match_player(k, roster)[0] if k else None
    if pid is None and k:
        cand = directory.get(k) or []
        pid = cand[0] if len(cand) == 1 else None
    if pid is None:
        parts = name.split()
        alts = ({name_key(" ".join(parts[:-1]), parts[-1]), name_key(parts[-1], " ".join(parts[:-1]))} - {k}) if len(parts) > 1 else set()
        hits = {roster[a] for a in alts if a in roster} or {x for a in alts for x in (directory.get(a) or [])}
        pid = hits.pop() if len(hits) == 1 else None
    return pid
