"""Idea: Bait the defender's "soon" launch rule with a radial feint that stops short of its gun, retreat to a far orbit while every parked interceptor ages out at the asset, then collapse all 30 strikers together against a gun-only defense.

Weakness exploited
------------------
2026-10-14_defender_parked_hover_ring_doublecover launches interceptors from its
"soon" rule. Any non-decoy track that is closing with eta <= 24 counts as "soon".
The rule keeps launching 2 per tick until parked + launches >= ceil(0.8*len(soon)) + 1.
With 30 strikers closing at speed 4, that threshold is about r <= 121 and need = 25,
which is more than its whole stock of 20. So one radial feint of the full ring from
r~200 down to r~84 empties the magazine.

The parked interceptors then hover and jitter at the origin. They only leave the hover
in two cases:
  (a) the ring enters the commit zone (r <= 42 or eta <= 4.5), or
  (b) they reach age 80. Then they chase the nearest uncovered threat with 10 ticks
      of life left, which is about 120 units of reach.
We never enter the zone during the feint. We sit on an orbit at r~215 (vr ~ 0, outside
gun range, beyond 120 reach) until every interceptor has expired. That leaves only the
single-target gun. One shot per tick cannot stop 30 simultaneous strikers when 3
impacts are enough for a breach.

What the replays show: its two closest calls were both against
magazine_lifetime_bleed_feint_ring (score_defender 0.06). In both it ended with
interceptors_launched 20, stock_left 0 and essentially zero interceptor kills
(0 and 1). Every kill came from the gun, and 7-11 strikers impacted on the same
tick. The magazine was spent on a feint and timed out in the hover. This bot makes
that bleed deliberate and repeatable:
  - it counts interceptor appearances;
  - it re-feints if fewer than 20 were drawn;
  - it waits for the interceptor list to go empty before the synchronized collapse.
"""
import math

NAME = "hover_expiry_feint_collapse"
ROLE = "attacker"

_S = {}

HOLD_R = 215.0
TURN_R = 84.0
RETREAT_R = 260.0
N_STRIKERS = 30


def reset(seed=None):
    _S.clear()


def _st():
    if not _S:
        _S.update(phase="approach", launched=0, order_i=0, prev_ic=0,
                  ilaunched=0, feints=0, phase_tick=0)
    return _S


def act(obs):
    try:
        return _act(obs)
    except Exception:
        return {"launch": [], "steer": {}}


def _act(obs):
    st = _st()
    tick = int(obs.get("tick", 0) or 0)
    rules = obs.get("rules", {}) or {}
    budget = float(obs.get("budget", 0.0) or 0.0)
    asset = obs.get("asset", {}) or {}
    ap = asset.get("pos", [0.0, 0.0]) or [0.0, 0.0]
    ax, ay = float(ap[0]), float(ap[1])
    scost = float(rules.get("striker_cost", 2.0))
    lpt = int(rules.get("attacker_launches_per_tick", 4))
    max_ticks = int(rules.get("max_ticks", 600))
    gun_range = float(rules.get("gun_range", 100.0))

    # ---- interceptor launch estimate ----
    ints = obs.get("interceptors", []) or []
    ic = len(ints)
    if ic > st["prev_ic"]:
        st["ilaunched"] += ic - st["prev_ic"]
    st["prev_ic"] = ic
    stock_total = int(rules.get("interceptor_stock", 20))

    # ---- launches ----
    launch = []
    while (len(launch) < lpt and st["launched"] < N_STRIKERS
           and budget >= scost * (len(launch) + 1) - 1e-9):
        k = (st["order_i"] * 7) % N_STRIKERS
        st["order_i"] += 1
        bearing = 2 * math.pi * k / N_STRIKERS
        launch.append({"type": "striker", "bearing": bearing})
        st["launched"] += 1

    drones = obs.get("drones", []) or []
    D = []
    for d in drones:
        did = d.get("id")
        if did is None:
            continue
        p = d.get("pos") or [ax, ay]
        x, y = float(p[0]) - ax, float(p[1]) - ay
        D.append((did, x, y, math.hypot(x, y), math.atan2(y, x)))

    rs = [d[3] for d in D]
    rmin = min(rs) if rs else 0.0
    rmax = max(rs) if rs else 0.0
    all_out = st["launched"] >= N_STRIKERS or budget < scost
    phase = st["phase"]
    since = tick - st["phase_tick"]
    late = tick >= max_ticks - 130

    def go(p):
        st["phase"] = p
        st["phase_tick"] = tick

    # ---- phase transitions ----
    if phase != "attack" and late and D:
        go("attack")
    elif phase == "approach":
        if all_out and D and rmax <= HOLD_R + 12 and (rmax - rmin <= 15 or since > 140):
            if st["ilaunched"] >= stock_total:
                go("hold")
            else:
                go("feint")
                st["feints"] += 1
    elif phase == "feint":
        if rmin <= TURN_R or st["ilaunched"] >= stock_total or since > 40:
            go("retreat")
    elif phase == "retreat":
        if rmin >= HOLD_R - 15 or since > 45:
            go("hold")
    elif phase == "hold":
        if ic == 0 and since > 3:
            if st["ilaunched"] >= stock_total - 1 or st["feints"] >= 3 or tick > max_ticks - 190:
                go("attack")
            elif rmax - rmin <= 15 or since > 30:
                go("feint")
                st["feints"] += 1
    phase = st["phase"]

    # ---- steering ----
    steer = {}
    for did, x, y, r, th in D:
        if phase == "attack":
            steer[did] = None
            continue
        if phase == "feint":
            R, lead = 40.0, 0.0
        elif phase == "retreat":
            R, lead = RETREAT_R, 0.0
        else:
            R = HOLD_R
            lead = max(0.12, 25.0 / max(R, 1.0))
            # never drift into gun range while orbiting
            if r < gun_range + 15:
                R, lead = RETREAT_R, 0.0
        a = th + lead
        wx = ax + R * math.cos(a)
        wy = ay + R * math.sin(a)
        # guarantee the waypoint is not reached this tick
        if math.hypot(wx - (x + ax), wy - (y + ay)) < 6.0:
            a = th + 0.15
            wx = ax + R * math.cos(a)
            wy = ay + R * math.sin(a)
        steer[did] = [wx, wy]

    return {"launch": launch, "steer": steer}
