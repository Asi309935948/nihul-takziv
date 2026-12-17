"""Three known momentum tweaks, each tested alone on the reliable backtest.

    python3 invest/research/variants/rule_variants.py

Research only. Never touches the bot, the paper accounts or any setting.
The base is "reliable" from ../reliable_backtest.py: point-in-time universe
(150 most traded of a broad pool), trades at the next day's open, 0.1% fee,
Israeli 25% tax on realized gains in shekels. Everything else is the bot's own
rules (config.json). Each variant changes ONE thing:

  skip1m    Score skips the latest month: 62.5% of the 3-month and 37.5% of
            the 6-month return, both measured up to 21 trading days ago (the
            1-month part is dropped). Same filters as the bot.
  sectorcap At most 3 of the 10 holdings from one GICS sector. A name that
            would break the cap is skipped and the next in the ranking (up to
            rank 20) is bought instead. Holdings are not force-sold for it.
  invvol    New buys are sized by 1 / volatility (63-day daily returns) over
            the 10 target names, instead of equal weight; one name at most 20%.

Also: all three together, and all three with the S&P 500 200-day brake.
No parameter was tuned; each is the common textbook form.

The fair comparison with the Nasdaq-100 (QQQ) is "net if sold": the strategy
pays tax every year, buy-and-hold pays once at the end, so both are compared
after selling everything and paying the tax.

Writes invest/research/variants/out/results.json and results.md.
"""
import json
import math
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
SECTOR_CAP = 3
VOL_DAYS = 63
MAX_W = 0.20

BASE = dict(universe=True, nextday=True, tax=True, brake=False,
            skip1m=False, sectorcap=False, invvol=False)
VARIANTS = [
    ("reliable", {}),
    ("skip1m", dict(skip1m=True)),
    ("sectorcap", dict(sectorcap=True)),
    ("invvol", dict(invvol=True)),
    ("all3", dict(skip1m=True, sectorcap=True, invvol=True)),
    ("all3+brake", dict(skip1m=True, sectorcap=True, invvol=True, brake=True)),
]


# ---------------------------------------------------------------- scoring ---

def score_skip1m(closes, vols, i, cfg):
    """Same filters as core.score_at, score measured up to one month ago."""
    rows = []
    for sym, c in closes.items():
        r63 = core._ret(c, i, 63)
        a, b = core._ret(c, i - 21, 63), core._ret(c, i - 21, 126)
        if r63 is None or a is None or b is None:
            continue
        window = [x for x in c[i - 49:i + 1] if x is not None]
        if len(window) < 50:
            continue
        sma50 = sum(window) / 50
        dollar_vol = sum((c[j] or 0) * vols[sym][j] for j in range(i - 19, i + 1)) / 20
        if c[i] < sma50 or r63 <= 0 or dollar_vol < cfg["min_dollar_volume"]:
            continue
        rows.append({"symbol": sym, "score": 0.625 * a + 0.375 * b})
    rows.sort(key=lambda r: r["score"], reverse=True)
    return rows


def vol_at(c, i):
    rs = []
    for j in range(i - VOL_DAYS + 1, i + 1):
        if j - 1 >= 0 and c[j] and c[j - 1]:
            rs.append(c[j] / c[j - 1] - 1)
    if len(rs) < 40:
        return None
    mu = sum(rs) / len(rs)
    return math.sqrt(sum((r - mu) ** 2 for r in rs) / (len(rs) - 1))


def inv_vol_weights(m, names, i):
    inv = {}
    for s in names:
        v = vol_at(m.close[s], i)
        inv[s] = 1 / v if v else None
    known = [x for x in inv.values() if x]
    fill = (sum(known) / len(known)) if known else 1.0
    raw = {s: (x or fill) for s, x in inv.items()}
    w = {s: x / sum(raw.values()) for s, x in raw.items()}
    for _ in range(10):  # cap one name at MAX_W, spread the rest
        over = {s for s, x in w.items() if x > MAX_W + 1e-12}
        if not over:
            break
        extra = sum(w[s] - MAX_W for s in over)
        free = [s for s in w if s not in over]
        tot = sum(w[s] for s in free)
        for s in over:
            w[s] = MAX_W
        for s in free:
            w[s] += extra * w[s] / tot if tot else 0
    return w


# ----------------------------------------------------------------- engine ---

