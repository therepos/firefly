"""Spot lines that move money between your own accounts (card bill payments, wallet top-ups),
and pair the two sides of one transfer when both accounts' statements show it.

A transfer goes into Firefly once. When the savings statement shows a card payment and the card
statement shows it too, the second line seen is the same transfer: it pairs with the one already
recorded and is not added. Pairing is one to one and only across the two accounts' statements:

- a line pairs only with a transfer recorded from the OTHER account's statement, with the same two
  ends and amount, dated within `transfer_match_days`, and not paired yet;
- two lines from the same account's statements are never the same transfer (equal top-ups a few
  days apart are two top-ups). A repeat of the very same line, in an overlapping statement, has the
  same external_id and is stopped by that;
- a wallet has no statement, so a top-up seen on the savings statement never pairs.

Each recorded transfer is {from, to, amount, date, seen, id, pair}: `seen` is the account whose
statement it was added from, `id` that line's external_id, and `pair` the other side's line
{seen, id, date} once it has been seen. Records from before pairing (no `seen`) may pair with
either side, as they did.
"""
import re
from collections import defaultdict
from datetime import date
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

    def ends_seen_from(self, account):
        """Every (source, destination) a line on this account's statements can be read as."""
        return {(account, r["other"]) if r["direction"] == "out" else (r["other"], account)
                for r in self.rules if r["account"] == account}

    def pair(self, lines, records):
        """Pair new transfer lines with recorded ones from the other account's statements.

        lines: [{from, to, amount, date, seen, id}], all from one statement. Returns
        {line index: record} for the lines that are the other side of a recorded transfer.
        Records already paired, and records from the same account's statements, are left out.
        """
        free = defaultdict(list)
        for r in records:
            if not r.get("pair"):
                free[(r["from"], r["to"], Decimal(r["amount"]))].append(r)
        want = defaultdict(list)
        for i, l in enumerate(lines):
            want[(l["from"], l["to"], Decimal(l["amount"]))].append(i)
        out = {}
        for key, idx in want.items():
            seen = lines[idx[0]]["seen"]
            cands = [r for r in free.get(key, []) if r.get("seen") in (None, *{key[0], key[1]} - {seen})]
            for i, j in match_dates([lines[i]["date"] for i in idx], [r["date"] for r in cands], self.window):
                out[idx[i]] = cands[j]
        return out


def match_dates(a, b, window):
    """Pair dates of list a with dates of list b, one to one, within `window` days.

    Both are walked in date order, pairing the earliest of each that are close enough; on a line
    this pairs as many as can be. Returns [(index in a, index in b)].
    """
    ia = sorted(range(len(a)), key=lambda i: a[i])
    ib = sorted(range(len(b)), key=lambda j: b[j])
    out, i, j = [], 0, 0
    while i < len(ia) and j < len(ib):
        da, db = date.fromisoformat(a[ia[i]]), date.fromisoformat(b[ib[j]])
        if abs((da - db).days) <= window:
            out.append((ia[i], ib[j]))
            i += 1
            j += 1
        elif da < db:
            i += 1
        else:
            j += 1
    return out


def effect(t, account):
    """What a recorded transfer does to one of its ends' balance."""
    return Decimal(t["amount"]) if t["to"] == account else -Decimal(t["amount"])


def transfer_ends(txn, other):
    """(source, destination) for a transfer seen from txn.account."""
    return (txn.account, other) if txn.direction == "out" else (other, txn.account)
