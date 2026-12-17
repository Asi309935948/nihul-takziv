"""Offline tests for the approve-and-execute flow (no network, no GitHub)."""
import datetime
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import broker  # noqa: E402
import core  # noqa: E402
import execute  # noqa: E402
import propose  # noqa: E402

PRICES = {"AAA": 100.0, "BBB": 50.0, "CCC": 20.0}


class Flow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        core.DATA = self.tmp
        propose.STATE_PATH = os.path.join(self.tmp, "auto_state.json")
        propose.PROP_DIR = os.path.join(self.tmp, "proposals")
        broker.PAPER_PATH = os.path.join(self.tmp, "paper_account.json")
        self.prices = dict(PRICES)
        execute.fresh_prices = lambda syms: {s: self.prices[s] for s in syms if s in self.prices}
        self.cfg = propose.load_auto_config()
        self.cfg.update(broker="local-paper", live=False, paper_start_usd=10000, top_n=2, trading_enabled=True)
        propose.load_auto_config = lambda: dict(self.cfg)

    def make(self, orders, hours=5, live=False):
        now = datetime.datetime.now(datetime.timezone.utc)
        for n, o in enumerate(orders):
            o["client_id"] = "t-%d" % n
        prop = {"id": "p1", "created_at": now.isoformat(),
                "expires_at": (now + datetime.timedelta(hours=hours)).isoformat(),
                "broker": "x", "live": live, "equity": 10000, "cash": 10000, "orders": orders,
                "sha": propose.orders_hash(orders), "status": "pending", "issue": None,
                "rebalance": True, "date": "2026-12-14"}
        propose.save_json(os.path.join(propose.PROP_DIR, "p1.json"), prop)

    def paper(self):
        with open(broker.PAPER_PATH) as f:
            return json.load(f)

    def buy(self, sym, usd):
        return {"side": "buy", "symbol": sym, "notional": usd, "ref_price": PRICES[sym], "est_usd": usd, "reason": "t"}

    def test_yes_buys(self):
        self.make([self.buy("AAA", 1000), self.buy("BBB", 1000)])
        self.assertEqual(execute.run("p1", "כן"), "executed")
        st = self.paper()
        self.assertAlmostEqual(st["positions"]["AAA"]["qty"], 10)
        self.assertAlmostEqual(st["cash"], 10000 - 2000 * 1.001)
        self.assertEqual(execute.run("p1", "כן"), "ignored")  # never twice

    def test_no_does_nothing(self):
        self.make([self.buy("AAA", 1000)])
        self.assertEqual(execute.run("p1", "לא, תודה"), "rejected")
        self.assertFalse(os.path.exists(broker.PAPER_PATH))

    def test_not_owner(self):
        self.make([self.buy("AAA", 1000)])
        self.assertEqual(execute.run("p1", "כן", author="someone", owner="me"), "ignored")
        self.assertFalse(os.path.exists(broker.PAPER_PATH))

    def test_unclear_answer(self):
        self.make([self.buy("AAA", 1000)])
        self.assertEqual(execute.run("p1", "אולי מחר?"), "ignored")

    def test_expired(self):
        self.make([self.buy("AAA", 1000)], hours=-1)
        self.assertEqual(execute.run("p1", "yes"), "expired")
        self.assertFalse(os.path.exists(broker.PAPER_PATH))

    def test_tampered(self):
        self.make([self.buy("AAA", 1000)])
        p = os.path.join(propose.PROP_DIR, "p1.json")
        d = json.load(open(p)); d["orders"][0]["notional"] = 9000; json.dump(d, open(p, "w"))
        self.assertEqual(execute.run("p1", "כן"), "error")

    def test_mode_changed_to_live(self):
        self.make([self.buy("AAA", 1000)], live=True)
        self.assertEqual(execute.run("p1", "כן"), "blocked")

    def test_kill_switch(self):
        self.make([self.buy("AAA", 1000)])
        self.cfg["trading_enabled"] = False
        self.assertEqual(execute.run("p1", "כן"), "blocked")

    def test_price_drift_skips_buy(self):
        self.make([self.buy("AAA", 1000), self.buy("BBB", 1000)])
        self.prices["AAA"] = 110  # +10% since proposal
        execute.run("p1", "כן")
        st = self.paper()
        self.assertNotIn("AAA", st["positions"])
        self.assertIn("BBB", st["positions"])

    def test_position_cap(self):
        self.make([self.buy("AAA", 9000)])
        execute.run("p1", "כן")
        self.assertAlmostEqual(self.paper()["positions"]["AAA"]["qty"] * 100, 10000 * self.cfg["max_position_pct"])

    def test_no_short_selling(self):
        self.make([self.buy("AAA", 1000)])
        execute.run("p1", "כן")
        sell = {"side": "sell", "symbol": "AAA", "qty": 50, "ref_price": 100, "est_usd": 5000, "reason": "t"}
        self.make([sell])
        execute.run("p1", "כן")
        self.assertNotIn("AAA", self.paper()["positions"])
        self.assertAlmostEqual(self.paper()["cash"], 10000 - 1000 * 1.001 + 1000 * 0.999)

    def test_trailing_stop_proposes_sell(self):
        state = {"peaks": {"AAA": 130.0}, "last_rebalance": "2026-12-13"}
        pos = {"AAA": {"qty": 10, "avg_entry": 100, "price": 100}}
        final = [{"symbol": "AAA"}, {"symbol": "BBB"}, {"symbol": "CCC"}]
        acct = {"equity": 1000, "cash": 0}
        orders, reb = propose.build_orders(self.cfg, state, acct, pos, self.prices, final, "2026-12-14")
        self.assertFalse(reb)
        self.assertEqual(orders[0]["side"], "sell")
        self.assertTrue(any(o["side"] == "buy" for o in orders))

    def test_rebalance_every_5_trading_days(self):
        pos = {"AAA": {"qty": 10, "avg_entry": 100, "price": 100}}
        final = [{"symbol": "AAA"}, {"symbol": "BBB"}]
        acct = {"equity": 1000, "cash": 0}
        state = {"peaks": {}, "last_rebalance": "2026-12-14"}
        cal = ["2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18",
               "2026-12-21", "2026-12-22", "2026-12-23", "2026-12-24", "2026-12-28"]
        _, reb = propose.build_orders(self.cfg, state, acct, pos, self.prices, final, "2026-12-18", cal)
        self.assertFalse(reb)  # 4 trading days
        _, reb = propose.build_orders(self.cfg, state, acct, pos, self.prices, final, "2026-12-21", cal)
        self.assertTrue(reb)   # 5 trading days, same day as bot.py
        state["last_rebalance"] = "2026-12-21"
        _, reb = propose.build_orders(self.cfg, state, acct, pos, self.prices, final, "2026-12-24", cal)
        self.assertFalse(reb)  # holiday on the 25th is not a trading day
        _, reb = propose.build_orders(self.cfg, state, acct, pos, self.prices, final, "2026-12-28", cal)
        self.assertFalse(reb)
        _, reb = propose.build_orders(self.cfg, state, acct, pos, self.prices, final, "2026-12-21")
        self.assertFalse(reb)  # no calendar: weekdays counted

    def test_decide(self):
        self.assertEqual(execute.decide("כן!"), "yes")
        self.assertEqual(execute.decide("Yes please"), "yes")
        self.assertEqual(execute.decide("לא"), "no")
        self.assertIsNone(execute.decide("כנראה"))
        self.assertIsNone(execute.decide(""))


if __name__ == "__main__":
    unittest.main()
