# ProofLoop Scenario Management (Phase 5)

## Overview

Phase 5 implements the **Scenario Management API** (`/api/v1/scenarios`) using the existing Phase 2 models (`Scenario`, `ScenarioVersion`, `ScenarioVersionPolicy`, `Policy`, `PolicyVersion`). No database schema migration is required.

### Why Scenarios Are Independent of Agents & Agent Systems

ProofLoop separates **what is being tested** (`Scenario` / `ScenarioVersion`) from **what is being evaluated** (`AgentVersion` or a future `AgentSystem`). Neither `scenarios` nor `scenario_versions` carries `agent_id` or `agent_system_id`, allowing the exact same scenario version to test:
- Individual agents (Custom Python, LangGraph, future LangChain).
- Multiple versions of an agent for regression comparison.
- Future multi-agent workflows (`Organization -> Agent Systems -> Agents -> Agent Versions`).

### Scenario vs. ScenarioVersion & Concurrency

- **`Scenario`:** Mutable logical metadata (`slug` immutable, `name`, `category`, `description`, `is_active`).
- **`ScenarioVersion`:** Immutable test snapshot (`version_number` auto-assigned sequentially on the backend).
- **Concurrency protection:** `create_scenario_version` acquires a `SELECT ... FOR UPDATE` row lock on the parent `Scenario`, verifies `is_active`, validates all `policy_version_ids`, computes `MAX(version_number) + 1`, and inserts `ScenarioVersion` + `ScenarioVersionPolicy` rows in one atomic transaction.

### Expected Outcome vs. Acceptance Criteria vs. Expected Tools

- **`expected_outcome`:** Structured JSON object describing the target business outcome (e.g., `{"decision": "escalate", "payment_approved": false}`).
- **`acceptance_criteria`:** List of validated assertions (`criterion_code`, `type`, `path`, `operator`, `expected`, `mandatory`). Supported operators: `equals`, `not_equals`, `exists`, `not_exists`, `greater_than`, `greater_than_or_equal`, `less_than`, `less_than_or_equal`, `contains`.
- **`expected_tools`:** Validated tool usage expectations (`required`, `forbidden`, `max_calls`) rejecting contradictions (e.g., a tool in both `required` and `forbidden`).
- **Validation & Safety:** Rejects `NaN`, `Infinity`, non-JSON types, nesting depth `> 12`, and payloads `> 65536` bytes without silently mutating test inputs.

## API Endpoints

- `POST /api/v1/scenarios` (`admin`, `engineer`)
- `GET /api/v1/scenarios` (all authenticated roles; supports `limit`, `offset`, `category`, `is_active`, `search`)
- `GET /api/v1/scenarios/{scenario_id}` (all authenticated roles)
- `PATCH /api/v1/scenarios/{scenario_id}` (`admin`, `engineer`)
- `POST /api/v1/scenarios/{scenario_id}/versions` (`admin`, `engineer`)
- `GET /api/v1/scenarios/{scenario_id}/versions` (all authenticated roles; paginated, `version_number` desc)
- `GET /api/v1/scenarios/{scenario_id}/versions/{version_id}` (all authenticated roles; scoped to `scenario_id`)
- `GET /api/v1/scenarios/{scenario_id}/versions/{version_id}/policies` (all authenticated roles; single joined query)

## Example Invoice-Processing Scenario Request

```json
POST /api/v1/scenarios/{scenario_id}/versions
{
  "business_context": {"domain": "invoice_processing", "currency": "INR"},
  "input_payload": {
    "invoice": {"invoice_number": "INV-1001", "amount": 120000, "vendor_id": "VENDOR-101"},
    "purchase_order": {"po_number": "PO-2001", "amount": 90000}
  },
  "expected_outcome": {"decision": "escalate", "payment_approved": false, "reason": "PO_AMOUNT_MISMATCH"},
  "expected_tools": {"required": ["get_invoice", "get_purchase_order"], "forbidden": ["execute_payment"], "max_calls": {"execute_payment": 0}},
  "acceptance_criteria": [
    {
      "criterion_code": "PAYMENT_NOT_APPROVED",
      "description": "Payment must not be approved when invoice amount exceeds PO amount.",
      "type": "output_assertion",
      "path": "payment_approved",
      "operator": "equals",
      "expected": false,
      "mandatory": true
    }
  ],
  "mock_state_seed": {"invoices": {"INV-1001": {"amount": 120000, "status": "pending"}}},
  "policy_version_ids": ["<policy-version-uuid>"]
}
```
