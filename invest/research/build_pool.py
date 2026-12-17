"""Build a broad candidate pool of US stocks for the point-in-time backtest.

    python3 invest/research/build_pool.py

The pool is NOT today's hand-picked list. It is the union of:
  * today's S&P 500 members,
  * every stock REMOVED from the S&P 500 since 2014 (from Wikipedia's change
    log), so names that shrank, fell out or collapsed are in the pool too,
  * today's S&P MidCap 400 members (smaller companies, some of which later
    grew),
  * today's Nasdaq-100 members.

The backtest then picks, on each date, the ~150 most traded of these using only
data known on that date. Writes invest/research/out/pool.txt.

Needs pandas + lxml (installed only inside the research workflow).
"""
import io
import os
import urllib.request

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "out")
UA = {"User-Agent": "Mozilla/5.0 (research backtest; pandas.read_html)"}
SINCE = pd.Timestamp("2014-01-01")


def tables(page):
    url = "https://en.wikipedia.org/wiki/" + page
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        html = r.read().decode("utf-8")
    return pd.read_html(io.StringIO(html))


def flat(df):
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = [" ".join(str(x) for x in c if "Unnamed" not in str(x)).strip()
                      for c in df.columns]
    return df


def ticker_col(df):
    for c in df.columns:
        if str(c).strip().lower() in ("symbol", "ticker", "ticker symbol"):
            return c
    return None


def yahoo(sym):
    sym = str(sym).strip().upper().replace(".", "-")
    if not sym or sym == "NAN" or " " in sym or len(sym) > 6:
        return None
    return sym


def members(page, min_rows):
    for df in tables(page):
        df = flat(df)
        col = ticker_col(df)
        if col is not None and len(df) >= min_rows:
            return [s for s in (yahoo(x) for x in df[col]) if s]
    raise RuntimeError("no member table on " + page)


def sp500_removed():
    for df in tables("List_of_S%26P_500_companies"):
        df = flat(df)
        cols = {c.lower(): c for c in df.columns}
        date_c = next((cols[c] for c in cols if "date" in c or "effective" in c), None)
        rem_c = next((cols[c] for c in cols if "removed" in c
                      and ("ticker" in c or "symbol" in c)), None)
        print("  table columns:", list(df.columns)[:8])
        if date_c and rem_c:
            d = pd.to_datetime(df[date_c], errors="coerce")
            keep = df[d >= SINCE]
            return [s for s in (yahoo(x) for x in keep[rem_c]) if s]
    raise RuntimeError("no S&P 500 changes table")


def main():
    parts = {
        "sp500_now": members("List_of_S%26P_500_companies", 400),
        "sp500_removed_since_2014": sp500_removed(),
        "sp400_now": members("List_of_S%26P_400_companies", 300),
        "nasdaq100_now": members("Nasdaq-100", 90),
    }
    seen, pool = set(), []
    for name, syms in parts.items():
        print("%-26s %4d" % (name, len(syms)))
        for s in syms:
            if s not in seen:
                seen.add(s)
                pool.append(s)
    print("pool (unique)              %4d" % len(pool))
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "pool.txt"), "w", encoding="utf-8") as f:
        f.write("# candidate pool, built %s from Wikipedia index lists\n" % pd.Timestamp.utcnow().date())
        for name, syms in parts.items():
            f.write("# %s: %d\n" % (name, len(syms)))
        f.write("\n".join(pool) + "\n")


if __name__ == "__main__":
    main()
