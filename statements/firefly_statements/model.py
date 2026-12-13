"""Plain data types shared by readers and the importer."""
from dataclasses import dataclass, field
from decimal import Decimal
from typing import List, Optional


@dataclass
class Txn:
    """One statement line, as the bank printed it.

    amount is always positive; direction says which way money moved for `account`.
    """
    date: str                 # YYYY-MM-DD
    amount: Decimal
    direction: str            # "out" (money left the account / card charge) or "in"
    description: str
    account: str              # account key from config, e.g. "posb_savings"
    currency: str = "SGD"
    reference: str = ""       # bank reference if printed
    foreign: str = ""         # e.g. "USD 12.99" when the bank prints the original amount

    def __post_init__(self):
        if not isinstance(self.amount, Decimal):
            self.amount = Decimal(str(self.amount))
        if self.amount < 0:
            raise ValueError("Txn.amount must be positive; use direction")
        if self.direction not in ("in", "out"):
            raise ValueError("Txn.direction must be 'in' or 'out'")


@dataclass
class Statement:
    """What a reader returns for one file."""
    reader: str
    account: str
    txns: List[Txn] = field(default_factory=list)
    period: str = ""                          # e.g. "2026-11" for the summary
    opening_balance: Optional[Decimal] = None # as printed, in the account's own sign
    closing_balance: Optional[Decimal] = None
    # For savings accounts balance = opening + in - out. For credit cards the printed balance is
    # what is owed, so balance = opening + out - in. Readers say which with balance_kind.
    balance_kind: str = "asset"               # "asset" or "card"
