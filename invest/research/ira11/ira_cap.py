"""Momentum inside a self-managed keren hishtalmut (IRA track): 11 stocks vs 10.

    python3 invest/research/ira11/ira_cap.py

Research only. Never touches the bot, the paper accounts or any setting.

Why: an IRA keren hishtalmut lets one company be at most 10% of the fund.
The bot holds 10 names at 10% each, so the first one that rises breaks the
cap. The plan is 11 names at about 9.1% each. This script replays that on the
reliable backtest (point-in-time universe of the 150 most traded names,
signal at the close, trades at the next open, 0.1% per trade, see
../reliable_backtest.py) and answers:

  1. 11 names vs the 10-name base, the S&P 500 (SPY) and the Nasdaq-100 (QQQ).
  2. Inside the fund: no 25% capital-gains tax, but a yearly management fee
     (main case 0.3%/yr, also 0.2% and 0.4%), taken daily from the value.
  3. How often a holding is above 10% of the fund at a close, and what a
     simple trim rule costs or gains.

Variants (the bot's rules unless said otherwise; keep rank stays 20):
  10 taxable      the reliable base: 10 names, 25% tax on realized gains.
  11 taxable      the same with 11 names.
  10 IRA          10 names, no tax, fee 0.3% (breaks the cap; reference only).
  11 IRA          11 names, no tax, fee 0.3%, no trimming (holdings drift).
  11 IRA trim     every 5-day rebalance: a holding above 9.5% is cut back to
                  1/11; the cash buys new names and then tops up holdings below
                  1/11. Nothing else changes.
  11 IRA equal    every 5-day rebalance: all holdings back to 1/11 each.
  11 IRA daily    like "trim", plus a check every close: a holding above 9.8%
                  is cut back to 1/11 at the next open.
  11 IRA trim fee 0.2% / 0.4%: the trim version with other fees.

Benchmarks: SPY and QQQ in shekels, taxable (25% once, at the end) and
inside the fund (no tax, fee 0.3%).

Writes invest/research/ira11/out/results.json and results.md.
"""
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
RESEARCH = os.path.dirname(HERE)
sys.path.insert(0, RESEARCH)
sys.path.insert(0, os.path.dirname(RESEARCH))
import core  # noqa: E402
import reliable_backtest as rb  # noqa: E402

OUT = os.path.join(HERE, "out")
CAP = 0.10
FEE_MAIN = 0.003

VARIANTS = [
    ("10 taxable", dict(top_n=10, tax=True, mfee=0.0, trim=None)),
    ("11 taxable", dict(top_n=11, tax=True, mfee=0.0, trim=None)),
    ("10 IRA", dict(top_n=10, tax=False, mfee=FEE_MAIN, trim=None)),
    ("11 IRA", dict(top_n=11, tax=False, mfee=FEE_MAIN, trim=None)),
    ("11 IRA trim", dict(top_n=11, tax=False, mfee=FEE_MAIN, trim="rebal")),
    ("11 IRA equal", dict(top_n=11, tax=False, mfee=FEE_MAIN, trim="equal")),
    ("11 IRA daily", dict(top_n=11, tax=False, mfee=FEE_MAIN, trim="daily")),
    ("11 IRA trim fee0.2", dict(top_n=11, tax=False, mfee=0.002, trim="rebal")),
    ("11 IRA trim fee0.4", dict(top_n=11, tax=False, mfee=0.004, trim="rebal")),
]
TRIM_AT_REBAL = 0.095
TRIM_DAILY = 0.098


