"use client";

import { useState } from "react";
import { RunTable } from "@/components/RunTable";
import { WorkerNote } from "@/components/WorkerNote";
import {
  Button,
  ButtonLink,
  Empty,
  Loading,
  PageHeader,
  RowLink,
  Table,
  Tabs,
} from "@/components/ui";
import { RunPage, Trial } from "@/lib/api";
import { isActive, loadAll, useAgents, useApi, useLoad, useTests } from "@/lib/data";
import { useSession } from "@/lib/session";
import { when } from "@/lib/text";

const SIZE = 25;

function Runs() {
  const [start, setStart] = useState(0);
  const runs = useApi<RunPage>(`/trial-batches?limit=${SIZE}&offset=${start}`, (page) =>
    page.items.some(isActive) ? 3000 : null,
  );
  if (!runs.data) return <Loading of={[runs]} />;
  const { items, total, worker_online } = runs.data;
  if (total === 0) return <Empty title="No runs yet" />;
  return (
    <>
      {!worker_online && items.some(isActive) && <WorkerNote />}
      <RunTable runs={items} />
      {total > SIZE && (
        <div className="mt-3 flex items-center gap-3">
          <Button disabled={start === 0} onClick={() => setStart(start - SIZE)}>
            Newer
          </Button>
          <Button disabled={start + SIZE >= total} onClick={() => setStart(start + SIZE)}>
            Older
          </Button>
          <span className="text-muted tabular-nums">
            {start + 1}–{Math.min(start + SIZE, total)} of {total}
          </span>
        </div>
      )}
    </>
  );
}

/** Trials that were started one by one through the API, not as part of a run. */
function SingleTrials() {
  const trials = useLoad("single trials", async (request) =>
    (await loadAll<Trial>(request, "/runs")).filter((t) => t.batch_id === null),
  );
  const agents = useAgents();
  const tests = useTests();
  if (!trials.data || !agents.data || !tests.data) return <Loading of={[trials, agents, tests]} />;
  if (trials.data.length === 0) return <Empty title="No single trials" />;
  const agentNames = new Map(
    agents.data.flatMap((a) => a.versions.map((v) => [v.id, `${a.name} ${v.version_label}`])),
  );
  const testNames = new Map(tests.data.flatMap((t) => t.versions.map((v) => [v.id, t.name])));
  return (
    <Table head={["Test", "Agent", "Status", "Started"]}>
      {trials.data.map((t) => (
        <tr key={t.id}>
          <td>
            <RowLink href={`/trials/${t.id}`}>{testNames.get(t.scenario_version_id) ?? "–"}</RowLink>
          </td>
          <td>{agentNames.get(t.agent_version_id) ?? "–"}</td>
          <td>{t.status.replaceAll("_", " ")}</td>
          <td className="whitespace-nowrap">{when(t.created_at)}</td>
        </tr>
      ))}
    </Table>
  );
}

export default function RunsPage() {
  const { canEdit } = useSession();
  const [view, setView] = useState<"runs" | "single">("runs");
  return (
    <>
      <PageHeader title="Runs" about="In a run, one agent version does one test many times.">
        {canEdit && (
          <ButtonLink main href="/runs/new">
            New run
          </ButtonLink>
        )}
      </PageHeader>
      <Tabs
        label="Kind"
        value={view}
        onChange={setView}
        options={[
          ["runs", "Runs"],
          ["single", "Single trials"],
        ]}
      />
      {view === "runs" ? <Runs /> : <SingleTrials />}
    </>
  );
}
