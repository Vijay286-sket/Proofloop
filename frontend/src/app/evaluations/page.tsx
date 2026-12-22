"use client";

import React, { useEffect, useState } from "react";
import { useAuth } from "@/components/AuthContext";
import { StatusBadge } from "@/components/StatusBadge";
import { apiRequest, EvaluationItem, EvaluationResultItem, TestRunItem } from "@/lib/api";

export default function EvaluationsPage() {
  const { token, user } = useAuth();
  const [evaluations, setEvaluations] = useState<EvaluationItem[]>([]);
  const [runs, setRuns] = useState<TestRunItem[]>([]);
  const [selectedRunId, setSelectedRunId] = useState("");
  const [selectedEval, setSelectedEval] = useState<EvaluationItem | null>(null);
  const [results, setResults] = useState<EvaluationResultItem[]>([]);
  const [filter, setFilter] = useState<"all" | "fail" | "pass" | "not_applicable">("all");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!token) return;
    apiRequest<EvaluationItem[]>("/api/v1/evaluations?limit=50", { token })
      .then((res) => {
        setEvaluations(res || []);
        if (res?.length) setSelectedEval(res[0]);
      })
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load evaluations"));

    apiRequest<{ items: TestRunItem[] }>("/api/v1/runs?limit=50", { token }).then((res) => {
      setRuns(res.items || []);
      if (res.items?.length) setSelectedRunId(res.items[0].id);
    });
  }, [token]);

  useEffect(() => {
    if (!token || !selectedEval) return;
    apiRequest<{ items: EvaluationResultItem[] }>(
      `/api/v1/evaluations/${selectedEval.id}/results?limit=100`,
      { token },
    )
      .then((res) => setResults(res.items || []))
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load results"));
  }, [token, selectedEval]);

  const handleEvaluateRun = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!token || !selectedRunId) return;
    setError(null);
    try {
      const created = await apiRequest<EvaluationItem>("/api/v1/evaluations", {
        method: "POST",
        token,
        body: { test_run_id: selectedRunId },
      });
      setEvaluations((prev) => [created, ...prev]);
      setSelectedEval(created);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Evaluation failed");
    }
  };

  if (!user) return <div className="text-xs font-mono text-slate-500">SIGN IN REQUIRED</div>;
  const canWrite = user.role === "admin" || user.role === "engineer";
  const filteredResults =
    filter === "all" ? results : results.filter((r) => r.outcome === filter);

  return (
    <div className="space-y-5">
      <div className="border-b border-slate-200 pb-3">
        <h1 className="text-lg font-semibold text-slate-900">Deterministic Evaluations</h1>
        <p className="text-xs text-slate-500">
          Structured acceptance criteria verification, mandatory policy gates, and evidence links.
        </p>
      </div>

      {error && (
        <div className="rounded border border-red-300 bg-red-50 px-3 py-2 text-xs text-red-800">
          {error}
        </div>
      )}

      {canWrite && (
        <form
          onSubmit={handleEvaluateRun}
          className="rounded-md border border-slate-200 bg-white p-3.5 flex flex-wrap gap-3 items-end"
        >
          <div className="flex-1 min-w-[240px]">
            <label className="block text-[11px] font-medium uppercase text-slate-600">
              Target Test Run
            </label>
            <select
              value={selectedRunId}
              onChange={(e) => setSelectedRunId(e.target.value)}
              className="mt-1 w-full rounded border border-slate-300 px-2.5 py-1.5 text-xs font-mono"
            >
              {runs.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.id.slice(0, 8)} • {r.status}
                </option>
              ))}
            </select>
          </div>
          <button
            type="submit"
            disabled={!selectedRunId}
            className="rounded bg-blue-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-blue-700"
          >
            Evaluate Run
          </button>
        </form>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
        <div className="lg:col-span-4 bg-white border border-slate-200 rounded-md overflow-hidden">
          <div className="px-3 py-2 border-b border-slate-200 bg-slate-50 text-[11px] font-semibold uppercase tracking-wider text-slate-600">
            Evaluations ({evaluations.length})
          </div>
          <div className="divide-y divide-slate-100">
            {evaluations.map((ev) => (
              <button
                key={ev.id}
                type="button"
                onClick={() => setSelectedEval(ev)}
                className={`w-full text-left px-3 py-2.5 text-xs ${
                  selectedEval?.id === ev.id
                    ? "bg-blue-50/70 border-l-2 border-blue-600"
                    : "hover:bg-slate-50"
                }`}
              >
                <div className="flex items-center justify-between">
                  <span className="font-mono font-medium text-slate-900">{ev.id.slice(0, 8)}</span>
                  <StatusBadge value={ev.status} />
                </div>
                <div className="mt-1 font-mono text-[11px] text-slate-500">
                  Run:{ev.test_run_id.slice(0, 8)} • v{ev.evaluator_version}
                </div>
              </button>
            ))}
          </div>
        </div>

        <div className="lg:col-span-8 bg-white border border-slate-200 rounded-md overflow-hidden">
          {selectedEval ? (
            <>
              <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 border-b border-slate-200 bg-slate-50/60">
                <div>
                  <h2 className="text-sm font-semibold font-mono text-slate-900">
                    EVAL {selectedEval.id}
                  </h2>
                  <p className="font-mono text-[11px] text-slate-500">
                    Score:{" "}
                    {selectedEval.score !== null && selectedEval.score !== undefined
                      ? `${Math.round(selectedEval.score * 100)}%`
                      : "N/A"}{" "}
                    • Criteria: {results.length}
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  {(["all", "fail", "pass", "not_applicable"] as const).map((tab) => (
                    <button
                      key={tab}
                      type="button"
                      onClick={() => setFilter(tab)}
                      className={`rounded px-2 py-1 text-[11px] font-mono uppercase ${
                        filter === tab
                          ? "bg-slate-900 text-white"
                          : "bg-white border border-slate-300 text-slate-600 hover:bg-slate-100"
                      }`}
                    >
                      {tab === "not_applicable" ? "unevaluable" : tab}
                    </button>
                  ))}
                  <StatusBadge value={selectedEval.status} />
                </div>
              </div>

              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-slate-200 bg-slate-50 text-[11px] uppercase text-slate-500">
                    <tr>
                      <th className="px-3 py-2 font-medium">Criterion</th>
                      <th className="px-3 py-2 font-medium">Category</th>
                      <th className="px-3 py-2 font-medium">Gate</th>
                      <th className="px-3 py-2 font-medium">Outcome</th>
                      <th className="px-3 py-2 font-medium">Explanation</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {filteredResults.map((r) => (
                      <tr key={r.id} className="hover:bg-slate-50/70">
                        <td className="px-3 py-2.5 font-mono font-medium text-slate-900">
                          {r.criterion_code}
                        </td>
                        <td className="px-3 py-2.5 font-mono text-[11px] text-slate-600">
                          {r.category}
                        </td>
                        <td className="px-3 py-2.5 font-mono text-[11px] text-slate-600">
                          {r.is_mandatory ? "MANDATORY" : "ADVISORY"}
                        </td>
                        <td className="px-3 py-2.5">
                          <StatusBadge value={r.outcome} />
                        </td>
                        <td className="px-3 py-2.5 text-slate-700">{r.explanation}</td>
                      </tr>
                    ))}
                    {filteredResults.length === 0 && (
                      <tr>
                        <td colSpan={5} className="px-3 py-4 text-slate-500">
                          No criteria match the selected filter.
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>
            </>
          ) : (
            <p className="p-4 text-xs text-slate-500">Select an evaluation to inspect criteria.</p>
          )}
        </div>
      </div>
    </div>
  );
}