def run(m, opts, start_i, pool, cfg, sectors):
    """rb.run with the three tweaks added (rb.run itself is unchanged)."""
    fee, top_n, keep_n = cfg["fee_rate"], cfg["top_n"], cfg["keep_rank"]
    st = {"cash": cfg["start_capital_ils"] / m.fx[start_i], "pos": {}, "days": None,
          "year": None, "gain": 0.0, "paid": 0.0, "tax": 0.0, "fees": 0.0, "trades": 0}
    curve, risk_on = [], []
    cap_skips, unknown_sector_buys, buys_total = 0, 0, 0
    end_i = len(m.cal) - 1

    def px_exec(s, i, at_open):
        if at_open and m.fresh[s][i] and m.open[s][i]:
            return m.open[s][i]
        return m.close[s][i]

    def value(i, at_open=False):
        return st["cash"] + sum(p["sh"] * px_exec(s, i, at_open) for s, p in st["pos"].items())

    def sell(s, i, px):
        p = st["pos"].pop(s)
        amt = p["sh"] * px
        f = amt * fee
        st["cash"] += amt - f
        st["fees"] += f
        st["trades"] += 1
        if opts["tax"]:
            fx = m.fx[i]
            yr = m.cal[i][:4]
            if yr != st["year"]:
                st["year"], st["gain"], st["paid"] = yr, 0.0, 0.0
            st["gain"] += (amt - f) * fx - p["cost_ils"]
            owed = rb.TAX * max(st["gain"], 0.0)
            delta = owed - st["paid"]
            st["cash"] -= delta / fx
            st["paid"] = owed
            st["tax"] += delta

    def buy(s, i, px, budget):
        f = budget * fee
        st["cash"] -= budget + f
        st["fees"] += f
        st["trades"] += 1
        st["pos"][s] = {"sh": budget / px, "peak": px, "cost_ils": (budget + f) * m.fx[i]}

    def execute(dec, i, at_open):
        for s in dec["sell"]:
            if s in st["pos"]:
                sell(s, i, px_exec(s, i, at_open))
        if dec["buy"] is None:
            return
        total = value(i, at_open)
        slots = top_n - len(st["pos"])
        buys = [s for s in dec["buy"] if s not in st["pos"]]
        for s in buys[:max(slots, 0)]:
            w = dec["w"].get(s, 1 / top_n) if dec.get("w") else 1 / top_n
            budget = min(total * w, st["cash"] / (1 + fee))
            if budget <= total * 0.002:
                break
            px = px_exec(s, i, at_open)
            if not px:
                continue
            buy(s, i, px, budget)

    pending = None
    for i in range(start_i, end_i + 1):
        if pending is not None:
            execute(pending, i, True)
            pending = None
        for s in list(st["pos"]):
            if i > m.last_bar[s] and m.last_bar[s] < end_i - 5:
                sell(s, i, m.close[s][i])
        sells = []
        for s, p in st["pos"].items():
            px = m.close[s][i]
            p["peak"] = max(p["peak"], px)
            if px <= p["peak"] * (1 - cfg["trail_stop_pct"]):
                sells.append(s)
        on = True
        if opts["brake"]:
            on = m.spx_ma[i] is None or m.spx[i] >= m.spx_ma[i]
        risk_on.append(on)
        dec = {"sell": sells, "buy": None}
        if not on:
            dec["sell"] = list(st["pos"])
            st["days"] = None
        else:
            due = st["days"] is None or st["days"] + 1 >= cfg["rebalance_days"]
            st["days"] = 0 if due else st["days"] + 1
            if due:
                names = rb.pit_universe(m, pool, i)
                cl = {s: m.close[s] for s in names}
                vo = {s: m.vol[s] for s in names}
                ranking = score_skip1m(cl, vo, i, cfg) if opts["skip1m"] else core.score_at(cl, vo, i, cfg)
                if ranking:
                    ranked = [r["symbol"] for r in ranking]
                    keep = set(ranked[:keep_n])
                    held = [s for s in st["pos"] if s not in sells]
                    kept = [s for s in held if s in keep]
                    dec["sell"] = sells + [s for s in held if s not in keep]
                    slots = top_n - len(kept)
                    if opts["sectorcap"]:
                        count = {}
                        for s in kept:
                            g = sectors.get(s)
                            if g:
                                count[g] = count.get(g, 0) + 1
                        new = []
                        for s in ranked[:keep_n]:
                            if len(new) >= slots:
                                break
                            if s in kept:
                                continue
                            g = sectors.get(s)
                            if g and count.get(g, 0) >= SECTOR_CAP:
                                cap_skips += 1
                                continue
                            if g:
                                count[g] = count.get(g, 0) + 1
                            new.append(s)
                    else:
                        new = [s for s in ranked[:top_n] if s not in kept][:slots]
                    buys_total += len(new)
                    unknown_sector_buys += sum(1 for s in new if s not in sectors)
                    dec["buy"] = new
                    if opts["invvol"]:
                        dec["w"] = inv_vol_weights(m, kept + new, i)
        if opts["nextday"]:
            if i < end_i:
                pending = dec
        else:
            execute(dec, i, False)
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
            "fees_usd": st["fees"], "trades": st["trades"], "risk_on": risk_on,
            "cap_skips": cap_skips, "buys": buys_total, "unknown_sector_buys": unknown_sector_buys}


# ------------------------------------------------------------------- main ---

def net_cagr(net, start, n_days):
    return (net / start) ** (252 / max(n_days - 1, 1)) - 1


