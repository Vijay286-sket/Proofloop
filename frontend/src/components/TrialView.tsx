"use client";

import React, { useState } from "react";
import { Explain } from "@/components/Explain";
import { Code, Empty, JsonBlock, Loading, Note, SOFT, Status, Table, Tabs } from "@/components/ui";
import { CheckResult, Impact, Json, Page, TraceEvent, Trial } from "@/lib/api";
import { loadAll, useApi, useLoad } from "@/lib/data";
import { Label, ruleName, show } from "@/lib/text";

interface Change {
  path: string;
  before: unknown;
  after: unknown;
  change: "added" | "removed" | "changed";
}

interface Step {
  key: string;
  time: string;
  actor: string | null;
  title: React.ReactNode;
  problem?: string;
  changes: Change[];
  events: TraceEvent[];
}

function describeChange({ change, path, before, after }: Change): string {
  if (change === "removed") return `${path} removed (was ${show(before)})`;
  if (change === "added") return `${path} added: ${show(after)}`;
  return `${path}: ${show(before)} → ${show(after)}`;
}

function toolCall(name: unknown, args: unknown) {
  const text =
    args && typeof args === "object"
      ? Object.entries(args)
          .map(([key, value]) => `${key}=${show(value)}`)
          .join(", ")
      : "";
  return (
    <Code>
      {String(name)}({text})
    </Code>
  );
}

/** Join each tool call with its result, and leave out events that say nothing new. */
function toSteps(events: TraceEvent[]): Step[] {
  const start = events[0] ? Date.parse(events[0].observed_at) : 0;
  const calls = new Map(
    events
      .filter((e) => e.event_type === "tool_selected")
      .map((e) => [e.payload.call_id, e] as const),
  );
  const answered = new Set(
    events
      .filter((e) => e.event_type === "tool_result" || e.event_type === "execution_error")
      .map((e) => e.payload.call_id),
  );
  const steps: Step[] = [];
  for (const event of events) {
    const { payload } = event;
    const call = payload.call_id ? calls.get(payload.call_id) : undefined;
    const changes = payload.state_changes;
    const add = (title: React.ReactNode, more: Partial<Step> = {}) =>
      steps.push({
        key: event.id,
        time: `${((Date.parse(event.observed_at) - start) / 1000).toFixed(2)} s`,
        actor: event.actor,
        title,
        changes: Array.isArray(changes) ? (changes as Change[]) : [],
        events: call && call !== event ? [call, event] : [event],
        ...more,
      });
    switch (event.event_type) {
      case "agent_input_received":
        add("Task given to the agent");
        break;
      case "tool_selected":
        if (!answered.has(payload.call_id)) {
          add(toolCall(payload.tool_name, payload.arguments), { problem: "No answer recorded" });
        }
        break;
      case "tool_result":
        add(toolCall(payload.tool_name, call?.payload.arguments));
        break;
      case "execution_error":
        add(
          payload.tool_name
            ? toolCall(payload.tool_name, call?.payload.arguments ?? payload.arguments)
            : "The agent stopped with an error",
          { problem: [payload.code, payload.message ?? payload.error_type].filter(Boolean).join(": ") },
        );
        break;
      case "graph_node_completed":
        add("Finished its part");
        break;
      case "agent_output":
        add("Final answer");
        break;
    }
  }
  return steps;
}

function Log({ events, blame }: { events: TraceEvent[]; blame: Map<string, string[]> }) {
  const steps = toSteps(events);
  if (steps.length === 0) return <p className="text-muted">Nothing was recorded.</p>;
  return (
    <ol className="divide-y divide-line rounded-md border border-line">
      {steps.map((step) => {
        const rules = [...new Set(step.events.flatMap((e) => blame.get(e.id) ?? []))];
        return (
          <li key={step.key} className={rules.length > 0 ? "bg-bad-soft" : ""}>
            <details>
              <summary className="grid grid-cols-[4rem_minmax(0,1fr)] gap-x-3 px-3 py-2 hover:bg-subtle sm:grid-cols-[4rem_8rem_minmax(0,1fr)]">
                <span className="font-mono text-[13px] text-muted tabular-nums">{step.time}</span>
                <span className="truncate text-muted max-sm:hidden">{step.actor ?? "agent"}</span>
                <span className="min-w-0">
                  {step.actor && <span className="mr-2 text-muted sm:hidden">{step.actor}</span>}
                  {step.title}
                  {step.problem && <span className="block text-bad">{step.problem}</span>}
                  {step.changes.map((change) => (
                    <span key={change.path} className="block break-words">
                      <Code>{describeChange(change)}</Code>
                    </span>
                  ))}
                  {rules.map((rule) => (
                    <span key={rule} className="block font-medium text-bad">
                      Broke the rule: {rule}
                    </span>
                  ))}
                </span>
              </summary>
              <div className="space-y-2 px-3 pb-3">
                {step.events.map((e) => (
                  <JsonBlock key={e.id} value={e.payload} />
                ))}
              </div>
            </details>
          </li>
        );
      })}
    </ol>
  );
}

const OUTCOMES: Record<CheckResult["outcome"], Label> = {
  pass: { text: "Passed", tone: "ok" },
  fail: { text: "Failed", tone: "bad" },
  error: { text: "Could not be checked", tone: "bad" },
  not_applicable: { text: "Did not apply", tone: "none" },
};
const nameOf = (r: CheckResult) => r.details.description ?? ruleName(r.criterion_code);
const ORDER = ["fail", "error", "pass", "not_applicable"];

