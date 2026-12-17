"""Build a broad candidate pool of US stocks for the point-in-time backtest.

    python3 invest/research/build_pool.py

The pool is NOT today's hand-picked list. It is the union of:
  * today's S&P 500 members,
  * every stock that was in the S&P 500 at any time since 2014 (point-in-time
    membership file), so names that shrank, fell out or collapsed are in too,
  * today's S&P MidCap 400 members (smaller companies, some of which later
    grew),
  * today's Nasdaq-100 members.

The backtest then picks, on each date, the ~150 most traded of these using only
data known on that date. Writes invest/research/out/pool.txt.

Needs pandas + lxml (installed only inside the research workflow).
"""
import io
import json
import os
import re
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
    for c in df.columns:
        low = str(c).strip().lower()
        if "ticker" in low or "symbol" in low:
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


def sp500_ever_since_2014():
    """Every ticker that was in the S&P 500 at any date since 2014.

    Source: the public point-in-time membership file kept in the GitHub repo
    fja05680/sp500 (one row per change date with the full member list).
    """
    try:
        api = "https://api.github.com/repos/fja05680/sp500/contents/"
        req = urllib.request.Request(api, headers=UA)
        with urllib.request.urlopen(req, timeout=30) as r:
            items = json.load(r)
        files = [i["name"] for i in items
                 if i["name"].endswith(".csv") and "Historical Components" in i["name"]]
        print("  history files:", files)

        def when(n):
            for pat, fmt in ((r"(\d\d-\d\d-\d{4})", "%m-%d-%Y"), (r"(\d{4}-\d\d-\d\d)", "%Y-%m-%d"),
                             (r"(\d\d\.\d\d\.\d{4})", "%m.%d.%Y"), (r"(\d{8})", "%Y%m%d")):
                mt = re.search(pat, n)
                if mt:
                    return pd.to_datetime(mt.group(1), format=fmt, errors="coerce") or pd.Timestamp(0)
            return pd.Timestamp(0)
        name = max(files, key=lambda n: (when(n), "updated" in n.lower()))
        url = next(i["download_url"] for i in items if i["name"] == name)
        req = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(req, timeout=60) as r:
            df = pd.read_csv(io.StringIO(r.read().decode("utf-8")))
        df["date"] = pd.to_datetime(df["date"], errors="coerce")
        out = set()
        for t in df[df["date"] >= SINCE]["tickers"]:
            for s in str(t).split(","):
                s = yahoo(s.split("-")[0] if s.count("-") == 1 and len(s.split("-")[1]) == 6 else s)
                if s:
                    out.add(s)
        print("  S&P 500 history file:", name, "last date", df["date"].max().date())
        return sorted(out)
    except Exception as e:  # noqa: BLE001
        print("  ! S&P 500 history file failed:", e)
    raise RuntimeError("no S&P 500 membership history")


def main():
    parts = {
        "sp500_now": members("List_of_S%26P_500_companies", 400),
        "sp500_members_since_2014": sp500_ever_since_2014(),
        "sp400_now": members("List_of_S%26P_400_companies", 300),
    }
    try:
        parts["nasdaq100_now"] = members("Nasdaq-100", 90)
    except Exception as e:  # noqa: BLE001  (mostly overlaps the S&P 500)
        print("  ! Nasdaq-100 list skipped:", e)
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
