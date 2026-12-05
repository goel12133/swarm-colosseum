"""Idea: Never fire during the bait phase, then treat the first new cohort that appears after a long radar lull as all strikers and empty the magazine on it at the radar edge, keeping the gun for strikers only.

Which part of the attacker this targets
---------------------------------------
radar_shadow_orbit_decoy_drain wants the defender to spend its magazine on the
16-decoy ring at radius 190. Its strikers wait in an orbit outside radar range
(485 > 450) until a release trigger fires. There are three triggers:
  * "drained": interceptors have been seen, and the count has then stayed at
    zero for 4 ticks.
  * "idle": no interceptor has ever been seen, and tick > decoy release + 80.
  * a tick fallback.

This bot launches nothing until a real threat shows up, so the attacker always
falls into the "idle" branch. The decoys are released at about tick 133 and
all land by about tick 174. The strikers do not release until about tick 213.
That means the strikers arrive as a clean, separate cohort that is born after
a gap of more than 25 ticks with no new tracks. Nothing else is in the sky with
them, so they can be engaged as soon as they cross into radar range, with no
need to wait for identification at range 150.

What in the replays shows this
------------------------------
Its two closest losses are both against parked_hover_ring_doublecover. In both,
asset_hp stays at 30 even though 7-8 decoys hit at tick 174, so decoy impacts
do no damage. In both, every striker died to interceptors (20 and 22 kills)
plus the gun (6 and 4 kills). The magazine and gun that stop the striker
cohort are enough to win.

That defender still lost value in two ways. It fired gun shots at decoys
(9 and 8 decoy kills, 49-60 shots). It also only engaged late from hover
positions.

This bot does three things differently:
  * It ignores decoys completely: no interceptors and no gun.
  * It marks any track that hovers outside id range as a loiterer and does not
    spend interceptors on it.
  * It launches one interceptor per post-lull striker at the radar edge,
    2 per tick, and retargets any interceptor whose target died or turned out
    to be a decoy.
The gun then works the leakers, closest first, and skips any striker an
interceptor will reach in time.
"""

import math

NAME = "defender_post_lull_cohort_full_magazine_decoy_blind"
ROLE = "defender"

_S = {}


def reset(seed=0):
    _S.clear()
    _S.update({
        "hist": {},        # id -> list of (tick, r)
        "loiter": {},      # id -> count of ticks with low inbound rate
        "flag": set(),     # ids flagged as loiterers
        "cohort": {},      # id -> cohort index
        "last_new": None,  # tick of the most recent new track
        "cidx": 0,
    })


reset(0)


def act(obs):
    try:
        return _act(obs)
    except Exception:
        return {"intercept": [], "retarget": {}, "gun": None}


def _rate(h):
    if len(h) < 4:
        return None
    t0, r0 = h[0]
    t1, r1 = h[-1]
    if t1 <= t0:
        return None
    return (r1 - r0) / float(t1 - t0)


def _act(obs):
    tick = int(obs.get("tick", 0))
    rules = obs.get("rules", {}) or {}
    asset = obs.get("asset", {}) or {}
    ax, ay = (asset.get("pos") or [0.0, 0.0])[:2]
    a_rad = float(asset.get("radius", rules.get("asset_radius", 25.0)))
    tracks = obs.get("tracks", []) or []
    ics = obs.get("interceptors", []) or []
    stock = int(obs.get("stock", 0) or 0)
    ammo = int(obs.get("ammo", 0) or 0)
    gun_range = float(rules.get("gun_range", 100.0))
    id_range = float(rules.get("id_range", 150.0))
    radar = float(rules.get("radar_range", 450.0))
    ic_speed = float(rules.get("interceptor_speed", 12.0))
    s_speed = float(rules.get("striker_speed", 4.0))
    per_tick = int(rules.get("interceptor_launches_per_tick", 2))
    hold_r = min(185.0, radar - 20.0)

    hist = _S["hist"]
    info = {}
    for t in tracks:
        tid = t.get("id")
        px, py = (t.get("pos") or [0.0, 0.0])[:2]
        r = math.hypot(px - ax, py - ay)

        # A new id is a new track. Start a new cohort after a 25-tick gap.
        if tid not in hist:
            if _S["last_new"] is None or tick - _S["last_new"] >= 25:
                _S["cidx"] += 1
            _S["last_new"] = tick
            _S["cohort"][tid] = _S["cidx"]
            hist[tid] = []

        h = hist[tid]
        h.append((tick, r))
        if len(h) > 10:
            del h[0]
        rate = _rate(h)

        # Flag tracks that hover outside id range as loiterers.
        if rate is not None and rate > -1.5 and r > id_range:
            _S["loiter"][tid] = _S["loiter"].get(tid, 0) + 1
            if _S["loiter"][tid] >= 4:
                _S["flag"].add(tid)

        info[tid] = {
            "pos": (px, py),
            "r": r,
            "rate": rate,
            "cls": t.get("cls", "unknown"),
        }

    # Decide which tracks are real threats.
    threats = {}
    for tid, d in info.items():
        cls = d["cls"]
        if cls == "decoy":
            continue
        if cls != "striker":
            if tid in _S["flag"]:
                continue
            rate = d["rate"]
            if rate is None or rate > -2.0:
                continue
            late = _S["cohort"].get(tid, 1) >= 2
            if not (late or d["r"] < hold_r):
                continue
        threats[tid] = d

    # Interceptor coverage, and retargeting of interceptors with no threat.
    covered = {}
    free = []
    for ic in ics:
        iid = ic.get("id")
        tgt = ic.get("target")
        if tgt in threats and tgt not in covered:
            covered[tgt] = ic
        else:
            free.append(ic)

    retarget = {}
    uncovered = sorted(
        [k for k in threats if k not in covered], key=lambda k: threats[k]["r"]
    )
    for ic in free:
        if not uncovered:
            break
        ipx, ipy = (ic.get("pos") or [ax, ay])[:2]
        best = min(
            uncovered,
            key=lambda k: math.hypot(
                threats[k]["pos"][0] - ipx, threats[k]["pos"][1] - ipy
            ),
        )
        retarget[ic.get("id")] = best
        covered[best] = ic
        uncovered.remove(best)

    # Launch on the nearest uncovered threats, within the per-tick cap.
    intercept = []
    n = min(per_tick, stock)
    for k in uncovered:
        if len(intercept) >= n:
            break
        intercept.append(k)
        covered[k] = None

    # Gun: closest striker in range, skipping ones an interceptor will reach in time.
    gun = None
    if ammo > 0:
        best_score = None
        for tid, d in info.items():
            if d["cls"] == "decoy":
                continue
            if d["r"] > gun_range:
                continue
            if d["cls"] == "unknown" and tid in _S["flag"] and d["r"] > id_range:
                continue
            score = d["r"]
            ic = covered.get(tid)
            if ic is not None:
                ipx, ipy = (ic.get("pos") or [ax, ay])[:2]
                dist = math.hypot(d["pos"][0] - ipx, d["pos"][1] - ipy)
                eta_ic = dist / (ic_speed + s_speed)
                eta_hit = (d["r"] - a_rad) / s_speed
                if eta_ic < eta_hit - 1.0:
                    score += 60.0
            if best_score is None or score < best_score:
                best_score = score
                gun = tid

    return {"intercept": intercept, "retarget": retarget, "gun": gun}
