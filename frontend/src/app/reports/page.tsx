"use client";

import React, { useEffect, useState } from "react";
import { useAuth } from "@/components/AuthContext";
import { StatusBadge } from "@/components/StatusBadge";
import { apiRequest, ReleaseAssessmentItem } from "@/lib/api";

interface ComparisonResult {
  left_assessment_id: string;
  right_assessment_id: string;
  left_status: string;
  right_status: string;
  status_changed: boolean;
  blockers_added: string[];
  blockers_resolved: string[];
  left_exposure_by_currency: Record<string, string>;
  right_exposure_by_currency: Record<string, string>;
  summary_diff: Record<string, unknown>;
}

export default function ReportsPage() {
  const { token, user } = useAuth();
  const [view, setView] = useState<"business" | "engineering">("business");
  const [assessments, setAssessments] = useState<ReleaseAssessmentItem[]>([]);
  const [selectedId, setSelectedId] = useState("");
  const [leftId, setLeftId] = useState("");
  const [rightId, setRightId] = useState("");
  const [comparison, setComparison] = useState<ComparisonResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!token) return;
    apiRequest<{ items: ReleaseAssessmentItem[] }>("/api/v1/release-assessments?limit=50", {
      token,
    })
      .then((res) => {
        const items = res.items || [];
        setAssessments(items);
        if (items.length > 0) {
          setSelectedId(items[0].id);
          setLeftId(items[0].id);
          setRightId(items[Math.min(1, items.length - 1)].id);
        }
      })
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load reports"));
  }, [token]);

  const handleCompare = async () => {
    if (!token || !leftId || !rightId) return;
    setError(null);
    try {
      const res = await apiRequest<ComparisonResult>(
        `/api/v1/release-assessments/compare?left_id=${leftId}&right_id=${rightId}`,
        { token },
      );
      setComparison(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Comparison failed");
    }
  };

  if (!user) return <div className="text-xs font-mono text-slate-500">SIGN IN REQUIRED</div>;

  const current = assessments.find((a) => a.id === selectedId) || null;
  const summary = (current?.summary || {}) as Record<string, unknown>;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 pb-3">
        <div>
          <h1 className="text-lg font-semibold text-slate-900">
            Assurance Reports & Version Comparison
          </h1>
          <p className="text-xs text-slate-500">
            Stakeholder and Engineering perspectives derived from identical execution evidence.
          </p>
        </div>
        <div className="inline-flex rounded border border-slate-300 bg-white p-0.5">
          <button
            type="button"
            onClick={() => setView("business")}
            className={`rounded px-3 py-1 text-xs font-medium ${
              view === "business" ? "bg-slate-900 text-white" : "text-slate-600"
            }`}
          >
            Business View
          </button>
          <button
            type="button"
            onClick={() => setView("engineering")}
            className={`rounded px-3 py-1 text-xs font-medium ${
              view === "engineering" ? "bg-slate-900 text-white" : "text-slate-600"
            }`}
          >
            Engineering View
          </button>
        </div>
      </div>

      {error && (
        <div className="rounded border border-red-300 bg-red-50 px-3 py-2 text-xs text-red-800">
          {error}
        </div>
      )}

      <div className="bg-white border border-slate-200 rounded-md p-4 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 pb-3">
          <select
            value={selectedId}
            onChange={(e) => setSelectedId(e.target.value)}
            className="rounded border border-slate-300 px-2.5 py-1.5 text-xs font-mono"
          >
            {assessments.map((a) => (
              <option key={a.id} value={a.id}>
                v{a.version_number} • {a.status} ({a.agent_version_id.slice(0, 8)})
              </option>
            ))}
          </select>
          {current && <StatusBadge value={current.status} />}
        </div>

        {!current ? (
          <p className="text-xs text-slate-500">No release assessments available for reporting.</p>
        ) : view === "business" ? (
          <div className="space-y-4 text-xs">
            <div className="text-slate-700">{current.rationale}</div>
            <div className="grid grid-cols-1 sm:grid-cols-3 border border-slate-200 rounded divide-y sm:divide-y-0 sm:divide-x divide-slate-200">
              <div className="p-3">
                <div className="text-[11px] uppercase text-slate-500">
                  Simulated Financial Exposure
                </div>
                <div className="mt-1 font-mono font-semibold text-sm tabular-nums">
                  {JSON.stringify(summary.financial_exposure_by_currency || {})}
                </div>
              </div>
              <div className="p-3">
                <div className="text-[11px] uppercase text-slate-500">Operational Rework</div>
                <div className="mt-1 font-mono font-semibold text-sm tabular-nums">
                  {String(summary.operational_rework_minutes ?? "0")} min
                </div>
              </div>
              <div className="p-3">
                <div className="text-[11px] uppercase text-slate-500">Compliance Violations</div>
                <div className="mt-1 font-mono font-semibold text-sm tabular-nums">
                  {String(summary.compliance_violation_count ?? 0)}
                </div>
              </div>
            </div>
          </div>
        ) : (
          <pre className="rounded border border-slate-200 bg-slate-50 p-3 font-mono text-[11px] overflow-x-auto">
            {JSON.stringify(
              {
                readiness_criteria: summary.readiness_criteria,
                blocking_issues: summary.blocking_issues,
                insufficiency_issues: summary.insufficiency_issues,
                evaluation_ids: summary.evaluation_ids,
                impact_summary_references: summary.impact_summary_references,
                evidence_references: summary.evidence_references,
              },
              null,
              2,
            )}
          </pre>
        )}
      </div>

      <div className="bg-white border border-slate-200 rounded-md p-4 space-y-4">
        <div className="text-xs font-semibold uppercase tracking-wider text-slate-700">
          Regression & Version Comparison
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 items-end">
          <div>
            <label className="block text-[11px] font-medium uppercase text-slate-600">
              Baseline (Left)
            </label>
            <select
              value={leftId}
              onChange={(e) => setLeftId(e.target.value)}
              className="mt-1 w-full rounded border border-slate-300 px-2.5 py-1.5 text-xs font-mono"
            >
              {assessments.map((a) => (
                <option key={a.id} value={a.id}>
                  v{a.version_number} ({a.status})
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="block text-[11px] font-medium uppercase text-slate-600">
              Candidate (Right)
            </label>
            <select
              value={rightId}
              onChange={(e) => setRightId(e.target.value)}
              className="mt-1 w-full rounded border border-slate-300 px-2.5 py-1.5 text-xs font-mono"
            >
              {assessments.map((a) => (
                <option key={a.id} value={a.id}>
                  v{a.version_number} ({a.status})
                </option>
              ))}
            </select>
          </div>
          <button
            type="button"
            onClick={handleCompare}
            disabled={!leftId || !rightId}
            className="rounded bg-blue-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-blue-700"
          >
            Compare Assessments
          </button>
        </div>

        {comparison && (
          <pre className="rounded border border-slate-200 bg-slate-50 p-3 font-mono text-[11px] overflow-x-auto">
            {JSON.stringify(comparison, null, 2)}
          </pre>
        )}
      </div>
    </div>
  );
}
