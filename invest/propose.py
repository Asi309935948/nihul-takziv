"""Step 1 of the automatic flow, run every trading evening:

  scan ~160 stocks -> momentum ranking -> 2,000 scenarios per candidate ->
  pick the best 10 -> compare with what the broker account holds ->
  if anything should be bought or sold, open ONE proposal for the owner.

Nothing is traded here. Orders are sent only by execute.py, after the owner
answers "כן" on the proposal.

    python3 invest/propose.py
"""
import datetime
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import approval  # noqa: E402
import broker as brokers  # noqa: E402
import core  # noqa: E402
import scenarios  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
STATE_PATH = os.path.join(core.DATA, "auto_state.json")
PROP_DIR = os.path.join(core.DATA, "proposals")


def load_auto_config():
    with open(os.path.join(HERE, "auto_config.json"), encoding="utf-8") as f:
        return json.load(f)


def load_state():
    if os.path.exists(STATE_PATH):
        with open(STATE_PATH, encoding="utf-8") as f:
            return json.load(f)
    return {"peaks": {}, "last_rebalance": None, "last_proposal": None}


def save_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)


def orders_hash(orders):
    return hashlib.sha256(json.dumps(orders, sort_keys=True).encode()).hexdigest()[:16]


def trading_days_since(cal, last, today):
    """Trading days after `last` up to and including `today`, counted on the
    market calendar `cal`, the same way bot.py counts its rebalance days."""
    return sum(1 for d in cal if last < d <= today)


def build_orders(cfg, state, acct, pos, prices, final, today, cal=None):
    """Returns (orders, rebalance_today).

    A rebalance is due every `rebalance_trading_days` trading days, like the
    bot's portfolio (config.json rebalance_days), so the two paper portfolios
    rebalance on the same days. Without a calendar, weekdays are counted."""
    fee = cfg["fee_rate"]
    orders = []
    last = state.get("last_rebalance")
    if last and cal is None:
        d0, d1 = datetime.date.fromisoformat(last), datetime.date.fromisoformat(today)
        cal = [(d0 + datetime.timedelta(days=k)).isoformat() for k in range(1, (d1 - d0).days + 1)
               if (d0 + datetime.timedelta(days=k)).weekday() < 5]
    rebalance = (not last or not pos or
                 trading_days_since(cal, last, today) >= cfg["rebalance_trading_days"])
    ranked = [p["symbol"] for p in final]
    keep = set(ranked[:cfg["keep_rank"]])
    cash = acct["cash"]
    selling = set()
    for sym, p in sorted(pos.items()):
        px = prices.get(sym, p["price"])
        peak = state["peaks"].get(sym, max(px, p["avg_entry"]))
        reason = None
        if px <= peak * (1 - cfg["trail_stop_pct"]):
            reason = "סטופ נגרר: ירדה %.0f%% מהשיא (%.2f$)" % ((1 - px / peak) * 100, peak)
        elif rebalance and sym not in keep:
            reason = "יצאה מרשימת ה-%d הטובות" % cfg["keep_rank"]
        if reason:
            selling.add(sym)
            cash += p["qty"] * px * (1 - fee)
            orders.append({"side": "sell", "symbol": sym, "qty": p["qty"], "ref_price": round(px, 4),
                           "est_usd": round(p["qty"] * px, 2), "reason": reason})
    held_after = [s for s in pos if s not in selling]
    slots = cfg["top_n"] - len(held_after)
    if slots > 0 and (rebalance or not pos or selling):
        target = acct["equity"] * (1 - cfg["cash_buffer_pct"]) / cfg["top_n"]
        spendable = cash - acct["equity"] * cfg["cash_buffer_pct"]
        new = [s for s in ranked[:cfg["top_n"] + len(selling) + 5]
               if s not in pos and s not in selling][:slots]
        for i, sym in enumerate(new):
            remaining = len(new) - i
            notional = min(target, spendable / remaining / (1 + fee), cfg["max_order_usd"])
            if notional < cfg["min_order_usd"]:
                break
            spendable -= notional * (1 + fee)
            orders.append({"side": "buy", "symbol": sym, "notional": round(notional, 2),
                           "ref_price": round(prices[sym], 4), "est_usd": round(notional, 2),
                           "reason": "מקום %d בדירוג הסופי" % (ranked.index(sym) + 1)})
    return orders[:cfg["max_orders_per_proposal"]], rebalance


def pct(x):
    return "%+.1f%%" % (x * 100)


