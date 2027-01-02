"""Each statement account's opening balance in Firefly, worked out from its earliest statement.

Firefly's balance is the opening balance plus every transaction on the account, whatever its date.
So the opening balance is the earliest statement's opening balance, in Firefly's sign (a card's
printed balance is what is owed, so it goes in negative), dated before every line the import put
on the account:

- the day before the earliest statement's month starts, or the day before the earliest line on any
  of the account's statements, whichever is earlier. Card statements run mid-month to mid-month and
  carry lines from the month before, so their earliest line is what counts;
- transfers recorded from another account's statement (a card payment seen on the savings
  statement) that none of this account's statements show (not paired with a line on them), dated before its statements start, are
  already inside the statement's opening balance. They count again in Firefly, so their effect is
  taken off the opening balance, and the date moves before them.
"""
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from .transfers import transfer_ends

INFO_VERSION = 2   # 2: transfer lines carry their external_id; closing balance and last line kept


def statement_info(st, xfer, ids):
    """What the plan, the pairing repair and the balance check need from one statement, small
    enough to keep in the state file. ids are the lines' external_ids."""
    lines = []
    for t, ext in zip(st.txns, ids):
        other = xfer.other_side(t)
        if other:
            src, dst = transfer_ends(t, other)
            lines.append([src, dst, str(t.amount), t.date, ext])
    return {"v": INFO_VERSION, "account": st.account, "period": st.period or min(t.date for t in st.txns)[:7],
            "kind": st.balance_kind,
            "opening": None if st.opening_balance is None else str(st.opening_balance),
            "closing": None if st.closing_balance is None else str(st.closing_balance),
            "first": min(t.date for t in st.txns), "last": max(t.date for t in st.txns),
            "transfers": lines}


def _days(a, b):
    return abs((date.fromisoformat(a) - date.fromisoformat(b)).days)


def plan(infos, transfers, window):
    """{account: {"amount", "date", "period"}} for every account with a statement that has an opening balance."""
    by = defaultdict(list)
    for i in infos:
        if i and i.get("account") and i.get("opening") is not None:
            by[i["account"]].append(i)
    out = {}
    for acct, sts in by.items():
        earliest = min(sts, key=lambda i: (i["period"], i["first"]))
        start = min([i["first"] for i in sts] + [earliest["period"] + "-01"])
        own = [l for i in sts for l in i["transfers"]]

        def shown(t):
            if t.get("seen"):   # paired records say which statements show them
                return acct in (t["seen"], (t.get("pair") or {}).get("seen"))
            return any(l[0] == t["from"] and l[1] == t["to"] and Decimal(l[2]) == Decimal(t["amount"])
                       and _days(l[3], t["date"]) <= window for l in own)

        before = [t for t in transfers
                  if acct in (t["from"], t["to"]) and t["date"] < start and not shown(t)]
        amount = Decimal(earliest["opening"]) * (-1 if earliest["kind"] == "card" else 1)
        for t in before:
            amount -= Decimal(t["amount"]) if t["to"] == acct else -Decimal(t["amount"])
        amount = amount if amount else Decimal(0)   # never "-0.00"
        day = date.fromisoformat(min([start] + [t["date"] for t in before])) - timedelta(days=1)
        out[acct] = {"amount": f"{amount:.2f}", "date": day.isoformat(), "period": earliest["period"]}
    return out


def is_unset(attrs):
    """Firefly has no opening balance on the account (it drops one of zero)."""
    amt = attrs.get("opening_balance")
    if not attrs.get("opening_balance_date") or amt in (None, ""):
        return True
    return Decimal(str(amt)) == 0


def same(attrs, amount, day):
    if is_unset(attrs):
        return False
    return (Decimal(str(attrs["opening_balance"])) == Decimal(amount)
            and str(attrs["opening_balance_date"])[:10] == day)
