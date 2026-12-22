"use client";

import React, { useEffect, useState } from "react";
import { useAuth } from "@/components/AuthContext";
import { apiRequest, ScenarioItem, ScenarioVersionItem } from "@/lib/api";

export default function ScenariosPage() {
  const { token, user } = useAuth();
  const [scenarios, setScenarios] = useState<ScenarioItem[]>([]);
  const [selected, setSelected] = useState<ScenarioItem | null>(null);
  const [versions, setVersions] = useState<ScenarioVersionItem[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!token) return;
    apiRequest<{ items: ScenarioItem[] }>("/api/v1/scenarios?limit=100", { token })
      .then((res) => {
        setScenarios(res.items || []);
        if (res.items?.length) setSelected(res.items[0]);
      })
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load scenarios"));
  }, [token]);

  useEffect(() => {
    if (!token || !selected) return;
    apiRequest<{ items: ScenarioVersionItem[] }>(
      `/api/v1/scenarios/${selected.id}/versions?limit=50`,
      { token },
    )
      .then((res) => setVersions(res.items || []))
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load versions"));
  }, [token, selected]);

  if (!user) return <div className="text-xs font-mono text-slate-500">SIGN IN REQUIRED</div>;

  return (
    <div className="space-y-5">
      <div className="border-b border-slate-200 pb-3">
        <h1 className="text-lg font-semibold text-slate-900">Scenario Specifications</h1>
        <p className="text-xs text-slate-500">
          Immutable scenario contracts, expected tools, acceptance criteria, and policy bindings.
        </p>
      </div>

      {error && (
        <div className="rounded border border-red-300 bg-red-50 px-3 py-2 text-xs text-red-800">
          {error}
        </div>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
        <div className="lg:col-span-4 bg-white border border-slate-200 rounded-md overflow-hidden">
          <div className="px-3 py-2 border-b border-slate-200 bg-slate-50 text-[11px] font-semibold uppercase tracking-wider text-slate-600">
            Scenarios ({scenarios.length})
          </div>
          <div className="divide-y divide-slate-100">
            {scenarios.map((sc) => (
              <button
                key={sc.id}
                type="button"
                onClick={() => setSelected(sc)}
                className={`w-full text-left px-3 py-2.5 text-xs ${
                  selected?.id === sc.id
                    ? "bg-blue-50/70 border-l-2 border-blue-600"
                    : "hover:bg-slate-50"
                }`}
              >
                <div className="font-medium text-slate-900">{sc.name}</div>
                <div className="font-mono text-[11px] text-slate-500">
                  {sc.slug} • {sc.category}
                </div>
              </button>
            ))}
            {scenarios.length === 0 && (
              <p className="p-3 text-xs text-slate-500">No scenarios created yet.</p>
            )}
          </div>
        </div>

        <div className="lg:col-span-8 bg-white border border-slate-200 rounded-md p-4">
          {selected ? (
            <>
              <div className="border-b border-slate-200 pb-3">
                <h2 className="text-base font-semibold text-slate-900">{selected.name}</h2>
                <p className="font-mono text-[11px] text-slate-500">
                  {selected.slug} • {selected.description || selected.category}
                </p>
              </div>
              <div className="mt-4 space-y-4">
                {versions.map((v) => (
                  <div
                    key={v.id}
                    className="rounded border border-slate-200 bg-slate-50/60 p-3.5 space-y-3 text-xs"
                  >
                    <div className="flex items-center justify-between font-mono">
                      <span className="font-semibold text-slate-900">
                        Version v{v.version_number}
                      </span>
                      <span className="text-[11px] text-slate-500">{v.id}</span>
                    </div>
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                      <div>
                        <div className="text-[11px] font-semibold uppercase text-slate-600">
                          Input Payload
                        </div>
                        <pre className="mt-1 rounded bg-white p-2 border border-slate-200 font-mono text-[11px] overflow-x-auto">
                          {JSON.stringify(v.input_payload, null, 2)}
                        </pre>
                      </div>
                      <div>
                        <div className="text-[11px] font-semibold uppercase text-slate-600">
                          Expected Outcome & Tools
                        </div>
                        <pre className="mt-1 rounded bg-white p-2 border border-slate-200 font-mono text-[11px] overflow-x-auto">
                          {JSON.stringify(
                            { expected_outcome: v.expected_outcome, expected_tools: v.expected_tools },
                            null,
                            2,
                          )}
                        </pre>
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            </>
          ) : (
            <p className="text-xs text-slate-500">Select a scenario to inspect its versions.</p>
          )}
        </div>
      </div>
    </div>
  );
}
