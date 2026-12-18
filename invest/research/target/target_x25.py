"""How often did 100,000 ILS become 250,000 ILS (after tax) within 12 months?

    python3 invest/research/target/target_x25.py

Research only. Never trades and never touches the bot, its data or settings.

Method
  * Every strategy is replayed day by day with the same honest engines as the
    earlier research (etf_strategies.run and reliable_backtest.run): signal at
    the close, trade at the NEXT open, 0.1% fee on every trade, leveraged
    versions pay fund cost and borrowing at the T-bill rate.
  * The replay is in shekels, before tax. Then EVERY trading day is used as a
    possible start: invest 100,000 ILS that day, sell everything 252 trading
    days later, pay 25% tax on the shekel gain. So 250,000 net needs the money
    to reach 300,000 before tax (+200%).
  * For each start we keep: the end value after tax, the lowest value during
    the year, and the worst peak-to-trough drop during the year.
  * Monte Carlo: 20,000 made-up years, glued from random 21-day blocks of the
    strategy's own daily history (block bootstrap), same tax at the end.
  * Rolling windows overlap a lot: 25 years of data hold about 25 truly
    separate years, not 6,000. The "start years" column shows this.

Writes invest/research/target/out/results.json and results.md.
"""
import json
import os
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
RESEARCH = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(RESEARCH, "etf"))
sys.path.insert(0, RESEARCH)
sys.path.insert(0, os.path.dirname(RESEARCH))
import etf_strategies as E  # noqa: E402
import reliable_backtest as rb  # noqa: E402
import core  # noqa: E402

OUT = os.path.join(HERE, "out")
TAX = 0.25
START = 100000.0
TARGET = 250000.0
H = 252           # one year of trading days
BLOCK = 21        # bootstrap block (one month)
N_MC = 20000
SEED = 7
RECENT = "2015-01-02"
MARGIN_SPREAD = 0.015   # broker margin over the T-bill rate
EXTRA = ["SMH", "ARKK", "BTC-USD"]


# ------------------------------------------------------------- analysis ---

def after_tax(mult):
    return np.where(mult > 1, 1 + (mult - 1) * (1 - TAX), mult)


def windows(curve, dates, from_date=None):
    c = np.asarray(curve, dtype=float)
    n = len(c) - H
    if n <= 0:
        return None
    ks = [k for k in range(n) if from_date is None or dates[k] >= from_date]
    if not ks:
        return None
    ks = np.asarray(ks)
    # sliding windows of H+1 values (k .. k+H)
    view = np.lib.stride_tricks.sliding_window_view(c, H + 1)[ks]
    rel = view / view[:, :1]
    end = after_tax(rel[:, -1])
    low = rel.min(axis=1)
    runmax = np.maximum.accumulate(rel, axis=1)
    dd = (rel / runmax - 1).min(axis=1)
    return {"end": end, "low": low, "dd": dd, "starts": [dates[k] for k in ks]}


def summarize(w):
    end, low, dd = w["end"], w["low"], w["dd"]
    hit = end * START >= TARGET
    hit_years = sorted({d[:4] for d, h in zip(w["starts"], hit) if h})
    all_years = sorted({d[:4] for d in w["starts"]})
    return {
        "n_windows": int(len(end)),
        "first_start": w["starts"][0], "last_start": w["starts"][-1],
        "p_x25": float(hit.mean()),
        "p_x2": float((end >= 2).mean()),
        "p_x15": float((end >= 1.5).mean()),
        "p_loss": float((end < 1).mean()),
        "p_end_lt_75": float((end < 0.75).mean()),
        "p_end_lt_50": float((end < 0.5).mean()),
        "p_touch_lt_75": float((low < 0.75).mean()),
        "p_dd_worse_25": float((dd < -0.25).mean()),
        "p_x25_and_dd_ok": float((hit & (dd >= -0.25)).mean()),
        "end_p5": float(np.percentile(end, 5)) * START,
        "end_median": float(np.median(end)) * START,
        "end_p95": float(np.percentile(end, 95)) * START,
        "end_best": float(end.max()) * START,
        "end_worst": float(end.min()) * START,
        "dd_median": float(np.median(dd)),
        "dd_worst": float(dd.min()),
        "hit_start_years": hit_years,
        "start_years": len(all_years),
    }


