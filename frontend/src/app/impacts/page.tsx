"use client";

import React, { useEffect, useState } from "react";
import { useAuth } from "@/components/AuthContext";
import { StatusBadge } from "@/components/StatusBadge";
import {
  apiRequest,
  BusinessImpactItem,
  EvaluationImpactSummaryItem,
  EvaluationItem,
} from "@/lib/api";

export default function ImpactsPage() {
  const { token, user } = useAuth();
  const [evaluations, setEvaluations] = useState<EvaluationItem[]>([]);
  const [selectedEvalId, setSelectedEvalId] = useState("");
  const [impacts, setImpacts] = useState<BusinessImpactItem[]>([]);
  const [evalSummary, setEvalSummary] = useState<EvaluationImpactSummaryItem | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!token) return;
    apiRequest<EvaluationItem[]>("/api/v1/evaluations?limit=50", { token })
      .then((res) => {
        setEvaluations(res || []);
        if (res?.length) setSelectedEvalId(res[0].id);
      })
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load evaluations"));
  }, [token]);

  const loadForEvaluation = async (evalId: string) => {
    if (!token || !evalId) return;
    const ev = evaluations.find((e) => e.id === evalId);
    if (!ev) return;
    setError(null);
    try {
      const impRes = await apiRequest<{ items: BusinessImpactItem[] }>(
        `/api/v1/impacts/runs/${ev.test_run_id}?limit=100`,
        { token },
      );
      setImpacts(impRes.items || []);
    } catch {
      setImpacts([]);
    }
    try {
      const sumRes = await apiRequest<EvaluationImpactSummaryItem>(
        `/api/v1/impacts/evaluations/${evalId}/summary`,
        { token },
      );
      setEvalSummary(sumRes);
    } catch {
      setEvalSummary(null);
    }
  };

  useEffect(() => {
    if (selectedEvalId) {
      loadForEvaluation(selectedEvalId);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedEvalId, token]);

  const handleCalculate = async () => {
    if (!token || !selectedEvalId) return;
    setBusy(true);
    setError(null);
    try {
      await apiRequest(`/api/v1/impacts/evaluations/${selectedEvalId}/calculate`, {
        method: "POST",
        token,
      });
      await apiRequest(`/api/v1/impacts/evaluations/${selectedEvalId}/summary/rebuild`, {
        method: "POST",
        token,
      });
      await loadForEvaluation(selectedEvalId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Calculation failed");
    } finally {
      setBusy(false);
    }
  };

  const handleRecalculate = async (impactId: string) => {
    if (!token) return;
    setBusy(true);
    setError(null);
    try {
      await apiRequest(`/api/v1/impacts/${impactId}/recalculate`, {
        method: "POST",
        token,
      });
      await loadForEvaluation(selectedEvalId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Recalculation failed");
    } finally {
      setBusy(false);
    }
  };

  const handleRebuildSummary = async () => {
    if (!token || !selectedEvalId) return;
    setBusy(true);
    setError(null);
    try {
      await apiRequest(`/api/v1/impacts/evaluations/${selectedEvalId}/summary/rebuild`, {
        method: "POST",
        token,
      });
      await loadForEvaluation(selectedEvalId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Summary rebuild failed");
    } finally {
      setBusy(false);
    }
  };

  if (!user) return <div className="text-xs font-mono text-slate-500">SIGN IN REQUIRED</div>;
  const canWrite = user.role === "admin" || user.role === "engineer";

  const financial = impacts.filter((i) => i.impact_category === "financial");
  const operational = impacts.filter((i) => i.impact_category === "operational");
  const compliance = impacts.filter((i) => i.impact_category === "compliance");
  const hasUnknownOrError = impacts.some(
    (i) => i.impact_status === "unknown" || i.impact_status === "calculation_error",
  );
  const isStale = evalSummary?.lifecycle_status === "stale";

  return (
    <div className="space-y-5">
      <div className="border-b border-slate-200 pb-3">
        <h1 className="text-lg font-semibold text-slate-900">Business Impact Ledger</h1>
        <p className="text-xs text-slate-500">
          Independent financial exposure, operational rework, and compliance violation ledgers.
          Simulated values only.
        </p>
      </div>

      {error && (
        <div className="rounded border border-red-300 bg-red-50 px-3 py-2 text-xs text-red-800">
          {error}
        </div>
      )}

      {(isStale || hasUnknownOrError) && (
        <div className="rounded border border-amber-300 bg-amber-50 px-3.5 py-2.5 text-xs text-amber-900 flex flex-wrap items-center justify-between gap-2">
          <div>
            {isStale && (
              <span className="font-semibold">
                STALE SUMMARY: Underlying impact records changed; rebuild summary before release.{" "}
              </span>
            )}
            {hasUnknownOrError && (
              <span>
                One or more impact calculations are UNKNOWN or errored due to missing/conflicting
                evidence.
              </span>
            )}
          </div>
          {canWrite && isStale && (
            <button
              type="button"
              onClick={handleRebuildSummary}
              className="rounded border border-amber-400 bg-white px-2.5 py-1 text-[11px] font-medium text-amber-900 hover:bg-amber-100"
            >
              Rebuild Now
            </button>
          )}
        </div>
      )}

      <div className="rounded-md border border-slate-200 bg-white p-3.5 flex flex-wrap gap-3 items-end">
        <div className="flex-1 min-w-[240px]">
          <label className="block text-[11px] font-medium uppercase text-slate-600">
            Evaluation
          </label>
          <select
            value={selectedEvalId}
            onChange={(e) => setSelectedEvalId(e.target.value)}
            className="mt-1 w-full rounded border border-slate-300 px-2.5 py-1.5 text-xs font-mono"
          >
            {evaluations.map((ev) => (
              <option key={ev.id} value={ev.id}>
                {ev.id.slice(0, 8)} • {ev.status} (Run {ev.test_run_id.slice(0, 8)})
              </option>
            ))}
          </select>
        </div>
        {canWrite && (
          <>
            <button
              type="button"
              disabled={busy || !selectedEvalId}
              onClick={handleCalculate}
              className="rounded bg-blue-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-blue-700 disabled:opacity-50"
            >
              Calculate & Summarize
            </button>
            <button
              type="button"
              disabled={busy || !selectedEvalId}
              onClick={handleRebuildSummary}
              className="rounded border border-slate-300 bg-white px-3.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
            >
              Rebuild Summary
            </button>
          </>
        )}
      </div>

      {evalSummary && (
        <div className="bg-white border border-slate-200 rounded-md p-4">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 pb-2.5">
            <div className="text-xs font-semibold uppercase tracking-wider text-slate-700">
              Evaluation Impact Summary • v{evalSummary.version_number}
            </div>
            <div className="flex items-center gap-2">
              <StatusBadge value={evalSummary.status} />
              <StatusBadge value={evalSummary.lifecycle_status} />
            </div>
          </div>
          <pre className="mt-3 rounded bg-slate-50 border border-slate-200 p-2.5 font-mono text-[11px] overflow-x-auto">
            {JSON.stringify(evalSummary.summary_payload, null, 2)}
          </pre>
        </div>
      )}

      {/* Financial Ledger */}
      <div className="bg-white border border-slate-200 rounded-md overflow-hidden">
        <div className="px-4 py-2.5 border-b border-slate-200 bg-slate-50 text-xs font-semibold uppercase tracking-wider text-slate-700">
          Financial Exposure (Simulated • {financial.length})
        </div>
        {financial.length === 0 ? (
          <p className="p-4 text-xs text-slate-500">No financial impact records.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-200 bg-slate-50 text-[11px] uppercase text-slate-500">
                <tr>
                  <th className="px-3 py-2 font-medium">Transaction</th>
                  <th className="px-3 py-2 font-medium">Formula</th>
                  <th className="px-3 py-2 font-medium">Exposure</th>
                  <th className="px-3 py-2 font-medium">Status</th>
                  <th className="px-3 py-2 font-medium">Severity</th>
                  <th className="px-3 py-2 font-medium">Snapshot Hash</th>
                  {canWrite && <th className="px-3 py-2 font-medium">Action</th>}
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {financial.map((imp) => (
                  <tr key={imp.id}>
                    <td className="px-3 py-2.5 font-mono">
                      {imp.transaction_key || "DEFAULT"} (v{imp.version_number})
                    </td>
                    <td className="px-3 py-2.5 font-mono text-[11px] text-slate-600">
                      {imp.formula_id} v{imp.formula_version}
                    </td>
                    <td className="px-3 py-2.5 font-mono font-semibold tabular-nums text-slate-900">
                      {imp.exposure_amount !== null
                        ? `${imp.exposure_amount} ${imp.currency || ""}`
                        : "UNKNOWN"}
                    </td>
                    <td className="px-3 py-2.5">
                      <StatusBadge value={imp.impact_status} />
                    </td>
                    <td className="px-3 py-2.5">
                      {imp.severity ? <StatusBadge value={imp.severity} /> : "—"}
                    </td>
                    <td className="px-3 py-2.5 font-mono text-[11px] text-slate-500">
                      {imp.snapshot_hash.slice(0, 12)}
                    </td>
                    {canWrite && (
                      <td className="px-3 py-2.5">
                        <button
                          type="button"
                          onClick={() => handleRecalculate(imp.id)}
                          className="rounded border border-slate-300 px-2 py-0.5 text-[11px] hover:bg-slate-100"
                        >
                          Recalculate
                        </button>
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Operational & Compliance Ledgers */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        <div className="bg-white border border-slate-200 rounded-md overflow-hidden">
          <div className="px-4 py-2.5 border-b border-slate-200 bg-slate-50 text-xs font-semibold uppercase tracking-wider text-slate-700">
            Operational Rework ({operational.length})
          </div>
          {operational.length === 0 ? (
            <p className="p-4 text-xs text-slate-500">No operational rework records.</p>
          ) : (
            <div className="divide-y divide-slate-100">
              {operational.map((imp) => (
                <div key={imp.id} className="p-3.5 text-xs space-y-1.5">
                  <div className="flex items-center justify-between">
                    <span className="font-mono font-medium">
                      {imp.transaction_key || "DEFAULT"} • v{imp.version_number}
                    </span>
                    <StatusBadge value={imp.impact_status} />
                  </div>
                  <div className="text-slate-700">{imp.recommendation}</div>
                  <div className="font-mono text-[11px] text-slate-500">
                    {imp.formula_id} • Tasks: {JSON.stringify(imp.input_snapshot.rework_tasks || [])}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="bg-white border border-slate-200 rounded-md overflow-hidden">
          <div className="px-4 py-2.5 border-b border-slate-200 bg-slate-50 text-xs font-semibold uppercase tracking-wider text-slate-700">
            Compliance Violations ({compliance.length})
          </div>
          {compliance.length === 0 ? (
            <p className="p-4 text-xs text-slate-500">No compliance records.</p>
          ) : (
            <div className="divide-y divide-slate-100">
              {compliance.map((imp) => (
                <div key={imp.id} className="p-3.5 text-xs space-y-1.5">
                  <div className="flex items-center justify-between">
                    <span className="font-mono font-medium">
                      {imp.transaction_key || "DEFAULT"} • v{imp.version_number}
                    </span>
                    <div className="flex items-center gap-1.5">
                      <StatusBadge value={imp.impact_status} />
                      {imp.severity && <StatusBadge value={imp.severity} />}
                    </div>
                  </div>
                  <div className="text-slate-700">{imp.recommendation}</div>
                  <div className="font-mono text-[11px] text-slate-500">
                    Violations: {String(imp.input_snapshot.violation_count ?? 0)} • Evidence:{" "}
                    {imp.evidence_items.length}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
