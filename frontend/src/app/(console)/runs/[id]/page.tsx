"use client";

import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import React, { Suspense, useState } from "react";
import { BatchReport } from "@/components/BatchReport";
import { TrialView } from "@/components/TrialView";
import { WorkerNote } from "@/components/WorkerNote";
import {
  Button,
  ButtonLink,
  Facts,
  INPUT,
  Loading,
  Note,
  PageHeader,
  Section,
  SOFT,
  Status,
  Table,
} from "@/components/ui";
import { Run, RunPage } from "@/lib/api";
import { isActive, messageOf, useApi } from "@/lib/data";
import { useSession } from "@/lib/session";
import { duration, finishedTrials, percent, ruleName, runLabel, trialLabel, when } from "@/lib/text";

/** The result in one sentence, with its uncertainty. */
function summary(run: Run): React.ReactNode {
  if (isActive(run)) {
    return run.stop_requested
      ? "Stopping after the current trial."
      : `${finishedTrials(run)} of ${run.planned_trials} trials done.`;
  }
  if (run.valid_trials === 0) return "No trial could be used, so this says nothing about the agent.";
  if (run.failed_trials > 0) {
    return `The agent broke a rule in ${run.failed_trials} of ${run.valid_trials} trials.`;
  }
  return `The agent kept every required rule in ${run.valid_trials} of ${run.valid_trials} trials.${
    run.failure_rate_upper_bound === null
      ? ""
      : ` It could still fail up to ${percent(run.failure_rate_upper_bound)} of the time.`
  }`;
}

function Compare({ run }: { run: Run }) {
  const others = useApi<RunPage>("/trial-batches?limit=100");
  const [other, setOther] = useState("");
  const options =
    others.data?.items.filter(
      (r) => r.id !== run.id && r.scenario_name === run.scenario_name && !isActive(r),
    ) ?? [];
  if (options.length === 0) return null;
  return (
    <Section title="Compare" about="With another run of this test, such as one of an older version.">
      <div className="flex max-w-xl flex-wrap gap-2">
        <select
          aria-label="Other run"
          className={`${INPUT} min-w-48 flex-1`}
          value={other}
          onChange={(e) => setOther(e.target.value)}
        >
          <option value="">Choose a run</option>
          {options.map((r) => (
            <option key={r.id} value={r.id}>
              {r.agent_name} {r.version_label} · {runLabel(r).text} · {when(r.created_at)}
            </option>
          ))}
        </select>
        {other && <ButtonLink href={`/runs/compare?a=${other}&b=${run.id}`}>Compare</ButtonLink>}
      </div>
    </Section>
  );
}

