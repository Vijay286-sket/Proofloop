# ProofLoop — Impact Engine, Release Assessment & End-to-End Architecture

## 1. End-to-End Decision Assurance Flow

```text
Agent Registry & Versions
        │
        ▼
Scenario & Policy Versions
        │
        ▼
Controlled Execution Engine (Custom Python / LangGraph + registered environment)
        │  observable events only (no hidden chain-of-thought)
        ▼
Deterministic Evaluation Engine (/api/v1/evaluations)
        │
        ▼
Evidence Resolver (Phase 8B) ──► Source provenance, conflict detection & rule validation
        │
        ▼
Deterministic Calculators (Phase 8C)
  ├── Financial (FIN-EXCESS-PO, FIN-DUPLICATE-TX; Decimal only)
  ├── Operational (OPS-REWORK-TIME; deduplicated tasks)
  └── Compliance (COMP-POLICY-VIOLATION; no invented penalties)
        │
        ▼
Immutable BusinessImpact + BusinessImpactEvidence (Phase 8D)
  ├── Canonical SHA-256 snapshot_hash (recomputed on ORM insert)
  └── ProofLoopSession bulk-insert protections + DB immutability triggers
        │
        ▼
Two-Level Aggregation Engine (Phase 8E)
  ├── TransactionImpactSummary (per transaction_key, separate currencies)
  ├── EvaluationImpactSummary (exact transaction summary versions)
  └── ImpactSummaryHead (mutable lifecycle: current / stale)
        │
        ▼
Release Assessment Engine (Phase 9, /api/v1/release-assessments)
  ├── ready | ready_with_conditions | not_recommended | insufficient_evidence
  └── Human retains final release authority (no auto-deployment)
```

## 2. Key Architectural Guarantees

- **Evidence Before Conclusions:** Every `BusinessImpactEvidence` row enforces same-run composite foreign keys (`execution_event`, `evaluation_result`, `scenario_version`) or `before_flush` ORM provenance validation (`policy_version`), and `ProofLoopSession` prohibits legacy bulk inserts that could bypass hooks.
- **Deterministic First & Decimal Precision:** All monetary calculations use `Decimal`, never `float`. Different currencies are never summed without an explicit conversion contract.
- **Money Needs a Policy:** The financial and rework formulas run only when a policy of the scenario lists them in `impact_rules`. Without such rules, only broken policies and criteria are reported (`COMP-POLICY-VIOLATION`).
- **Explicit Unknowns & Stale Lifecycle:** Missing or conflicting evidence produces `unknown` rather than fabricated numbers. Recalculations create a new immutable version (`supersedes_id`) and mark dependent `ImpactSummaryHead` rows `stale` until explicitly rebuilt.
- **Unchecked Is Not Passed:** A mandatory criterion that could not be checked (such as a `hybrid` policy) gives `insufficient_evidence`. A check whose situation never came up, such as "approval before deletion" when nothing was deleted, is marked `did_not_apply` and does not hold back a release.
- **Trusted Local Execution Boundary:** The MVP in-process adapters (`custom_python`, `langgraph`) and `ToolProxy` are designed for trusted local agent implementations only and do not provide OS-level sandboxing against malicious Python code.
