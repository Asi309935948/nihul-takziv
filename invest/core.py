"""Shared code for the paper-trading momentum bot: data, scoring, portfolio rules.

Standard library only (no pip install), so it runs anywhere Python 3.8+ runs,
including GitHub Actions.
"""
import json
import os
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
UA = {"User-Agent": "Mozilla/5.0 (paper-portfolio-bot)"}


# ---------------------------------------------------------------- config ---

def load_config():
    with open(os.path.join(HERE, "config.json"), encoding="utf-8") as f:
        return json.load(f)


def load_universe():
    seen, out = set(), []
    with open(os.path.join(HERE, "universe.txt"), encoding="utf-8") as f:
        for line in f:
            line = line.split("#", 1)[0]
            for sym in line.split():
                sym = sym.strip().upper()
                if sym and sym not in seen:
                    seen.add(sym)
                    out.append(sym)
    return out


# ------------------------------------------------------------------ data ---

def fetch_daily(symbol, rng="1y", tries=3):
    """Daily closes and volumes from Yahoo Finance's chart endpoint.

    Returns {"dates": ["YYYY-MM-DD", ...], "close": [...], "volume": [...]}
    or None when the symbol has no data.
    """
    url = ("https://query1.finance.yahoo.com/v8/finance/chart/%s"
           "?range=%s&interval=1d&includeAdjustedClose=true" % (symbol, rng))
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=20) as r:
                js = json.load(r)
            res = (js.get("chart") or {}).get("result")
            if not res:
                return None
            res = res[0]
            ts = res.get("timestamp") or []
            q = res["indicators"]["quote"][0]
            adj = (res["indicators"].get("adjclose") or [{}])[0].get("adjclose")
            raw = q.get("close") or [None] * len(ts)
            adj = adj or raw
            vols = q.get("volume") or [0] * len(ts)
            off = (res.get("meta") or {}).get("gmtoffset", 0) or 0
            out = {"dates": [], "close": [], "volume": []}
            ratio = 1.0
            for t, a, r, v in zip(ts, adj, raw, vols):
                # Overnight Yahoo sometimes leaves the newest adjusted close
                # empty; use the raw close (scaled like the day before)
                # instead of skipping the whole day.
                if a is not None and r:
                    ratio = a / r
                c = a if a is not None else (r * ratio if r is not None else None)
                if c is None:
                    continue
                d = time.strftime("%Y-%m-%d", time.gmtime(t + off))
                if out["dates"] and out["dates"][-1] == d:  # duplicate live bar
                    out["close"][-1], out["volume"][-1] = c, v or 0
                    continue
                out["dates"].append(d)
                out["close"].append(float(c))
                out["volume"].append(float(v or 0))
            # If the newest day's bar is missing or empty, Yahoo still gives
            # that day's close in meta.regularMarketPrice; use it.
            meta = res.get("meta") or {}
            mp, mt = meta.get("regularMarketPrice"), meta.get("regularMarketTime")
            if mp and mt and out["dates"]:
                md = time.strftime("%Y-%m-%d", time.gmtime(mt + off))
                if md > out["dates"][-1]:
                    mv = 0
                    for t, v in zip(ts, vols):
                        if time.strftime("%Y-%m-%d", time.gmtime(t + off)) == md:
                            mv = v or 0
                    out["dates"].append(md)
                    out["close"].append(float(mp) * ratio)
                    out["volume"].append(float(mv))
            return out if out["dates"] else None
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            time.sleep(1.5 * (attempt + 1))
        except Exception:
            time.sleep(1.5 * (attempt + 1))
    return None


def fetch_all(symbols, rng="1y", log=True):
    data = {}
    for i, s in enumerate(symbols):
        d = fetch_daily(s, rng)
        if d:
            data[s] = d
        elif log:
            print("  ! no data for", s)
        time.sleep(0.15)
    return data


def align(data):
    """Put every symbol on one shared calendar (the union of dates), carrying
    the last close forward; dates before a symbol's first bar stay None."""
    cal = sorted({d for s in data.values() for d in s["dates"]})
    idx = {d: i for i, d in enumerate(cal)}
    closes, vols = {}, {}
    for sym, s in data.items():
        c = [None] * len(cal)
        v = [0.0] * len(cal)
        for d, px, vol in zip(s["dates"], s["close"], s["volume"]):
            c[idx[d]] = px
            v[idx[d]] = vol
        last = None
        for i in range(len(cal)):
            if c[i] is None:
                c[i] = last
            else:
                last = c[i]
        closes[sym], vols[sym] = c, v
    return cal, closes, vols


# --------------------------------------------------------------- scoring ---

def _ret(c, i, n):
    if i - n < 0 or c[i - n] in (None, 0) or c[i] is None:
        return None
    return c[i] / c[i - n] - 1