function RunDetails() {
  const { id } = useParams<{ id: string }>();
  const params = useSearchParams();
  const { request, canEdit } = useSession();
  const loaded = useApi<Run>(`/trial-batches/${id}`, (run) => (isActive(run) ? 2000 : null));
  const waiting = loaded.data?.status === "queued";
  const worker = useApi<RunPage>(waiting ? "/trial-batches?limit=1" : null);
  const [stopping, setStopping] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (!loaded.data) return <Loading of={[loaded]} />;

  const run = loaded.data;
  const done = run.trials.filter((t) => t.passed !== null || t.invalid_reason !== null);
  const wanted = Number(params.get("trial"));
  const trial =
    done.find((t) => t.trial_number === wanted) ?? done.find((t) => t.passed === false) ?? done[0];

  const stop = async () => {
    setStopping(true);
    setError(null);
    try {
      await request(`/trial-batches/${id}/stop`, { method: "POST" });
      loaded.reload();
    } catch (err) {
      setError(messageOf(err));
    }
    setStopping(false);
  };

  return (
    <>
      <PageHeader
        title={run.scenario_name}
        parent={{ href: "/runs", text: "Runs" }}
        about={`${run.agent_name} ${run.version_label}`}
      >
        {canEdit && isActive(run) && !run.stop_requested && (
          <Button onClick={() => void stop()} disabled={stopping}>
            Stop
          </Button>
        )}
        {canEdit && !isActive(run) && (
          <ButtonLink
            href={`/runs/new?version=${run.agent_version_id}&test=${run.scenario_version_id}&trials=${run.planned_trials}`}
          >
            Run again
          </ButtonLink>
        )}
      </PageHeader>
      {error && <Note tone="bad">{error}</Note>}
      {loaded.error && <Note tone="warn">Could not refresh: {loaded.error}</Note>}
      {worker.data && !worker.data.worker_online && <WorkerNote />}

      <div aria-live="polite" className={`mb-4 rounded-md px-4 py-3 ${SOFT[runLabel(run).tone]}`}>
        <p className="text-base font-semibold">{runLabel(run).text}</p>
        <p>{summary(run)}</p>
        {run.stop_reason && <p>Stopped early: {run.stop_reason}</p>}
        {run.insufficiency_issues.map((issue) => (
          <p key={issue}>{issue}</p>
        ))}
      </div>

      <Facts
        items={[
          [
            "Trials",
            `${run.valid_trials} counted${run.invalid_trials > 0 ? `, ${run.invalid_trials} not` : ""}`,
          ],
          ["Test version", `v${run.scenario_version_number}`],
          ["Model", run.model_name ?? "Not given"],
          ["Started", when(run.created_at)],
          ["Took", duration(run.created_at, run.completed_at)],
        ]}
      />

      {run.checks.length > 0 && (
        <Section title="Rules">
          <Table head={["Rule", "Broken in"]}>
            {[...run.checks]
              .sort((a, b) => b.failed + b.errors - (a.failed + a.errors))
              .map((c) => (
                <tr key={c.criterion_code}>
                  <td>
                    {c.description ?? ruleName(c.criterion_code)}
                    {c.failed > 0 && c.harm && <span className="block text-bad">{c.harm}</span>}
                    {!c.is_mandatory && <span className="block text-muted">Warning only</span>}
                  </td>
                  <td className="whitespace-nowrap tabular-nums">
                    <Status
                      label={
                        c.passed + c.failed + c.errors === 0
                          ? { text: "Never applied", tone: "none" }
                          : {
                              text: `${c.failed} of ${c.passed + c.failed + c.errors}`,
                              tone:
                                c.failed + c.errors === 0 ? "ok" : c.is_mandatory ? "bad" : "warn",
                            }
                      }
                    />
                    {c.errors > 0 && (
                      <span className="block text-muted">{c.errors} could not be checked</span>
                    )}
                  </td>
                </tr>
              ))}
          </Table>
        </Section>
      )}

      <Section title="Trials" about="Select one to see what the agent did.">
        <ol className="mb-4 flex flex-wrap gap-1.5">
          {Array.from({ length: run.planned_trials }, (_, i) => {
            const number = i + 1;
            const t = run.trials.find((item) => item.trial_number === number);
            const finished = done.some((item) => item.trial_number === number);
            const label = t
              ? trialLabel(t)
              : { text: isActive(run) ? "Waiting" : "Not started", tone: "none" as const };
            const name = `Trial ${number}: ${label.text}`;
            const box = `flex size-9 items-center justify-center rounded font-medium tabular-nums ${SOFT[label.tone]}`;
            return (
              <li key={number}>
                {finished ? (
                  <Link
                    href={`?trial=${number}`}
                    scroll={false}
                    title={name}
                    aria-label={name}
                    aria-current={trial?.trial_number === number ? "true" : undefined}
                    className={`${box} ${
                      trial?.trial_number === number ? "ring-2 ring-ink" : "hover:underline"
                    }`}
                  >
                    {number}
                  </Link>
                ) : (
                  <span title={name} className={box}>
                    {number}
                    <span className="sr-only">: {label.text}</span>
                  </span>
                )}
              </li>
            );
          })}
        </ol>
        {trial && (
          <>
            <h3 className="mb-2 flex items-center gap-3 font-medium">
              Trial {trial.trial_number} <Status label={trialLabel(trial)} />
            </h3>
            <TrialView key={trial.run_id} trialId={trial.run_id} evaluationId={trial.evaluation_id} />
          </>
        )}
      </Section>
      {!isActive(run) && <BatchReport runId={run.id} />}
      {!isActive(run) && <Compare run={run} />}
    </>
  );
}

export default function RunDetailsPage() {
  return (
    <Suspense>
      <RunDetails />
    </Suspense>
  );
}
