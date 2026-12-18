"""A more honest backtest of the momentum rules, one fix at a time.

    python3 invest/research/reliable_backtest.py

Research only. It does not touch the bot, the paper account or any setting.
It reuses the bot's own scoring (core.score_at) and config.json, and changes
only how the past is replayed:

  universe  On each rebalance date, the stock list is the 150 most traded
            names (average dollar volume over the last 63 days) out of a broad
            pool built from index lists (see build_pool.py), using only data
            known on that date. The original uses today's hand-picked list.
  nextday   The signal is computed at the close; trades happen at the NEXT
            day's open. The original trades at the same close it measured.
  tax       Israeli 25% tax on realized gains in shekels, netted within each
            calendar year (an Israeli broker withholds on gains and refunds
            against losses in the same year). The 0.1% fee is kept as is.
  brake     Hold stocks only while the S&P 500 closed above its 200-day
            average; otherwise sell everything and wait in cash.

Variants: the original, each fix alone, reliable (universe+nextday+tax),
and all four together. Two windows: the original one (from 24.6.2022) and a
long one (from 2015). No parameter was tuned.

Writes invest/research/out/results.json and results.md.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import core  # noqa: E402
import backtest as orig_bt  # noqa: E402

OUT = HERE  # [paper3m] pool.txt sits next to this file
UA = {"User-Agent": "Mozilla/5.0 (paper-portfolio-bot research)"}
P1 = 1388534400  # 2014-01-01
TAX = 0.25
UNIVERSE_N = 150
DV_DAYS = 63
WINDOW = 126
BRAKE_MA = 200
WINDOWS = {"original_window": "2022-06-24", "long_window": "2015-01-02"}
LATE_NAMES = ["PLTR", "APP", "RKLB", "IONQ", "HOOD", "CVNA", "VST", "GEV"]


# ------------------------------------------------------------------ data ---

def fetch(symbol, tries=4):
    """Adjusted open/close and volume since 2014 from Yahoo's chart API."""
    url = ("https://query1.finance.yahoo.com/v8/finance/chart/%s?period1=%d&period2=%d"
           "&interval=1d&includeAdjustedClose=true"
           % (urllib.parse.quote(symbol), P1, int(time.time()) + 86400))
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=25) as r:
                js = json.load(r)
            res = (js.get("chart") or {}).get("result")
            if not res:
                return None
            res = res[0]
            ts = res.get("timestamp") or []
            q = res["indicators"]["quote"][0]
            adj = (res["indicators"].get("adjclose") or [{}])[0].get("adjclose") or q.get("close")
            off = (res.get("meta") or {}).get("gmtoffset", 0) or 0
            out, ratio = {}, 1.0
            for t, o, c, a, v in zip(ts, q.get("open") or [], q.get("close") or [], adj or [],
                                      q.get("volume") or []):
                if c in (None, 0):
                    continue
                # [paper3m] Yahoo sometimes leaves the newest adjusted close
                # empty overnight; scale the raw close like the day before.
                if a is None:
                    a = c * ratio
                ratio = a / c
                d = time.strftime("%Y-%m-%d", time.gmtime(t + off))
                f = a / c
                out[d] = ((o or c) * f, a, float(v or 0))
            return out or None
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            time.sleep(8 if e.code == 429 else 2 * (attempt + 1))
        except Exception:
            time.sleep(2 * (attempt + 1))
    return None


def load_pool():
    with open(os.path.join(OUT, "pool.txt"), encoding="utf-8") as f:
        return [ln.strip() for ln in f if ln.strip() and not ln.startswith("#")]


def get_data(symbols):
    raw, missing = {}, []
    for k, s in enumerate(symbols):
        d = fetch(s)
        if d:
            raw[s] = d
        else:
            missing.append(s)
        if k % 100 == 0:
            print("  fetched %d/%d" % (k, len(symbols)), flush=True)
        time.sleep(0.12)
    return raw, missing


