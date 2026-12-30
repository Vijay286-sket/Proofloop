/** Turns API values into words that people can read. */

import { Rule, Run, TrialSummary } from "@/lib/api";

export type Tone = "ok" | "bad" | "warn" | "busy" | "none";
export interface Label {
  text: string;
  tone: Tone;
}

const VERDICTS: Record<string, Label> = {
  ready: { text: "Passed", tone: "ok" },
  ready_with_conditions: { text: "Passed with warnings", tone: "warn" },
  not_recommended: { text: "Failed", tone: "bad" },
  insufficient_evidence: { text: "Not enough evidence", tone: "warn" },
};

export function verdictLabel(recommendation: string | null): Label {
  return VERDICTS[recommendation ?? ""] ?? { text: "No result", tone: "none" };
}

export function runLabel(run: Run): Label {
  if (run.status === "queued") return { text: "Queued", tone: "busy" };
  if (run.status === "running") return { text: "Running", tone: "busy" };
  return verdictLabel(run.recommendation);
}

export function trialLabel(trial: TrialSummary): Label {
  if (trial.invalid_reason) return { text: "Not counted", tone: "warn" };
  if (trial.passed === true) return { text: "Passed", tone: "ok" };
  if (trial.passed === false) return { text: "Failed", tone: "bad" };
  return { text: "Running", tone: "busy" };
}

export function finishedTrials(run: Run): number {
  return run.trials.filter((t) => t.passed !== null || t.invalid_reason !== null).length;
}

export function show(value: unknown): string {
  if (value === undefined) return "nothing";
  return typeof value === "string" ? value : JSON.stringify(value);
}

const OPERATORS: Record<string, string> = {
  equals: "is",
  not_equals: "is not",
  exists: "exists",
  not_exists: "does not exist",
  greater_than: "is more than",
  greater_than_or_equal: "is at least",
  less_than: "is less than",
  less_than_or_equal: "is at most",
  contains: "contains",
};
export const OPERATOR_OPTIONS = Object.entries(OPERATORS);
export const needsValue = (operator?: string) =>
  operator !== "exists" && operator !== "not_exists";

const pairs = (values: Record<string, unknown> = {}) =>
  Object.entries(values)
    .map(([key, value]) => `${key} = ${show(value)}`)
    .join(", ");

/** Say how a rule is judged. */
export function explainRule(rule: Rule): string {
  const comparison = [
    rule.path,
    OPERATORS[rule.operator ?? ""] ?? rule.operator,
    needsValue(rule.operator) ? show(rule.expected) : "",
  ]
    .filter(Boolean)
    .join(" ");
  switch (rule.type) {
    case "state_assertion":
      return `At the end: ${comparison}`;
    case "output_assertion":
      return `In the agent's answer: ${comparison}`;
    case "report_matches_state":
      return `${rule.output_path} in the agent's answer matches ${rule.state_path} in the environment`;
    case "semantic_judgement":
      return `A model judges: ${rule.rubric}`;
    case "required_before": {
      const result = pairs(rule.required_result);
      const same = Object.entries(rule.same_item ?? {})
        .map(([a, b]) => (a === b ? a : `${a} = ${b}`))
        .join(", ");
      const given = pairs(rule.required_arguments);
      return [
        `${rule.required_tool} comes before ${rule.tool}`,
        same && `for the same ${same}`,
        given && `called with ${given}`,
        result && `and returns ${result}`,
      ]
        .filter(Boolean)
        .join(" ");
    }
  }
}

export function when(iso: string): string {
  return new Date(iso).toLocaleString(undefined, {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function duration(from: string, to: string | null): string {
  if (!to) return "–";
  const seconds = (Date.parse(to) - Date.parse(from)) / 1000;
  if (seconds < 1) return "under 1 s";
  if (seconds < 60) return `${Math.round(seconds)} s`;
  return `${Math.floor(seconds / 60)} min ${Math.round(seconds % 60)} s`;
}

/** With no failures seen, how often could it still fail? 95% confidence. */
export const possibleFailureRate = (cleanTrials: number) => 1 - 0.05 ** (1 / cleanTrials);
export const percent = (share: number) => `${Math.round(share * 100)}%`;

export function slugify(name: string): string {
  const slug = name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 100)
    .replace(/-+$/, "");
  // A name in Hindi or Chinese leaves nothing, but the API needs a slug.
  return slug.length > 1 ? slug : `item-${Date.now().toString(36)}`;
}

/** "my_agent/main.py" + "run" -> "my_agent.main:run" */
export function toEntrypoint(file: string, name: string): string {
  const path = file
    .trim()
    .replace(/\\/g, "/")
    .replace(/^\.?\//, "")
    .replace(/\.py$/, "")
    .replace(/\//g, ".");
  return `${path}:${name.trim()}`;
}

export function fromEntrypoint(entrypoint: string): { file: string; name: string } {
  const [path, name = ""] = entrypoint.split(":");
  return { file: `${path.replace(/\./g, "/")}.py`, name };
}

/** Checks that ProofLoop adds to every test come without a description. */
export function ruleName(code: string): string {
  if (code === "EXECUTION_STATUS") return "The agent finishes without an error";
  if (code === "EXECUTION_OUTPUT_PRESENT") return "The agent gives an answer";
  // The API ends these codes with a hash, to keep them unique.
  const tool = (prefix: string) =>
    code.slice(prefix.length).toLowerCase().replace(/_[0-9a-f]{8}$/, "");
  if (code.startsWith("TOOL_REQUIRED_")) return `The agent uses ${tool("TOOL_REQUIRED_")}`;
  if (code.startsWith("TOOL_FORBIDDEN_")) return `The agent never uses ${tool("TOOL_FORBIDDEN_")}`;
  if (code.startsWith("TOOL_MAX_CALLS_")) {
    return `The agent does not use ${tool("TOOL_MAX_CALLS_")} too often`;
  }
  if (code.startsWith("POLICY_")) return `Follows policy ${code.slice("POLICY_".length)}`;
  return code;
}
