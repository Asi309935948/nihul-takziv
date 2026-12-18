"""Three-month paper test: four strategies and two indexes, 100,000 ILS each.

    python3 invest/paper3m/tracker.py

Paper only. Never trades, never connects to a broker, and never touches the
bot (invest/bot.py), its two paper portfolios or their files.

Every run replays all six portfolios from the same start day with the exact
engines of the research that tested them (copied to engine/ with only marked
[paper3m] additions: a data fallback and returning the holdings):

  momentum10   reliable_backtest.run, top 10 (config.json: rebalance every 5
               trading days, keep while in the top 20, 15% trailing stop),
               stock list = the 150 most traded names of the research pool
  momentum3b   same engine, top 3 (keep while in the top 6), market brake:
               hold stocks only while the S&P 500 closes above its 200-day
               average, otherwise all cash
  momentum3x2  the top 3 portfolio without brake, levered x2 every day
               (target_x25.levered): 2 x the day's return, minus borrowing on
               the extra 1x at the T-bill rate + 1.5% a year
  nasdaq2x     etf_strategies.run with make_trend("QQQx2"): a synthetic 2x
               Nasdaq-100 fund (2 x QQQ's day, less 0.95% fund cost and
               borrowing at the T-bill rate) while QQQ closed above its 200-day
               average at the last month end, otherwise IEF (Treasury bonds)
  spy, qqq     buy and hold with the same engine

All: signal at a day's close, trade at the next day's open, 0.1% fee per
trade, values in shekels before tax ("net if sold" takes 25% of the gain).
Replaying from the start each day means a day the data came late is fixed on
the next run; runs.csv keeps what each run saw, so any change is visible.

Writes invest/paper3m/data/status.json, STATUS.md, history.csv, runs.csv.
"""
import csv
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
INVEST = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(HERE, "engine"))
sys.path.insert(0, INVEST)
import core  # noqa: E402
import reliable_backtest as rb  # noqa: E402
import etf_strategies as E  # noqa: E402

DATA = os.environ.get("PAPER3M_DATA") or os.path.join(HERE, "data")
START = os.environ.get("PAPER3M_START") or "2026-12-18"   # first close; first trades at the next open
END = os.environ.get("PAPER3M_END") or "2027-03-18"
CAPITAL = 100000.0
TAX = 0.25
MARGIN_SPREAD = 0.015    # same as target_x25.py
FUND_COST_2X = 0.0095    # same as target_x25.py

ORDER = ["momentum10", "momentum3b", "momentum3x2", "nasdaq2x", "spy", "qqq"]
NAMES = {
    "momentum10": "המומנטום שלך, 10 מניות",
    "momentum3b": "מומנטום 3 מניות עם בלם שוק",
    "momentum3x2": "מומנטום 3 מניות במינוף פי 2",
    "nasdaq2x": 'נאסד"ק כפול עם בלם מגמה',
    "spy": "S&P 500 (השוואה)",
    "qqq": 'נאסד"ק 100 (השוואה)',
}


def levered(curve_ils, fx, irx, lev, spread):
    """Copied from invest/research/target/target_x25.py (unchanged).
    Daily-reset leverage on a strategy's USD returns, borrowing at T-bill + spread."""
    usd = [v / f for v, f in zip(curve_ils, fx)]
    out = [usd[0]]
    for k in range(1, len(usd)):
        r = usd[k] / usd[k - 1] - 1
        borrow = (lev - 1) * ((irx[k - 1] or 0) / 100.0 + spread)
        out.append(out[-1] * (1 + lev * r - borrow / 252.0))
    return [v * f for v, f in zip(out, fx)]


def read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def write_json(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)


def weights(final_pos, cash_usd, mult=1.0):
    total = cash_usd + sum(p["value_usd"] for p in final_pos.values())
    rows = [{"symbol": s, "weight": round(mult * p["value_usd"] / total, 4),
             **({"from_peak": round(p["from_peak"], 4)} if "from_peak" in p else {})}
            for s, p in final_pos.items()]
    rows.sort(key=lambda r: -r["weight"])
    return rows, round(mult * cash_usd / total, 4) if total else 0.0


def next_open(res, top_n):
    """What the momentum engine will do at the next open (decided at the last close)."""
    dec = res.get("pending")
    if not dec:
        return {"sell": [], "buy": []}
    held = [s for s in res["final_pos"] if s not in dec["sell"]]
    buys = [s for s in (dec["buy"] or []) if s not in held][:max(top_n - len(held), 0)]
    return {"sell": sorted(dec["sell"]), "buy": buys}


