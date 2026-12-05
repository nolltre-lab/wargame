"""Nation registry — Shared Foundation for both roadmap tracks.

A nation is the strategic actor (Track B); a coalition ("blue"/"red") is just
the set of nations currently fighting together. Clash-phase code keeps keying
on `unit.side` for speed, but that side is *derived* from the unit's nation's
coalition, and `NationRegistry.set_coalition()` is the one place a nation
changes sides (future diplomacy, B4).

Only two coalitions exist for now (the clash sim is two-sided). A nation with
coalition None is neutral: it can own territory/objectives but not units.
"""
from typing import Dict, Iterable, Optional

from pydantic import BaseModel

COALITIONS = ("blue", "red")


class Nation(BaseModel):
    id: str                          # lowercase, matches terrain country names / Objective.country
    name: str
    coalition: Optional[str] = None  # "blue" | "red" | None (neutral)


class NationRegistry:
    def __init__(self) -> None:
        self.nations: Dict[str, Nation] = {}

    @staticmethod
    def _key(nation_id: str) -> str:
        return nation_id.strip().lower()

    def build(self, coalitions: Dict[str, Iterable[str]], known_countries: Iterable[str]) -> None:
        """Register every known country (neutral) then apply the scenario's coalitions map."""
        self.nations = {}
        for c in known_countries:
            self.ensure(c)
        for side, members in coalitions.items():
            if side not in COALITIONS:
                continue
            for c in members:
                self.ensure(c).coalition = side

    def ensure(self, nation_id: str) -> Nation:
        key = self._key(nation_id)
        if key not in self.nations:
            self.nations[key] = Nation(id=key, name=key.replace("_", " ").title())
        return self.nations[key]

    def get(self, nation_id: Optional[str]) -> Optional[Nation]:
        if not nation_id:
            return None
        return self.nations.get(self._key(nation_id))

    def coalition_of(self, nation_id: Optional[str]) -> Optional[str]:
        n = self.get(nation_id)
        return n.coalition if n else None

    def members(self, coalition: str) -> list:
        return [n.id for n in self.nations.values() if n.coalition == coalition]

    def neutral(self) -> set:
        return {n.id for n in self.nations.values() if n.coalition is None}

    def to_state(self) -> Dict[str, dict]:
        return {k: n.model_dump() for k, n in self.nations.items()}