def issue_text(prop, final, rejected, owner):
    live = prop["live"]
    banner = ("🔴 **חשבון אמיתי. אישור יבצע קנייה ומכירה בכסף אמיתי.**" if live
              else "🟢 חשבון דמו (כסף וירטואלי)")
    lines = ["%s" % banner, "",
             "@%s יש הצעה חדשה לתיק. **כדי לאשר, כתוב תגובה: `כן`**. כדי לדחות: `לא`." % owner if owner else "",
             "", "ההצעה בתוקף עד %s UTC. אם מחיר של מניה לקנייה יעלה ביותר מ-%.0f%% עד הביצוע, הקנייה שלה תדולג." % (
                 prop["expires_at"][:16].replace("T", " "), prop["max_price_drift"] * 100), "",
             "**חשבון:** %s · שווי $%s · מזומן $%s" % (prop["broker"], format(int(prop["equity"]), ","),
                                                     format(int(prop["cash"]), ",")), "",
             "### הפקודות", "", "| | מניה | כמות / סכום | מחיר אחרון | סיבה |", "|---|---|---|---|---|"]
    for o in prop["orders"]:
        amt = ("$%s" % format(int(o["notional"]), ",")) if o["side"] == "buy" else ("%.4g מניות (~$%s)" % (o["qty"], format(int(o["est_usd"]), ",")))
        lines.append("| %s | **%s** | %s | $%.2f | %s |" % ("🟢 קנייה" if o["side"] == "buy" else "🔴 מכירה",
                                                          o["symbol"], amt, o["ref_price"], o["reason"]))
    lines += ["", "### למה אלה: 10 הטובות אחרי %d תרחישים לכל מניה" % prop["paths"], "",
              "| # | מניה | 3 חודשים | חודש הבא: תרחיש אמצעי | 5% הגרועים | סיכוי להפסד | ציון סופי |",
              "|---|---|---|---|---|---|---|"]
    for i, p in enumerate(final[:10], 1):
        s = p["scenario"]
        lines.append("| %d | **%s** | %s | %s | %s | %.0f%% | %.2f |" % (
            i, p["symbol"], pct(p["r63"]), pct(s["median"]), pct(s["cvar5"]), s["prob_loss"] * 100, p["final"]))
    if rejected:
        lines += ["", "נפסלו בגלל סיכון: " + ", ".join("%s (%s)" % (r["symbol"], r["rejected"]) for r in rejected[:6])]
    lines += ["", "<sub>ציון סופי = 60% מומנטום + 40% יחס סיכוי/סיכון בתרחישים. זה לא ייעוץ השקעות; תרחישים מבוססים על העבר ואינם מבטיחים כלום.</sub>",
              "", "<!-- proposal-id: %s -->" % prop["id"]]
    return "\n".join(lines)


def main():
    cfg = load_auto_config()
    state = load_state()
    syms = core.load_universe()
    print("fetching %d symbols ..." % len(syms))
    data = core.fetch_all(syms, "1y", log=False)
    cal, closes, vols = core.align(data)
    i = len(cal) - 1
    today = cal[i]
    prices = {s: c[i] for s, c in closes.items() if c[i] is not None}

    ranking = core.score_at(closes, vols, i, cfg)
    final, rejected = scenarios.rank_with_scenarios(ranking, closes, cfg)
    print("final top 10:", [p["symbol"] for p in final[:10]])

    brk = brokers.get_broker(cfg, prices)
    acct = brk.account()
    pos = brk.positions()
    for s, p in pos.items():  # held names outside the universe still need a price
        prices.setdefault(s, p["price"])
    for s, p in pos.items():
        state["peaks"][s] = max(state["peaks"].get(s, p["avg_entry"]), prices[s])
    state["peaks"] = {s: v for s, v in state["peaks"].items() if s in pos}

    orders, rebalance = build_orders(cfg, state, acct, pos, prices, final, today, cal)
    status = {"date": today, "broker": acct["name"], "live": acct["live"],
              "equity": acct["equity"], "cash": acct["cash"],
              "positions": {s: dict(p, peak=state["peaks"].get(s)) for s, p in pos.items()},
              "top10": [{"symbol": p["symbol"], "final": round(p["final"], 3),
                         "scenario": {k: round(v, 4) for k, v in p["scenario"].items()}} for p in final[:10]],
              "proposal": None}

    if not cfg.get("trading_enabled", True):
        print("trading_enabled is false: no proposal")
        orders = []
    if orders:
        now = datetime.datetime.now(datetime.timezone.utc)
        for n, o in enumerate(orders):
            o["client_id"] = "inv-%s-%d" % (today.replace("-", ""), n)
        prop = {"id": "%s-%s" % (today, orders_hash(orders)[:6]), "created_at": now.isoformat(),
                "expires_at": (now + datetime.timedelta(hours=cfg["proposal_valid_hours"])).isoformat(),
                "broker": acct["name"], "live": acct["live"], "equity": acct["equity"], "cash": acct["cash"],
                "orders": orders, "sha": orders_hash(orders), "status": "pending",
                "max_price_drift": cfg["max_price_drift"], "paths": cfg["scenario_paths"],
                "rebalance": rebalance, "date": today}
        owner = os.environ.get("GITHUB_REPOSITORY_OWNER", "")
        body = issue_text(prop, final, rejected, owner)
        title = "%s הצעת מסחר %s: %d קניות, %d מכירות" % (
            "🔴" if acct["live"] else "🟢", today,
            sum(o["side"] == "buy" for o in orders), sum(o["side"] == "sell" for o in orders))
        prop["issue"] = approval.open_proposal_issue(title, body)
        save_json(os.path.join(PROP_DIR, prop["id"] + ".json"), prop)
        state["last_proposal"] = prop["id"]
        status["proposal"] = {"id": prop["id"], "issue": prop["issue"], "orders": len(orders), "status": "pending"}
        print("proposal", prop["id"], "with", len(orders), "orders")
    else:
        print("nothing to change today")
        if rebalance and cfg.get("trading_enabled", True):
            # A rebalance day with nothing to change still counts, as in bot.py,
            # so the next one comes 5 trading days later and not every day.
            state["last_rebalance"] = today
    save_json(STATE_PATH, state)
    save_json(os.path.join(core.DATA, "auto_status.json"), status)


if __name__ == "__main__":
    main()
