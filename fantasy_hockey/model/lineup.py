"""Multi-position lineup assignment (methodology doc section 6).

The doc's greedy "most-constrained-first" heuristic fixed the main flaw of the
earlier single-position model. This module goes one step further while staying
just as simple: players are taken in descending value and each is admitted if
an augmenting path exists that seats him without unseating anyone already
admitted (a C/LW can slide from C to LW to open a C slot, and so on).

Seating sets of players in slots is a transversal matroid, so this greedy
procedure is *provably* the maximum-value lineup, not just a good heuristic,
and it never wrongly benches a dual-eligible player because his first-listed
position happened to be full.
"""
from __future__ import annotations

ACTIVE_EXCLUDE = {"BN", "IR", "IR+", "NA"}


def slot_accepts(slot: str, positions, is_goalie: bool) -> bool:
    if slot in positions:
        return True
    if is_goalie:
        return False
    if slot == "Util":
        return True
    if slot == "F":
        return any(p in ("C", "LW", "RW") for p in positions)
    if slot == "W":
        return any(p in ("LW", "RW") for p in positions)
    return False


def active_slots(roster_slots: dict) -> list[str]:
    out = []
    for s, n in roster_slots.items():
        if s not in ACTIVE_EXCLUDE:
            out += [s] * int(n)
    return out


def assign(cands: list[tuple], slots: list[str]) -> dict:
    """cands: [(id, positions, is_goalie, weight)]. Returns {id: slot} for starters.

    Highest weight first; ties go to the player with fewer eligible positions.
    """
    order = sorted(cands, key=lambda c: (-c[3], len(c[1])))
    elig = {}
    for cid, pos, g, _ in order:
        elig[cid] = [j for j, s in enumerate(slots) if slot_accepts(s, pos, g)]
    holder = [None] * len(slots)

    def try_seat(cid, seen):
        for j in elig[cid]:
            if j in seen:
                continue
            seen.add(j)
            if holder[j] is None or try_seat(holder[j], seen):
                holder[j] = cid
                return True
        return False

    for cid, pos, g, w in order:
        if w <= 0:  # starting him would hurt (e.g. a goalie who drags the ratios)
            continue
        try_seat(cid, set())
    return {cid: slots[j] for j, cid in enumerate(holder) if cid is not None}


def fits(players: list[tuple], roster_slots: dict) -> dict:
    """Which players have a real path onto the roster (active, bench, or none).

    players: [(id, positions, is_goalie, weight)] -> {id: 'active'|'bench'|'none'}
    """
    seated = assign(players, active_slots(roster_slots))
    out = {}
    bench_left = int(roster_slots.get("BN", 0))
    for cid, pos, g, w in sorted(players, key=lambda c: -c[3]):
        if cid in seated:
            out[cid] = "active"
        elif bench_left > 0:
            out[cid] = "bench"
            bench_left -= 1
        else:
            out[cid] = "none"
    return out
