"""ETF strategies vs QQQ and SPY buy-and-hold. Research only.

    python3 invest/research/etf/etf_strategies.py

Never trades and never touches the bot, its data or its settings.
Same honest method as reliable_backtest.py:
  * the signal is read at a day's close, the trade happens at the NEXT open
  * 0.1% fee on every buy and sell
  * Israeli 25% tax on realized gains in shekels, netted per calendar year,
    with a year's net loss carried forward to later years
  * the end figure is what is left after selling everything and paying tax,
    and the two indexes are taxed the same way (once, at the end)

Strategies (all published rules, no parameter tuned here):
  trend_qqq    QQQ while QQQ closes above its 200-day average at month end,
               otherwise IEF (Treasury bonds, cash before IEF existed)
  trend_qld    same switch, but holds QLD (2x Nasdaq-100) when risk-on
  gem          Antonacci's dual momentum: SPY or EFA, whichever rose more over
               12 months, while SPY beats short Treasuries (SHY); else AGG
  sectors      the 3 strongest of the 9 sector ETFs (average of 3/6/12-month
               return), equal weight, while SPY is above its 200-day average;
               otherwise IEF
  gtaa5        Faber: SPY, EFA, IEF, VNQ, DBC, 20% each, each held only while
               above its 10-month (210-day) average, otherwise that slice in SHY

Robustness: the same rules on sub-periods, other average lengths (100-250),
daily instead of monthly checks, and a synthetic 2x/3x Nasdaq built from QQQ
(with fund cost and borrowing at the T-bill rate) to reach back to 2000.

Writes invest/research/etf/out/results.json and results.md.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "out")
UA = {"User-Agent": "Mozilla/5.0 (paper-portfolio-bot research)"}
P1 = 915148800  # 1999-01-01
TAX = 0.25
FEE = 0.001
START_ILS = 100000.0
ETFS = ["SPY", "QQQ", "QLD", "IEF", "SHY", "AGG", "EFA", "VNQ", "DBC",
        "XLB", "XLE", "XLF", "XLI", "XLK", "XLP", "XLU", "XLV", "XLY"]
SECTORS = ["XLB", "XLE", "XLF", "XLI", "XLK", "XLP", "XLU", "XLV", "XLY"]
WINDOWS = {"main": "2006-07-03", "long": "2000-01-03"}
SUBS = [("2000-01-03", "2006-06-30"), ("2006-07-03", "2012-12-31"),
        ("2013-01-02", "2019-12-31"), ("2020-01-02", "2099-12-31")]


# ------------------------------------------------------------------ data ---

def fetch(symbol, tries=4):
    """{date: (adjusted open, adjusted close)} since 1999 from Yahoo."""
    url = ("https://query1.finance.yahoo.com/v8/finance/chart/%s?period1=%d&period2=%d"
           "&interval=1d&includeAdjustedClose=true"
           % (urllib.parse.quote(symbol), P1, int(time.time()) + 86400))
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=25) as r:
                js = json.load(r)
            res = ((js.get("chart") or {}).get("result") or [None])[0]
            if not res:
                return None
            ts = res.get("timestamp") or []
            q = res["indicators"]["quote"][0]
            adj = (res["indicators"].get("adjclose") or [{}])[0].get("adjclose") or q.get("close")
            off = (res.get("meta") or {}).get("gmtoffset", 0) or 0
            out, ratio = {}, 1.0
            for t, o, c, a in zip(ts, q.get("open") or [], q.get("close") or [], adj or []):
                if c in (None, 0):
                    continue
                # [paper3m] same fallback as in reliable_backtest.fetch
                if a is None:
                    a = c * ratio
                ratio = a / c
                d = time.strftime("%Y-%m-%d", time.gmtime(t + off))
                f = a / c
                out[d] = ((o or c) * f, a)
            return out or None
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            time.sleep(2 * (attempt + 1))
        except Exception:
            time.sleep(2 * (attempt + 1))
    return None


class Market:
    def __init__(self, raw, fx, irx):
        self.cal = sorted(raw["SPY"])
        n = len(self.cal)
        self.open, self.close, self.first = {}, {}, {}
        for s, r in raw.items():
            o, c, last, first = [None] * n, [None] * n, None, None
            for i, d in enumerate(self.cal):
                if d in r:
                    o[i], c[i] = r[d]
                    last = c[i]
                    if first is None:
                        first = i
                else:
                    c[i] = last
            self.open[s], self.close[s], self.first[s] = o, c, (first if first is not None else n)
        self.fx = self._ffill(fx)
        self.irx = self._ffill(irx)

    def _ffill(self, m):
        out, last = [], None
        for d in self.cal:
            if d in m:
                last = m[d]
            out.append(last)
        first = next((x for x in out if x is not None), None)
        return [first if x is None else x for x in out]

    def add_levered(self, name, base, lev, cost):
        """Daily-reset leveraged copy of `base`, less fund cost and borrowing."""
        c0, o0 = self.close[base], self.open[base]
        n = len(self.cal)
        c, o = [None] * n, [None] * n
        st = self.first[base]
        c[st] = o[st] = 100.0
        for i in range(st + 1, n):
            r = c0[i] / c0[i - 1] - 1
            borrow = (lev - 1) * (self.irx[i - 1] or 0) / 100.0
            c[i] = c[i - 1] * (1 + lev * r - (borrow + cost) / 252.0)
            gap = (o0[i] / c0[i - 1] - 1) if o0[i] else 0.0
            o[i] = c[i - 1] * (1 + lev * gap)
        self.close[name], self.open[name], self.first[name] = c, o, st

    def idx(self, date):
        return next(i for i, d in enumerate(self.cal) if d >= date)

    def has(self, s, i, look=0):
        return s in self.first and self.first[s] <= i - look


# ------------------------------------------------------------ strategies ---

def ret(m, s, i, n):
    return m.close[s][i] / m.close[s][i - n] - 1


def sma(m, s, i, n):
    return sum(m.close[s][i - n + 1:i + 1]) / n


def month_end(m, i):
    return i + 1 < len(m.cal) and m.cal[i + 1][:7] != m.cal[i][:7]


def safe(m, i, pref=("IEF",)):
    for s in pref:
        if m.has(s, i):
            return {s: 1.0}
    return {}


def make_trend(on_asset, signal="QQQ", ma=200, freq="M", off=("IEF",)):
    def f(m, i):
        if freq == "M" and not month_end(m, i):
            return None
        if not m.has(signal, i, ma) or not m.has(on_asset, i):
            return "skip"
        if m.close[signal][i] > sma(m, signal, i, ma):
            return {on_asset: 1.0}
        return safe(m, i, off)
    return f


def make_gem(stock="SPY"):
    def f(m, i):
        if not month_end(m, i):
            return None
        need = [stock, "EFA", "SHY", "AGG"]
        if not all(m.has(s, i, 252) for s in need):
            return "skip"
        if ret(m, stock, i, 252) > ret(m, "SHY", i, 252):
            return {stock if ret(m, stock, i, 252) >= ret(m, "EFA", i, 252) else "EFA": 1.0}
        return {"AGG": 1.0}
    return f


def make_sectors(top=3):
    def f(m, i):
        if not month_end(m, i):
            return None
        if not all(m.has(s, i, 252) for s in SECTORS) or not m.has("SPY", i, 200):
            return "skip"
        if m.close["SPY"][i] <= sma(m, "SPY", i, 200):
            return safe(m, i)
        sc = sorted(SECTORS, key=lambda s: -(ret(m, s, i, 63) + ret(m, s, i, 126) + ret(m, s, i, 252)) / 3)
        return {s: 1.0 / top for s in sc[:top]}
    return f


def make_gtaa5():
    assets = ["SPY", "EFA", "IEF", "VNQ", "DBC"]

    def f(m, i):
        if not month_end(m, i):
            return None
        if not m.has("SHY", i) or not m.has("SPY", i, 210):
            return "skip"
        w = {}
        for s in assets:
            k = s if (m.has(s, i, 210) and m.close[s][i] > sma(m, s, i, 210)) else "SHY"
            w[k] = w.get(k, 0) + 0.2
        return w
    return f


def realized_vol(m, s, i, n=21):
    rs = [m.close[s][k] / m.close[s][k - 1] - 1 for k in range(i - n + 1, i + 1)]
    mu = sum(rs) / n
    return (sum((r - mu) ** 2 for r in rs) / (n - 1) * 252) ** 0.5


def make_voltarget(target=0.15, lev="QLD", freq="W", trend=False, cap=2.0):
    """Volatility-managed Nasdaq (Moreira & Muir 2017 style): exposure to the
    Nasdaq-100 = target / last month's volatility, up to `cap` (QQQ plus the 2x
    fund), the rest in IEF. With trend=True, IEF only while QQQ is below its
    200-day average."""
    def f(m, i):
        if freq == "M" and not month_end(m, i):
            return None
        if freq == "W" and (i % 5 or i < 0):
            return None
        if not m.has("QQQ", i, 200) or not m.has(lev, i):
            return "skip"
        if trend and m.close["QQQ"][i] <= sma(m, "QQQ", i, 200):
            return safe(m, i)
        e = min(target / max(realized_vol(m, "QQQ", i), 1e-6), cap)
        if e <= 1:
            w = {"QQQ": e}
            rest = 1 - e
        else:
            w = {lev: e - 1, "QQQ": 2 - e}
            rest = 0.0
        if rest > 0.01:
            for k, v in safe(m, i).items():
                w[k] = rest * v
        return w
    return f


def make_hold(s):
    def f(m, i):
        return {s: 1.0} if m.has(s, i) else "skip"
    return f


# ---------------------------------------------------------------- engine ---

def run(m, strat, start_i, tax=True):
    n = len(m.cal)
    st = {"cash": START_ILS / m.fx[start_i], "pos": {}, "year": m.cal[start_i][:4],
          "gain": 0.0, "paid": 0.0, "carry": 0.0, "tax": 0.0, "trades": 0}
    curve, usd, pending, started, held_on = [], [], None, False, 0

    def px(s, i, at_open):
        if at_open and m.open[s][i]:
            return m.open[s][i]
        return m.close[s][i]

    def value(i, at_open=False):
        return st["cash"] + sum(p["sh"] * px(s, i, at_open) for s, p in st["pos"].items())

    def roll_year(i):
        y = m.cal[i][:4]
        if y != st["year"]:
            st["carry"] = max(st["carry"] - st["gain"], 0.0)
            st["year"], st["gain"], st["paid"] = y, 0.0, 0.0

    def sell(s, i, sh, p):
        pos = st["pos"][s]
        frac = sh / pos["sh"]
        amt = sh * p
        f = amt * FEE
        st["cash"] += amt - f
        st["trades"] += 1
        cost = pos["cost_ils"] * frac
        pos["sh"] -= sh
        pos["cost_ils"] -= cost
        if pos["sh"] <= 1e-9:
            st["pos"].pop(s)
        if tax:
            roll_year(i)
            st["gain"] += (amt - f) * m.fx[i] - cost
            owed = TAX * max(st["gain"] - st["carry"], 0.0)
            delta = owed - st["paid"]
            st["cash"] -= delta / m.fx[i]
            st["paid"] = owed
            st["tax"] += delta

    def buy(s, i, budget, p):
        f = budget * FEE
        st["cash"] -= budget + f
        st["trades"] += 1
        pos = st["pos"].setdefault(s, {"sh": 0.0, "cost_ils": 0.0})
        pos["sh"] += budget / p
        pos["cost_ils"] += (budget + f) * m.fx[i]

    def execute(w, i):
        total = value(i, True)
        band = 0.02 * total
        for s in list(st["pos"]):
            cur = st["pos"][s]["sh"] * px(s, i, True)
            tgt = w.get(s, 0.0) * total
            if tgt == 0 or cur - tgt > band:
                p = px(s, i, True)
                sell(s, i, st["pos"][s]["sh"] if tgt == 0 else (cur - tgt) / p, p)
        for s, wt in w.items():
            p = px(s, i, True)
            if not p:
                continue
            cur = st["pos"][s]["sh"] * p if s in st["pos"] else 0.0
            need = wt * total - cur
            if need > band or (cur == 0 and need > 0.002 * total):
                b = min(need, st["cash"] / (1 + FEE))
                if b > 0.002 * total:
                    buy(s, i, b, p)

    for i in range(start_i, n):
        if pending is not None:
            execute(pending, i)
            pending = None
        d = strat(m, i) if (i < n - 1) else None
        if d == "skip":
            return None
        if not started:
            if d is None:  # first decision: act right away at the next open
                d = strat_first(strat, m, i)
            started = True
        if d is not None and i < n - 1:
            pending = d
        curve.append(value(i) * m.fx[i])
        usd.append(value(i))
        held_on += 1 if any(s in st["pos"] for s in ("QQQ", "QLD", "QQQx2", "QQQx3", "SPY",
                                                      "EFA") + tuple(SECTORS)) else 0
    end = n - 1
    net = st["cash"]
    roll_year(end)
    gain = st["gain"]
    for s, p in st["pos"].items():
        amt = p["sh"] * m.close[s][end]
        f = amt * FEE
        net += amt - f
        gain += (amt - f) * m.fx[end] - p["cost_ils"]
    if tax:
        net -= (TAX * max(gain - st["carry"], 0.0) - st["paid"]) / m.fx[end]
    return {"curve": curve, "usd": usd, "net_end_ils": net * m.fx[end], "tax_ils": st["tax"],
            "trades": st["trades"], "time_in_stocks": held_on / max(len(curve), 1),
            # [paper3m] holdings at the last close
            "final_pos": {s: {"value_usd": p["sh"] * m.close[s][end]} for s, p in st["pos"].items()},
            "final_cash_usd": st["cash"]}


def strat_first(strat, m, i):
    """Evaluate a monthly rule on day i as if it were a month end."""
    j = i
    # find the last month end at or before i and reuse that decision
    while j > 0 and not month_end(m, j):
        j -= 1
    r = strat(m, j) if j > 0 else None
    return r if isinstance(r, dict) else None


# ----------------------------------------------------------------- stats ---

def mdd(xs):
    peak, worst = xs[0], 0.0
    for v in xs:
        peak = max(peak, v)
        worst = min(worst, v / peak - 1)
    return worst


def cagr(a, b, days):
    return (b / a) ** (252.0 / max(days, 1)) - 1


def stats(m, r, start_i):
    c, u = r["curve"], r["usd"]
    dates = m.cal[start_i:start_i + len(c)]
    years = (len(c) - 1) / 252.0
    by_year, last, prev = {}, {}, START_ILS
    for d, v in zip(dates, c):
        last[d[:4]] = v
    for y in sorted(last):
        by_year[y] = last[y] / prev - 1
        prev = last[y]
    subs = {}
    for a, b in SUBS:
        ks = [k for k, d in enumerate(dates) if a <= d <= b]
        if len(ks) > 200:
            subs["%s..%s" % (a[:4], dates[ks[-1]][:4])] = cagr(u[ks[0]], u[ks[-1]], ks[-1] - ks[0])
    return {
        "net_cagr_ils": (r["net_end_ils"] / START_ILS) ** (1 / years) - 1,
        "net_end_ils": r["net_end_ils"],
        "max_dd_ils": mdd(c),
        "max_dd_usd": mdd(u),
        "worst_year_ils": min(by_year.values()),
        "worst_year": min(by_year, key=by_year.get),
        "by_year_ils": by_year,
        "sub_cagr_usd_pre_tax": subs,
        "trades_per_year": r["trades"] / years,
        "tax_paid_ils": r["tax_ils"],
        "time_in_stocks": r["time_in_stocks"],
        "years": years,
        "start": dates[0], "end": dates[-1],
    }


# ------------------------------------------------------------------ main ---

def strategies():
    core = {
        "QQQ buy&hold": make_hold("QQQ"),
        "SPY buy&hold": make_hold("SPY"),
        "trend_qqq": make_trend("QQQ"),
        "trend_qld": make_trend("QLD"),
        "trend_qqq_x2_synthetic": make_trend("QQQx2"),
        "gem": make_gem("SPY"),
        "sectors": make_sectors(),
        "gtaa5": make_gtaa5(),
        "voltarget15": make_voltarget(0.15),
        "voltarget15_trend": make_voltarget(0.15, trend=True),
    }
    sens = {}
    for ma in (100, 150, 200, 250):
        for fr in ("M", "D"):
            sens["trend_qqq ma%d %s" % (ma, fr)] = make_trend("QQQ", ma=ma, freq=fr)
            sens["trend_x2 ma%d %s" % (ma, fr)] = make_trend("QQQx2", ma=ma, freq=fr)
    sens["trend_x3 ma200 M"] = make_trend("QQQx3")
    sens["trend_x2 signal SPY"] = make_trend("QQQx2", signal="SPY")
    sens["trend_x2 off SHY"] = make_trend("QQQx2", off=("SHY",))
    sens["gem with QQQ"] = make_gem("QQQ")
    sens["sectors top 2"] = make_sectors(2)
    sens["sectors top 4"] = make_sectors(4)
    sens["QQQx2 buy&hold"] = make_hold("QQQx2")
    for t in (0.10, 0.15, 0.20, 0.25):
        for fr in ("W", "M"):
            sens["voltarget%d %s x2syn" % (100 * t, fr)] = make_voltarget(t, lev="QQQx2", freq=fr)
            sens["voltarget%d %s x2syn trend" % (100 * t, fr)] = make_voltarget(t, lev="QQQx2", freq=fr, trend=True)
    return core, sens


def main(raw=None, fx=None, irx=None):
    os.makedirs(OUT, exist_ok=True)
    missing = []
    if raw is None:
        raw = {}
        for s in ETFS:
            d = fetch(s)
            if d:
                raw[s] = d
            else:
                missing.append(s)
            time.sleep(0.3)
        fxr = fetch("ILS=X") or {}
        irr = fetch("^IRX") or {}
        fx = {d: v[1] for d, v in fxr.items()}
        irx = {d: v[1] for d, v in irr.items()}
    m = Market(raw, fx, irx)
    m.add_levered("QQQx2", "QQQ", 2, 0.0095)
    m.add_levered("QQQx3", "QQQ", 3, 0.0095)
    core, sens = strategies()
    res = {"made": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()), "missing": missing,
           "data_end": m.cal[-1], "fx_from": min(fx) if fx else None,
           "first_bar": {s: m.cal[m.first[s]] for s in m.first if m.first[s] < len(m.cal)},
           "windows": {}}
    for wn, wd in WINDOWS.items():
        si = m.idx(wd)
        out = {"core": {}, "sensitivity": {}}
        for group, strats in (("core", core), ("sensitivity", sens)):
            for name, fn in strats.items():
                r = run(m, fn, si)
                if r:
                    out[group][name] = stats(m, r, si)
                    print(wn, name, "%.1f%%/yr dd %.1f%%" % (100 * out[group][name]["net_cagr_ils"],
                                                            100 * out[group][name]["max_dd_ils"]), flush=True)
        res["windows"][wn] = out
    # how close the synthetic 2x is to the real QLD over the same days
    si = m.first["QLD"] + 1
    a, b = m.close["QLD"], m.close["QQQx2"]
    res["synthetic_check"] = {"from": m.cal[si],
                              "qld_cagr": cagr(a[si], a[-1], len(a) - 1 - si),
                              "synthetic_cagr": cagr(b[si], b[-1], len(b) - 1 - si)}
    with open(os.path.join(OUT, "results.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, indent=1)
    with open(os.path.join(OUT, "results.md"), "w", encoding="utf-8") as f:
        f.write(markdown(res))
    return res


def pct(x):
    return "%.1f%%" % (100 * x)


def markdown(res):
    lines = ["# ETF strategies vs QQQ and SPY (research only)", "",
             "Made %s, data to %s, missing: %s" % (res["made"], res["data_end"], res["missing"] or "none"), ""]
    for wn, w in res["windows"].items():
        for g in ("core", "sensitivity"):
            lines += ["## %s window, %s" % (wn, g), "",
                      "| strategy | net CAGR ILS | max DD ILS | max DD USD | worst year | trades/yr | in stocks | sub-periods USD |",
                      "|---|---|---|---|---|---|---|---|"]
            for k, s in w[g].items():
                lines.append("| %s | %s | %s | %s | %s (%s) | %.1f | %s | %s |" % (
                    k, pct(s["net_cagr_ils"]), pct(s["max_dd_ils"]), pct(s["max_dd_usd"]),
                    pct(s["worst_year_ils"]), s["worst_year"], s["trades_per_year"],
                    pct(s["time_in_stocks"]),
                    ", ".join("%s %s" % (a, pct(b)) for a, b in s["sub_cagr_usd_pre_tax"].items())))
            lines.append("")
    sc = res["synthetic_check"]
    lines.append("Synthetic 2x check from %s: QLD %s/yr, synthetic %s/yr" % (
        sc["from"], pct(sc["qld_cagr"]), pct(sc["synthetic_cagr"])))
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    main()