class Market:
    """Everything on one calendar: the S&P 500 ETF's trading days."""

    def __init__(self, raw, spx, fx):
        self.cal = sorted(raw["SPY"])
        n = len(self.cal)
        self.syms = sorted(raw)
        self.open, self.close, self.vol, self.fresh = {}, {}, {}, {}
        for s in self.syms:
            r = raw[s]
            o, c, v, fr = [None] * n, [None] * n, [0.0] * n, [False] * n
            last = None
            for i, d in enumerate(self.cal):
                if d in r:
                    o[i], c[i], v[i] = r[d]
                    fr[i] = True
                    last = c[i]
                else:
                    c[i] = last
            self.open[s], self.close[s], self.vol[s], self.fresh[s] = o, c, v, fr
        # history length and cumulative dollar volume for the universe ranking
        self.last_bar = {s: max((i for i in range(n) if self.fresh[s][i]), default=-1) for s in self.syms}
        self.nbars, self.cumdv = {}, {}
        for s in self.syms:
            nb, cd, cnt, acc = [0] * n, [0.0] * n, 0, 0.0
            for i in range(n):
                if self.fresh[s][i]:
                    cnt += 1
                    acc += self.close[s][i] * self.vol[s][i]
                nb[i], cd[i] = cnt, acc
            self.nbars[s], self.cumdv[s] = nb, cd
        self.fx = self._ffill(fx)
        spx_c = self._ffill({d: v[1] for d, v in spx.items()})
        self.spx = spx_c
        self.spx_ma = [None] * n
        for i in range(BRAKE_MA - 1, n):
            self.spx_ma[i] = sum(spx_c[i - BRAKE_MA + 1:i + 1]) / BRAKE_MA

    def _ffill(self, m):
        out, last = [], None
        for d in self.cal:
            if d in m:
                last = m[d] if not isinstance(m[d], tuple) else m[d][1]
            out.append(last)
        first = next(x for x in out if x is not None)
        return [first if x is None else x for x in out]

    def idx(self, date):
        return next(i for i, d in enumerate(self.cal) if d >= date)


# -------------------------------------------------------------- universe ---

def pit_universe(m, pool, i):
    rows = []
    for s in pool:
        if s not in m.fresh or not m.fresh[s][i] or m.nbars[s][i] < 127:
            continue
        j = i - DV_DAYS
        dv = (m.cumdv[s][i] - (m.cumdv[s][j] if j >= 0 else 0.0)) / DV_DAYS
        rows.append((dv, s))
    rows.sort(reverse=True)
    return [s for _, s in rows[:UNIVERSE_N]]


# ---------------------------------------------------------------- engine ---

def run(m, opts, start_i, fixed, pool, cfg):
    """Replay the bot's rules (same as core.step) with the chosen fixes."""
    fee, top_n, keep_n = cfg["fee_rate"], cfg["top_n"], cfg["keep_rank"]
    st = {"cash": cfg["start_capital_ils"] / m.fx[start_i], "pos": {}, "days": None,
          "year": None, "gain": 0.0, "paid": 0.0, "tax": 0.0, "fees": 0.0, "trades": 0}
    curve, risk_on, pit_seen = [], [], {}
    end_i = len(m.cal) - 1

    def px_close(s, i):
        return m.close[s][i]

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
            owed = TAX * max(st["gain"], 0.0)
            delta = owed - st["paid"]
            st["cash"] -= delta / fx
            st["paid"] = owed
            st["tax"] += delta * 1.0  # in ILS

    def buy(s, i, px, budget):
        sh = budget / px
        f = budget * fee
        st["cash"] -= budget + f
        st["fees"] += f
        st["trades"] += 1
        st["pos"][s] = {"sh": sh, "peak": px, "cost_ils": (budget + f) * m.fx[i]}

    def execute(dec, i, at_open):
        for s in dec["sell"]:
            if s in st["pos"]:
                sell(s, i, px_exec(s, i, at_open))
        if dec["buy"] is None:
            return
        total = value(i, at_open)
        target = total / top_n
        slots = top_n - len(st["pos"])
        buys = [s for s in dec["buy"] if s not in st["pos"]]
        for s in buys[:max(slots, 0)]:
            budget = min(target, st["cash"] / (1 + fee))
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
        # a holding whose data stopped (delisted/merged): cash out at last price
        for s in list(st["pos"]):
            if i > m.last_bar[s] and m.last_bar[s] < end_i - 5:
                sell(s, i, px_close(s, i))
        # --- decisions at the close of day i (same rules as core.step) ---
        sells = []
        for s, p in st["pos"].items():
            px = px_close(s, i)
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
                names = pit_universe(m, pool, i) if opts["universe"] else \
                    [s for s in fixed if s in m.fresh and m.fresh[s][i]]
                if opts["universe"]:
                    for s in names:
                        pit_seen.setdefault(s, m.cal[i])
                cl = {s: m.close[s] for s in names}
                vo = {s: m.vol[s] for s in names}
                ranking = core.score_at(cl, vo, i, cfg)
                if ranking:
                    keep = {r["symbol"] for r in ranking[:keep_n]}
                    held = [s for s in st["pos"] if s not in sells]
                    dec["sell"] = sells + [s for s in held if s not in keep]
                    dec["buy"] = [r["symbol"] for r in ranking[:top_n]]
        if opts["nextday"]:
            if i < end_i:
                pending = dec
        else:
            execute(dec, i, False)
        curve.append(value(i) * m.fx[i])

    # what you would keep if you sold everything at the last close
    net = st["cash"]
    gain = st["gain"] if st["year"] == m.cal[-1][:4] else 0.0
    paid = st["paid"] if st["year"] == m.cal[-1][:4] else 0.0
    for s, p in st["pos"].items():
        amt = p["sh"] * px_close(s, end_i)
        f = amt * fee
        net += amt - f
        gain += (amt - f) * m.fx[end_i] - p["cost_ils"]
    if opts["tax"]:
        net -= (TAX * max(gain, 0.0) - paid) / m.fx[end_i]
    return {"curve": curve, "net_end_ils": net * m.fx[end_i], "tax_ils": st["tax"],
            "fees_usd": st["fees"], "trades": st["trades"], "risk_on": risk_on,
            "pit_first_seen": {s: pit_seen[s] for s in LATE_NAMES if s in pit_seen},
            # [paper3m] holdings at the last close and the decision made at that close
            "final_pos": {s: {"value_usd": p["sh"] * px_close(s, end_i),
                              "from_peak": px_close(s, end_i) / p["peak"] - 1}
                          for s, p in st["pos"].items()},
            "final_cash_usd": st["cash"], "pending": dec}


