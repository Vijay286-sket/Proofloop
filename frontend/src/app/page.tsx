"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { useAuth } from "@/components/AuthContext";
import { StatusBadge } from "@/components/StatusBadge";
import {
  AgentItem,
  apiRequest,
  EvaluationItem,
  ReleaseAssessmentItem,
  ScenarioItem,
  TestRunItem,
} from "@/lib/api";

export default function OverviewPage() {
  const { token, user, loading: authLoading } = useAuth();
  const [agents, setAgents] = useState<AgentItem[]>([]);
  const [scenarios, setScenarios] = useState<ScenarioItem[]>([]);
  const [runs, setRuns] = useState<TestRunItem[]>([]);
  const [evaluations, setEvaluations] = useState<EvaluationItem[]>([]);
  const [assessments, setAssessments] = useState<ReleaseAssessmentItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!token) return;
    setLoading(true);
    setError(null);
    Promise.all([
      apiRequest<{ items: AgentItem[] }>("/api/v1/agents?limit=100", { token }),
      apiRequest<{ items: ScenarioItem[] }>("/api/v1/scenarios?limit=100", { token }),
      apiRequest<{ items: TestRunItem[] }>("/api/v1/runs?limit=100", { token }),
      apiRequest<EvaluationItem[]>("/api/v1/evaluations?limit=100", { token }),
      apiRequest<{ items: ReleaseAssessmentItem[] }>("/api/v1/release-assessments?limit=50", {
        token,
      }),
    ])
      .then(([ag, sc, rn, ev, rel]) => {
        setAgents(ag.items || []);
        setScenarios(sc.items || []);
        setRuns(rn.items || []);
        setEvaluations(ev || []);
        setAssessments(rel.items || []);
      })
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load overview"))
      .finally(() => setLoading(false));
  }, [token]);

  if (authLoading) {
    return <div className="text-xs font-mono text-slate-500">VERIFYING SESSION...</div>;
  }

  if (!user) {
    return (
      <div className="rounded-md border border-slate-200 bg-white p-8 max-w-xl mx-auto mt-8">
        <div className="text-xs font-mono uppercase tracking-wider text-blue-600">
          ProofLoop Assurance Platform
        </div>
        <h1 className="mt-2 text-lg font-semibold text-slate-900">
          Evidence-Backed AI Agent Decision Assurance
        </h1>
        <p className="mt-2 text-sm text-slate-600">
          Sign in to inspect agent execution traces, deterministic policy evaluations, simulated
          financial/operational/compliance impact ledgers, and formal release readiness decisions.
        </p>
        <Link
          href="/login"
          className="mt-5 inline-flex rounded bg-blue-600 px-4 py-1.5 text-xs font-medium text-white hover:bg-blue-700"
        >
          Sign in
        </Link>
      </div>
    );
  }

  const passedEvals = evaluations.filter((e) => e.status === "passed").length;
  const failedEvals = evaluations.filter((e) => e.status === "failed").length;
  const completedRuns = runs.filter((r) => r.status === "completed").length;
  const failedRuns = runs.filter((r) => r.status === "failed" || r.status === "timed_out").length;
  const passRate =
    evaluations.length > 0 ? Math.round((passedEvals / evaluations.length) * 100) : null;

  const chartData = [
    { name: "Passed Evals", count: passedEvals, color: "#059669" },
    { name: "Failed Evals", count: failedEvals, color: "#dc2626" },
    { name: "Completed Runs", count: completedRuns, color: "#2563eb" },
    { name: "Failed/Timeout", count: failedRuns, color: "#d97706" },
  ];

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 pb-3">
        <div>
          <h1 className="text-lg font-semibold text-slate-900">
            Operational Assurance Command Centre
          </h1>
          <p className="text-xs text-slate-500">
            Live telemetry from controlled executions, deterministic evaluations, and release gates.
          </p>
        </div>
        <span className="rounded border border-slate-300 bg-white px-2.5 py-1 font-mono text-[11px] text-slate-600">
          SIMULATED ENVIRONMENT
        </span>
      </div>

      {error && (
        <div className="rounded border border-red-300 bg-red-50 px-3 py-2 text-xs text-red-800">
          {error}
        </div>
      )}

      {loading ? (
        <div className="text-xs font-mono text-slate-500">LOADING TELEMETRY...</div>
      ) : (
        <>
          {/* Compact Hairline Strip */}
          <div className="grid grid-cols-2 sm:grid-cols-5 bg-white border border-slate-200 rounded-md divide-y sm:divide-y-0 sm:divide-x divide-slate-200">
            <div className="px-4 py-3">
              <div className="text-[11px] font-medium uppercase tracking-wider text-slate-500">
                Agents
              </div>
              <div className="mt-1 text-xl font-semibold tabular-nums text-slate-900">
                {agents.length}
              </div>
            </div>
            <div className="px-4 py-3">
              <div className="text-[11px] font-medium uppercase tracking-wider text-slate-500">
                Scenarios
              </div>
              <div className="mt-1 text-xl font-semibold tabular-nums text-slate-900">
                {scenarios.length}
              </div>
            </div>
            <div className="px-4 py-3">
              <div className="text-[11px] font-medium uppercase tracking-wider text-slate-500">
                Test Runs
              </div>
              <div className="mt-1 text-xl font-semibold tabular-nums text-slate-900">
                {runs.length}
              </div>
            </div>
            <div className="px-4 py-3">
              <div className="text-[11px] font-medium uppercase tracking-wider text-slate-500">
                Eval Pass Rate
              </div>
              <div className="mt-1 text-xl font-semibold tabular-nums text-slate-900">
                {passRate !== null ? `${passRate}%` : "—"}
              </div>
            </div>
            <div className="px-4 py-3">
              <div className="text-[11px] font-medium uppercase tracking-wider text-slate-500">
                Assessments
              </div>
              <div className="mt-1 text-xl font-semibold tabular-nums text-slate-900">
                {assessments.length}
              </div>
            </div>
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
            {/* Recent Evaluations Table */}
            <div className="lg:col-span-7 bg-white border border-slate-200 rounded-md overflow-hidden">
              <div className="flex items-center justify-between px-4 py-2.5 border-b border-slate-200 bg-slate-50/70">
                <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-700">
                  Recent Evaluations
                </h2>
                <Link
                  href="/evaluations"
                  className="text-xs font-medium text-blue-600 hover:underline"
                >
                  Open Evaluations →
                </Link>
              </div>
              {evaluations.length === 0 ? (
                <div className="p-4 text-xs text-slate-500">No evaluations recorded yet.</div>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead className="border-b border-slate-200 bg-slate-50 text-[11px] uppercase text-slate-500">
                      <tr>
                        <th className="px-3 py-2 font-medium">Evaluation</th>
                        <th className="px-3 py-2 font-medium">Run</th>
                        <th className="px-3 py-2 font-medium">Score</th>
                        <th className="px-3 py-2 font-medium">Status</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {evaluations.slice(0, 6).map((ev) => (
                        <tr key={ev.id} className="hover:bg-slate-50/70">
                          <td className="px-3 py-2 font-mono text-slate-800">
                            {ev.id.slice(0, 8)}
                          </td>
                          <td className="px-3 py-2 font-mono text-slate-500">
                            {ev.test_run_id.slice(0, 8)}
                          </td>
                          <td className="px-3 py-2 tabular-nums text-slate-700">
                            {ev.score !== null && ev.score !== undefined
                              ? `${Math.round(ev.score * 100)}%`
                              : "—"}
                          </td>
                          <td className="px-3 py-2">
                            <StatusBadge value={ev.status} />
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>

            {/* Execution & Evaluation Distribution */}
            <div className="lg:col-span-5 bg-white border border-slate-200 rounded-md p-4">
              <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-700">
                Execution & Evaluation Signals
              </h2>
              <div className="mt-3 h-52">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={chartData}>
                    <CartesianGrid strokeDasharray="2 2" stroke="#e2e8f0" vertical={false} />
                    <XAxis dataKey="name" tick={{ fontSize: 11, fill: "#475569" }} />
                    <YAxis allowDecimals={false} tick={{ fontSize: 11, fill: "#475569" }} />
                    <Tooltip />
                    <Bar dataKey="count" radius={[2, 2, 0, 0]}>
                      {chartData.map((entry) => (
                        <Cell key={entry.name} fill={entry.color} />
                      ))}
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </div>
          </div>

          {/* Release Readiness Gate */}
          <div className="bg-white border border-slate-200 rounded-md overflow-hidden">
            <div className="flex items-center justify-between px-4 py-2.5 border-b border-slate-200 bg-slate-50/70">
              <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-700">
                Release Readiness Gate
              </h2>
              <Link
                href="/release-assessments"
                className="text-xs font-medium text-blue-600 hover:underline"
              >
                Decision Documents →
              </Link>
            </div>
            {assessments.length === 0 ? (
              <div className="p-4 text-xs text-slate-500">No release assessments generated yet.</div>
            ) : (
              <div className="divide-y divide-slate-100">
                {assessments.slice(0, 5).map((a) => (
                  <div
                    key={a.id}
                    className="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5 text-xs hover:bg-slate-50"
                  >
                    <div className="flex items-center gap-3 min-w-0">
                      <span className="font-mono text-slate-500">
                        AV:{a.agent_version_id.slice(0, 8)} • v{a.version_number}
                      </span>
                      <span className="text-slate-800 truncate">{a.rationale}</span>
                    </div>
                    <StatusBadge value={a.status} />
                  </div>
                ))}
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
}
