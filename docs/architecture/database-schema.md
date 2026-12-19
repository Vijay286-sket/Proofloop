# ProofLoop Database & Domain Architecture (Phase 2)

## Overview

ProofLoop uses PostgreSQL 19 (synchronous SQLAlchemy 2.x + `psycopg` v3 + Alembic) with a 16-table relational domain schema (17 tables including `alembic_version`) designed for **evidence-backed assurance** and **historical immutability**.

- **Primary Keys:** `UUID` across all domain entities.
- **Timestamps:** UTC `TIMESTAMPTZ` (`DateTime(timezone=True)`).
- **Deletion Policy:** `ON DELETE RESTRICT` across all foreign keys; logical entities (`users`, `agents`, `policies`, `scenarios`) use `is_active` for deactivation.
- **Monetary Values:** `NUMERIC(14, 2)` with `CHECK (is_simulated = true)` in MVP.
- **JSONB Usage:** Strictly for variable payloads (`config_snapshot`, `rule_config`, `input_payload`, `payload`, `formula_inputs`, `thresholds_config`).

## Tables

| Category | Tables | Mutability |
|---|---|---|
| Actors | `users` (`hashed_password` nullable until Phase 3) | Mutable |
| Agents | `agents`, `agent_versions` | `agents` mutable; `agent_versions` **immutable** |
| Policies | `policies`, `policy_versions` | `policies` mutable; `policy_versions` **immutable** |
| Scenarios | `scenarios`, `scenario_versions`, `scenario_version_policies` | `scenarios` mutable; versions/bindings **immutable** |
| Execution | `test_runs`, `execution_events` | `test_runs` status transitions; `execution_events` **immutable** |
| Evaluation & Evidence | `evaluations`, `evaluation_results`, `evaluation_result_evidence` | **Immutable** |
| Business Impact | `business_impacts` | **Immutable** |
| Release Assessment | `release_assessments`, `release_assessment_evaluations` | **Immutable** |

## Database-Enforced Safeguards

1. **Same-Run Evidence Integrity:** Composite foreign keys `(test_run_id, evaluation_result_id)` and `(test_run_id, execution_event_id)` on `evaluation_result_evidence` guarantee an evaluation result can only cite execution events from the exact same `test_run`.
2. **Release Assessment Integrity:** Composite foreign keys `(agent_version_id, release_assessment_id)` and `(agent_version_id, evaluation_id)` on `release_assessment_evaluations` guarantee a release assessment can only include evaluations belonging to the assessed `agent_version`.
3. **Historical Immutability:** Enforced at two layers:
   - **PostgreSQL triggers (`trg_<table_name>_immutable`):** `BEFORE UPDATE OR DELETE` calling `prevent_immutable_record_mutation()` on all 11 immutable tables.
   - **SQLAlchemy ORM guard (`ImmutableRecordMixin`):** `before_flush` session listener raising `ImmutabilityError`.
4. **Simulated Exposure Consistency:** `business_impacts` enforces `is_simulated = true` and requires `exposure_amount >= 0` + `currency` when `calculation_status = 'calculated'`, and `exposure_amount IS NULL` when `unavailable`.