# ----------------------------------------------------------------- stats ---

def stats(curve, dates, start_ils):
    rets = sorted(curve[k + WINDOW] / curve[k] - 1 for k in range(len(curve) - WINDOW))
    peak, mdd = curve[0], 0.0
    for v in curve:
        peak = max(peak, v)
        mdd = min(mdd, v / peak - 1)
    years = (len(curve) - 1) / 252
    by_year = {}
    last_of = {}
    for d, v in zip(dates, curve):
        last_of[d[:4]] = v
    prev = start_ils
    for y in sorted(last_of):
        by_year[y] = last_of[y] / prev - 1
        prev = last_of[y]
    return {
        "total": curve[-1] / start_ils - 1,
        "cagr": (curve[-1] / start_ils) ** (1 / years) - 1,
        "max_drawdown": mdd,
        "by_year": by_year,
        "median_6m": rets[len(rets) // 2],
        "worst_6m": rets[0],
        "best_6m": rets[-1],
        "share_losing_6m": sum(r < 0 for r in rets) / len(rets),
        "share_x10_6m": sum(r >= 9 for r in rets) / len(rets),
    }


def brake_report(m, risk_on, start_i):
    """Episodes in cash, what the S&P 500 did meanwhile, and the rebound missed."""
    eps, k = [], 0
    n = len(risk_on)
    while k < n:
        if risk_on[k]:
            k += 1
            continue
        a = k
        while k < n and not risk_on[k]:
            k += 1
        i0, i1 = start_i + a, start_i + min(k, n - 1)
        low = min(m.spx[i0:i1 + 1])
        eps.append({"off": m.cal[i0], "on": m.cal[i1] if k < n else None,
                    "days": k - a,
                    "spx_change": m.spx[i1] / m.spx[i0] - 1,
                    "missed_from_low": m.spx[i1] / low - 1})
    days_off = sum(1 for x in risk_on if not x)
    return {"episodes": eps, "switches": len(eps), "share_days_in_cash": days_off / n,
            "spx_change_while_out_compounded": _prod([1 + e["spx_change"] for e in eps]) - 1}


def _prod(xs):
    p = 1.0
    for x in xs:
        p *= x
    return p


# ------------------------------------------------------------------ main ---

VARIANTS = [
    ("original", dict(universe=False, nextday=False, tax=False, brake=False)),
    ("+universe", dict(universe=True, nextday=False, tax=False, brake=False)),
    ("+nextday", dict(universe=False, nextday=True, tax=False, brake=False)),
    ("+tax", dict(universe=False, nextday=False, tax=True, brake=False)),
    ("+brake", dict(universe=False, nextday=False, tax=False, brake=True)),
    ("reliable", dict(universe=True, nextday=True, tax=True, brake=False)),
    ("reliable+brake", dict(universe=True, nextday=True, tax=True, brake=True)),
]


def main():
    cfg = core.load_config()
    fixed = core.load_universe()
    pool = load_pool()
    want = sorted(set(fixed) | set(pool) | {"SPY", "QQQ"})
    print("fetching %d symbols since 2014 ..." % len(want), flush=True)
    raw, missing = get_data(want)
    spx = fetch("^GSPC") or raw["SPY"]
    fxr = fetch("USDILS=X")
    fx = {d: v[1] for d, v in fxr.items()}
    m = Market(raw, spx, fx)
    pool_ok = [s for s in pool if s in raw]
    print("pool with data: %d of %d; missing (delisted/renamed): %d"
          % (len(pool_ok), len(pool), len([s for s in pool if s not in raw])))

    results = {"generated": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()),
               "data_to": m.cal[-1], "pool_size": len(pool), "pool_with_data": len(pool_ok),
               "pool_missing": [s for s in pool if s not in raw],
               "fixed_universe_missing": [s for s in fixed if s not in raw],
               "windows": {}}
    for wname, wstart in WINDOWS.items():
        si = m.idx(wstart)
        dates = m.cal[si:]
        start_ils = cfg["start_capital_ils"]
        w = {"from": dates[0], "to": dates[-1], "variants": {}, "bench": {}}
        for name, opts in VARIANTS:
            t0 = time.time()
            r = run(m, opts, si, fixed, pool_ok, cfg)
            s = stats(r["curve"], dates, start_ils)
            s.update({"net_after_selling_ils": r["net_end_ils"], "tax_paid_ils": r["tax_ils"],
                      "trades": r["trades"], "fees_usd_per_start_usd":
                      r["fees_usd"] / (start_ils / m.fx[si])})
            if opts["brake"]:
                s["brake"] = brake_report(m, r["risk_on"], si)
            if r["pit_first_seen"]:
                s["late_names_first_in_universe"] = r["pit_first_seen"]
            w["variants"][name] = {"stats": s, "curve": r["curve"]}
            print("%-12s %-15s total %+8.1f%%  CAGR %+6.1f%%  maxDD %6.1f%%  (%.0fs)" % (
                wname, name, s["total"] * 100, s["cagr"] * 100, s["max_drawdown"] * 100,
                time.time() - t0), flush=True)
        for b in ("SPY", "QQQ"):
            c = [m.close[b][k] * m.fx[k] for k in range(si, len(m.cal))]
            c = [v / c[0] * start_ils for v in c]
            s = stats(c, dates, start_ils)
            s["net_after_selling_ils"] = c[-1] - TAX * max(c[-1] - start_ils, 0)
            w["bench"][b] = {"stats": s, "curve": c}
        # check: our engine in "original" mode vs the bot's own backtest code
        if wname == "original_window":
            names = [s for s in fixed if s in raw]
            closes = {s: m.close[s] for s in names}
            vols = {s: m.vol[s] for s in names}
            c_core, _ = orig_bt.simulate(m.cal, closes, vols, cfg, si)
            ours = w["variants"]["original"]["curve"]
            k_end = len(ours) - 1
            w["check_vs_core"] = {
                "core_total_usd": c_core[-1] / c_core[0] - 1,
                "ours_total_usd": (ours[k_end] / m.fx[si + k_end]) / (ours[0] / m.fx[si]) - 1}
            print("check vs core.step:", w["check_vs_core"])
        results["windows"][wname] = w

    os.makedirs(OUT, exist_ok=True)
    slim = json.loads(json.dumps(results))
    for w in slim["windows"].values():
        step = max(1, len(w["variants"]["original"]["curve"]) // 300)
        dates = [d for d in m.cal if d >= w["from"]]
        w["curve_dates"] = dates[::step]
        for grp in ("variants", "bench"):
            for v in w[grp].values():
                v["curve"] = [round(x / v["curve"][0], 4) for x in v["curve"][::step]]
    with open(os.path.join(OUT, "results.json"), "w", encoding="utf-8") as f:
        json.dump(slim, f, indent=1)
    with open(os.path.join(OUT, "results.md"), "w", encoding="utf-8") as f:
        f.write(markdown(results))
    print(markdown(results))


def pct(x):
    return "%+.1f%%" % (x * 100)


def markdown(res):
    lines = ["# Reliable backtest results", "", "data to %s, pool %d (with data %d)" % (
        res["data_to"], res["pool_size"], res["pool_with_data"]), ""]
    for wname, w in res["windows"].items():
        lines += ["## %s: %s .. %s" % (wname, w["from"], w["to"]), "",
                  "| variant | total | CAGR | max DD | 2025 | 6m median | 6m worst | 6m best | 6m losing | net if sold (ILS) |",
                  "|---|---|---|---|---|---|---|---|---|---|"]
        rows = list(w["variants"].items()) + list(w["bench"].items())
        for name, v in rows:
            s = v["stats"]
            lines.append("| %s | %s | %s | %s | %s | %s | %s | %s | %.0f%% | %s |" % (
                name, pct(s["total"]), pct(s["cagr"]), pct(s["max_drawdown"]),
                pct(s["by_year"]["2025"]) if "2025" in s["by_year"] else "-",
                pct(s["median_6m"]), pct(s["worst_6m"]), pct(s["best_6m"]),
                s["share_losing_6m"] * 100, "{:,.0f}".format(s["net_after_selling_ils"])))
        lines.append("")
        for name, v in w["variants"].items():
            if "brake" in v["stats"]:
                b = v["stats"]["brake"]
                lines.append("brake (%s): %d switches, %.0f%% of days in cash, S&P 500 change while out %s"
                             % (name, b["switches"], b["share_days_in_cash"] * 100,
                                pct(b["spx_change_while_out_compounded"])))
        if "check_vs_core" in w:
            lines.append("check vs core.step: %s" % w["check_vs_core"])
        lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    main()