def evaluate(m, pool, cfg, sectors):
    res = {"data_to": m.cal[-1], "windows": {}}
    for wname, wstart in rb.WINDOWS.items():
        si = m.idx(wstart)
        dates = m.cal[si:]
        start = cfg["start_capital_ils"]
        w = {"from": dates[0], "to": dates[-1], "variants": {}, "bench": {}}
        for name, extra in VARIANTS:
            opts = dict(BASE, **extra)
            t0 = time.time()
            r = run(m, opts, si, pool, cfg, sectors)
            s = rb.stats(r["curve"], dates, start)
            s.update({"net_after_selling_ils": r["net_end_ils"],
                      "net_cagr": net_cagr(r["net_end_ils"], start, len(dates)),
                      "tax_paid_ils": r["tax_ils"], "trades": r["trades"],
                      "cap_skips": r["cap_skips"], "buys": r["buys"],
                      "unknown_sector_buys": r["unknown_sector_buys"]})
            if opts["brake"]:
                s["brake"] = rb.brake_report(m, r["risk_on"], si)
            w["variants"][name] = {"stats": s, "curve": r["curve"]}
            print("%-14s %-11s net CAGR %+6.1f%%  maxDD %6.1f%%  (%.0fs)" % (
                wname, name, s["net_cagr"] * 100, s["max_drawdown"] * 100, time.time() - t0), flush=True)
        for b in ("SPY", "QQQ"):
            c = [m.close[b][k] * m.fx[k] for k in range(si, len(m.cal))]
            c = [v / c[0] * start for v in c]
            s = rb.stats(c, dates, start)
            s["net_after_selling_ils"] = c[-1] - rb.TAX * max(c[-1] - start, 0)
            s["net_cagr"] = net_cagr(s["net_after_selling_ils"], start, len(dates))
            w["bench"][b] = {"stats": s, "curve": c}
        q = w["bench"]["QQQ"]["stats"]
        for v in w["variants"].values():
            s = v["stats"]
            s["beats_qqq_net"] = s["net_cagr"] > q["net_cagr"]
            s["dd_within_25"] = s["max_drawdown"] >= -0.25
        res["windows"][wname] = w
    return res


def main():
    cfg = core.load_config()
    pool = rb.load_pool()
    with open(os.path.join(OUT, "sectors.json"), encoding="utf-8") as f:
        sectors = json.load(f)["sectors"]
    want = sorted(set(pool) | {"SPY", "QQQ"})
    print("fetching %d symbols since 2014 ..." % len(want), flush=True)
    raw, _missing = rb.get_data(want)
    spx = rb.fetch("^GSPC") or raw["SPY"]
    fx = {d: v[1] for d, v in rb.fetch("USDILS=X").items()}
    m = rb.Market(raw, spx, fx)
    pool_ok = [s for s in pool if s in raw]
    print("pool with data: %d of %d; sectors known for %d" % (
        len(pool_ok), len(pool), sum(1 for s in pool_ok if s in sectors)), flush=True)
    res = evaluate(m, pool_ok, cfg, sectors)
    res.update({"generated": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()),
                "pool_with_data": len(pool_ok),
                "sectors_known_in_pool": sum(1 for s in pool_ok if s in sectors)})
    save(res, m)


def save(res, m):
    os.makedirs(OUT, exist_ok=True)
    slim = json.loads(json.dumps(res))
    for w in slim["windows"].values():
        step = max(1, len(w["variants"]["reliable"]["curve"]) // 300)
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
    lines = ["# Rule variants on the reliable backtest", "",
             "data to %s, pool with data %s, sectors known %s" % (
                 res["data_to"], res.get("pool_with_data"), res.get("sectors_known_in_pool")), ""]
    for wname, w in res["windows"].items():
        lines += ["## %s: %s .. %s" % (wname, w["from"], w["to"]), "",
                  "| variant | net CAGR (after selling+tax) | net if sold (ILS) | curve CAGR | max DD | 2025 | 6m median | 6m worst | 6m losing | trades | beats QQQ net | DD<=25% |",
                  "|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for grp in ("variants", "bench"):
            for name, v in w[grp].items():
                s = v["stats"]
                lines.append("| %s | %s | %s | %s | %s | %s | %s | %s | %.0f%% | %s | %s | %s |" % (
                    name, p(s["net_cagr"]), "{:,.0f}".format(s["net_after_selling_ils"]), p(s["cagr"]),
                    p(s["max_drawdown"]), p(s["by_year"]["2025"]) if "2025" in s["by_year"] else "-",
                    p(s["median_6m"]), p(s["worst_6m"]), s["share_losing_6m"] * 100,
                    s.get("trades", "-"), {True: "yes", False: "no"}.get(s.get("beats_qqq_net"), "-"),
                    {True: "yes", False: "no"}.get(s.get("dd_within_25"), "-")))
        lines.append("")
        for name, v in w["variants"].items():
            s = v["stats"]
            if s.get("cap_skips"):
                lines.append("%s: sector cap skipped %d buys; %d of %d buys had no known sector" % (
                    name, s["cap_skips"], s["unknown_sector_buys"], s["buys"]))
        lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    main()
