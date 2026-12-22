"use client";

import React, { useCallback, useEffect, useState } from "react";
import { useAuth } from "@/components/AuthContext";
import { StatusBadge } from "@/components/StatusBadge";
import { AgentItem, AgentVersionItem, apiRequest, TestRunItem } from "@/lib/api";

export default function AgentsPage() {
  const { token, user } = useAuth();
  const [agents, setAgents] = useState<AgentItem[]>([]);
  const [selectedAgent, setSelectedAgent] = useState<AgentItem | null>(null);
  const [versions, setVersions] = useState<AgentVersionItem[]>([]);
  const [runs, setRuns] = useState<TestRunItem[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const [slug, setSlug] = useState("");
  const [name, setName] = useState("");
  const [domain, setDomain] = useState("invoice_processing");

  const [versionLabel, setVersionLabel] = useState("v1.0.0");
  const [adapterType, setAdapterType] = useState("custom_python");
  const [entrypoint, setEntrypoint] = useState("demo_agents.invoice_agent:run_v1");
  const modelProvider = "deterministic";
  const [modelName, setModelName] = useState("policy-compliant-v1");

  const loadAgents = useCallback(async () => {
    if (!token) return;
    setLoading(true);
    try {
      const [res, runsRes] = await Promise.all([
        apiRequest<{ items: AgentItem[] }>("/api/v1/agents?limit=100", { token }),
        apiRequest<{ items: TestRunItem[] }>("/api/v1/runs?limit=100", { token }),
      ]);
      setAgents(res.items || []);
      setRuns(runsRes.items || []);
      if (res.items?.length && !selectedAgent) {
        setSelectedAgent(res.items[0]);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load agents");
    } finally {
      setLoading(false);
    }
  }, [token, selectedAgent]);

  useEffect(() => {
    loadAgents();
  }, [loadAgents]);

  useEffect(() => {
    if (!token || !selectedAgent) return;
    apiRequest<{ items: AgentVersionItem[] }>(
      `/api/v1/agents/${selectedAgent.id}/versions?limit=50`,
      { token },
    )
      .then((res) => setVersions(res.items || []))
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load versions"));
  }, [token, selectedAgent]);

  const handleCreateAgent = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!token) return;
    setError(null);
    try {
      const created = await apiRequest<AgentItem>("/api/v1/agents", {
        method: "POST",
        token,
        body: { slug, name, domain },
      });
      setSlug("");
      setName("");
      setAgents((prev) => [created, ...prev]);
      setSelectedAgent(created);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create agent");
    }
  };

  const handleCreateVersion = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!token || !selectedAgent) return;
    setError(null);
    try {
      const created = await apiRequest<AgentVersionItem>(
        `/api/v1/agents/${selectedAgent.id}/versions`,
        {
          method: "POST",
          token,
          body: {
            version_label: versionLabel,
            adapter_type: adapterType,
            entrypoint,
            model_provider: modelProvider || null,
            model_name: modelName || null,
          },
        },
      );
      setVersions((prev) => [created, ...prev]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to register version");
    }
  };

  if (!user) return <div className="text-xs font-mono text-slate-500">SIGN IN REQUIRED</div>;

  const canWrite = user.role === "admin" || user.role === "engineer";
  const versionIds = new Set(versions.map((v) => v.id));
  const agentRuns = runs.filter((r) => versionIds.has(r.agent_version_id));

  return (
    <div className="space-y-5">
      <div className="border-b border-slate-200 pb-3">
        <h1 className="text-lg font-semibold text-slate-900">Agent Registry</h1>
        <p className="text-xs text-slate-500">
          Registered agent identities, immutable versions, framework adapters, and execution history.
        </p>
      </div>

      {error && (
        <div className="rounded border border-red-300 bg-red-50 px-3 py-2 text-xs text-red-800">
          {error}
        </div>
      )}

      {canWrite && (
        <form
          onSubmit={handleCreateAgent}
          className="rounded-md border border-slate-200 bg-white p-3.5 grid grid-cols-1 sm:grid-cols-4 gap-3 items-end"
        >
          <div>
            <label className="block text-[11px] font-medium uppercase text-slate-600">Slug</label>
            <input
              required
              value={slug}
              onChange={(e) => setSlug(e.target.value)}
              placeholder="invoice-agent"
              className="mt-1 w-full rounded border border-slate-300 px-2.5 py-1.5 text-xs font-mono"
            />
          </div>
          <div>
            <label className="block text-[11px] font-medium uppercase text-slate-600">Name</label>
            <input
              required
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Invoice Agent"
              className="mt-1 w-full rounded border border-slate-300 px-2.5 py-1.5 text-xs"
            />
          </div>
          <div>
            <label className="block text-[11px] font-medium uppercase text-slate-600">Domain</label>
            <input
              required
              value={domain}
              onChange={(e) => setDomain(e.target.value)}
              className="mt-1 w-full rounded border border-slate-300 px-2.5 py-1.5 text-xs font-mono"
            />
          </div>
          <button
            type="submit"
            className="rounded bg-blue-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-blue-700"
          >
            Register Agent
          </button>
        </form>
      )}

      {loading ? (
        <div className="text-xs font-mono text-slate-500">LOADING AGENTS...</div>
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
          <div className="lg:col-span-4 bg-white border border-slate-200 rounded-md overflow-hidden">
            <div className="px-3 py-2 border-b border-slate-200 bg-slate-50 text-[11px] font-semibold uppercase tracking-wider text-slate-600">
              Agents ({agents.length})
            </div>
            <div className="divide-y divide-slate-100">
              {agents.length === 0 ? (
                <p className="p-3 text-xs text-slate-500">No agents registered yet.</p>
              ) : (
                agents.map((ag) => (
                  <button
                    key={ag.id}
                    type="button"
                    onClick={() => setSelectedAgent(ag)}
                    className={`w-full text-left px-3 py-2.5 text-xs transition-colors ${
                      selectedAgent?.id === ag.id
                        ? "bg-blue-50/70 border-l-2 border-blue-600"
                        : "hover:bg-slate-50"
                    }`}
                  >
                    <div className="font-medium text-slate-900">{ag.name}</div>
                    <div className="font-mono text-[11px] text-slate-500">
                      {ag.slug} • {ag.domain}
                    </div>
                  </button>
                ))
              )}
            </div>
          </div>

          <div className="lg:col-span-8 space-y-5">
            {selectedAgent ? (
              <>
                <div className="bg-white border border-slate-200 rounded-md p-4">
                  <div className="flex items-center justify-between border-b border-slate-200 pb-3">
                    <div>
                      <h2 className="text-base font-semibold text-slate-900">
                        {selectedAgent.name}
                      </h2>
                      <p className="font-mono text-[11px] text-slate-500">
                        ID: {selectedAgent.id} • Domain: {selectedAgent.domain}
                      </p>
                    </div>
                    <StatusBadge value={selectedAgent.is_active ? "current" : "stale"} />
                  </div>

                  <h3 className="mt-4 text-xs font-semibold uppercase tracking-wider text-slate-600">
                    Immutable Versions ({versions.length})
                  </h3>
                  {canWrite && (
                    <form
                      onSubmit={handleCreateVersion}
                      className="mt-2 rounded border border-slate-200 bg-slate-50/70 p-3 grid grid-cols-1 sm:grid-cols-6 gap-2 items-end"
                    >
                      <div>
                        <label className="block text-[10px] font-medium uppercase text-slate-600">
                          Version
                        </label>
                        <input
                          required
                          value={versionLabel}
                          onChange={(e) => setVersionLabel(e.target.value)}
                          placeholder="v1.0.0"
                          className="mt-1 w-full rounded border border-slate-300 bg-white px-2 py-1 text-xs font-mono"
                        />
                      </div>
                      <div>
                        <label className="block text-[10px] font-medium uppercase text-slate-600">
                          Adapter
                        </label>
                        <select
                          value={adapterType}
                          onChange={(e) => setAdapterType(e.target.value)}
                          className="mt-1 w-full rounded border border-slate-300 bg-white px-2 py-1 text-xs font-mono"
                        >
                          <option value="custom_python">custom_python</option>
                          <option value="langgraph">langgraph</option>
                        </select>
                      </div>
                      <div className="sm:col-span-2">
                        <label className="block text-[10px] font-medium uppercase text-slate-600">
                          Entrypoint
                        </label>
                        <input
                          required
                          value={entrypoint}
                          onChange={(e) => setEntrypoint(e.target.value)}
                          placeholder="demo_agents.invoice_agent:run_v1"
                          className="mt-1 w-full rounded border border-slate-300 bg-white px-2 py-1 text-xs font-mono"
                        />
                      </div>
                      <div>
                        <label className="block text-[10px] font-medium uppercase text-slate-600">
                          Model
                        </label>
                        <input
                          value={modelName}
                          onChange={(e) => setModelName(e.target.value)}
                          placeholder="policy-compliant-v1"
                          className="mt-1 w-full rounded border border-slate-300 bg-white px-2 py-1 text-xs font-mono"
                        />
                      </div>
                      <button
                        type="submit"
                        className="rounded bg-blue-600 px-3 py-1 text-xs font-medium text-white hover:bg-blue-700"
                      >
                        Add Version
                      </button>
                    </form>
                  )}
                  <div className="mt-2 overflow-x-auto border border-slate-200 rounded">
                    <table className="w-full text-left text-xs">
                      <thead className="bg-slate-50 border-b border-slate-200 text-[11px] uppercase text-slate-500">
                        <tr>
                          <th className="px-3 py-2 font-medium">Version</th>
                          <th className="px-3 py-2 font-medium">Adapter</th>
                          <th className="px-3 py-2 font-medium">Entrypoint</th>
                          <th className="px-3 py-2 font-medium">Model / Rev</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {versions.map((v) => (
                          <tr key={v.id}>
                            <td className="px-3 py-2 font-mono font-medium text-slate-900">
                              {v.version_label}
                            </td>
                            <td className="px-3 py-2 font-mono text-slate-700">{v.adapter_type}</td>
                            <td className="px-3 py-2 font-mono text-[11px] text-slate-600">
                              {v.entrypoint}
                            </td>
                            <td className="px-3 py-2 font-mono text-[11px] text-slate-500">
                              {v.model_name || "N/A"} • {v.source_revision || "NULL"}
                            </td>
                          </tr>
                        ))}
                        {versions.length === 0 && (
                          <tr>
                            <td colSpan={4} className="px-3 py-3 text-slate-500">
                              No versions registered.
                            </td>
                          </tr>
                        )}
                      </tbody>
                    </table>
                  </div>
                </div>

                <div className="bg-white border border-slate-200 rounded-md overflow-hidden">
                  <div className="px-4 py-2.5 border-b border-slate-200 bg-slate-50 text-xs font-semibold uppercase tracking-wider text-slate-600">
                    Execution History ({agentRuns.length})
                  </div>
                  {agentRuns.length === 0 ? (
                    <div className="p-4 text-xs text-slate-500">
                      No test runs executed for this agent yet.
                    </div>
                  ) : (
                    <table className="w-full text-left text-xs">
                      <thead className="border-b border-slate-200 bg-slate-50 text-[11px] uppercase text-slate-500">
                        <tr>
                          <th className="px-3 py-2 font-medium">Run ID</th>
                          <th className="px-3 py-2 font-medium">Version</th>
                          <th className="px-3 py-2 font-medium">Scenario</th>
                          <th className="px-3 py-2 font-medium">Status</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {agentRuns.slice(0, 10).map((r) => (
                          <tr key={r.id}>
                            <td className="px-3 py-2 font-mono">{r.id.slice(0, 8)}</td>
                            <td className="px-3 py-2 font-mono text-slate-600">
                              {r.agent_version_id.slice(0, 8)}
                            </td>
                            <td className="px-3 py-2 font-mono text-slate-600">
                              {r.scenario_version_id.slice(0, 8)}
                            </td>
                            <td className="px-3 py-2">
                              <StatusBadge value={r.status} />
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                </div>
              </>
            ) : (
              <div className="bg-white border border-slate-200 rounded-md p-6 text-xs text-slate-500">
                Select an agent to inspect metadata, versions, and execution history.
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