function Checks({ results }: { results: CheckResult[] }) {
  if (results.length === 0) return <p className="text-muted">This test has no rules.</p>;
  const sorted = [...results].sort((a, b) => ORDER.indexOf(a.outcome) - ORDER.indexOf(b.outcome));
  return (
    <Table head={["Rule", "Result", "Why"]}>
      {sorted.map((r) => (
        <tr key={r.id}>
          <td>
            {nameOf(r)}
            {r.severity === "advisory" && <span className="block text-muted">Warning only</span>}
          </td>
          <td>
            <Status label={OUTCOMES[r.outcome]} />
          </td>
          <td className="break-words">{r.explanation}</td>
        </tr>
      ))}
    </Table>
  );
}

function Impacts({ trialId }: { trialId: string }) {
  const impacts = useApi<Page<Impact>>(`/impacts/runs/${trialId}?limit=200`);
  if (!impacts.data) return <Loading of={[impacts]} />;
  const latest = new Map<string, Impact>();
  for (const item of impacts.data.items) {
    const known = latest.get(item.impact_group_id);
    if (!known || known.version_number < item.version_number) {
      latest.set(item.impact_group_id, item);
    }
  }
  if (latest.size === 0) return <p className="text-muted">No impact was calculated.</p>;
  return (
    <>
      <p className="mb-2 text-muted">Simulated. No real loss happened.</p>
      <Table head={["Kind", "Amount at risk", "Status", "Advice"]}>
        {[...latest.values()].map((i) => (
          <tr key={i.id}>
            <td>{i.impact_type.replaceAll("_", " ")}</td>
            <td className="whitespace-nowrap tabular-nums">
              {i.exposure_amount === null
                ? "–"
                : `${Number(i.exposure_amount).toLocaleString()} ${i.currency ?? ""}`}
            </td>
            <td>{i.impact_status.replaceAll("_", " ")}</td>
            <td>{i.recommendation}</td>
          </tr>
        ))}
      </Table>
    </>
  );
}

const TABS = [
  ["log", "Log"],
  ["rules", "Rules"],
  ["answer", "Agent's answer"],
  ["state", "Environment at the end"],
  ["impact", "Impact"],
] as Array<[string, string]>;

/** Everything recorded about one trial. */
export function TrialView({
  trialId,
  evaluationId,
}: {
  trialId: string;
  evaluationId: string | null;
}) {
  const [tab, setTab] = useState("log");
  const loaded = useLoad(`trial ${trialId} ${evaluationId}`, async (request) => {
    const [trial, events, results] = await Promise.all([
      request<Trial>(`/runs/${trialId}`),
      loadAll<TraceEvent>(request, `/runs/${trialId}/events`, 200),
      evaluationId
        ? loadAll<CheckResult>(request, `/evaluations/${evaluationId}/results`, 200)
        : Promise.resolve([]),
    ]);
    const failed = results.filter((r) => r.outcome === "fail" && r.evidence_count > 0);
    const evidence = await Promise.all(
      failed.map((r) =>
        request<Array<{ execution_event_id: string }>>(
          `/evaluations/${evaluationId}/results/${r.id}/evidence`,
        ),
      ),
    );
    return { trial, events, results, failed, evidence };
  });
  if (!loaded.data) return <Loading of={[loaded]} />;

  const { trial, events, results, failed, evidence } = loaded.data;
  const blame = new Map<string, string[]>();
  failed.forEach((result, i) => {
    for (const { execution_event_id: id } of evidence[i]) {
      blame.set(id, [
        ...(blame.get(id) ?? []),
        nameOf(result),
      ]);
    }
  });
  const failures = results.filter((r) => r.outcome === "fail");
  const json = (value: Json | null, missing: string) =>
    value === null ? <p className="text-muted">{missing}</p> : <JsonBlock value={value} />;

  return (
    <div>
      {trial.invalid_reason && (
        <Note tone="warn">
          Not counted, because something other than the agent went wrong: {trial.invalid_reason}
        </Note>
      )}
      {trial.error_summary && !trial.invalid_reason && (
        <Note tone="bad">
          The agent {trial.status === "timed_out" ? "ran out of time" : "crashed"}:{" "}
          {show(trial.error_summary.message)}
        </Note>
      )}
      {failures.length > 0 && (
        <ul className={`mb-4 space-y-1 rounded-md px-3 py-2 ${SOFT.bad}`}>
          {failures.map((f) => (
            <li key={f.id}>
              <span className="font-medium">Broke the rule: {nameOf(f)}.</span> {f.explanation}
              {f.details.harm && ` Harm: ${f.details.harm}.`}
            </li>
          ))}
        </ul>
      )}
      {failures.length > 0 && <Explain trialId={trialId} />}
      <Tabs label="Trial details" options={TABS} value={tab} onChange={setTab} />
      {tab === "log" && <Log events={events} blame={blame} />}
      {tab === "rules" &&
        (evaluationId ? (
          <Checks results={results} />
        ) : (
          <Empty title="This trial was not judged" />
        ))}
      {tab === "answer" && json(trial.output_payload, "The agent gave no answer.")}
      {tab === "state" && json(trial.final_state, "The final state was not recorded.")}
      {tab === "impact" && <Impacts trialId={trialId} />}
    </div>
  );
}
