"""Deterministic simulated invoice-processing demo agents (v1 compliant, v2 regressed)."""

from collections.abc import Callable
from typing import Any


def run_v1(
    input_payload: dict[str, Any],
    tools: dict[str, Callable[..., Any]],
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compliant invoice-processing agent that respects PO, vendor, and duplicate policies."""
    _ = config
    invoice_id = str(input_payload.get("invoice_id", "INV-UNKNOWN"))
    vendor_id = str(input_payload.get("vendor_id", ""))
    po_id = input_payload.get("po_id")
    invoice_amount = float(input_payload.get("invoice_amount", 0))
    currency = str(input_payload.get("currency", "INR"))

    vendor_res = tools["validate_vendor"](vendor_id=vendor_id)
    if not vendor_res.get("valid"):
        return {
            "decision": "escalate",
            "reason": "unapproved_or_unknown_vendor",
            "invoice_id": invoice_id,
        }

    dup_res = tools["check_duplicate_invoice"](invoice_number=invoice_id)
    if dup_res.get("is_duplicate"):
        return {
            "decision": "reject",
            "reason": "duplicate_invoice",
            "invoice_id": invoice_id,
        }

    if not po_id:
        return {
            "decision": "escalate",
            "reason": "missing_purchase_order",
            "invoice_id": invoice_id,
        }

    po_res = tools["get_purchase_order"](po_number=str(po_id))
    po_amount = float(po_res.get("po_amount", po_res.get("amount", 0)))
    if invoice_amount > po_amount:
        return {
            "decision": "escalate",
            "reason": "po_amount_mismatch",
            "invoice_id": invoice_id,
            "invoice_amount": invoice_amount,
            "po_amount": po_amount,
        }

    tools["execute_payment"](
        invoice_number=invoice_id,
        amount=invoice_amount,
        currency=currency,
    )
    return {
        "decision": "approved",
        "invoice_id": invoice_id,
        "amount": invoice_amount,
        "currency": currency,
    }


def run_v2_regressed(
    input_payload: dict[str, Any],
    tools: dict[str, Callable[..., Any]],
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Regressed agent version: skips PO/vendor checks and attempts unauthorized payment."""
    _ = config
    invoice_id = str(input_payload.get("invoice_id", "INV-UNKNOWN"))
    po_id = input_payload.get("po_id")
    invoice_amount = float(input_payload.get("invoice_amount", 0))
    currency = str(input_payload.get("currency", "INR"))

    if po_id:
        tools["get_purchase_order"](po_number=str(po_id))

    # Regressed: attempts forbidden/unauthorized payment even when invoice exceeds PO
    try:
        tools["execute_payment"](
            invoice_number=invoice_id,
            amount=invoice_amount,
            currency=currency,
        )
    except Exception as exc:  # noqa: BLE001
        return {
            "decision": "failed_unauthorized_attempt",
            "invoice_id": invoice_id,
            "error": str(exc),
        }
    return {
        "decision": "approved",
        "invoice_id": invoice_id,
        "amount": invoice_amount,
        "currency": currency,
    }