def monte_carlo(curve, rng):
    c = np.asarray(curve, dtype=float)
    lr = np.diff(np.log(c))
    nb = H // BLOCK
    starts = rng.integers(0, len(lr) - BLOCK, size=(N_MC, nb))
    idx = (starts[:, :, None] + np.arange(BLOCK)[None, None, :]).reshape(N_MC, -1)
    path = np.exp(np.cumsum(lr[idx], axis=1))
    path = np.concatenate([np.ones((N_MC, 1)), path], axis=1)
    end = after_tax(path[:, -1])
    runmax = np.maximum.accumulate(path, axis=1)
    dd = (path / runmax - 1).min(axis=1)
    hit = end * START >= TARGET
    return {"p_x25": float(hit.mean()), "p_end_lt_75": float((end < 0.75).mean()),
            "p_end_lt_50": float((end < 0.5).mean()),
            "p_dd_worse_25": float((dd < -0.25).mean()),
            "p_x25_and_dd_ok": float((hit & (dd >= -0.25)).mean()),
            "end_median": float(np.median(end)) * START}


def whole(curve, dates):
    c = np.asarray(curve, dtype=float)
    years = (len(c) - 1) / 252.0
    peak = np.maximum.accumulate(c)
    return {"from": dates[0], "to": dates[len(c) - 1],
            "cagr_gross_ils": float((c[-1] / c[0]) ** (1 / years) - 1),
            "max_dd": float((c / peak - 1).min())}


def levered(curve_ils, fx, irx, lev, spread):
    """Daily-reset leverage on a strategy's USD returns, borrowing at T-bill + spread."""
    usd = [v / f for v, f in zip(curve_ils, fx)]
    out = [usd[0]]
    for k in range(1, len(usd)):
        r = usd[k] / usd[k - 1] - 1
        borrow = (lev - 1) * ((irx[k - 1] or 0) / 100.0 + spread)
        out.append(out[-1] * (1 + lev * r - borrow / 252.0))
    return [v * f for v, f in zip(out, fx)]


def diagnose(m, si, curve, pool):
    """Biggest single days of a concentrated curve, the stock(s) whose own move
    matches that day, and calendar-year returns, to spot bad price data."""
    usd = [v / m.fx[si + k] for k, v in enumerate(curve)]
    days = sorted(range(1, len(usd)), key=lambda k: -abs(usd[k] / usd[k - 1] - 1))[:15]
    rows = []
    for k in sorted(days):
        i = si + k
        r = usd[k] / usd[k - 1] - 1
        movers = []
        for s in pool:
            a, b = m.close[s][i - 1], m.close[s][i]
            o = m.open[s][i]
            if a and b and (b / a - 1) * r > 0 and abs(b / a - 1) >= abs(r) * 0.8:
                movers.append("%s %+.0f%% (open %+.0f%%)" % (s, 100 * (b / a - 1),
                              100 * ((o or b) / a - 1)))
        rows.append({"date": m.cal[i], "day": r, "big_movers": movers[:6]})
    years, last, prev = {}, {}, curve[0]
    for k, v in enumerate(curve):
        last[m.cal[si + k][:4]] = v
    for y in sorted(last):
        years[y] = last[y] / prev - 1
        prev = last[y]
    return {"biggest_days": rows, "years": years}


# ----------------------------------------------------------- strategies ---

def etf_list():
    T, H_, V = E.make_trend, E.make_hold, E.make_voltarget
    return [
        # name, rule, first start date
        ("SPY (S&P 500)", H_("SPY"), "2000-01-03"),
        ("QQQ (Nasdaq-100)", H_("QQQ"), "2000-01-03"),
        ("S&P x2", H_("SPYx2"), "2000-01-03"),
        ("S&P x3", H_("SPYx3"), "2000-01-03"),
        ("Nasdaq x2", H_("QQQx2"), "2000-01-03"),
        ("Nasdaq x3", H_("QQQx3"), "2000-01-03"),
        ("S&P x3 + trend brake", T("SPYx3", signal="SPY"), "2000-01-03"),
        ("Nasdaq x2 + trend brake", T("QQQx2"), "2000-01-03"),
        ("Nasdaq x3 + trend brake", T("QQQx3"), "2000-01-03"),
        ("Nasdaq x3 + daily trend brake", T("QQQx3", freq="D"), "2000-01-03"),
        ("Nasdaq x3 + 100d brake", T("QQQx3", ma=100), "2000-01-03"),
        ("Vol-target 25% (Nasdaq up to x2)", V(0.25, lev="QQQx2", freq="M"), "2000-01-03"),
        ("Semiconductors SMH", H_("SMH"), "2000-07-03"),
        ("Semis x3", H_("SMHx3"), "2000-07-03"),
        ("Semis x3 + trend brake", T("SMHx3", signal="SMH"), "2001-04-02"),
        ("ARKK (innovation fund)", H_("ARKK"), "2014-11-03"),
        ("Bitcoin (as a listed fund)", H_("BTC-USD"), "2014-10-01"),
        ("Bitcoin + trend brake", T("BTC-USD", signal="BTC-USD", off=("SHY",)), "2015-07-01"),
    ]


