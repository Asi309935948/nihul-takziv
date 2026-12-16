"""Daily run of the paper portfolio (demo money only; it never places a real order).

    python3 invest/bot.py            # catch up to the latest close and rebuild the dashboard
    python3 invest/bot.py --reset    # start a fresh demo portfolio from today

State lives in invest/data/portfolio.json; the page is invest/dashboard.html.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core  # noqa: E402
import dashboard  # noqa: E402

PF_PATH = os.path.join(core.DATA, "portfolio.json")


def main():
    cfg = core.load_config()
    reset = "--reset" in sys.argv
    syms = core.load_universe()
    print("fetching %d symbols + USD/ILS ..." % len(syms))
    data = core.fetch_all(syms, "1y")
    fx = core.fetch_daily("USDILS=X", "1y")
    if not data or not fx:
        sys.exit("no market data; check the network")
    cal, closes, vols = core.align(data)
    fx_by_date = dict(zip(fx["dates"], fx["close"]))

    def fx_at(d):
        best = None
        for fd in fx["dates"]:
            if fd <= d:
                best = fd
        return fx_by_date[best] if best else fx["close"][0]

    pf = None
    if os.path.exists(PF_PATH) and not reset:
        with open(PF_PATH, encoding="utf-8") as f:
            pf = json.load(f)
    if pf is None:
        start = cal[-1]
        pf = core.new_portfolio(cfg, start)
        pf["cash_usd"] = cfg["start_capital_ils"] / fx_at(start)
        pf["last_processed"] = None
        todo = [len(cal) - 1]
    else:
        todo = [i for i, d in enumerate(cal) if d > (pf.get("last_processed") or "")]

    ranking = []
    for i in todo:
        d = cal[i]
        prices = {s: c[i] for s, c in closes.items() if c[i] is not None}
        ranking = core.score_at(closes, vols, i, cfg)
        core.step(pf, d, prices, ranking, cfg)
        rate = fx_at(d)
        v = core.value_usd(pf, prices)
        pf["history"] = [h for h in pf["history"] if h["date"] != d]
        pf["history"].append({"date": d, "value_usd": round(v, 2),
                              "usd_ils": round(rate, 4), "value_ils": round(v * rate, 2)})
        pf["last_processed"] = d
        pf["prices"] = {s: round(prices[s], 4) for s in pf["positions"]}
        pf["usd_ils"] = rate

    if todo:
        pf["ranking"] = [{k: (round(v, 4) if isinstance(v, float) else v) for k, v in r.items()}
                         for r in ranking[:25]]
    os.makedirs(core.DATA, exist_ok=True)
    with open(PF_PATH, "w", encoding="utf-8") as f:
        json.dump(pf, f, ensure_ascii=False, indent=1)
    last = pf["history"][-1]
    print("%s  portfolio = %s ILS  (%d positions, cash %.0f USD)" % (
        last["date"], format(round(last["value_ils"]), ","), len(pf["positions"]), pf["cash_usd"]))
    dashboard.build()


if __name__ == "__main__":
    main()
