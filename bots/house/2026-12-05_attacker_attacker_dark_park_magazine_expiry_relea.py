"""Idea: Burn the defender's whole magazine on a cheap decoy ring while every striker idles just outside radar range, then release the strikers only after the attacker's own view shows no interceptor left in the sky.

Target: 2026-10-06_defender_contracting_ring_blaster.

The weakness
------------
The blaster's trigger is "tracks start coming inward". When that happens it
launches its entire magazine at 2 per tick. It then holds the interceptors near
the origin and waits for the ring to contract inside about 60. It never asks
whether the inbound ring is worth the magazine. Its rules leave it nothing for a
second wave:

  * interceptor_lifetime is 90 ticks, so interceptors that dither at the origin
    expire,
  * the stock is 20 and does not regenerate,
  * the gun (range 100) is the only thing left afterwards.

The pairing that shows it
-------------------------
2026-12-01_attacker_..._decoy_collapse_bait_ vs contracting_ring_blaster, seed 0,
scored 0.0356 for the defender:

  * 16 decoys impacted at ticks 118 to 120,
  * all 20 interceptors were launched and none killed anything,
  * stock_left was 0,
  * 5 strikers impacted at tick 257, and the gun got only 4 kills.

The mean score over the pairing was 0.033.

What this bot does differently
------------------------------
  * Strikers are parked on a ring at radius ~478, outside the 450 radar.
    The defender cannot see them at all, so they cannot be what triggers it,
    and they cannot be engaged early.
  * The release is gated on the observed sky, not on a fixed tick. Strikers
    go only once the decoys are gone and the obs.interceptors list is empty.
    There is a fallback deadline so the raid still lands well before
    max_ticks.
  * All strikers leave the same ring on the same tick. They arrive together
    and saturate the single gun, which needs 3 striker hits to fail.
  * Bearing units are detected from the first decoy launch. Parking uses
    measured positions, so it works for either units convention.
"""

import math

NAME = "attacker_dark_park_magazine_expiry_release"
ROLE = "attacker"

N_DECOYS = 16
N_STRIKERS = 26
PARK_R = 478.0
TEST_BEARINGS = [0.0, 1.0, 2.0, 3.0]

_st = {}


def reset(seed=0):
    global _st
    _st = {
        "decoys_launched": 0,
        "strikers_launched": 0,
        "unit_scale": 1.0,      # multiply radians by this to get engine bearing
        "unit_known": False,
        "angle": {},            # drone id -> parked angle (radians)
        "seen_ic": False,
        "released": False,
        "release_tick": None,
    }


reset(0)


def _ang(p):
    try:
        return math.atan2(float(p[1]), float(p[0]))
    except Exception:
        return 0.0


def _circ_spread(angles):
    if len(angles) < 2:
        return 0.0
    best = 0.0
    for i in range(len(angles)):
        for j in range(i + 1, len(angles)):
            d = abs(angles[i] - angles[j]) % (2 * math.pi)
            d = min(d, 2 * math.pi - d)
            if d > best:
                best = d
    return best


def act(obs):
    try:
        return _act(obs)
    except Exception:
        return {"launch": [], "steer": {}}


def _act(obs):
    st = _st
    tick = int(obs.get("tick", 0))
    budget = float(obs.get("budget", 0.0))
    rules = obs.get("rules", {}) or {}
    per_tick = int(rules.get("attacker_launches_per_tick", 4))
    s_cost = float(rules.get("striker_cost", 2.0))
    d_cost = float(rules.get("decoy_cost", 0.5))
    max_ticks = int(rules.get("max_ticks", 600))
    radar = float(rules.get("radar_range", 450.0))
    spawn = float(rules.get("spawn_radius", 490.0))
    park_r = min(PARK_R, spawn - 6.0)
    if park_r <= radar:
        park_r = (radar + spawn) / 2.0

    drones = obs.get("drones", []) or []
    interceptors = obs.get("interceptors", []) or []
    if interceptors:
        st["seen_ic"] = True

    # Detect bearing units from the test decoys.
    if not st["unit_known"] and drones:
        angs = [_ang(d.get("pos", [0, 0])) for d in drones]
        if len(angs) >= 2:
            st["unit_scale"] = 1.0 if _circ_spread(angs) > 0.8 else 180.0 / math.pi
            st["unit_known"] = True

    launch = []
    steer = {}

    # Launch decoys first, then strikers.
    slots = per_tick
    if tick == 0:
        for b in TEST_BEARINGS[:slots]:
            if budget >= d_cost and st["decoys_launched"] < N_DECOYS:
                launch.append({"type": "decoy", "bearing": b})
                budget -= d_cost
                st["decoys_launched"] += 1
        slots = 0
    elif st["unit_known"] or tick >= 2:
        sc = st["unit_scale"]
        while slots > 0 and st["decoys_launched"] < N_DECOYS and budget >= d_cost:
            k = st["decoys_launched"]
            a = (k * 2 * math.pi / N_DECOYS) + 0.2
            launch.append({"type": "decoy", "bearing": a * sc})
            budget -= d_cost
            st["decoys_launched"] += 1
            slots -= 1
        while (slots > 0 and st["decoys_launched"] >= N_DECOYS
               and st["strikers_launched"] < N_STRIKERS and budget >= s_cost):
            k = st["strikers_launched"]
            a = (k * 2 * math.pi / N_STRIKERS) + 0.07
            launch.append({"type": "striker", "bearing": a * sc})
            budget -= s_cost
            st["strikers_launched"] += 1
            slots -= 1
        # Spend leftover budget on extra decoys once strikers are out.
        while (slots > 0 and st["strikers_launched"] >= N_STRIKERS
               and budget >= d_cost and budget < s_cost):
            a = (tick * 0.37) % (2 * math.pi)
            launch.append({"type": "decoy", "bearing": a * sc})
            budget -= d_cost
            slots -= 1

    # Release decision.
    decoys_alive = any(d.get("type") == "decoy" for d in drones)
    all_out = st["strikers_launched"] >= N_STRIKERS
    if not st["released"] and all_out:
        hard_deadline = max(150, max_ticks - 260)
        if st["seen_ic"]:
            ready = tick >= 130 and not decoys_alive and not interceptors
        else:
            ready = tick >= 170 and not decoys_alive
        if ready or tick >= hard_deadline:
            st["released"] = True
            st["release_tick"] = tick

    # Steering.
    for d in drones:
        if d.get("type") != "striker":
            continue
        did = d.get("id")
        if did is None:
            continue
        if did not in st["angle"]:
            st["angle"][did] = _ang(d.get("pos", [0, 0]))
        if st["released"]:
            steer[did] = None
        else:
            a = st["angle"][did]
            steer[did] = [park_r * math.cos(a), park_r * math.sin(a)]

    return {"launch": launch, "steer": steer}