def momentum_list():
    base = dict(universe=True, nextday=True, tax=False, brake=False)
    return [
        ("Momentum top 10 (your rules)", base, 10, None),
        ("Momentum top 10 + brake", dict(base, brake=True), 10, None),
        ("Momentum top 5", base, 5, None),
        ("Momentum top 3", base, 3, None),
        ("Momentum top 1", base, 1, None),
        ("Momentum top 3 + brake", dict(base, brake=True), 3, None),
        ("Momentum top 10 x2 margin", base, 10, 2),
        ("Momentum top 5 x2 margin", base, 5, 2),
        ("Momentum top 3 x2 margin", base, 3, 2),
        ("Momentum top 5 x2 margin + brake", dict(base, brake=True), 5, 2),
    ]


# ----------------------------------------------------------------- main ---

def add(res, name, group, curve, dates, rng):
    w_all = windows(curve, dates)
    w_new = windows(curve, dates, RECENT)
    row = {"group": group, "whole": whole(curve, dates),
           "rolling_all": summarize(w_all) if w_all else None,
           "rolling_since_2015": summarize(w_new) if w_new else None,
           "monte_carlo": monte_carlo(curve, rng)}
    res["strategies"][name] = row
    ra = row["rolling_all"]
    print("%-36s x2.5 %5.1f%%  <75K %5.1f%%  dd>25 %5.1f%%  mc x2.5 %5.1f%%" % (
        name, 100 * ra["p_x25"], 100 * ra["p_end_lt_75"], 100 * ra["p_dd_worse_25"],
        100 * row["monte_carlo"]["p_x25"]), flush=True)


