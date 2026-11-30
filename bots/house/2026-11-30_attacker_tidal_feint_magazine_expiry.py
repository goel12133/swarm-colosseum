"""Idea: Tidal feint - the whole striker ring repeatedly dives just deep enough to trip the defender's ETA-based launch rule, then pulls back out of reach and orbits until every parked interceptor ages out, and only after the magazine is spent does it commit to one real attack.

Why this is not the obvious counter
-----------------------------------
The obvious answer to parked_hover_ring_doublecover attacks its blast geometry. That
means spreading strikers so no ring chord falls inside one blast width, or staggering
arrivals so the r~42 commit sees only a few tracks at a time. Both still fight the
interceptors when they are used. This bot instead targets the defender's launch trigger
and the interceptor lifetime.

The defender launches parked interceptors whenever closing threats have an ETA of 24 or
less. Those interceptors hover near the asset and do nothing until something reaches
r<=42. It never questions whether a dive will finish. Parked interceptors only reach
about 120 units in their last 10 ticks of life before they expire at age 90.

So the swarm orbits at r~170, which is out of reach. It dives in unison to r~96, which
puts the ETA inside 24 while staying mostly outside gun range. Then it reverses back to
the orbit and waits until the radar picture shows zero interceptors aloft. It counts
launches by watching the interceptor count rise. After the stock of 20 is burned, which
takes two or three feints, all strikers come straight in together. Only the gun is left,
with about 19 low-probability shots against 30 strikers, and the asset needs just 3 hits.
"""
import math

NAME = "tidal_feint_magazine_expiry"
ROLE = "attacker"

_S = {}

R_ORBIT = 170.0
DIVE_MIN = 96.0
ORBIT_LEAD = 0.25
N_STRIKERS = 30
DEADLINE = 515
STOCK_GUESS = 20


def reset(seed=None):
    _S.clear()


def _st():
    if not _S:
        _S.update(phase="stage", launched=0, prev_int=0, int_launched=0,
                  feints=0, dstate={}, feint_start_launch=0, zero_launch_feints=0)
    return _S


def act(obs):
    try:
        return _act(obs)
    except Exception:
        return {"launch": [], "steer": {}}


def _act(obs):
    st = _st()
    tick = int(obs.get("tick", 0) or 0)
    budget = float(obs.get("budget", 0.0) or 0.0)
    rules = obs.get("rules", {}) or {}
    asset = obs.get("asset", {}) or {}
    ap = asset.get("pos", [0.0, 0.0]) or [0.0, 0.0]
    ax, ay = float(ap[0]), float(ap[1])
    lpt = int(rules.get("attacker_launches_per_tick", 4))
    scost = float(rules.get("striker_cost", 2.0))
    stock_guess = int(rules.get("interceptor_stock", STOCK_GUESS))

    # ---- count defender launches from interceptor count rises ----
    ints = obs.get("interceptors", []) or []
    n_int = len(ints)
    if n_int > st["prev_int"]:
        st["int_launched"] += n_int - st["prev_int"]
    st["prev_int"] = n_int

    # ---- launches: full evenly spaced ring of strikers ----
    launch = []
    while (st["launched"] < N_STRIKERS and len(launch) < lpt
           and budget >= scost - 1e-9):
        i = st["launched"]
        launch.append({"type": "striker",
                       "bearing": 2 * math.pi * i / N_STRIKERS})
        st["launched"] += 1
        budget -= scost
    launch_done = st["launched"] >= N_STRIKERS or budget < scost

    drones = obs.get("drones", []) or []
    D = []
    for d in drones:
        did = d.get("id")
        if did is None:
            continue
        p = d.get("pos") or [0.0, 0.0]
        x, y = float(p[0]) - ax, float(p[1]) - ay
        D.append((did, x, y, math.hypot(x, y), math.atan2(y, x)))

    def pt(r, th):
        return [ax + r * math.cos(th), ay + r * math.sin(th)]

    # ---- phase transitions ----
    phase = st["phase"]
    drained = st["int_launched"] >= stock_guess - 2
    if phase != "assault":
        if tick >= DEADLINE:
            phase = "assault"
        elif phase == "stage":
            staged = launch_done and D and all(r >= R_ORBIT - 15 for _, _, _, r, _ in D)
            if staged and n_int == 0:
                if (drained or st["feints"] >= 4
                        or st["zero_launch_feints"] >= 2):
                    phase = "assault"
                else:
                    phase = "dive"
                    st["feints"] += 1
                    st["feint_start_launch"] = st["int_launched"]
                    st["dstate"] = {did: "in" for did, _, _, _, _ in D}
        elif phase == "dive":
            ds = st["dstate"]
            done = all(ds.get(did, "out") == "out" and r >= R_ORBIT - 10
                       for did, _, _, r, _ in D)
            if done:
                if st["int_launched"] == st["feint_start_launch"]:
                    st["zero_launch_feints"] += 1
                phase = "stage"
    st["phase"] = phase

    # ---- steering ----
    steer = {}
    if phase == "assault":
        for did, x, y, r, th in D:
            steer[did] = None
    elif phase == "dive":
        ds = st["dstate"]
        for did, x, y, r, th in D:
            s = ds.get(did, "out")
            if s == "in" and r <= DIVE_MIN:
                s = "out"
                ds[did] = s
            if s == "in":
                steer[did] = pt(45.0, th)
            elif r < R_ORBIT - 10:
                steer[did] = pt(R_ORBIT + 40.0, th)
            else:
                steer[did] = pt(R_ORBIT, th + ORBIT_LEAD)
    else:  # stage / orbit
        for did, x, y, r, th in D:
            steer[did] = pt(R_ORBIT, th + ORBIT_LEAD)

    return {"launch": launch, "steer": steer}
