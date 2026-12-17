"""Sector (GICS) for every name in the backtest pool, for the sector-cap test.

    python3 invest/research/variants/build_sectors.py

Sources, in order:
  1. Wikipedia lists of today's S&P 500, S&P 400, S&P 600 and Nasdaq-100
     (their GICS sector column).
  2. Yahoo Finance search, for pool names no list covers (mostly companies
     that left the indexes). Yahoo's sector names are mapped to GICS names.
Names still unknown are left out; the backtest never caps them.

Note: this is today's sector, applied to the whole history (GICS moved some
big names in 2018 and 2023). Writes invest/research/variants/out/sectors.json.
Needs pandas + lxml (installed only inside the research workflow).
"""
import io
import json
import os
import time
import urllib.parse
import urllib.request

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "out")
POOL = os.path.join(HERE, "..", "out", "pool.txt")
UA = {"User-Agent": "Mozilla/5.0 (research backtest; sector lookup)"}

PAGES = ["List_of_S%26P_500_companies", "List_of_S%26P_400_companies",
         "List_of_S%26P_600_companies", "Nasdaq-100"]
YAHOO_TO_GICS = {
    "Technology": "Information Technology", "Healthcare": "Health Care",
    "Financial Services": "Financials", "Consumer Cyclical": "Consumer Discretionary",
    "Consumer Defensive": "Consumer Staples", "Basic Materials": "Materials",
    "Communication Services": "Communication Services", "Industrials": "Industrials",
    "Energy": "Energy", "Utilities": "Utilities", "Real Estate": "Real Estate",
}
GICS = set(YAHOO_TO_GICS.values())


def get(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8")


def yahoo_sym(s):
    return str(s).strip().upper().replace(".", "-")


def from_wikipedia():
    out = {}
    for page in PAGES:
        try:
            dfs = pd.read_html(io.StringIO(get("https://en.wikipedia.org/wiki/" + page)))
        except Exception as e:  # noqa: BLE001
            print("  ! %s failed: %s" % (page, e))
            continue
        found = 0
        for df in dfs:
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = [" ".join(str(x) for x in c).strip() for c in df.columns]
            cols = {str(c).strip().lower(): c for c in df.columns}
            tcol = next((cols[k] for k in cols if k in ("symbol", "ticker", "ticker symbol")), None)
            scol = next((cols[k] for k in cols if "sector" in k and "sub" not in k), None)
            if tcol is None or scol is None or len(df) < 50:
                continue
            for t, sec in zip(df[tcol], df[scol]):
                sec = str(sec).strip()
                if sec in GICS:
                    out.setdefault(yahoo_sym(t), sec)
                    found += 1
            break
        print("  %-30s %4d" % (page, found))
    return out


def from_yahoo(sym):
    url = ("https://query2.finance.yahoo.com/v1/finance/search?q=%s&quotesCount=3&newsCount=0"
           % urllib.parse.quote(sym))
    try:
        js = json.loads(get(url))
    except Exception:  # noqa: BLE001
        return None
    for q in js.get("quotes") or []:
        if str(q.get("symbol", "")).upper() == sym and q.get("sector"):
            return YAHOO_TO_GICS.get(q["sector"])
    return None


def main():
    with open(POOL, encoding="utf-8") as f:
        pool = [ln.strip() for ln in f if ln.strip() and not ln.startswith("#")]
    sec = from_wikipedia()
    known = {s: sec[s] for s in pool if s in sec}
    missing = [s for s in pool if s not in known]
    print("pool %d, from Wikipedia %d, asking Yahoo for %d" % (len(pool), len(known), len(missing)))
    via_yahoo = 0
    for s in missing:
        g = from_yahoo(s)
        if g:
            known[s] = g
            via_yahoo += 1
        time.sleep(0.15)
    print("from Yahoo %d, still unknown %d" % (via_yahoo, len(pool) - len(known)))
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "sectors.json"), "w", encoding="utf-8") as f:
        json.dump({"built": time.strftime("%Y-%m-%d"), "sectors": known,
                   "unknown": [s for s in pool if s not in known]}, f, indent=0, sort_keys=True)


if __name__ == "__main__":
    main()