def summary(curve):
    peak, mdd = curve[0], 0.0
    for v in curve:
        peak = max(peak, v)
        mdd = min(mdd, v / peak - 1)
    v = curve[-1]
    return {
        "value_ils": round(v, 0),
        "day_change": round(curve[-1] / curve[-2] - 1, 5) if len(curve) > 1 else 0.0,
        "total_change": round(v / CAPITAL - 1, 5),
        "max_drop": round(mdd, 5),
        "from_peak_now": round(v / peak - 1, 5),
        "net_if_sold_ils": round(v - TAX * max(v - CAPITAL, 0.0), 0),
    }


def main():
    os.makedirs(DATA, exist_ok=True)
    old = read_json(os.path.join(DATA, "status.json")) or {}
    if old.get("finished"):
        print("test finished on", old.get("data_date"), "- nothing to do")
        return

    # ---- ETF side (same data and setup as target_x25.py)
    raw = {}
    for s in ("SPY", "QQQ", "IEF"):
        d = E.fetch(s)
        if not d:
            raise SystemExit("no data for %s" % s)
        raw[s] = d
        time.sleep(0.3)
    fx = {d: v[1] for d, v in (E.fetch("ILS=X") or {}).items()}
    irx = {d: v[1] for d, v in (E.fetch("^IRX") or {}).items()}
    m = E.Market(raw, fx, irx)
    m.add_levered("QQQx2", "QQQ", 2, FUND_COST_2X)

    # ---- momentum side (same data and setup as target_x25.py)
    cfg = core.load_config()
    pool = rb.load_pool()
    want = sorted(set(pool) | {"SPY", "QQQ"})
    print("fetching %d symbols ..." % len(want), flush=True)
    raw2, missing = rb.get_data(want)
    spx = rb.fetch("^GSPC") or raw2["SPY"]
    fx2 = {d: v[1] for d, v in rb.fetch("USDILS=X").items()}
    m2 = rb.Market(raw2, spx, fx2)
    irx_raw = {d: v[1] for d, v in (rb.fetch("^IRX") or {}).items()}
    irx2 = m2._ffill(irx_raw) if irx_raw else [0.0] * len(m2.cal)
    pool_ok = [s for s in pool if s in raw2]

    last = min(m.cal[-1], m2.cal[-1])
    if last < START:
        write_json(os.path.join(DATA, "status.json"), {
            "start": START, "end": END, "data_date": last, "waiting": True,
            "updated_utc": time.strftime("%Y-%m-%d %H:%M", time.gmtime()),
            "note": "the start day's close is not in the data yet"})
        print("waiting for the close of", START)
        return

    curves, extra = {}, {}

    # momentum engines
    si2 = m2.idx(START)
    dates2 = m2.cal[si2:]
    base = dict(universe=True, nextday=True, tax=False, brake=False)
    runs = {}
    for key, top, brake in (("momentum10", 10, False), ("momentum3b", 3, True), ("top3", 3, False)):
        c = dict(cfg, top_n=top, keep_rank=max(2 * top, 2))
        runs[key] = rb.run(m2, dict(base, brake=brake), si2, [], pool_ok, c)
        runs[key]["top_n"] = top
    for key in ("momentum10", "momentum3b"):
        r = runs[key]
        curves[key] = r["curve"]
        h, cash = weights(r["final_pos"], r["final_cash_usd"])
        extra[key] = {"holdings": h, "cash_weight": cash, "next_open": next_open(r, r["top_n"])}
    extra["momentum3b"]["market_brake"] = "on: S&P 500 above its 200-day average" \
        if runs["momentum3b"]["risk_on"][-1] else "off: S&P 500 below its 200-day average, all cash"
    t3 = runs["top3"]
    curves["momentum3x2"] = levered(t3["curve"], m2.fx[si2:], irx2[si2:], 2, MARGIN_SPREAD)
    h, cash = weights(t3["final_pos"], t3["final_cash_usd"], mult=2.0)
    extra["momentum3x2"] = {"holdings": h, "cash_weight": round(cash - 1.0, 4),
                            "next_open": next_open(t3, 3),
                            "note": "2x the top-3 portfolio; borrowing = T-bill + 1.5%"}

    # ETF engines
    si = m.idx(START)
    dates = m.cal[si:]
    for key, rule in (("nasdaq2x", E.make_trend("QQQx2")), ("spy", E.make_hold("SPY")),
                      ("qqq", E.make_hold("QQQ"))):
        r = E.run(m, rule, si, tax=False)
        if not r:
            raise SystemExit("ETF engine skipped %s" % key)
        curves[key] = r["curve"]
        h, cash = weights(r["final_pos"], r["final_cash_usd"])
        extra[key] = {"holdings": h, "cash_weight": cash}
    q = m.close["QQQ"]
    i = len(m.cal) - 1
    ma = sum(q[i - 199:i + 1]) / 200
    extra["nasdaq2x"]["trend"] = "QQQ %.2f vs its 200-day average %.2f (checked at month end)" % (q[i], ma)

    # ---- one calendar for all six, cut at the end date
    in2 = set(dates2)
    common = [d for d in dates if d in in2 and d <= END]
    idx = {k: {d: n for n, d in enumerate(dates if k in ("nasdaq2x", "spy", "qqq") else dates2)}
           for k in ORDER}
    series = {k: [curves[k][idx[k][d]] for d in common] for k in ORDER}
    data_date = common[-1]

    with open(os.path.join(DATA, "history.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["date"] + ORDER)
        for n, d in enumerate(common):
            w.writerow([d] + ["%.0f" % series[k][n] for k in ORDER])
    runs_path = os.path.join(DATA, "runs.csv")
    new = not os.path.exists(runs_path)
    with open(runs_path, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["run_utc", "data_date"] + ORDER)
        w.writerow([time.strftime("%Y-%m-%d %H:%M", time.gmtime()), data_date]
                   + ["%.0f" % series[k][-1] for k in ORDER])

    ports = []
    for k in ORDER:
        row = {"key": k, "name": NAMES[k], **summary(series[k]), **extra[k]}
        if data_date != m2.cal[-1] or data_date != m.cal[-1]:
            row.pop("next_open", None)  # holdings refer to the last data day, not the end date
        ports.append(row)
    ranking = sorted(ORDER, key=lambda k: -series[k][-1])
    status = {
        "start": START, "end": END, "first_trades": common[1] if len(common) > 1 else "next open",
        "data_date": data_date, "trading_days": len(common) - 1,
        "updated_utc": time.strftime("%Y-%m-%d %H:%M", time.gmtime()),
        "finished": data_date >= END,
        "capital_ils_each": CAPITAL,
        "ranking": ranking,
        "portfolios": ports,
        "pool_with_data": len(pool_ok), "pool_missing": len(missing),
        "method": "replay from the start day with the research engines; next-open trades, "
                  "0.1% fee, values in ILS before tax",
    }
    write_json(os.path.join(DATA, "status.json"), status)
    with open(os.path.join(DATA, "STATUS.md"), "w", encoding="utf-8") as f:
        f.write(markdown(status))
    print(markdown(status))


def pct(x):
    return "%+.1f%%" % (100 * x)


def markdown(st):
    L = ["# מבחן נייר 3 חודשים", "",
         "התחלה %s, סיום %s. נתונים עד %s (%d ימי מסחר). 100,000 ש\"ח לכל תיק." % (
             st["start"], st["end"], st["data_date"], st["trading_days"]), "",
         "| תיק | שווי | היום | מההתחלה | ירידה מקסימלית | נטו אם מוכרים |",
         "|---|---|---|---|---|---|"]
    for p in st["portfolios"]:
        L.append("| %s | %s | %s | %s | %s | %s |" % (
            p["name"], "{:,.0f}".format(p["value_ils"]), pct(p["day_change"]),
            pct(p["total_change"]), pct(p["max_drop"]), "{:,.0f}".format(p["net_if_sold_ils"])))
    L.append("")
    for p in st["portfolios"]:
        hold = ", ".join("%s %.0f%%" % (h["symbol"], 100 * h["weight"]) for h in p["holdings"]) or "מזומן"
        L.append("- %s: %s" % (p["name"], hold))
        if p.get("next_open") and (p["next_open"]["sell"] or p["next_open"]["buy"]):
            L.append("  - בפתיחה הבאה: מכירה %s, קנייה %s" % (
                ", ".join(p["next_open"]["sell"]) or "-", ", ".join(p["next_open"]["buy"]) or "-"))
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    main()