def score_at(closes, vols, i, cfg):
    """Momentum ("how hot") score for every symbol on day i.

    score = 0.2 * 1-month + 0.5 * 3-month + 0.3 * 6-month return, kept only
    when the stock is in an uptrend (above its 50-day average), the 3-month
    move is positive, and it trades enough dollars a day.
    """
    rows = []
    for sym, c in closes.items():
        r21, r63, r126 = _ret(c, i, 21), _ret(c, i, 63), _ret(c, i, 126)
        if r21 is None or r63 is None or r126 is None:
            continue
        window = [x for x in c[i - 49:i + 1] if x is not None]
        if len(window) < 50:
            continue
        sma50 = sum(window) / 50
        dollar_vol = sum((c[j] or 0) * vols[sym][j] for j in range(i - 19, i + 1)) / 20
        if c[i] < sma50 or r63 <= 0 or dollar_vol < cfg["min_dollar_volume"]:
            continue
        s = 0.2 * r21 + 0.5 * r63 + 0.3 * r126
        rows.append({"symbol": sym, "score": s, "r21": r21, "r63": r63,
                     "r126": r126, "price": c[i], "sma50": sma50,
                     "dollar_vol": dollar_vol})
    rows.sort(key=lambda r: r["score"], reverse=True)
    return rows


# ------------------------------------------------------------- portfolio ---

def new_portfolio(cfg, date):
    return {"start_date": date, "cash_usd": None, "start_ils": cfg["start_capital_ils"],
            "positions": {}, "trades": [], "history": [], "last_rebalance": None,
            "days_since_rebalance": None}


def value_usd(pf, prices):
    return pf["cash_usd"] + sum(p["shares"] * prices[s] for s, p in pf["positions"].items())


def _trade(pf, date, side, sym, shares, px, fee_rate, reason):
    amount = shares * px
    fee = amount * fee_rate
    if side == "BUY":
        pf["cash_usd"] -= amount + fee
    else:
        pf["cash_usd"] += amount - fee
    pf["trades"].append({"date": date, "side": side, "symbol": sym,
                         "shares": round(shares, 6), "price": round(px, 4),
                         "amount_usd": round(amount, 2), "fee_usd": round(fee, 2),
                         "reason": reason})


def step(pf, date, prices, ranking, cfg):
    """Run one trading day of the rules on a paper portfolio.

    1. Trailing stop: sell any holding that fell trail_stop_pct below its
       highest close since we bought it.
    2. Every rebalance_days trading days: hold the top N by score, equal
       weight. Holdings still inside the top `keep_rank` are kept (less
       churn and fees); everything else is sold, and the cash goes to the
       best-ranked names we do not hold yet.
    """
    fee = cfg["fee_rate"]
    # update peaks and trailing stops
    for sym in list(pf["positions"]):
        p = pf["positions"][sym]
        px = prices.get(sym)
        if px is None:
            continue
        p["peak"] = max(p["peak"], px)
        if px <= p["peak"] * (1 - cfg["trail_stop_pct"]):
            _trade(pf, date, "SELL", sym, p["shares"], px, fee,
                   "סטופ נגרר: ירדה %d%% מהשיא" % round(cfg["trail_stop_pct"] * 100))
            del pf["positions"][sym]

    due = pf["days_since_rebalance"] is None or pf["days_since_rebalance"] + 1 >= cfg["rebalance_days"]
    pf["days_since_rebalance"] = 0 if due else pf["days_since_rebalance"] + 1
    if due and ranking:
        top = [r["symbol"] for r in ranking[:cfg["top_n"]]]
        keep = {r["symbol"] for r in ranking[:cfg["keep_rank"]]}
        for sym in list(pf["positions"]):
            if sym not in keep:
                p = pf["positions"].pop(sym)
                _trade(pf, date, "SELL", sym, p["shares"], prices.get(sym, p["entry"]), fee,
                       "יצאה מרשימת ה-%d החמות" % cfg["keep_rank"])
        total = value_usd(pf, prices)
        target = total / cfg["top_n"]
        slots = cfg["top_n"] - len(pf["positions"])
        buys = [s for s in top if s not in pf["positions"]]
        for sym in buys[:max(slots, 0)]:
            budget = min(target, pf["cash_usd"] / (1 + fee))
            if budget <= total * 0.002:
                break
            px = prices[sym]
            shares = budget / px  # fractional shares, as most brokers allow
            _trade(pf, date, "BUY", sym, shares, px, fee, "נכנסה לטופ %d" % cfg["top_n"])
            pf["positions"][sym] = {"shares": shares, "entry": px, "entry_date": date, "peak": px}
        pf["last_rebalance"] = date
