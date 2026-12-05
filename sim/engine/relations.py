"""Relations & reputation — Shared Foundation data model.

Storage only: who thinks what of whom, and every change with its reason.
Dynamics (what moves the numbers: exports, vetoes, violations, attacks) live
in Track B (B4); clash-phase triggers in Integration.

- **Opinion** is *directed*: `opinion(a, b)` is how nation a views nation b,
  in [-100, 100]. Directed because views are not symmetric (a small state
  can depend on and like a supplier that is indifferent to it), and B4's
  veto fallout needs "how much does X sympathise with Y".
- **Reputation** is public, per nation, per kind (e.g. "supplier_reliability"),
  in [0, 100]. Every nation observes the same value, so one action can shift
  many relationships at once.
- Every change is appended to `log` (tick, what, applied delta after clamping,
  new value, reason) —
  the raw material for B5's time-series dashboard.
"""
from typing import Dict, Iterable, List, Optional, Tuple

OPINION_MIN, OPINION_MAX = -100.0, 100.0
REPUTATION_MIN, REPUTATION_MAX = 0.0, 100.0

# Seed opinion between two nations from their coalitions at scenario load.
SEED_ALLIED = 50.0      # same coalition
SEED_HOSTILE = -60.0    # opposing coalitions
SEED_NEUTRAL = 0.0      # either side neutral

REPUTATION_KINDS: Dict[str, float] = {
    # kind -> default value
    "supplier_reliability": 50.0,  # vetoes, embargoes, support cut in a crisis lower it (B3/B4)
}

LOG_MAX = 5000  # cap on retained change records


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


class RelationsModel:
    def __init__(self) -> None:
        self._opinion: Dict[Tuple[str, str], float] = {}
        self._reputation: Dict[str, Dict[str, float]] = {}
        self._coalition_of: Dict[str, Optional[str]] = {}
        self.log: List[dict] = []

    # ── Setup ────────────────────────────────────────────────────────────────

    def seed(
        self,
        coalition_of: Dict[str, Optional[str]],
        overrides: Optional[Dict[str, Dict[str, float]]] = None,
        reputations: Optional[Dict[str, Dict[str, float]]] = None,
    ) -> None:
        """Reset and seed every pair from coalitions, then apply scenario overrides.

        `coalition_of`: nation id -> "blue" | "red" | None.
        `overrides`:   {"estonia": {"russia": -90}} — directed (estonia's view of russia).
        `reputations`: {"usa": {"supplier_reliability": 70}}.
        """
        self._opinion = {}
        self._reputation = {}
        self.log = []
        self._coalition_of = {k.lower(): v for k, v in coalition_of.items()}
        for (nation_id, rep) in (reputations or {}).items():
            for kind, value in rep.items():
                self._rep_dict(nation_id)[kind] = _clamp(float(value), REPUTATION_MIN, REPUTATION_MAX)
        for a, row in (overrides or {}).items():
            for b, value in row.items():
                if a.lower() != b.lower():
                    self._opinion[(a.lower(), b.lower())] = _clamp(float(value), OPINION_MIN, OPINION_MAX)

    def _seed_value(self, a: str, b: str) -> float:
        ca, cb = self._coalition_of.get(a), self._coalition_of.get(b)
        if ca is None or cb is None:
            return SEED_NEUTRAL
        return SEED_ALLIED if ca == cb else SEED_HOSTILE

    def register(self, nation_id: str, coalition: Optional[str]) -> None:
        """Make a nation known that appeared after seeding (e.g. added mid-scenario).
        Its opinions are seeded lazily from this coalition on first read."""
        self._coalition_of.setdefault(nation_id.lower(), coalition)

    # ── Opinion ──────────────────────────────────────────────────────────────

    def opinion(self, a: str, b: str) -> float:
        """How nation a views nation b. Self-opinion is always the max."""
        a, b = a.lower(), b.lower()
        if a == b:
            return OPINION_MAX
        key = (a, b)
        if key not in self._opinion:
            # Lazily materialise the seed so later coalition changes don't
            # retroactively rewrite how nations felt about each other.
            self._opinion[key] = self._seed_value(a, b)
        return self._opinion[key]

    def adjust_opinion(self, a: str, b: str, delta: float, reason: str, tick: int,
                       mutual: bool = False) -> float:
        """Change a's view of b by delta (clamped). mutual=True applies it both ways."""
        a, b = a.lower(), b.lower()
        if a == b:
            return OPINION_MAX
        old = self.opinion(a, b)
        new = _clamp(old + delta, OPINION_MIN, OPINION_MAX)
        self._opinion[(a, b)] = new
        self._record({"tick": tick, "kind": "opinion", "from": a, "to": b,
                      "delta": new - old, "value": new, "reason": reason})
        if mutual:
            self.adjust_opinion(b, a, delta, reason, tick, mutual=False)
        return new

    def set_opinion(self, a: str, b: str, value: float, reason: str, tick: int) -> float:
        current = self.opinion(a, b)
        return self.adjust_opinion(a, b, value - current, reason, tick)

    # ── Reputation ───────────────────────────────────────────────────────────

    def _rep_dict(self, nation_id: str) -> Dict[str, float]:
        return self._reputation.setdefault(nation_id.lower(), {})

    def reputation(self, nation_id: str, kind: str) -> float:
        if kind not in REPUTATION_KINDS:
            raise ValueError(f"unknown reputation kind {kind!r}")
        return self._rep_dict(nation_id).get(kind, REPUTATION_KINDS[kind])

    def adjust_reputation(self, nation_id: str, kind: str, delta: float, reason: str, tick: int) -> float:
        old = self.reputation(nation_id, kind)
        new = _clamp(old + delta, REPUTATION_MIN, REPUTATION_MAX)
        self._rep_dict(nation_id)[kind] = new
        self._record({"tick": tick, "kind": "reputation", "nation": nation_id.lower(),
                      "reputation": kind, "delta": new - old, "value": new, "reason": reason})
        return new

    # ── Export ───────────────────────────────────────────────────────────────

    def _record(self, entry: dict) -> None:
        self.log.append(entry)
        if len(self.log) > LOG_MAX:
            del self.log[: len(self.log) - LOG_MAX]

    def nations(self) -> List[str]:
        return sorted(self._coalition_of)

    def matrix(self, nation_ids: Optional[Iterable[str]] = None) -> Dict[str, Dict[str, float]]:
        """{a: {b: opinion(a, b)}} for every ordered pair of the given (default: all) nations."""
        ids = sorted(n.lower() for n in (nation_ids or self._coalition_of))
        return {a: {b: self.opinion(a, b) for b in ids if b != a} for a in ids}

    def reputations(self, nation_ids: Optional[Iterable[str]] = None) -> Dict[str, Dict[str, float]]:
        ids = sorted(n.lower() for n in (nation_ids or self._coalition_of))
        return {n: {k: self.reputation(n, k) for k in REPUTATION_KINDS} for n in ids}
