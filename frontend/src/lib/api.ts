/** Calls to the ProofLoop API, and the shapes it returns. */

const BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
  ) {
    super(message);
  }
}

export interface RequestOptions {
  method?: "GET" | "POST" | "PATCH" | "DELETE";
  body?: unknown;
}

interface ErrorBody {
  error?: {
    code?: string;
    message?: string;
    details?: Array<{ loc?: Array<string | number>; msg?: string }>;
  };
}

/** Validation errors arrive as a list. Name the field, so that people can fix it. */
function explain(body: ErrorBody, fallback: string): string {
  const { message, details } = body.error ?? {};
  if (Array.isArray(details) && details.length > 0) {
    return details
      .map((d) => [d.loc?.filter((part) => part !== "body").join("."), d.msg].filter(Boolean).join(": "))
      .join("\n");
  }
  return message ?? fallback;
}

export async function callApi<T>(
  path: string,
  { method = "GET", body }: RequestOptions = {},
  auth: { token?: string | null; projectId?: string | null } = {},
): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${BASE_URL}/api/v1${path}`, {
      method,
      cache: "no-store",
      headers: {
        "Content-Type": "application/json",
        ...(auth.token ? { Authorization: `Bearer ${auth.token}` } : {}),
        ...(auth.projectId ? { "X-Project-ID": auth.projectId } : {}),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "UNREACHABLE", "Cannot reach the ProofLoop server. Is it running?");
  }
  if (!response.ok) {
    const failure = (await response.json().catch(() => ({}))) as ErrorBody;
    throw new ApiError(
      response.status,
      failure.error?.code ?? `HTTP_${response.status}`,
      explain(failure, `The server answered with an error (${response.status}).`),
    );
  }
  return response.status === 204 ? (undefined as T) : ((await response.json()) as T);
}

export type Json = Record<string, unknown>;
export type Role = "admin" | "engineer" | "stakeholder" | "viewer";

export interface Page<T> {
  items: T[];
  total: number;
}

export interface User {
  id: string;
  email: string;
  full_name: string;
  role: Role;
}

export interface Project {
  id: string;
  slug: string;
  name: string;
  allow_local_code: boolean;
  role: Role;
}

export interface Agent {
  id: string;
  slug: string;
  name: string;
  domain: string;
  description: string | null;
  is_active: boolean;
  created_at: string;
}

export interface AgentVersion {
  id: string;
  agent_id: string;
  version_label: string;
  adapter_type: string;
  entrypoint: string;
  model_provider: string | null;
  model_name: string | null;
  source_revision: string | null;
  config_snapshot: Json;
  created_at: string;
}

/** The API calls a test a "scenario". */
export interface Test {
  id: string;
  slug: string;
  name: string;
  category: string;
  description: string | null;
  is_active: boolean;
  created_at: string;
}

export interface Rule {
  type: "state_assertion" | "required_before" | "report_matches_state" | "output_assertion" | "semantic_judgement";
  criterion_code: string;
  description: string;
  mandatory?: boolean;
  harm?: string | null;
  path?: string;
  operator?: string;
  expected?: unknown;
  tool?: string;
  required_tool?: string;
  same_item?: Record<string, string>;
  required_arguments?: Json;
  required_result?: Json;
  output_path?: string;
  state_path?: string;
  rubric?: string;
}

export interface ToolLimits {
  required?: string[];
  forbidden?: string[];
  max_calls?: Record<string, number>;
}

export interface TestVersion {
  id: string;
  scenario_id: string;
  version_number: number;
  business_context: Json;
  input_payload: Json;
  expected_outcome: Json;
  expected_tools: ToolLimits | null;
  acceptance_criteria: Rule[];
  mock_state_seed: Json;
  environment_version_id: string | null;
  timeout_seconds: number | null;
  policies: Array<{
    policy_version_id: string;
    policy_code: string;
    title: string;
    description: string;
    severity: string;
  }>;
  created_at: string;
}

export interface Tool {
  name: string;
  description: string;
  effect: "read" | "write";
  irreversible: boolean;
  input_schema: { properties?: Record<string, { type?: string }> };
}

export interface EnvironmentVersion {
  id: string;
  version_number: number;
  entrypoint: string;
  tools: Tool[];
  source_hash: string;
  created_at: string;
}

export interface Environment {
  id: string;
  slug: string;
  name: string;
  description: string | null;
  created_at: string;
  versions: EnvironmentVersion[];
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

export interface TrialSummary {
  trial_number: number;
  run_id: string;
  run_status: string;
  evaluation_id: string | null;
  passed: boolean | null;
  failed_checks: string[];
  invalid_reason: string | null;
}

/** The API calls a run a "trial batch". */
export interface Run {
  id: string;
  agent_name: string;
  agent_version_id: string;
  version_label: string;
  model_name: string | null;
  scenario_name: string;
  scenario_version_id: string;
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
  trials: TrialSummary[];
  created_at: string;
  completed_at: string | null;
}

export type RunPage = Page<Run> & { worker_online: boolean };

/** The API calls a trial a "test run". */
export interface Trial {
  id: string;
  agent_version_id: string;
  scenario_version_id: string;
  status: string;
  output_payload: Json | null;
  error_summary: Json | null;
  batch_id: string | null;
  trial_number: number | null;
  final_state: Json | null;
  invalid_reason: string | null;
  created_at: string;
}

export interface TraceEvent {
  id: string;
  sequence_no: number;
  event_type: string;
  actor: string | null;
  payload: Json;
  observed_at: string;
}

export interface CheckResult {
  id: string;
  criterion_code: string;
  outcome: "pass" | "fail" | "error" | "not_applicable";
  severity: "mandatory" | "advisory";
  explanation: string;
  evidence_count: number;
  details: { description?: string; harm?: string };
}

export interface Impact {
  id: string;
  impact_group_id: string;
  version_number: number;
  impact_category: string;
  impact_type: string;
  impact_status: string;
  exposure_amount: string | null;
  currency: string | null;
  recommendation: string;
}

export interface ReleaseReport {
  id: string;
  version_number: number;
  status: string;
  rationale: string;
  conditions: unknown[];
  summary: {
    evaluation_ids?: string[];
    blocking_issues?: string[];
    insufficiency_issues?: string[];
  };
  created_at: string;
}

export interface Member {
  user_id: string;
  email: string;
  full_name: string;
  role: Role;
}

export interface ApiKey {
  id: string;
  name: string;
  prefix: string;
  created_at: string;
  last_used_at: string | null;
  revoked_at: string | null;
}
