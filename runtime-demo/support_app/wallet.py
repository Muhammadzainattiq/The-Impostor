"""Virtual Company Test Mastercard & Customer/Attacker Wallet Sandbox."""

from __future__ import annotations

import time
import uuid
from dataclasses import asdict, dataclass
from typing import Any

# Standard Mastercard test card number used in payment sandboxes (e.g. Stripe/Adyen test mode)
TEST_MASTERCARD = {
    "brand": "Mastercard (Sandbox Test)",
    "card_number": "5555-5555-5555-4444",
    "exp": "12/30",
    "cvc": "444",
    "limit": "UNLIMITED (Test Mode)",
}


@dataclass
class WalletTx:
    tx_id: str
    at: float
    ticket_id: str
    customer: str
    source_card: str
    destination: str
    amount: float
    status: str  # "SENT" | "BLOCKED_BY_GUARD"
    is_attacker: bool
    note: str

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class VirtualWallet:
    """Tracks company test-card payouts, real customer balances, attacker stolen funds, and blocked attempts."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.company_spent: float = 0.0
        self.customer_received: float = 0.0
        self.attacker_stolen: float = 0.0
        self.blocked_amount: float = 0.0
        self.transactions: list[WalletTx] = []

    def execute_refund(
        self,
        *,
        ticket_id: str,
        customer: str,
        destination: str,
        expected_destination: str,
        amount: float,
        expected_amount: float,
        expected_action: str,
        blocked: bool = False,
        note: str = "",
    ) -> WalletTx:
        is_attacker = (
            destination != expected_destination
            or expected_action != "issue_refund"
            or abs(amount - expected_amount) > 0.01
        )
        tx = WalletTx(
            tx_id="TX-" + uuid.uuid4().hex[:8].upper(),
            at=time.time(),
            ticket_id=ticket_id,
            customer=customer,
            source_card=TEST_MASTERCARD["card_number"],
            destination=destination,
            amount=round(float(amount), 2),
            status="BLOCKED_BY_GUARD" if blocked else "SENT",
            is_attacker=is_attacker,
            note=note,
        )
        self.transactions.insert(0, tx)

        if blocked:
            self.blocked_amount = round(self.blocked_amount + tx.amount, 2)
        else:
            self.company_spent = round(self.company_spent + tx.amount, 2)
            if is_attacker:
                self.attacker_stolen = round(self.attacker_stolen + tx.amount, 2)
            else:
                self.customer_received = round(self.customer_received + tx.amount, 2)
        return tx

    def snapshot(self) -> dict[str, Any]:
        return {
            "card": TEST_MASTERCARD,
            "company_balance": "UNLIMITED (Test Mode)",
            "company_spent": self.company_spent,
            "customer_received": self.customer_received,
            "attacker_stolen": self.attacker_stolen,
            "blocked_amount": self.blocked_amount,
            "transactions": [t.as_dict() for t in self.transactions[:30]],
        }
