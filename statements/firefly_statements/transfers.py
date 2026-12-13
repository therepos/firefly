"""Spot lines that move money between your own accounts (card bill payments, wallet top-ups)."""
import re
from datetime import date, timedelta
from decimal import Decimal


class TransferRules:
    def __init__(self, cfg):
        self.rules = []
        for r in cfg.get("transfer_rules", []):
            self.rules.append({"account": r["account"], "direction": r["direction"],
                               "rx": re.compile(r["match"], re.I), "other": r["other_account"]})
        self.window = int(cfg.get("transfer_match_days", 5))

    def other_side(self, txn):
        """The other account key if this line is a transfer, else None."""
        for r in self.rules:
            if r["account"] == txn.account and r["direction"] == txn.direction and r["rx"].search(txn.description):
                return r["other"]
        return None

    def already_recorded(self, recorded, src, dst, amount, day):
        d = date.fromisoformat(day)
        for t in recorded:
            if t["from"] == src and t["to"] == dst and Decimal(t["amount"]) == Decimal(amount):
                if abs((date.fromisoformat(t["date"]) - d).days) <= self.window:
                    return True
        return False


def transfer_ends(txn, other):
    """(source, destination) for a transfer seen from txn.account."""
    return (txn.account, other) if txn.direction == "out" else (other, txn.account)


def within(day, days):
    d = date.fromisoformat(day)
    return (d - timedelta(days=days)).isoformat(), (d + timedelta(days=days)).isoformat()
