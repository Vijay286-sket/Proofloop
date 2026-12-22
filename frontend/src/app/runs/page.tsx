"use client";

import React, { useEffect, useState } from "react";
import { useAuth } from "@/components/AuthContext";
import { StatusBadge } from "@/components/StatusBadge";
import {
  AgentItem,
  AgentVersionItem,
  apiRequest,
  ExecutionEventItem,
  ScenarioItem,
  ScenarioVersionItem,
  TestRunItem,
} from "@/lib/api";

export default function RunsPage() {
  const { token, user } = useAuth();
  const [runs, setRuns] = useState<TestRunItem[]>([]);
  const [selectedRun, setSelectedRun] = useState<TestRunItem | null>(null);
  const [events, setEvents] = useState<ExecutionEventItem[]>([]);
  const [agentVersions, setAgentVersions] = useState<(AgentVersionItem & { agentName: string })[]>([]);
  const [scenarioVersions, setScenarioVersions] = useState<
    (ScenarioVersionItem & { scenarioName: string })[]
  >([]);
  const [selectedAvId, setSelectedAvId] = useState("");
  const [selectedSvId, setSelectedSvId] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [executing, setExecuting] = useState(false);

  useEffect(() => {
    if (!token) return;
    apiRequest<{ items: TestRunItem[] }>("/api/v1/runs?limit=50", { token })
      .then((res) => {
        setRuns(res.items || []);
        if (res.items?.length) setSelectedRun(res.items[0]);
      })
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load runs"));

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

    apiRequest<{ items: ScenarioItem[] }>("/api/v1/scenarios?limit=50", { token }).then(
      async (sc) => {
        const svs: (ScenarioVersionItem & { scenarioName: string })[] = [];
        for (const s of sc.items || []) {
          const vRes = await apiRequest<{ items: ScenarioVersionItem[] }>(
            `/api/v1/scenarios/${s.id}/versions?limit=20`,
            { token },
          );
          svs.push(...(vRes.items || []).map((v) => ({ ...v, scenarioName: s.name })));
        }
        setScenarioVersions(svs);
        if (svs.length) setSelectedSvId(svs[0].id);
      },
    );
  }, [token]);

  useEffect(() => {
    if (!token || !selectedRun) return;
    apiRequest<{ items: ExecutionEventItem[] }>(
      `/api/v1/runs/${selectedRun.id}/events?limit=200`,
      { token },
    )
      .then((res) => setEvents(res.items || []))
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load trace"));
  }, [token, selectedRun]);

  const handleStartRun = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!token || !selectedAvId || !selectedSvId) return;
    setExecuting(true);
    setError(null);
    try {
      const created = await apiRequest<TestRunItem>("/api/v1/runs", {
        method: "POST",
        token,
        body: { agent_version_id: selectedAvId, scenario_version_id: selectedSvId },
      });
      setRuns((prev) => [created, ...prev]);
      setSelectedRun(created);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Execution failed");
    } finally {
      setExecuting(false);
    }
  };

  if (!user) return <div className="text-xs font-mono text-slate-500">SIGN IN REQUIRED</div>;
  const canWrite = user.role === "admin" || user.role === "engineer";
  const durationMs = selectedRun?.execution_metadata?.duration_ms;

  return (
    <div className="space-y-5">
      <div className="border-b border-slate-200 pb-3">
        <h1 className="text-lg font-semibold text-slate-900">Execution Trace Explorer</h1>
        <p className="text-xs text-slate-500">
          Controlled in-process execution timeline, tool calls, arguments, results, and failures.
        </p>
      </div>

      {error && (
        <div className="rounded border border-red-300 bg-red-50 px-3 py-2 text-xs text-red-800">
          {error}
        </div>
      )}

      {canWrite && (
        <form
          onSubmit={handleStartRun}
          className="rounded-md border border-slate-200 bg-white p-3.5 grid grid-cols-1 sm:grid-cols-3 gap-3 items-end"
        >
          <div>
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
          <div>
            <label className="block text-[11px] font-medium uppercase text-slate-600">
              Scenario Version
            </label>
            <select
              value={selectedSvId}
              onChange={(e) => setSelectedSvId(e.target.value)}
              className="mt-1 w-full rounded border border-slate-300 px-2.5 py-1.5 text-xs font-mono"
            >
              {scenarioVersions.map((sv) => (
                <option key={sv.id} value={sv.id}>
                  {sv.scenarioName} v{sv.version_number}
                </option>
              ))}
            </select>
          </div>
          <button
            type="submit"
            disabled={executing || !selectedAvId || !selectedSvId}
            className="rounded bg-blue-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-blue-700 disabled:opacity-50"
          >
            {executing ? "Executing..." : "Execute Run"}
          </button>
        </form>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
        <div className="lg:col-span-4 bg-white border border-slate-200 rounded-md overflow-hidden">
          <div className="px-3 py-2 border-b border-slate-200 bg-slate-50 text-[11px] font-semibold uppercase tracking-wider text-slate-600">
            Test Runs ({runs.length})
          </div>
          <div className="divide-y divide-slate-100">
            {runs.map((r) => (
              <button
                key={r.id}
                type="button"
                onClick={() => setSelectedRun(r)}
                className={`w-full text-left px-3 py-2.5 text-xs ${
                  selectedRun?.id === r.id
                    ? "bg-blue-50/70 border-l-2 border-blue-600"
                    : "hover:bg-slate-50"
                }`}
              >
                <div className="flex items-center justify-between">
                  <span className="font-mono font-medium text-slate-900">{r.id.slice(0, 8)}</span>
                  <StatusBadge value={r.status} />
                </div>
                <div className="mt-1 font-mono text-[11px] text-slate-500">
                  AV:{r.agent_version_id.slice(0, 8)} • SV:{r.scenario_version_id.slice(0, 8)}
                </div>
              </button>
            ))}
          </div>
        </div>

        <div className="lg:col-span-8 bg-white border border-slate-200 rounded-md p-4 space-y-4">
          {selectedRun ? (
            <>
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 pb-3">
                <div>
                  <h2 className="text-sm font-semibold font-mono text-slate-900">
                    TRACE {selectedRun.id}
                  </h2>
                  <p className="font-mono text-[11px] text-slate-500">
                    Duration: {durationMs !== undefined ? `${String(durationMs)} ms` : "N/A"} •
                    Observable events only (no hidden chain-of-thought)
                  </p>
                </div>
                <StatusBadge value={selectedRun.status} />
              </div>

              {selectedRun.error_summary && (
                <div className="rounded border border-red-300 bg-red-50 p-3 text-xs">
                  <div className="font-semibold text-red-900">Failure Summary</div>
                  <pre className="mt-1 font-mono text-[11px] text-red-800 overflow-x-auto">
                    {JSON.stringify(selectedRun.error_summary, null, 2)}
                  </pre>
                </div>
              )}

              {selectedRun.output_payload && (
                <div>
                  <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-600">
                    Agent Output
                  </div>
                  <pre className="mt-1 rounded border border-slate-200 bg-slate-50 p-2.5 font-mono text-[11px] overflow-x-auto">
                    {JSON.stringify(selectedRun.output_payload, null, 2)}
                  </pre>
                </div>
              )}

              <div>
                <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-600">
                  Event Timeline ({events.length})
                </div>
                <div className="mt-2 border border-slate-200 rounded divide-y divide-slate-200">
                  {events.map((ev) => (
                    <div key={ev.id} className="p-3 text-xs bg-white hover:bg-slate-50/60">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2 font-mono">
                          <span className="rounded bg-slate-100 border border-slate-300 px-1.5 py-0.5 text-[10px] font-semibold text-slate-700">
                            #{ev.sequence_no}
                          </span>
                          <span className="font-semibold text-slate-900">{ev.event_type}</span>
                          <span className="text-[11px] text-slate-700">
                            by {ev.actor ?? "not recorded"}
                          </span>
                          <span className="text-[11px] text-slate-500">
                            ({ev.source_framework})
                          </span>
                        </div>
                        <span className="font-mono text-[10px] text-slate-400">
                          {ev.observed_at}
                        </span>
                      </div>
                      <pre className="mt-2 rounded bg-slate-50 border border-slate-200 p-2 font-mono text-[11px] text-slate-700 overflow-x-auto">
                        {JSON.stringify(ev.payload, null, 2)}
                      </pre>
                    </div>
                  ))}
                </div>
              </div>
            </>
          ) : (
            <p className="text-xs text-slate-500">Select a test run to inspect its trace.</p>
          )}
        </div>
      </div>
    </div>
  );
}
