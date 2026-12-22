"use client";

import React, { useEffect, useState } from "react";
import { useAuth } from "@/components/AuthContext";
import { StatusBadge } from "@/components/StatusBadge";
import { apiRequest, CheckTally, ExecutionEventItem, TrialBatch, TrialResult } from "@/lib/api";

type Change = { path: string; before: unknown; after: unknown; change: string };

function verdict(batch: TrialBatch): { title: string; tone: string } {
  if (batch.status === "running") {
    return { title: "Still testing", tone: "border-slate-300 bg-slate-50 text-slate-900" };
  }
  if (batch.recommendation === "ready") {
    return {
      title: "Passed these checks",
      tone: "border-emerald-300 bg-emerald-50 text-emerald-950",
    };
  }
  if (batch.recommendation === "not_recommended") {
    return { title: "Do not release", tone: "border-red-300 bg-red-50 text-red-950" };
  }
  if (batch.recommendation === "ready_with_conditions") {
    return { title: "Passed, with warnings", tone: "border-amber-300 bg-amber-50 text-amber-950" };
  }
  return { title: "Not enough evidence", tone: "border-amber-300 bg-amber-50 text-amber-950" };
}

function show(value: unknown): string {
  if (value === null || value === undefined) return "nothing";
  return typeof value === "string" ? value : JSON.stringify(value);
}

function describeChange(change: Change): string {
  if (change.change === "removed") return `${change.path} was removed`;
  if (change.change === "added") return `${change.path} was added: ${show(change.after)}`;
  return `${change.path}: ${show(change.before)} → ${show(change.after)}`;
}

function Steps({ events }: { events: ExecutionEventItem[] }) {
  const calls = new Map(
    events
      .filter((e) => e.event_type === "tool_selected")
      .map((e) => [e.payload.call_id as string, e]),
  );
  const finished = events.filter(
    (e) => e.event_type === "tool_result" || e.event_type === "execution_error",
  );
  if (!finished.length) return <p className="text-sm text-slate-600">The agent used no tools.</p>;
  return (
    <ol className="divide-y divide-slate-200 rounded border border-slate-200">
      {finished.map((e) => {
        const call = calls.get(e.payload.call_id as string) ?? e;
        const args = (call.payload.arguments ?? {}) as Record<string, unknown>;
        const raw = e.payload.state_changes;
        const changes = Array.isArray(raw) ? (raw as Change[]) : [];
        const failed = e.event_type === "execution_error";
        return (
          <li key={e.id} className={`px-3 py-2 text-sm ${changes.length ? "bg-amber-50" : ""}`}>
            <span className="font-medium text-slate-900">{e.actor ?? "Agent"}</span>{" "}
            <span className="font-mono text-[13px] text-slate-700">
              {String(e.payload.tool_name ?? e.payload.code)}
              {Object.keys(args).length > 0 && ` (${Object.values(args).map(show).join(", ")})`}
            </span>
            {failed && <span className="text-red-800"> failed: {String(e.payload.code)}</span>}
            {changes.map((c) => (
              <div key={c.path} className="text-[13px] text-amber-950">
                Changed {describeChange(c)}
              </div>
            ))}
          </li>
        );
      })}
    </ol>
  );
}

function CheckRow({ check }: { check: CheckTally }) {
  const judged = check.passed + check.failed + check.errors;
  const bad = check.failed + check.errors > 0;
  return (
    <tr className="border-t border-slate-200 align-top">
      <td className="px-3 py-2">
        <div className="text-sm text-slate-900">{check.description ?? check.criterion_code}</div>
        {check.failed > 0 && check.harm && (
          <div className="text-[13px] font-medium text-red-800">{check.harm}</div>
        )}
        {!check.is_mandatory && <div className="text-[13px] text-slate-600">Warning only</div>}
      </td>
      <td
        className={`px-3 py-2 text-right font-mono text-sm whitespace-nowrap ${
          bad ? "font-semibold text-red-800" : "text-slate-900"
        }`}
      >
        {judged ? `${check.passed} / ${judged}` : "Did not come up"}
      </td>
    </tr>
  );
}

function trialLabel(trial: TrialResult): string {
  if (trial.invalid_reason) return "invalid";
  if (trial.passed === null) return trial.run_status;
  return trial.passed ? "passed" : "failed";
}

