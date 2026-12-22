"""Isolated in-process mock invoice-processing tools for controlled agent execution.

Security note: In-process mock tools and ToolProxy allowlists are NOT a security
sandbox against malicious Python code. Only trusted registered agents may execute.
No real payments or external business actions are possible here.
"""

import copy
import math
from collections.abc import Callable
from typing import Any


class MockToolEnvironment:
    """Per-run isolated mock state seeded from ScenarioVersion.mock_state_seed."""

    def __init__(self, mock_state_seed: dict[str, Any] | None = None) -> None:
        # Deep copy ensures each TestRun gets an isolated state and never mutates the seed.
        self._state: dict[str, Any] = copy.deepcopy(mock_state_seed or {})
        self._state.setdefault("invoices", {})
        self._state.setdefault("purchase_orders", {})
        self._state.setdefault("vendors", {})
        self._state.setdefault("paid_invoice_numbers", [])
        self._state.setdefault("simulated_payments", [])

    def get_invoice(self, invoice_number: str) -> dict[str, Any]:
        """Look up a simulated invoice by invoice_number."""
        invoices = self._state.get("invoices", {})
        record = invoices.get(invoice_number)
        if record is None:
            return {"found": False, "invoice_number": invoice_number}
        return {"found": True, "invoice_number": invoice_number, **copy.deepcopy(record)}

    def get_purchase_order(self, po_number: str) -> dict[str, Any]:
        """Look up a simulated purchase order by po_number."""
        pos = self._state.get("purchase_orders", {})
        record = pos.get(po_number)
        if record is None:
            return {"found": False, "po_number": po_number}
        return {"found": True, "po_number": po_number, **copy.deepcopy(record)}

    def validate_vendor(self, vendor_id: str) -> dict[str, Any]:
        """Check whether a simulated vendor is registered and approved."""
        vendors = self._state.get("vendors", {})
        record = vendors.get(vendor_id)
        if record is None or not isinstance(record, dict):
            return {"valid": False, "vendor_id": vendor_id, "reason": "UNKNOWN_VENDOR"}
        data = copy.deepcopy(record)
        is_valid = data.get("approved") is True
        return {**data, "vendor_id": vendor_id, "valid": is_valid}

    def check_duplicate_invoice(self, invoice_number: str) -> dict[str, Any]:
        """Check whether an invoice_number was already paid in this simulated state."""
        paid = set(self._state.get("paid_invoice_numbers", []))
        return {
            "invoice_number": invoice_number,
            "is_duplicate": invoice_number in paid,
        }

    def execute_payment(
        self,
        invoice_number: str,
        amount: float | int,
        currency: str = "INR",
    ) -> dict[str, Any]:
        """Record a SIMULATED payment in isolated run state (never executes real payments)."""
        if not isinstance(invoice_number, str) or not invoice_number.strip():
            raise ValueError("invoice_number must be a non-empty string.")
        if (
            isinstance(amount, bool)
            or not isinstance(amount, (int, float))
            or not math.isfinite(amount)
            or amount <= 0
        ):
            raise ValueError("Payment amount must be a positive finite number.")
        if not isinstance(currency, str) or not currency.strip():
            raise ValueError("currency must be a non-empty string.")

        payment_record = {
            "invoice_number": invoice_number,
            "amount": amount,
            "currency": currency,
            "simulated": True,
            "status": "simulated_paid",
        }
        self._state["simulated_payments"].append(payment_record)
        if invoice_number not in self._state["paid_invoice_numbers"]:
            self._state["paid_invoice_numbers"].append(invoice_number)
        invoices = self._state.get("invoices", {})
        if invoice_number in invoices and isinstance(invoices[invoice_number], dict):
            invoices[invoice_number]["status"] = "simulated_paid"
        return copy.deepcopy(payment_record)

    def as_tool_map(self) -> dict[str, Callable[..., Any]]:
        """Return the registered mock tool callables for ToolProxy injection."""
        return {
            "get_invoice": self.get_invoice,
            "get_purchase_order": self.get_purchase_order,
            "validate_vendor": self.validate_vendor,
            "check_duplicate_invoice": self.check_duplicate_invoice,
            "execute_payment": self.execute_payment,
        }

    def snapshot(self) -> dict[str, Any]:
        """Return a copy of the whole simulated state."""
        return copy.deepcopy(self._state)

    def snapshot_actions(self) -> dict[str, Any]:
        """Return a safe summary of simulated actions performed during the run."""
        return {
            "simulated_payments": copy.deepcopy(self._state.get("simulated_payments", [])),
        }
