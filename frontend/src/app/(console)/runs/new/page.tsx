"use client";

import { useRouter, useSearchParams } from "next/navigation";
import React, { Suspense, useState } from "react";
import { WorkerNote } from "@/components/WorkerNote";
import { Button, Empty, Field, INPUT, Loading, Note, PageHeader } from "@/components/ui";
import { Run, RunPage } from "@/lib/api";
import { AgentWithVersions, messageOf, TestWithVersions, useAgents, useApi, useTests } from "@/lib/data";
import { useSession } from "@/lib/session";
import { percent, possibleFailureRate } from "@/lib/text";

function RunForm({ agents, tests }: { agents: AgentWithVersions[]; tests: TestWithVersions[] }) {
  const params = useSearchParams();
  const router = useRouter();
  const { request } = useSession();
  const worker = useApi<RunPage>("/trial-batches?limit=1");
  const versions = agents.flatMap((a) =>
    // A recorded agent cannot be run; its recordings are uploaded instead.
    a.versions.filter((v) => v.adapter_type !== "trace").map((v) => ({ ...v, agent: a.name })),
  );
  const wantedTest = params.get("test");
  const wanted = tests.find((t) => t.versions.some((v) => v.id === wantedTest));
  // An older version of a test can only be chosen from that test's own page.
  const versionOf = (t: TestWithVersions) =>
    t.versions.find((v) => v.id === wantedTest) ?? t.versions[0];

  const [versionId, setVersionId] = useState(params.get("version") ?? versions[0].id);
  const [chosen, setChosen] = useState<string[]>(
    wanted ? [wanted.id] : tests.length === 1 ? [tests[0].id] : [],
  );
  const [trials, setTrials] = useState(params.get("trials") ?? "10");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const version = versions.find((v) => v.id === versionId);
  const count = Number(trials);
  const validCount = Number.isInteger(count) && count >= 1 && count <= 100;

  const start = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setError(null);
    const started: string[] = [];
    try {
      for (const id of chosen) {
        const test = tests.find((t) => t.id === id)!;
        const run = await request<Run>("/trial-batches", {
          method: "POST",
          body: {
            agent_version_id: versionId,
            scenario_version_id: versionOf(test).id,
            planned_trials: count,
          },
        });
        started.push(run.id);
      }
      router.push(started.length === 1 ? `/runs/${started[0]}` : "/runs");
    } catch (err) {
      // Trying again must not start the same runs twice.
      setChosen(chosen.slice(started.length));
      setError(
        started.length > 0
          ? `${started.length} started. The rest did not: ${messageOf(err)}`
          : messageOf(err),
      );
      setSaving(false);
    }
  };

  return (
    <form onSubmit={start} className="max-w-2xl space-y-6">
      {worker.data && !worker.data.worker_online && <WorkerNote />}
      <Field label="Agent version">
        <select
          className={INPUT}
          value={version?.id}
          onChange={(e) => setVersionId(e.target.value)}
        >
          {versions.map((v) => (
            <option key={v.id} value={v.id}>
              {v.agent} · {v.version_label}
            </option>
          ))}
        </select>
      </Field>
      <fieldset>
        <legend className="mb-1 font-medium">Tests</legend>
        <div className="divide-y divide-line rounded-md border border-line">
          {tests.map((t) => (
            <label key={t.id} className="flex min-h-11 cursor-pointer items-start gap-3 px-3 py-2.5">
              <input
                type="checkbox"
                className="mt-1"
                checked={chosen.includes(t.id)}
                onChange={() =>
                  setChosen((ids) =>
                    ids.includes(t.id) ? ids.filter((id) => id !== t.id) : [...ids, t.id],
                  )
                }
              />
              <span>
                {t.name} <span className="text-muted">v{versionOf(t).version_number}</span>
                {t.description && <span className="block text-muted">{t.description}</span>}
              </span>
            </label>
          ))}
        </div>
      </fieldset>
      <Field
        label="Trials per test"
        hint={
          validCount
            ? `AI agents vary, so once is not enough. If all ${count} pass, the agent could still fail up to ${percent(possibleFailureRate(count))} of the time.`
            : "Between 1 and 100."
        }
      >
        <input
          className={`${INPUT} max-w-32`}
          type="number"
          required
          min={1}
          max={100}
          value={trials}
          onChange={(e) => setTrials(e.target.value)}
        />
      </Field>
      {version?.model_name && (
        <Note tone="warn">
          This agent uses {version.model_name}. Each trial calls it, and that may cost money.
        </Note>
      )}
      {error && <Note tone="bad">{error}</Note>}
      <Button main type="submit" disabled={saving || chosen.length === 0 || !version}>
        {saving
          ? "Starting…"
          : chosen.length === 0
            ? "Choose a test"
            : `Start ${validCount ? count * chosen.length : ""} trials`}
      </Button>
    </form>
  );
}

function NewRun() {
  const { canEdit } = useSession();
  const agents = useAgents();
  const tests = useTests();
  if (!canEdit) return <Empty title="Only an engineer or admin can start runs" />;
  if (!agents.data || !tests.data) return <Loading of={[agents, tests]} />;
  const usable = tests.data.filter((t) => t.versions.length > 0);
  if (!agents.data.some((a) => a.versions.some((v) => v.adapter_type !== "trace")) || usable.length === 0) {
    return <Empty title="You need an agent and a test first" />;
  }
  return <RunForm agents={agents.data} tests={usable} />;
}

export default function NewRunPage() {
  return (
    <>
      <PageHeader title="New run" parent={{ href: "/runs", text: "Runs" }} />
      <Suspense>
        <NewRun />
      </Suspense>
    </>
  );
}