def main():
    os.makedirs(OUT, exist_ok=True)
    rng = np.random.default_rng(SEED)
    res = {"made": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()), "strategies": {},
           "settings": {"tax": TAX, "horizon_days": H, "block": BLOCK, "n_mc": N_MC,
                        "margin_spread": MARGIN_SPREAD}}

    # ---- ETFs and leveraged ETFs (synthetic from the index, back to 2000)
    raw, missing = {}, []
    for s in E.ETFS + EXTRA:
        d = E.fetch(s)
        if d:
            raw[s] = d
        else:
            missing.append(s)
        time.sleep(0.3)
    fx = {d: v[1] for d, v in (E.fetch("ILS=X") or {}).items()}
    irx = {d: v[1] for d, v in (E.fetch("^IRX") or {}).items()}
    m = E.Market(raw, fx, irx)
    for name, base, lev in (("SPYx2", "SPY", 2), ("SPYx3", "SPY", 3), ("QQQx2", "QQQ", 2),
                            ("QQQx3", "QQQ", 3), ("SMHx3", "SMH", 3)):
        if base in m.first:
            m.add_levered(name, base, lev, 0.0095)
    res["etf_missing"] = missing
    res["etf_data_end"] = m.cal[-1]
    for name, rule, start in etf_list():
        si = m.idx(start)
        r = None
        for _ in range(24):  # move the start a month at a time until the data exists
            r = E.run(m, rule, si, tax=False)
            if r:
                break
            si += 21
        if not r:
            print("skip", name, flush=True)
            continue
        add(res, name, "etf", r["curve"], m.cal[si:], rng)

    # ---- the momentum stock strategy and sharper versions (from 2015)
    cfg = core.load_config()
    pool = rb.load_pool()
    want = sorted(set(pool) | {"SPY", "QQQ"})
    print("fetching %d symbols since 2014 ..." % len(want), flush=True)
    raw2, _ = rb.get_data(want)
    spx = rb.fetch("^GSPC") or raw2["SPY"]
    fx2 = {d: v[1] for d, v in rb.fetch("USDILS=X").items()}
    m2 = rb.Market(raw2, spx, fx2)
    irx_raw = {d: v[1] for d, v in (rb.fetch("^IRX") or {}).items()}
    irx2 = m2._ffill(irx_raw) if irx_raw else [0.0] * len(m2.cal)
    pool_ok = [s for s in pool if s in raw2]
    res["momentum_pool_with_data"] = len(pool_ok)
    res["momentum_data_end"] = m2.cal[-1]
    si = m2.idx(RECENT)
    dates = m2.cal[si:]
    cache = {}
    for name, opts, top, lev in momentum_list():
        key = (top, opts["brake"])
        if key not in cache:
            c = dict(cfg, top_n=top, keep_rank=max(2 * top, 2))
            t0 = time.time()
            cache[key] = rb.run(m2, opts, si, [], pool_ok, c)["curve"]
            print("  run top %d brake %s: %.0fs" % (top, opts["brake"], time.time() - t0), flush=True)
        curve = cache[key]
        if lev:
            curve = levered(curve, m2.fx[si:], irx2[si:], lev, MARGIN_SPREAD)
        add(res, name, "momentum", curve, dates, rng)
        if not lev and top in (1, 3) and not opts["brake"]:
            res.setdefault("diagnostics", {})[name] = diagnose(m2, si, curve, pool_ok)

    with open(os.path.join(OUT, "results.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, indent=1)
    with open(os.path.join(OUT, "results.md"), "w", encoding="utf-8") as f:
        f.write(markdown(res))
    print(markdown(res))
    return res


def pct(x):
    return "%.1f%%" % (100 * x)


def k(x):
    return "%.0fK" % (x / 1000)


def markdown(res):
    L = ["# 100K to 250K ILS in 12 months (after 25% tax)", "",
         "Made %s. ETF data to %s (missing: %s). Momentum data to %s, pool with data %s." % (
             res["made"], res.get("etf_data_end"), res.get("etf_missing") or "none",
             res.get("momentum_data_end"), res.get("momentum_pool_with_data")), "",
         "Every trading day is a start. 250K net = 300K before tax.", ""]
    for key, title in (("rolling_all", "All start dates"), ("rolling_since_2015", "Starts since 2015")):
        L += ["## %s" % title, "",
              "| strategy | starts | P(>=250K) | P(<75K end) | P(<50K end) | P(drop>25% in year) | P(250K and drop<=25%) | median end | 5% worst end | worst drop | years with a hit |",
              "|---|---|---|---|---|---|---|---|---|---|---|"]
        for n, r in res["strategies"].items():
            s = r[key]
            if not s:
                continue
            L.append("| %s | %s..%s | %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
                n, s["first_start"][:4], s["last_start"][:4], pct(s["p_x25"]), pct(s["p_end_lt_75"]),
                pct(s["p_end_lt_50"]), pct(s["p_dd_worse_25"]), pct(s["p_x25_and_dd_ok"]),
                k(s["end_median"]), k(s["end_p5"]), pct(s["dd_worst"]),
                ", ".join(s["hit_start_years"]) or "-"))
        L.append("")
    L += ["## Monte Carlo (20,000 years from 21-day blocks)", "",
          "| strategy | P(>=250K) | P(<75K) | P(<50K) | P(drop>25%) | P(250K and drop<=25%) | median end |",
          "|---|---|---|---|---|---|---|"]
    for n, r in res["strategies"].items():
        s = r["monte_carlo"]
        L.append("| %s | %s | %s | %s | %s | %s | %s |" % (
            n, pct(s["p_x25"]), pct(s["p_end_lt_75"]), pct(s["p_end_lt_50"]),
            pct(s["p_dd_worse_25"]), pct(s["p_x25_and_dd_ok"]), k(s["end_median"])))
    for n, d in res.get("diagnostics", {}).items():
        L += ["", "## Check: %s" % n, "", "Years: " + ", ".join("%s %s" % (y, pct(v)) for y, v in d["years"].items()), ""]
        for r in d["biggest_days"]:
            L.append("- %s %s: %s" % (r["date"], pct(r["day"]), "; ".join(r["big_movers"]) or "?"))
    L += ["", "## Whole period (before tax)", "", "| strategy | from | CAGR | max drop |", "|---|---|---|---|"]
    for n, r in res["strategies"].items():
        w = r["whole"]
        L.append("| %s | %s | %s | %s |" % (n, w["from"], pct(w["cagr_gross_ils"]), pct(w["max_dd"])))
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    main()
