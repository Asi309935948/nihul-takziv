"""Replay the exact same rules on the last 5 years of real prices ("time machine").

    python3 invest/backtest.py

Runs the strategy from every possible start date and measures what each
6-month stretch would have done to the money, in shekels, against simply
holding the S&P 500 (SPY) or the Nasdaq 100 (QQQ). Writes
invest/data/backtest.json, which the dashboard reads.

Honesty note: the stock list is today's list. Many names are on it *because*
they already went up a lot (survivorship bias), so these results are more
optimistic than reality.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core  # noqa: E402

WINDOW = 126  # trading days in ~6 months


def simulate(cal, closes, vols, cfg, start_i):
    pf = core.new_portfolio(cfg, cal[start_i])
    pf["cash_usd"] = 1.0
    curve = []
    for i in range(start_i, len(cal)):
        prices = {s: c[i] for s, c in closes.items() if c[i] is not None}
        core.step(pf, cal[i], prices, core.score_at(closes, vols, i, cfg), cfg)
        curve.append(core.value_usd(pf, prices))
    return curve, len(pf["trades"])


def main():
    cfg = core.load_config()
    syms = core.load_universe()
    print("fetching 5 years for %d symbols ..." % len(syms))
    data = core.fetch_all(syms, "5y")
    bench = core.fetch_all(["SPY", "QQQ"], "5y")
    fx = core.fetch_daily("USDILS=X", "5y")
    cal, closes, vols = core.align(data)
    fxm = dict(zip(fx["dates"], fx["close"]))
    fx_series, last = [], fx["close"][0]
    for d in cal:
        last = fxm.get(d, last)
        fx_series.append(last)

    first = 130  # need 126 days of history to score
    print("simulating %s .. %s" % (cal[first], cal[-1]))
    curve, ntrades = simulate(cal, closes, vols, cfg, first)
    ils = [v * fx_series[first + k] for k, v in enumerate(curve)]

    def bench_ils(sym):
        b = bench[sym]
        bm = dict(zip(b["dates"], b["close"]))
        out, lastp = [], b["close"][0]
        for k in range(first, len(cal)):
            lastp = bm.get(cal[k], lastp)
            out.append(lastp * fx_series[k])
        return out

    series = {"strategy": ils, "SPY": bench_ils("SPY"), "QQQ": bench_ils("QQQ")}
    goal_mult = cfg["goal_ils"] / cfg["start_capital_ils"]
    stats = {}
    for name, s in series.items():
        rets = [s[k + WINDOW] / s[k] - 1 for k in range(0, len(s) - WINDOW)]
        rets_sorted = sorted(rets)
        peak, mdd = s[0], 0.0
        for v in s:
            peak = max(peak, v)
            mdd = min(mdd, v / peak - 1)
        years = len(s) / 252
        stats[name] = {
            "windows": len(rets),
            "median_6m": rets_sorted[len(rets) // 2],
            "best_6m": rets_sorted[-1],
            "worst_6m": rets_sorted[0],
            "share_losing_6m": sum(r < 0 for r in rets) / len(rets),
            "share_hit_goal": sum(r + 1 >= goal_mult for r in rets) / len(rets),
            "total": s[-1] / s[0] - 1,
            "cagr": (s[-1] / s[0]) ** (1 / years) - 1,
            "max_drawdown": mdd,
        }
    step = max(1, len(cal[first:]) // 250)
    out = {
        "from": cal[first], "to": cal[-1], "trades": ntrades, "goal_multiple": goal_mult,
        "stats": stats,
        "curve": [{"date": cal[first + k],
                   "strategy": round(series["strategy"][k] / series["strategy"][0], 4),
                   "SPY": round(series["SPY"][k] / series["SPY"][0], 4),
                   "QQQ": round(series["QQQ"][k] / series["QQQ"][0], 4)}
                  for k in range(0, len(ils), step)],
    }
    os.makedirs(core.DATA, exist_ok=True)
    with open(os.path.join(core.DATA, "backtest.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1)
    for name, st in stats.items():
        print("%-8s median 6m %+6.1f%%  worst %+6.1f%%  best %+7.1f%%  losing %4.0f%%  hit x%.0f %4.1f%%  maxDD %5.1f%%  CAGR %+5.1f%%" % (
            name, st["median_6m"] * 100, st["worst_6m"] * 100, st["best_6m"] * 100,
            st["share_losing_6m"] * 100, goal_mult, st["share_hit_goal"] * 100,
            st["max_drawdown"] * 100, st["cagr"] * 100))


if __name__ == "__main__":
    main()
