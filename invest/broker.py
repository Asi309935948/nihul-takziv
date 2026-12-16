"""Broker connectors with one small interface:

    account()            -> {"equity": usd, "cash": usd, "live": bool, "name": str}
    positions()          -> {symbol: {"qty": float, "avg_entry": usd, "price": usd}}
    place(order)         -> {"id":..., "status":...}
    market_open()        -> bool or None

LocalPaperBroker: a virtual account kept in invest/data/paper_account.json.
    Works with no signup, so the whole approve-and-execute flow can be tried.
AlpacaBroker: Alpaca's REST API. Paper account unless config says live AND
    the separate live keys exist (ALPACA_LIVE_API_KEY / ALPACA_LIVE_SECRET_KEY).
"""
import json
import os
import urllib.error
import urllib.request

import core

PAPER_PATH = os.path.join(core.DATA, "paper_account.json")


def to_broker_symbol(sym):
    return sym.replace("-", ".")  # Yahoo BRK-B -> Alpaca BRK.B


def from_broker_symbol(sym):
    return sym.replace(".", "-")


class LocalPaperBroker:
    name = "חשבון דמו מקומי"
    live = False

    def __init__(self, cfg, prices):
        self.cfg, self.prices = cfg, prices
        if os.path.exists(PAPER_PATH):
            with open(PAPER_PATH, encoding="utf-8") as f:
                self.state = json.load(f)
        else:
            self.state = {"cash": cfg["paper_start_usd"], "positions": {}, "orders": []}

    def save(self):
        os.makedirs(core.DATA, exist_ok=True)
        with open(PAPER_PATH, "w", encoding="utf-8") as f:
            json.dump(self.state, f, ensure_ascii=False, indent=1)

    def positions(self):
        return {s: {"qty": p["qty"], "avg_entry": p["avg_entry"],
                    "price": self.prices.get(s, p["avg_entry"])}
                for s, p in self.state["positions"].items()}

    def account(self):
        eq = self.state["cash"] + sum(p["qty"] * p["price"] for p in self.positions().values())
        return {"equity": eq, "cash": self.state["cash"], "live": False, "name": self.name}

    def market_open(self):
        return None

    def place(self, order):
        px = self.prices[order["symbol"]]
        fee = self.cfg["fee_rate"]
        pos = self.state["positions"]
        if order["side"] == "buy":
            notional = order["notional"]
            qty = notional / px
            self.state["cash"] -= notional * (1 + fee)
            p = pos.setdefault(order["symbol"], {"qty": 0.0, "avg_entry": px})
            p["avg_entry"] = (p["avg_entry"] * p["qty"] + px * qty) / (p["qty"] + qty)
            p["qty"] += qty
        else:
            p = pos[order["symbol"]]
            qty = min(order["qty"], p["qty"])
            self.state["cash"] += qty * px * (1 - fee)
            p["qty"] -= qty
            if p["qty"] <= 1e-9:
                del pos[order["symbol"]]
        rec = {"id": "paper-%d" % (len(self.state["orders"]) + 1), "status": "filled",
               "symbol": order["symbol"], "side": order["side"], "qty": qty, "price": px}
        self.state["orders"].append(rec)
        self.save()
        return rec


class AlpacaBroker:
    def __init__(self, cfg, prices=None):
        self.live = bool(cfg.get("live"))
        if self.live:
            self.key = os.environ.get("ALPACA_LIVE_API_KEY")
            self.secret = os.environ.get("ALPACA_LIVE_SECRET_KEY")
            self.base = "https://api.alpaca.markets/v2"
            self.name = "Alpaca - חשבון אמיתי"
        else:
            self.key = os.environ.get("ALPACA_API_KEY")
            self.secret = os.environ.get("ALPACA_SECRET_KEY")
            self.base = "https://paper-api.alpaca.markets/v2"
            self.name = "Alpaca - חשבון דמו"
        if not self.key or not self.secret:
            raise RuntimeError("missing Alpaca keys for %s mode (GitHub secrets)" % ("live" if self.live else "paper"))

    def _req(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method, headers={
            "APCA-API-KEY-ID": self.key, "APCA-API-SECRET-KEY": self.secret,
            "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            raise RuntimeError("Alpaca %s %s -> %s %s" % (method, path, e.code, e.read()[:300].decode("utf-8", "replace")))

    def account(self):
        a = self._req("GET", "/account")
        return {"equity": float(a["equity"]), "cash": float(a["cash"]),
                "live": self.live, "name": self.name, "blocked": a.get("trading_blocked")}

    def positions(self):
        return {from_broker_symbol(p["symbol"]): {"qty": float(p["qty"]),
                                                   "avg_entry": float(p["avg_entry_price"]),
                                                   "price": float(p["current_price"])}
                for p in self._req("GET", "/positions")}

    def market_open(self):
        return bool(self._req("GET", "/clock").get("is_open"))

    def place(self, order):
        body = {"symbol": to_broker_symbol(order["symbol"]), "side": order["side"],
                "type": "market", "time_in_force": "day",
                "client_order_id": order["client_id"]}
        if order["side"] == "buy":
            body["notional"] = "%.2f" % order["notional"]
        else:
            body["qty"] = ("%.9f" % order["qty"]).rstrip("0").rstrip(".")
        r = self._req("POST", "/orders", body)
        return {"id": r.get("id"), "status": r.get("status"), "symbol": order["symbol"],
                "side": order["side"]}


def get_broker(cfg, prices):
    if cfg["broker"] == "alpaca":
        return AlpacaBroker(cfg, prices)
    return LocalPaperBroker(cfg, prices)
