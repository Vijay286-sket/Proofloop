"use client";

import React, { useEffect, useState } from "react";
import { useAuth } from "@/components/AuthContext";
import { StatusBadge } from "@/components/StatusBadge";
import { AgentItem, AgentVersionItem, apiRequest, ReleaseAssessmentItem } from "@/lib/api";

export default function ReleaseAssessmentsPage() {
  const { token, user } = useAuth();
  const [assessments, setAssessments] = useState<ReleaseAssessmentItem[]>([]);
  const [agentVersions, setAgentVersions] = useState<(AgentVersionItem & { agentName: string })[]>([]);
  const [selectedAvId, setSelectedAvId] = useState("");
  const [selected, setSelected] = useState<ReleaseAssessmentItem | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!token) return;
    apiRequest<{ items: ReleaseAssessmentItem[] }>("/api/v1/release-assessments?limit=50", {
      token,
    })
      .then((res) => {
        setAssessments(res.items || []);
        if (res.items?.length) setSelected(res.items[0]);
      })
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load assessments"));

    apiRequest<AgentItem[]>("/api/v1/agents", { token }).then(async (ag) => {
      const avs: (AgentVersionItem & { agentName: string })[] = [];
      for (const a of ag) {
        const vRes = await apiRequest<AgentVersionItem[]>(`/api/v1/agents/${a.id}/versions`, {
          token,
        });
        avs.push(...vRes.map((v) => ({ ...v, agentName: a.name })));
      }
      setAgentVersions(avs);
      if (avs.length) setSelectedAvId(avs[0].id);
    });
  }, [token]);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!token || !selectedAvId) return;
    setError(null);
    try {
      const created = await apiRequest<ReleaseAssessmentItem>("/api/v1/release-assessments", {
        method: "POST",
        token,
        body: { agent_version_id: selectedAvId },
      });
      setAssessments((prev) => [created, ...prev]);
      setSelected(created);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Assessment creation failed");
    }
  };

  if (!user) return <div className="text-xs font-mono text-slate-500">SIGN IN REQUIRED</div>;
  const canWrite = user.role === "admin" || user.role === "engineer";
  const summary = (selected?.summary || {}) as Record<string, unknown>;
  const criteria = (summary.readiness_criteria || []) as Array<{
    criterion: string;
    passed: boolean;
  }>;
  const blockers = (summary.blocking_issues || []) as string[];
  const insufficiencies = (summary.insufficiency_issues || []) as string[];

  return (
    <div className="space-y-5">
      <div className="border-b border-slate-200 pb-3">
        <h1 className="text-lg font-semibold text-slate-900">Release Decision Documents</h1>
        <p className="text-xs text-slate-500">
          ProofLoop recommends readiness based on verified evidence. Human operators retain final
          release authority.
        </p>
      </div>

      {error && (
        <div className="rounded border border-red-300 bg-red-50 px-3 py-2 text-xs text-red-800">
          {error}
        </div>
      )}

      {canWrite && (
        <form
          onSubmit={handleCreate}
          className="rounded-md border border-slate-200 bg-white p-3.5 flex flex-wrap gap-3 items-end"
        >
          <div className="flex-1 min-w-[240px]">
            <label className="block text-[11px] font-medium uppercase text-slate-600">
              Agent Version
            </label>
            <select
              value={selectedAvId}
              onChange={(e) => setSelectedAvId(e.target.value)}
              className="mt-1 w-full rounded border border-slate-300 px-2.5 py-1.5 text-xs font-mono"
            >
              {agentVersions.map((av) => (
                <option key={av.id} value={av.id}>
                  {av.agentName} {av.version_label}
                </option>
              ))}
            </select>
          </div>
          <button
            type="submit"
            disabled={!selectedAvId}
            className="rounded bg-blue-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-blue-700"
          >
            Generate Assessment
          </button>
        </form>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
        <div className="lg:col-span-4 bg-white border border-slate-200 rounded-md overflow-hidden">
          <div className="px-3 py-2 border-b border-slate-200 bg-slate-50 text-[11px] font-semibold uppercase tracking-wider text-slate-600">
            Assessment History ({assessments.length})
          </div>
          <div className="divide-y divide-slate-100">
            {assessments.map((a) => (
              <button
                key={a.id}
                type="button"
                onClick={() => setSelected(a)}
                className={`w-full text-left px-3 py-2.5 text-xs ${
                  selected?.id === a.id
                    ? "bg-blue-50/70 border-l-2 border-blue-600"
                    : "hover:bg-slate-50"
                }`}
              >
                <div className="flex items-center justify-between">
                  <span className="font-mono font-medium text-slate-900">
                    v{a.version_number} • AV:{a.agent_version_id.slice(0, 8)}
                  </span>
                  <StatusBadge value={a.status} />
                </div>
                <div className="mt-1 text-[11px] text-slate-500 truncate">{a.rationale}</div>
              </button>
            ))}
          </div>
        </div>

        {/* Formal Release Decision Document */}
        <div className="lg:col-span-8 bg-white border border-slate-200 rounded-md p-5 space-y-5">
          {selected ? (
            <>
              <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-200 pb-4">
                <div>
                  <div className="text-[11px] font-mono uppercase tracking-wider text-slate-500">
                    RELEASE DECISION DOCUMENT • ASSESSMENT v{selected.version_number}
                  </div>
                  <h2 className="mt-1 text-base font-semibold text-slate-900 font-mono">
                    {selected.id}
                  </h2>
                  <div className="mt-1 text-xs font-mono text-slate-500">
                    AgentVersion: {selected.agent_version_id} • Created: {selected.created_at}
                  </div>
                </div>
                <StatusBadge value={selected.status} />
              </div>

              <div className="rounded border border-slate-200 bg-slate-50 p-3.5 text-xs text-slate-800">
                <span className="font-semibold uppercase text-[11px] text-slate-500 block mb-1">
                  Recommendation Rationale
                </span>
                {selected.rationale}
              </div>

              {blockers.length > 0 && (
                <div className="rounded border border-red-300 bg-red-50 p-3.5 text-xs">
                  <div className="font-semibold uppercase text-[11px] text-red-900">
                    Blocking Criteria ({blockers.length})
                  </div>
                  <ul className="mt-1.5 list-disc list-inside text-red-800 space-y-1">
                    {blockers.map((b, idx) => (
                      <li key={idx}>{b}</li>
                    ))}
                  </ul>
                </div>
              )}

              {insufficiencies.length > 0 && (
                <div className="rounded border border-amber-300 bg-amber-50 p-3.5 text-xs">
                  <div className="font-semibold uppercase text-[11px] text-amber-900">
                    Evidence Gaps / Stale Dependencies ({insufficiencies.length})
                  </div>
                  <ul className="mt-1.5 list-disc list-inside text-amber-900 space-y-1">
                    {insufficiencies.map((ins, idx) => (
                      <li key={idx}>{ins}</li>
                    ))}
                  </ul>
                </div>
              )}

              {Array.isArray(selected.conditions) && selected.conditions.length > 0 && (
                <div className="rounded border border-amber-200 bg-amber-50/50 p-3.5 text-xs">
                  <div className="font-semibold uppercase text-[11px] text-amber-800">
                    Conditions
                  </div>
                  <ul className="mt-1 list-disc list-inside text-amber-800 space-y-1">
                    {selected.conditions.map((c, idx) => (
                      <li key={idx}>{String(c)}</li>
                    ))}
                  </ul>
                </div>
              )}

              {criteria.length > 0 && (
                <div>
                  <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-600">
                    Readiness Gates
                  </h3>
                  <div className="mt-2 border border-slate-200 rounded overflow-hidden">
                    <table className="w-full text-left text-xs">
                      <thead className="bg-slate-50 border-b border-slate-200 text-[11px] uppercase text-slate-500">
                        <tr>
                          <th className="px-3 py-2 font-medium">Gate</th>
                          <th className="px-3 py-2 font-medium">Status</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {criteria.map((c) => (
                          <tr key={c.criterion}>
                            <td className="px-3 py-2 font-mono text-slate-800">{c.criterion}</td>
                            <td className="px-3 py-2">
                              <StatusBadge value={c.passed ? "pass" : "fail"} />
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}

              <div>
                <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-600">
                  Impact & Evidence Provenance
                </h3>
                <pre className="mt-2 rounded border border-slate-200 bg-slate-50 p-3 font-mono text-[11px] overflow-x-auto">
                  {JSON.stringify(
                    {
                      financial_exposure_by_currency: summary.financial_exposure_by_currency,
                      operational_rework_minutes: summary.operational_rework_minutes,
                      compliance_violation_count: summary.compliance_violation_count,
                      evaluation_ids: summary.evaluation_ids,
                      impact_summary_references: summary.impact_summary_references,
                      evidence_references: summary.evidence_references,
                    },
                    null,
                    2,
                  )}
                </pre>
              </div>
            </>
          ) : (
            <p className="text-xs text-slate-500">Select an assessment to view its decision document.</p>
          )}
        </div>
      </div>
    </div>
  );
}
