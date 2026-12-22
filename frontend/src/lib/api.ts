export interface ApiErrorEnvelope {
  error?: {
    code?: string;
    message?: string;
    request_id?: string;
    details?: unknown;
  };
}

export class ApiClientError extends Error {
  status: number;
  code: string;
  requestId?: string;

  constructor(status: number, code: string, message: string, requestId?: string) {
    super(message);
    this.status = status;
    this.code = code;
    this.requestId = requestId;
  }
}

export function getApiBaseUrl(): string {
  if (typeof window !== "undefined") {
    return process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000";
  }
  return process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000";
}

export async function apiRequest<T>(
  path: string,
  options: {
    method?: string;
    token?: string | null;
    body?: unknown;
  } = {},
): Promise<T> {
  const baseUrl = getApiBaseUrl();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
  };
  if (options.token) {
    headers["Authorization"] = `Bearer ${options.token}`;
  }

  const res = await fetch(`${baseUrl}${path}`, {
    method: options.method ?? "GET",
    headers,
    body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
    cache: "no-store",
  });

  if (!res.ok) {
    let errBody: ApiErrorEnvelope = {};
    try {
      errBody = (await res.json()) as ApiErrorEnvelope;
    } catch {
      // ignore non-JSON error bodies
    }
    throw new ApiClientError(
      res.status,
      errBody.error?.code || `HTTP_${res.status}`,
      errBody.error?.message || res.statusText || "Request failed",
      errBody.error?.request_id,
    );
  }

  if (res.status === 204) {
    return undefined as T;
  }
  return (await res.json()) as T;
}

export interface UserProfile {
  id: string;
  email: string;
  full_name: string;
  role: "admin" | "engineer" | "stakeholder" | "viewer";
  is_active: boolean;
}

export interface AgentItem {
  id: string;
  slug: string;
  name: string;
  domain: string;
  description: string | null;
  is_active: boolean;
  created_at: string;
}

export interface AgentVersionItem {
  id: string;
  agent_id: string;
  version_label: string;
  adapter_type: string;
  entrypoint: string;
  model_provider: string | null;
  model_name: string | null;
  source_revision: string | null;
  artifact_digest: string | null;
  prompt_hash: string | null;
  config_snapshot: Record<string, unknown>;
  created_at: string;
}

export interface ScenarioItem {
  id: string;
  slug: string;
  name: string;
  category: string;
  description: string | null;
  is_active: boolean;
  created_at: string;
}

export interface ScenarioVersionItem {
  id: string;
  scenario_id: string;
  version_number: number;
  business_context: Record<string, unknown>;
  input_payload: Record<string, unknown>;
  expected_outcome: Record<string, unknown>;
  expected_tools: string[] | Record<string, unknown> | null;
  acceptance_criteria: unknown[];
  mock_state_seed: Record<string, unknown>;
  policy_version_ids?: string[];
  created_at: string;
}

export interface TestRunItem {
  id: string;
  agent_version_id: string;
  scenario_version_id: string;
  status: string;
  output_payload: Record<string, unknown> | null;
  error_summary: Record<string, unknown> | null;
  execution_metadata: Record<string, unknown>;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
}

export interface ExecutionEventItem {
  id: string;
  test_run_id: string;
  sequence_no: number;
  event_type: string;
  source_framework: string;
  actor: string | null;
  payload: Record<string, unknown>;
  observed_at: string;
}

export interface EvaluationItem {
  id: string;
  test_run_id: string;
  agent_version_id: string;
  evaluator_version: string;
  status: string;
  llm_used: boolean;
  score?: number | null;
  summary?: Record<string, unknown>;
  created_at: string;
}

export interface EvaluationResultItem {
  id: string;
  evaluation_id: string;
  criterion_code: string;
  category: string;
  evaluation_method: string;
  outcome: string;
  is_mandatory: boolean;
  explanation: string;
  expected_value?: unknown;
  actual_value?: unknown;
  policy_version_id: string | null;
}

export interface BusinessImpactItem {
  id: string;
  test_run_id: string;
  impact_group_id: string;
  version_number: number;
  supersedes_id: string | null;
  impact_category: "financial" | "operational" | "compliance";
  impact_type: string;
  transaction_key: string | null;
  impact_status: "calculated" | "unknown" | "not_applicable" | "calculation_error";
  calculation_status: string;
  exposure_amount: string | null;
  currency: string | null;
  severity: string | null;
  formula_id: string;
  formula_version: string;
  formula_inputs: Record<string, unknown>;
  input_snapshot: Record<string, unknown>;
  provenance_snapshot: Record<string, unknown>;
  snapshot_hash: string;
  recommendation: string;
  created_at: string;
  evidence_items: Array<{
    id: string;
    source_type: string;
    source_id: string | null;
    fact_name: string;
    fact_role: string;
    validation_status: string;
    source_value_snapshot: Record<string, unknown>;
  }>;
}

export interface EvaluationImpactSummaryItem {
  id: string;
  evaluation_id: string;
  version_number: number;
  status: string;
  lifecycle_status: string | null;
  summary_payload: Record<string, unknown>;
  dependency_snapshot: Record<string, unknown>;
  created_at: string;
}

export interface ReleaseAssessmentItem {
  id: string;
  agent_version_id: string;
  version_number: number;
  status: "ready" | "ready_with_conditions" | "not_recommended" | "insufficient_evidence";
  thresholds_config: Record<string, unknown>;
  summary: Record<string, unknown>;
  conditions: unknown[];
  rationale: string;
  assessed_by: string;
  created_at: string;
}

export interface CheckTally {
  criterion_code: string;
  description: string | null;
  harm: string | null;
  is_mandatory: boolean;
  passed: number;
  failed: number;
  not_applicable: number;
  errors: number;
}

export interface TrialResult {
  trial_number: number;
  run_id: string;
  run_status: string;
  evaluation_id: string | null;
  passed: boolean | null;
  failed_checks: string[];
  invalid_reason: string | null;
}

export interface TrialBatch {
  id: string;
  agent_name: string;
  version_label: string;
  model_name: string | null;
  scenario_name: string;
  scenario_version_number: number;
  status: "queued" | "running" | "completed" | "stopped";
  stop_requested: boolean;
  stop_reason: string | null;
  planned_trials: number;
  valid_trials: number;
  invalid_trials: number;
  failed_trials: number;
  failure_rate_upper_bound: number | null;
  recommendation: string | null;
  rationale: string | null;
  blocking_issues: string[];
  insufficiency_issues: string[];
  checks: CheckTally[];
  trials: TrialResult[];
  created_at: string;
}

export interface TrialBatchList {
  items: TrialBatch[];
  worker_online: boolean;
}
