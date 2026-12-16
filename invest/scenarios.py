"""Scenario engine: for each candidate stock, simulate thousands of possible
next periods from its own recent daily moves (block bootstrap) and measure
the odds. Standard library only."""
import math
import random


def daily_log_returns(closes, lookback=252):
    c = [x for x in closes[-(lookback + 1):] if x]
    return [math.log(c[i] / c[i - 1]) for i in range(1, len(c)) if c[i - 1] > 0]


def simulate(closes, horizon=21, paths=2000, block=5, seed=7):
    """Replays `paths` futures of `horizon` trading days, each stitched from
    random 5-day blocks of the stock's last year, and returns the spread of
    outcomes as simple returns."""
    r = daily_log_returns(closes)
    if len(r) < 60:
        return None
    rnd = random.Random(seed)
    outs = []
    n = len(r)
    for _ in range(paths):
        tot, left = 0.0, horizon
        while left > 0:
            start = rnd.randrange(0, n - block)
            take = min(block, left)
            tot += sum(r[start:start + take])
            left -= take
        outs.append(math.exp(tot) - 1)
    outs.sort()
    k5 = max(1, int(paths * 0.05))
    mean = sum(outs) / paths
    cvar5 = sum(outs[:k5]) / k5  # average of the worst 5% of futures
    vol = (sum((x - sum(r) / n) ** 2 for x in r) / (n - 1)) ** 0.5 * math.sqrt(252)
    peak, mdd = closes[-253] if len(closes) > 253 and closes[-253] else closes[0], 0.0
    for x in closes[-252:]:
        if x:
            peak = max(peak, x)
            mdd = min(mdd, x / peak - 1)
    return {
        "mean": mean,
        "median": outs[paths // 2],
        "p5": outs[k5],
        "p95": outs[int(paths * 0.95)],
        "prob_loss": sum(o < 0 for o in outs) / paths,
        "prob_up10": sum(o >= 0.10 for o in outs) / paths,
        "cvar5": cvar5,
        "vol_annual": vol,
        "max_drawdown_1y": mdd,
    }


def _z(values):
    m = sum(values) / len(values)
    sd = (sum((v - m) ** 2 for v in values) / max(1, len(values) - 1)) ** 0.5 or 1.0
    return [(v - m) / sd for v in values]


def rank_with_scenarios(ranking, closes, cfg):
    """Takes the momentum ranking, runs scenarios on the top candidates and
    returns them re-ranked by a final score:
        60% momentum + 40% reward-to-risk from the scenarios
    Candidates whose worst-5% month is worse than cfg['max_cvar_loss'] are
    dropped (too wild for the money)."""
    pool = []
    for row in ranking[:cfg["candidates"]]:
        sc = simulate(closes[row["symbol"]], horizon=cfg["scenario_horizon_days"],
                      paths=cfg["scenario_paths"])
        if not sc:
            continue
        row = dict(row, scenario=sc)
        row["reward_risk"] = sc["mean"] / max(abs(sc["cvar5"]), 0.02)
        row["rejected"] = None
        if sc["cvar5"] < -cfg["max_cvar_loss"]:
            row["rejected"] = "תרחיש גרוע מדי: ב-5%% הגרועים מפסידה %.0f%% בחודש" % (-sc["cvar5"] * 100)
        pool.append(row)
    ok = [p for p in pool if not p["rejected"]]
    if ok:
        zm = _z([p["score"] for p in ok])
        zr = _z([p["reward_risk"] for p in ok])
        for p, a, b in zip(ok, zm, zr):
            p["final"] = 0.6 * a + 0.4 * b
    ok.sort(key=lambda p: p["final"], reverse=True)
    return ok, [p for p in pool if p["rejected"]]