def run(m, opts, start_i, pool, cfg):
    fee, keep_n = cfg["fee_rate"], cfg["keep_rank"]
    top_n = opts["top_n"]
    target_w = 1.0 / top_n
    day_keep = (1 - opts["mfee"]) ** (1 / 252.0)
    st = {"cash": cfg["start_capital_ils"] / m.fx[start_i], "pos": {}, "days": None,
          "year": None, "gain": 0.0, "paid": 0.0, "tax": 0.0, "fees": 0.0, "trades": 0,
          "trims": 0, "topups": 0, "small": []}
    curve, maxw = [], []
    breach_days_before_rebal, rebal_days = 0, 0
    end_i = len(m.cal) - 1

    def px_exec(s, i, at_open):
        if at_open and m.fresh[s][i] and m.open[s][i]:
            return m.open[s][i]
        return m.close[s][i]

    def value(i, at_open=False):
        return st["cash"] + sum(p["sh"] * px_exec(s, i, at_open) for s, p in st["pos"].items())

    def realize(i, proceeds_net, cost_ils):
        if not opts["tax"]:
            return
        fx = m.fx[i]
        yr = m.cal[i][:4]
        if yr != st["year"]:
            st["year"], st["gain"], st["paid"] = yr, 0.0, 0.0
        st["gain"] += proceeds_net * fx - cost_ils
        owed = rb.TAX * max(st["gain"], 0.0)
        delta = owed - st["paid"]
        st["cash"] -= delta / fx
        st["paid"] = owed
        st["tax"] += delta

    def sell(s, i, px, frac=1.0):
        p = st["pos"][s]
        sh = p["sh"] * frac
        amt = sh * px
        f = amt * fee
        cost = p["cost_ils"] * frac
        if frac >= 1.0 - 1e-12:
            st["pos"].pop(s)
        else:
            p["sh"] -= sh
            p["cost_ils"] -= cost
        st["cash"] += amt - f
        st["fees"] += f
        st["trades"] += 1
        realize(i, amt - f, cost)

    def buy(s, i, px, budget):
        f = budget * fee
        st["cash"] -= budget + f
        st["fees"] += f
        st["trades"] += 1
        if s in st["pos"]:
            p = st["pos"][s]
            p["sh"] += budget / px
            p["cost_ils"] += (budget + f) * m.fx[i]
        else:
            st["pos"][s] = {"sh": budget / px, "peak": px, "cost_ils": (budget + f) * m.fx[i]}

    def trim_over(i, at_open, limit):
        total = value(i, at_open)
        for s in list(st["pos"]):
            px = px_exec(s, i, at_open)
            w = st["pos"][s]["sh"] * px / total
            if w > limit:
                sell(s, i, px, 1 - target_w / w)
                st["trims"] += 1
                st["small"].append(w - target_w)

    def topup(i, at_open):
        total = value(i, at_open)
        gaps = {}
        for s, p in st["pos"].items():
            g = target_w * total - p["sh"] * px_exec(s, i, at_open)
            if g > total * 0.002:
                gaps[s] = g
        spend = st["cash"] / (1 + fee)
        need = sum(gaps.values())
        if not gaps or spend <= total * 0.002:
            return
        k = min(1.0, spend / need)
        for s, g in gaps.items():
            buy(s, i, px_exec(s, i, at_open), g * k)
            st["topups"] += 1
            st["small"].append(g * k / total)

    def execute(dec, i, at_open):
        for s in dec["sell"]:
            if s in st["pos"]:
                sell(s, i, px_exec(s, i, at_open))
        if dec.get("daily_trim"):
            trim_over(i, at_open, TRIM_DAILY)
        if dec["buy"] is None:
            return
        if opts["trim"] in ("rebal", "daily"):
            trim_over(i, at_open, TRIM_AT_REBAL)
        elif opts["trim"] == "equal":
            trim_over(i, at_open, target_w + 1e-9)
        total = value(i, at_open)
        slots = top_n - len(st["pos"])
        buys = [s for s in dec["buy"] if s not in st["pos"]]
        for s in buys[:max(slots, 0)]:
            budget = min(total * target_w, st["cash"] / (1 + fee))
            if budget <= total * 0.002:
                break
            px = px_exec(s, i, at_open)
            if not px:
                continue
            buy(s, i, px, budget)
        if opts["trim"] in ("rebal", "daily", "equal"):
            topup(i, at_open)

    def weights_now(i):
        total = value(i)
        if total <= 0:
            return 0.0
        return max([p["sh"] * m.close[s][i] / total for s, p in st["pos"].items()] or [0.0])

    pending = None
    for i in range(start_i, end_i + 1):
        if pending is not None:
            execute(pending, i, True)
            pending = None
        for s in list(st["pos"]):
            if i > m.last_bar[s] and m.last_bar[s] < end_i - 5:
                sell(s, i, m.close[s][i])
        # management fee, taken from everything every day
        if day_keep < 1:
            st["cash"] *= day_keep
            for p in st["pos"].values():
                p["sh"] *= day_keep
        sells = []
        for s, p in st["pos"].items():
            px = m.close[s][i]
            p["peak"] = max(p["peak"], px)
            if px <= p["peak"] * (1 - cfg["trail_stop_pct"]):
                sells.append(s)
        mw = weights_now(i)
        maxw.append(mw)
        dec = {"sell": sells, "buy": None}
        due = st["days"] is None or st["days"] + 1 >= cfg["rebalance_days"]
        st["days"] = 0 if due else st["days"] + 1
        if due:
            rebal_days += 1
            if mw > CAP:
                breach_days_before_rebal += 1
            names = rb.pit_universe(m, pool, i)
            cl = {s: m.close[s] for s in names}
            vo = {s: m.vol[s] for s in names}
            ranking = core.score_at(cl, vo, i, cfg)
            if ranking:
                keep = {r["symbol"] for r in ranking[:keep_n]}
                held = [s for s in st["pos"] if s not in sells]
                dec["sell"] = sells + [s for s in held if s not in keep]
                dec["buy"] = [r["symbol"] for r in ranking[:top_n]]
        elif opts["trim"] == "daily" and mw > TRIM_DAILY:
            dec["daily_trim"] = True
        if i < end_i:
            pending = dec
        curve.append(value(i) * m.fx[i])

    net = st["cash"]
    gain = st["gain"] if st["year"] == m.cal[-1][:4] else 0.0
    paid = st["paid"] if st["year"] == m.cal[-1][:4] else 0.0
    for s, p in st["pos"].items():
        amt = p["sh"] * m.close[s][end_i]
        f = amt * fee
        net += amt - f
        gain += (amt - f) * m.fx[end_i] - p["cost_ils"]
    if opts["tax"]:
        net -= (rb.TAX * max(gain, 0.0) - paid) / m.fx[end_i]
    return {"curve": curve, "net_end_ils": net * m.fx[end_i], "tax_ils": st["tax"],
            "fees_usd": st["fees"], "trades": st["trades"], "trims": st["trims"],
            "topups": st["topups"], "maxw": maxw,
            "median_small_order": sorted(st["small"])[len(st["small"]) // 2] if st["small"] else 0.0, "rebal_days": rebal_days,
            "breach_rebal_days": breach_days_before_rebal}


def breach_stats(maxw, rebal_days, breach_rebal_days):
    days = len(maxw)
    over = [w > CAP for w in maxw]
    episodes, k, lengths = 0, 0, []
    while k < days:
        if over[k]:
            a = k
            while k < days and over[k]:
                k += 1
            episodes += 1
            lengths.append(k - a)
        else:
            k += 1
    srt = sorted(maxw)
    return {"share_days_over_10": sum(over) / days,
            "episodes": episodes,
            "episodes_per_year": episodes / (days / 252.0),
            "median_episode_days": sorted(lengths)[len(lengths) // 2] if lengths else 0,
            "longest_episode_days": max(lengths) if lengths else 0,
            "share_rebal_days_over_10": breach_rebal_days / max(rebal_days, 1),
            "max_weight": srt[-1] if srt else 0.0,
            "p95_max_weight": srt[int(0.95 * (len(srt) - 1))] if srt else 0.0}


def net_cagr(net, start, n_days):
    return (net / start) ** (252 / max(n_days - 1, 1)) - 1


def bench_curve(m, sym, si, start, mfee):
    keep = (1 - mfee) ** (1 / 252.0)
    c, adj = [], 1.0
    base = m.close[sym][si] * m.fx[si]
    for k in range(si, len(m.cal)):
        if k > si:
            adj *= keep
        c.append(m.close[sym][k] * m.fx[k] / base * start * adj)
    return c


def evaluate(m, pool, cfg, variants=VARIANTS):
    res = {"data_to": m.cal[-1], "windows": {}}
    start = cfg["start_capital_ils"]
    for wname, wstart in rb.WINDOWS.items():
        si = m.idx(wstart)
        dates = m.cal[si:]
        w = {"from": dates[0], "to": dates[-1], "variants": {}, "bench": {}}
        for name, opts in variants:
            t0 = time.time()
            r = run(m, opts, si, pool, cfg)
            s = rb.stats(r["curve"], dates, start)
            s.update({"net_after_selling_ils": r["net_end_ils"],
                      "net_cagr": net_cagr(r["net_end_ils"], start, len(dates)),
                      "worst_year": min(s["by_year"].values()),
                      "tax_paid_ils": r["tax_ils"], "trades": r["trades"],
                      "trades_per_year": r["trades"] / (len(dates) / 252.0),
                      "trims": r["trims"], "topups": r["topups"],
                      "median_small_order": r["median_small_order"],
                      "fees_usd_per_start_usd": r["fees_usd"] / (start / m.fx[si])})
            s["cap"] = breach_stats(r["maxw"], r["rebal_days"], r["breach_rebal_days"])
            w["variants"][name] = {"stats": s, "curve": r["curve"]}
            print("%-14s %-20s net CAGR %+6.1f%%  maxDD %6.1f%%  days>10%% %4.0f%%  (%.0fs)" % (
                wname, name, s["net_cagr"] * 100, s["max_drawdown"] * 100,
                s["cap"]["share_days_over_10"] * 100, time.time() - t0), flush=True)
        for b in ("SPY", "QQQ"):
            for label, mfee, taxed in (("taxable", 0.0, True), ("IRA", FEE_MAIN, False)):
                c = bench_curve(m, b, si, start, mfee)
                s = rb.stats(c, dates, start)
                net = c[-1] - (rb.TAX * max(c[-1] - start, 0) if taxed else 0.0)
                s["net_after_selling_ils"] = net
                s["net_cagr"] = net_cagr(net, start, len(dates))
                s["worst_year"] = min(s["by_year"].values())
                w["bench"]["%s %s" % (b, label)] = {"stats": s, "curve": c}
        res["windows"][wname] = w
    return res


def main():
    cfg = core.load_config()
    pool = rb.load_pool()
    want = sorted(set(pool) | {"SPY", "QQQ"})
    print("fetching %d symbols since 2014 ..." % len(want), flush=True)
    raw, _missing = rb.get_data(want)
    spx = rb.fetch("^GSPC") or raw["SPY"]
    fx = {d: v[1] for d, v in rb.fetch("USDILS=X").items()}
    m = rb.Market(raw, spx, fx)
    pool_ok = [s for s in pool if s in raw]
    print("pool with data: %d of %d" % (len(pool_ok), len(pool)), flush=True)
    res = evaluate(m, pool_ok, cfg)
    res.update({"generated": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()),
                "pool_with_data": len(pool_ok)})
    save(res, m)


def save(res, m):
    os.makedirs(OUT, exist_ok=True)
    slim = json.loads(json.dumps(res))
    for w in slim["windows"].values():
        first = next(iter(w["variants"].values()))
        step = max(1, len(first["curve"]) // 300)
        w["curve_dates"] = [d for d in m.cal if d >= w["from"]][::step]
        for grp in ("variants", "bench"):
            for v in w[grp].values():
                v["curve"] = [round(x / v["curve"][0], 4) for x in v["curve"][::step]]
    with open(os.path.join(OUT, "results.json"), "w", encoding="utf-8") as f:
        json.dump(slim, f, indent=1)
    md = markdown(res)
    with open(os.path.join(OUT, "results.md"), "w", encoding="utf-8") as f:
        f.write(md)
    print(md)


def markdown(res):
    p = rb.pct
    lines = ["# Momentum in an IRA keren hishtalmut: 11 names vs 10", "",
             "data to %s, pool with data %s" % (res["data_to"], res.get("pool_with_data")), ""]
    for wname, w in res["windows"].items():
        lines += ["## %s: %s .. %s" % (wname, w["from"], w["to"]), "",
                  "| variant | net CAGR | net if sold (ILS) | max DD | worst year | 2025 | 6m worst | trades/yr | days >10% | episodes/yr | longest (days) | rebal days >10% | max weight | trims | top-ups | median trim/top-up |",
                  "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for name, v in w["variants"].items():
            s, c = v["stats"], v["stats"]["cap"]
            lines.append("| %s | %s | %s | %s | %s | %s | %s | %.0f | %.0f%% | %.1f | %d | %.0f%% | %.1f%% | %d | %d | %.2f%% |" % (
                name, p(s["net_cagr"]), "{:,.0f}".format(s["net_after_selling_ils"]),
                p(s["max_drawdown"]), p(s["worst_year"]),
                p(s["by_year"]["2025"]) if "2025" in s["by_year"] else "-", p(s["worst_6m"]),
                s["trades_per_year"], c["share_days_over_10"] * 100, c["episodes_per_year"],
                c["longest_episode_days"], c["share_rebal_days_over_10"] * 100,
                c["max_weight"] * 100, s["trims"], s["topups"], s["median_small_order"] * 100))
        for name, v in w["bench"].items():
            s = v["stats"]
            lines.append("| %s | %s | %s | %s | %s | %s | %s | - | - | - | - | - | - | - | - | - |" % (
                name, p(s["net_cagr"]), "{:,.0f}".format(s["net_after_selling_ils"]),
                p(s["max_drawdown"]), p(s["worst_year"]),
                p(s["by_year"]["2025"]) if "2025" in s["by_year"] else "-", p(s["worst_6m"])))
        lines.append("")
        lines.append("by year (curve, ILS):")
        names = list(w["variants"]) + list(w["bench"])
        years = sorted(next(iter(w["variants"].values()))["stats"]["by_year"])
        lines.append("| year | " + " | ".join(names) + " |")
        lines.append("|---|" + "---|" * len(names))
        for y in years:
            row = []
            for n in names:
                v = w["variants"].get(n) or w["bench"][n]
                row.append(p(v["stats"]["by_year"].get(y, 0.0)))
            lines.append("| %s | %s |" % (y, " | ".join(row)))
        lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    main()
