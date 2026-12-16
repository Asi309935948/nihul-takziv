"""Step 2 of the automatic flow: act on the owner's answer to a proposal.

Run by the invest-execute workflow when someone comments on a proposal
issue. Every check below must pass, or nothing is sent:

  * the comment author is the repository owner,
  * the answer is a clear yes ("כן" / "yes" / "אשר") or no ("לא" / "no"),
  * the proposal file exists, is still pending, is not expired, and its
    orders were not changed since they were proposed (hash),
  * trading is enabled and the account mode (demo / real) is the same as
    when the proposal was made,
  * risk limits: no short selling, no order above max_order_usd, no position
    above max_position_pct of the account, buys fit the cash,
  * a buy whose price moved more than max_price_drift since the proposal
    is skipped (sells always go: they reduce risk).

Local test:  python3 invest/execute.py --proposal <id> --answer כן
"""
import argparse
import datetime
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import approval  # noqa: E402
import broker as brokers  # noqa: E402
import core  # noqa: E402
import propose  # noqa: E402

YES = {"כן", "yes", "y", "אשר", "מאשר", "approve", "approved"}
NO = {"לא", "no", "n", "בטל", "דחה", "reject"}


def decide(text):
    words = re.findall(r"[\w֐-׿]+", (text or "").strip().lower())
    if not words:
        return None
    if words[0] in YES:
        return "yes"
    if words[0] in NO:
        return "no"
    return None


def fresh_prices(symbols):
    out = {}
    for s in symbols:
        d = core.fetch_daily(s, "5d")
        if d:
            out[s] = d["close"][-1]
    return out


def run(prop_id, answer, author=None, owner=None, issue=None):
    cfg = propose.load_auto_config()
    path = os.path.join(propose.PROP_DIR, prop_id + ".json")
    if owner is not None and (author or "").lower() != owner.lower():
        print("ignored: comment by %s, not the owner" % author)
        return "ignored"
    d = decide(answer)
    if d is None:
        print("ignored: not a yes/no answer")
        return "ignored"
    if not os.path.exists(path):
        approval.comment(issue, "⚠️ לא מצאתי את קובץ ההצעה %s. לא בוצע כלום." % prop_id)
        return "error"
    with open(path, encoding="utf-8") as f:
        prop = json.load(f)
    issue = issue or prop.get("issue")

    def finish(status, msg):
        prop["status"] = status
        prop["decided_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
        propose.save_json(path, prop)
        state = propose.load_state()
        if prop.get("rebalance") and status in ("executed", "rejected"):
            state["last_rebalance"] = prop.get("date")
        propose.save_json(propose.STATE_PATH, state)
        approval.comment(issue, msg)
        approval.close(issue)
        print(status)
        return status

    if prop["status"] != "pending":
        approval.comment(issue, "ההצעה כבר טופלה (%s). לא בוצע כלום." % prop["status"])
        return "ignored"
    if d == "no":
        return finish("rejected", "👍 ההצעה נדחתה. לא נשלחה אף פקודה.")
    now = datetime.datetime.now(datetime.timezone.utc)
    if now > datetime.datetime.fromisoformat(prop["expires_at"]):
        return finish("expired", "⌛ ההצעה פגה. לא בוצע כלום. הצעה חדשה תגיע בהרצה הבאה.")
    if propose.orders_hash(prop["orders"]) != prop["sha"]:
        return finish("error", "⚠️ הפקודות בקובץ ההצעה השתנו מאז שנוצרה. מטעמי בטיחות לא בוצע כלום.")
    if not cfg.get("trading_enabled", True):
        return finish("blocked", "⛔ המסחר כבוי (trading_enabled=false). לא בוצע כלום.")

    syms = sorted({o["symbol"] for o in prop["orders"]})
    prices = fresh_prices(syms)
    brk = brokers.get_broker(cfg, prices)
    prices.update(fresh_prices([s for s in brk.positions() if s not in prices]))
    acct = brk.account()
    if bool(acct["live"]) != bool(prop["live"]):
        return finish("blocked", "⛔ מצב החשבון השתנה (דמו/אמיתי) מאז ההצעה. לא בוצע כלום.")
    if acct.get("blocked"):
        return finish("blocked", "⛔ הברוקר חוסם מסחר בחשבון. לא בוצע כלום.")
    pos = brk.positions()
    equity = acct["equity"]
    cash = acct["cash"]
    results = []

    for o in [o for o in prop["orders"] if o["side"] == "sell"]:
        held = pos.get(o["symbol"], {}).get("qty", 0)
        if held <= 0:
            results.append("⏭️ %s: כבר לא בתיק" % o["symbol"])
            continue
        o = dict(o, qty=min(o["qty"], held))  # never sell more than held (no shorting)
        try:
            r = brk.place(o)
            px = prices.get(o["symbol"], o["ref_price"])
            cash += o["qty"] * px * (1 - cfg["fee_rate"])
            results.append("🔴 מכירה %s: %.4g מניות · %s" % (o["symbol"], o["qty"], r["status"]))
        except Exception as e:  # report and continue with the rest
            results.append("❌ מכירה %s נכשלה: %s" % (o["symbol"], e))

    for o in [o for o in prop["orders"] if o["side"] == "buy"]:
        px = prices.get(o["symbol"])
        if px is None:
            results.append("⏭️ %s: אין מחיר עדכני, דילגתי" % o["symbol"])
            continue
        drift = px / o["ref_price"] - 1
        if drift > cfg["max_price_drift"]:
            results.append("⏭️ %s: המחיר עלה %.1f%% מאז ההצעה, דילגתי" % (o["symbol"], drift * 100))
            continue
        notional = min(o["notional"], cfg["max_order_usd"])
        have = pos.get(o["symbol"], {}).get("qty", 0) * px
        if have + notional > equity * cfg["max_position_pct"]:
            notional = max(0.0, equity * cfg["max_position_pct"] - have)
        spendable = cash - equity * cfg["cash_buffer_pct"]
        notional = min(notional, spendable / (1 + cfg["fee_rate"]))
        if notional < cfg["min_order_usd"]:
            results.append("⏭️ %s: לא נשאר מספיק מזומן" % o["symbol"])
            continue
        try:
            r = brk.place(dict(o, notional=round(notional, 2)))
            cash -= notional * (1 + cfg["fee_rate"])
            results.append("🟢 קנייה %s: $%s · %s" % (o["symbol"], format(int(notional), ","), r["status"]))
        except Exception as e:
            results.append("❌ קנייה %s נכשלה: %s" % (o["symbol"], e))

    note = ""
    if brk.market_open() is False:
        note = "\n\nהבורסה סגורה עכשיו: הפקודות ימתינו אצל הברוקר ויבוצעו בפתיחת המסחר."
    prop["results"] = results
    return finish("executed", "✅ בוצע (%s):\n\n" % acct["name"] + "\n".join("- " + r for r in results) + note)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--proposal")
    ap.add_argument("--answer")
    a = ap.parse_args()
    if a.proposal:  # local test
        run(a.proposal, a.answer)
        return
    body = os.environ.get("ISSUE_BODY", "")
    m = re.search(r"<!-- proposal-id: ([\w-]+) -->", body)
    if not m:
        print("not a proposal issue")
        return
    run(m.group(1), os.environ.get("COMMENT_BODY", ""),
        author=os.environ.get("COMMENT_AUTHOR"), owner=os.environ.get("GITHUB_REPOSITORY_OWNER"),
        issue=int(os.environ["ISSUE_NUMBER"]))


if __name__ == "__main__":
    main()
