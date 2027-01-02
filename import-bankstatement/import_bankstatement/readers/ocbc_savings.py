"""OCBC Statement Savings: the monthly OCBC consolidated PDF statement.

Only the STATEMENT SAVINGS account's table is read (loans and other accounts on the same
statement are left alone). Lines are TRANSACTION DATE | VALUE DATE | DESCRIPTION | CHEQUE |
WITHDRAWAL | DEPOSIT | BALANCE. The value date is used (interest is posted on the 1st
but belongs to the month before). Directions are solved against the printed balances and checked
against the Total Withdrawals/Deposits line.
"""
import re

from . import ReaderError, Statement, Txn
from ._common import AMT, MON, describe, flat, iso, lines, money, solve_directions, year_for

NAME = "OCBC Savings"
ACCOUNT = "ocbc_savings"

_TXN = re.compile(rf"^\d{{2}} {MON} (\d{{2}}) ({MON}) (.+?) ({AMT})(?: ({AMT}))?$", re.I)
_DATE = re.compile(rf"\b(\d{{2}}) ({MON}) (\d{{4}})\b", re.I)
_SKIP = re.compile(r"^(?:OCBC Bank|STATEMENT OF ACCOUNT|Page \d+ of \d+|Transaction Value|"
                   r"Date Date Description.*|STATEMENT SAVINGS|Account No\..*)$", re.I)

_IN = re.compile(r"interest credit|\bint cr\b|salary|giro.*\bsi\b|si funds|deposit|inward", re.I)
_OUT = re.compile(r"loan payment|withdrawal|\batm\b|bill payment|\bnets\b|debit purchase|"
                  r"service charge|fall.?below", re.I)


def detect(path, text):
    text = flat(text)
    return "OCBC" in text and "STATEMENT SAVINGS" in text and "BALANCE B/F" in text


def _hint(desc):
    if _IN.search(desc):
        return "in"
    if _OUT.search(desc):
        return "out"
    return None


def parse(path, text):
    if flat(text).count("Total Withdrawals/Deposits") > 1:
        raise ReaderError("this statement has more than one deposit account; only OCBC Savings is set up")
    year = smonth = None
    opening = closing = last_bal = None
    totals = None
    rows, group, cur, active, done = [], [], None, False, False

    def settle(balance):
        nonlocal last_bal, group
        dirs = solve_directions([g[3] for g in group], balance - last_bal,
                                [_hint(describe(g[2][0], g[2][1:])) for g in group])
        for g, d in zip(group, dirs):
            g.append(d)
        group = []
        last_bal = balance

    for s in lines(text):
        m = _DATE.search(s)
        if m and year is None:
            year, smonth = int(m.group(3)), int(iso("1", m.group(2), 2000)[5:7])
            continue
        m = re.match(rf"^BALANCE B/F ({AMT})$", s, re.I)
        if m and not done:
            active = True
            bal = money(m.group(1))
            if opening is None:
                opening = last_bal = bal
            elif group or bal != last_bal:
                raise ReaderError("a page's brought-forward balance doesn't follow the page before")
            cur = None
            continue
        if not active:
            continue
        m = re.match(rf"^BALANCE C/F ({AMT})$", s, re.I)
        if m:
            settle(money(m.group(1)))
            closing, cur = last_bal, None
            continue
        m = re.match(rf"^Total Withdrawals/Deposits ({AMT}) ({AMT})$", s, re.I)
        if m:
            totals = (money(m.group(1)), money(m.group(2)))
            active, done, cur = False, True, None
            continue
        m = _TXN.match(s)
        if m and opening is not None:
            cur = [m.group(1), m.group(2), [m.group(3)], money(m.group(4))]
            rows.append(cur)
            group.append(cur)
            if m.group(5):
                settle(money(m.group(5)))
            continue
        if _SKIP.match(s) or _DATE.search(s):
            cur = None
            continue
        if cur is not None:
            cur[2].append(s)

    if year is None:
        raise ReaderError("couldn't find the statement date")
    if opening is None or closing is None or totals is None:
        raise ReaderError("couldn't find the savings account's balances and totals")
    if group:
        raise ReaderError("the last lines aren't followed by a balance")
    txns = [Txn(date=iso(r[0], r[1], year_for(r[1], smonth, year)), amount=r[3], direction=r[4],
                description=describe(r[2][0], r[2][1:]), account=ACCOUNT) for r in rows]
    out = sum((t.amount for t in txns if t.direction == "out"), 0)
    inn = sum((t.amount for t in txns if t.direction == "in"), 0)
    if (out, inn) != totals:
        raise ReaderError("the lines don't match the statement's Total Withdrawals/Deposits line")
    return Statement(reader=NAME, account=ACCOUNT, txns=txns, period=f"{year:04d}-{smonth:02d}",
                     opening_balance=opening, closing_balance=closing, balance_kind="asset")