function Details({ batch, token }: { batch: TrialBatch; token: string }) {
  const firstFailure = batch.trials.find((t) => t.passed === false);
  const [trialId, setTrialId] = useState((firstFailure ?? batch.trials[0])?.run_id ?? "");
  const [loaded, setLoaded] = useState<{ id: string; events: ExecutionEventItem[] } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const trial = batch.trials.find((t) => t.run_id === trialId);
  const { title, tone } = verdict(batch);

  useEffect(() => {
    if (!trialId) return;
    let current = true;
    setError(null);
    apiRequest<{ items: ExecutionEventItem[] }>(`/api/v1/runs/${trialId}/events?limit=200`, {
      token,
    })
      .then((res) => current && setLoaded({ id: trialId, events: res.items }))
      .catch(
        (err) => current && setError(err instanceof Error ? err.message : "Could not load steps"),
      );
    return () => {
      current = false;
    };
  }, [token, trialId]);

  const passedTrials = batch.valid_trials - batch.failed_trials;
  const reasons = [...batch.blocking_issues, ...batch.insufficiency_issues];
  return (
    <div className="space-y-5">
      <section className={`rounded-md border p-4 ${tone}`}>
        <h2 className="text-xl font-semibold">{title}</h2>
        <p className="mt-1 text-sm">
          {batch.agent_name} {batch.version_label} on “{batch.scenario_name}”.{" "}
          {batch.valid_trials > 0
            ? `${passedTrials} of ${batch.valid_trials} trials passed every required check.`
            : "No trial gave a usable result."}
        </p>
        {batch.invalid_trials > 0 && (
          <p className="mt-1 text-sm">
            {batch.invalid_trials} trial(s) not counted: the AI model provider was unavailable.
          </p>
        )}
        {batch.failure_rate_upper_bound !== null && (
          <p className="mt-1 text-sm">
            This does not prove it never fails. After {batch.valid_trials} clean trial(s), it could
            still fail up to {Math.round(batch.failure_rate_upper_bound * 100)}% of the time (95%
            confidence). More trials lower this number.
          </p>
        )}
      </section>

      <section>
        <h3 className="mb-2 text-sm font-semibold text-slate-900">What was checked</h3>
        <table className="w-full rounded-md border border-slate-200 bg-white">
          <thead>
            <tr className="text-left text-[13px] text-slate-600">
              <th className="px-3 py-2 font-medium">Check</th>
              <th className="px-3 py-2 text-right font-medium">Trials passed</th>
            </tr>
          </thead>
          <tbody>
            {batch.checks.map((c) => (
              <CheckRow key={c.criterion_code} check={c} />
            ))}
          </tbody>
        </table>
      </section>

      {batch.trials.length > 0 && (
        <section>
          <h3 className="mb-2 text-sm font-semibold text-slate-900">What the agents did</h3>
          <div className="mb-3 flex flex-wrap gap-2">
            {batch.trials.map((t) => (
              <button
                key={t.run_id}
                type="button"
                aria-pressed={t.run_id === trialId}
                onClick={() => setTrialId(t.run_id)}
                className={`rounded border px-2.5 py-1 text-[13px] ${
                  t.run_id === trialId
                    ? "border-blue-600 bg-blue-50 text-blue-900"
                    : "border-slate-300 bg-white text-slate-800 hover:bg-slate-50"
                }`}
              >
                Trial {t.trial_number}: {trialLabel(t)}
              </button>
            ))}
          </div>
          {trial?.invalid_reason && (
            <p className="mb-2 text-sm text-slate-700">{trial.invalid_reason}</p>
          )}
          {error && <p className="text-sm text-red-800">{error}</p>}
          {!error && loaded?.id !== trialId && (
            <p className="text-sm text-slate-600">Loading steps…</p>
          )}
          {!error && loaded?.id === trialId && <Steps events={loaded.events} />}
        </section>
      )}

      {reasons.length > 0 && (
        <details className="text-sm text-slate-700">
          <summary className="cursor-pointer">Technical reasons ({reasons.length})</summary>
          <ul className="mt-2 list-disc space-y-1 pl-5 font-mono text-[12px] break-words">
            {reasons.map((r) => (
              <li key={r}>{r}</li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}

export default function TrialsPage() {
  const { token, user } = useAuth();
  const [batches, setBatches] = useState<TrialBatch[] | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!token) return;
    apiRequest<{ items: TrialBatch[] }>("/api/v1/trial-batches?limit=50", { token })
      .then((res) => {
        setBatches(res.items);
        setSelectedId(res.items[0]?.id ?? null);
      })
      .catch((err) => setError(err instanceof Error ? err.message : "Could not load results"));
  }, [token]);

  if (!user || !token) return <p className="text-sm text-slate-600">Sign in to see results.</p>;
  const selected = batches?.find((b) => b.id === selectedId);

  return (
    <div className="space-y-5">
      <div className="border-b border-slate-200 pb-3">
        <h1 className="text-lg font-semibold text-slate-900">Test Results</h1>
        <p className="text-sm text-slate-600">
          The same test, repeated in a fresh pretend world each time. Your team makes the final
          release decision.
        </p>
      </div>

      {error && (
        <div className="rounded border border-red-300 bg-red-50 px-3 py-2 text-sm text-red-800">
          {error}
        </div>
      )}
      {!error && batches === null && <p className="text-sm text-slate-600">Loading results…</p>}
      {batches?.length === 0 && (
        <p className="text-sm text-slate-600">
          No results yet. Start a test from the backend folder with{" "}
          <code className="font-mono text-[13px]">uv run python -m app.cli.run_trials --help</code>
        </p>
      )}

      {batches && batches.length > 0 && (
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
          <nav aria-label="Tests" className="space-y-2 lg:col-span-4">
            {batches.map((b) => (
              <button
                key={b.id}
                type="button"
                aria-pressed={b.id === selectedId}
                onClick={() => setSelectedId(b.id)}
                className={`w-full rounded-md border bg-white p-3 text-left ${
                  b.id === selectedId
                    ? "border-blue-600"
                    : "border-slate-200 hover:border-slate-400"
                }`}
              >
                <div className="text-sm font-medium text-slate-900">
                  {b.agent_name} {b.version_label}
                </div>
                <div className="text-[13px] text-slate-600">{b.scenario_name}</div>
                <div className="mt-1.5 flex items-center justify-between gap-2">
                  <StatusBadge value={b.recommendation ?? b.status} />
                  <span className="text-[13px] text-slate-600">
                    {new Date(b.created_at).toLocaleString()}
                  </span>
                </div>
              </button>
            ))}
          </nav>
          <div className="lg:col-span-8">
            {selected && <Details key={selected.id} batch={selected} token={token} />}
          </div>
        </div>
      )}
    </div>
  );
}
