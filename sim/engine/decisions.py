"""Delegation levels in the clash phase — the human decides as much or as little
as they want (roadmap Integration: "Delegation levels in the clash phase too").

AI code asks `engine.decisions.gate(...)` before acting on a gated decision.
Per side and per category a level applies:

  ask        the decision is queued for the player (sim auto-pauses if enabled)
  ask_major  queued only if the proposal is "major", otherwise like inform
  inform     the AI's recommendation is applied and the player is notified
  auto       the AI's recommendation is applied silently

Only sides marked human are ever asked: AI sides (the default for every side)
are always "auto", so existing behaviour is unchanged unless a scenario or the
player opts in (`"human_sides": ["blue"]`, optional `"delegation"` levels).

A pending decision that isn't answered within `timeout_min` sim-minutes while
the sim runs falls back to the recommendation. Decisions are cached per key
(e.g. side + target objective) for a TTL so the same question isn't asked
every tick; after the TTL the AI may raise it again if the situation persists.

Categories (gated today unless noted):
  indicator_response  react to a HIGH+ threat assessment (reinforce / monitor / ignore)
  invasion            launch a cross-water lift toward an objective (approve / hold)
  objective_change    commander adding/dropping/retasking goals   (reserved)
  posture             readiness / dispersal / EMCON / ROE changes  (reserved, needs A2 posture)
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field, asdict
from typing import Callable, Dict, List, Optional, Tuple

LEVELS = ("ask", "ask_major", "inform", "auto")
CATEGORIES = {
    "indicator_response": "React to intelligence warnings",
    "invasion": "Launch cross-water operations",
    "objective_change": "Change operational objectives (reserved)",
    "posture": "Posture changes (reserved)",
}
# Defaults for a human side: the escalatory and the threat-driven decisions are asked.
HUMAN_DEFAULTS = {"indicator_response": "ask", "invasion": "ask",
                  "objective_change": "inform", "posture": "ask"}
DEFAULT_TIMEOUT_MIN = 30.0
TTL_H = {"indicator_response": 6.0, "invasion": 24.0}


@dataclass
class Option:
    id: str
    label: str
    effect: str = ""


@dataclass
class Decision:
    id: str
    side: str
    category: str
    key: str
    title: str
    detail: str
    options: List[Option]
    recommended: str
    major: bool
    created_tick: int
    timeout_min: float = DEFAULT_TIMEOUT_MIN


class DecisionManager:
    def __init__(self) -> None:
        self.human: Dict[str, bool] = {"blue": False, "red": False}
        self.levels: Dict[str, Dict[str, str]] = {"blue": dict(HUMAN_DEFAULTS), "red": dict(HUMAN_DEFAULTS)}
        self.auto_pause: Dict[str, bool] = {"blue": True, "red": True}
        self.pending: Dict[str, Decision] = {}
        self.decided: Dict[Tuple[str, str, str], Tuple[str, int]] = {}  # (side, category, key) -> (option, tick)
        self.history: List[dict] = []
        self._ids = itertools.count(1)
        # True while the sim is paused because a human decision is waiting;
        # the UI resumes once the queue is empty. Cleared by /sim/start.
        self.paused_for_decision: bool = False

    def load(self, data: dict) -> None:
        self.__init__()
        for side in data.get("human_sides", []) or []:
            if side in self.human:
                self.human[side] = True
        for side, levels in (data.get("delegation") or {}).items():
            if side in self.levels:
                for cat, lvl in levels.items():
                    if cat in CATEGORIES and lvl in LEVELS:
                        self.levels[side][cat] = lvl

    def level(self, side: str, category: str) -> str:
        if not self.human.get(side):
            return "auto"
        return self.levels[side].get(category, "auto")

    # ── Gate ─────────────────────────────────────────────────────────────────

    def gate(self, engine, side: str, category: str, key: str,
             make: Callable[[], dict]) -> Optional[str]:
        """Return the chosen option id, or None while the player hasn't decided.

        `make()` builds the proposal lazily: {title, detail, options:[(id, label, effect)],
        recommended, major}. It's only called when a new decision is needed."""
        ck = (side, category, key)
        tick, tick_s = engine.tick_count, engine.tick_duration
        if ck in self.decided:
            opt, at = self.decided[ck]
            if (tick - at) * tick_s / 3600.0 < TTL_H.get(category, 6.0):
                return opt
            del self.decided[ck]
        for d in self.pending.values():
            if (d.side, d.category, d.key) == ck:
                return None
        p = make()
        lvl = self.level(side, category)
        if lvl == "ask_major" and not p.get("major", False):
            lvl = "inform"
        if lvl in ("auto", "inform"):
            self._record(engine, side, category, key, p["recommended"], p["title"], lvl)
            return p["recommended"]
        d = Decision(id=f"d{next(self._ids)}", side=side, category=category, key=key,
                     title=p["title"], detail=p.get("detail", ""),
                     options=[Option(*o) for o in p["options"]], recommended=p["recommended"],
                     major=p.get("major", False), created_tick=tick)
        self.pending[d.id] = d
        engine._pending_events.append({
            "type": "decision_required", "side": side, "decision_id": d.id, "category": category,
            "title": d.title, "tick": tick,
        })
        if self.auto_pause.get(side, True) and engine.running:
            engine.running = False
            self.paused_for_decision = True
        return None

    def _record(self, engine, side, category, key, option, title, how) -> None:
        self.decided[(side, category, key)] = (option, engine.tick_count)
        entry = {"tick": engine.tick_count, "side": side, "category": category, "key": key,
                 "option": option, "title": title, "by": how}
        self.history.append(entry)
        if how != "auto":
            engine._pending_events.append({
                "type": "decision_made", "side": side, "category": category, "title": title,
                "option": option, "by": how, "tick": engine.tick_count,
            })

    # ── Player input / timeouts ──────────────────────────────────────────────

    def resolve(self, engine, decision_id: str, option: str) -> dict:
        d = self.pending.get(decision_id)
        if d is None:
            raise KeyError(decision_id)
        if option not in {o.id for o in d.options}:
            raise ValueError(f"invalid option {option!r}")
        del self.pending[decision_id]
        self._record(engine, d.side, d.category, d.key, option, d.title, "player")
        return {"decision_id": decision_id, "option": option}

    def tick(self, engine) -> None:
        """Apply the recommendation to pending decisions that timed out (only
        advances while the sim runs — a paused sim waits for the player)."""
        for d in list(self.pending.values()):
            if (engine.tick_count - d.created_tick) * engine.tick_duration / 60.0 >= d.timeout_min:
                del self.pending[d.id]
                self._record(engine, d.side, d.category, d.key, d.recommended, d.title, "timeout")

    def configure(self, side: str, human: Optional[bool] = None, levels: Optional[dict] = None,
                  auto_pause: Optional[bool] = None) -> None:
        if human is not None:
            self.human[side] = human
        if auto_pause is not None:
            self.auto_pause[side] = auto_pause
        for cat, lvl in (levels or {}).items():
            if cat in CATEGORIES and lvl in LEVELS:
                self.levels[side][cat] = lvl

    def to_state(self) -> dict:
        return {
            "pending": [asdict(d) for d in self.pending.values()],
            "policy": {side: {"human": self.human[side], "auto_pause": self.auto_pause[side],
                              "levels": dict(self.levels[side])} for side in ("blue", "red")},
            "categories": CATEGORIES,
            "levels": list(LEVELS),
            "history": self.history[-20:],
            "paused_for_decision": self.paused_for_decision,
        }
