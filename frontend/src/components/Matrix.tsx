"use client";

import Link from "next/link";
import React from "react";
import { SOFT, Table } from "@/components/ui";
import { Run } from "@/lib/api";
import { isActive, TestWithVersions } from "@/lib/data";
import { finishedTrials, runLabel } from "@/lib/text";

export interface MatrixRow {
  versionId: string;
  /** Every version of the same agent. */
  agentVersionIds: string[];
  title: React.ReactNode;
}

/**
 * Agent versions against tests. Each cell is the newest run of that pair. Only the newest version
 * of each test counts, because results on different tests are not comparable.
 *
 * "Not run" appears only if a version of the agent did the test before: then a result is missing.
 * Other pairs, such as an on-call agent and a code review test, stay empty.
 */
export function Matrix({
  rows,
  tests,
  runs,
  canRun,
}: {
  rows: MatrixRow[];
  tests: TestWithVersions[];
  runs: Run[];
  canRun: boolean;
}) {
  const newest = new Map<string, Run>();
  for (const run of runs) {
    const pair = `${run.agent_version_id} ${run.scenario_version_id}`;
    if (!newest.has(pair)) newest.set(pair, run); // The API lists the newest first.
  }
  const tried = new Set(runs.map((r) => `${r.agent_version_id} ${r.scenario_version_id}`));
  const belongs = (row: MatrixRow, test: TestWithVersions) =>
    row.agentVersionIds.some((a) => test.versions.some((t) => tried.has(`${a} ${t.id}`)));
  const shown = tests.filter((t) => rows.some((row) => belongs(row, t)));
  if (shown.length === 0) return <p className="text-muted">No results yet.</p>;
  return (
    <Table
      head={[
        "Agent version",
        ...shown.map((t) => (
          <Link
            key={t.id}
            href={`/tests/${t.id}`}
            className="inline-block max-w-44 min-w-32 whitespace-normal hover:text-ink hover:underline"
          >
            {t.name}
          </Link>
        )),
      ]}
    >
      {rows.map((row) => (
        <tr key={row.versionId}>
          <th scope="row" className="font-normal whitespace-nowrap">
            {row.title}
          </th>
          {shown.map((test) => {
            const testVersion = test.versions[0].id;
            const run = newest.get(`${row.versionId} ${testVersion}`);
            return (
              <td key={test.id}>
                {run ? (
                  <Cell run={run} />
                ) : !belongs(row, test) ? (
                  <span className="inline-flex min-h-9 items-center text-muted">–</span>
                ) : canRun ? (
                  <Link
                    href={`/runs/new?version=${row.versionId}&test=${testVersion}`}
                    className="inline-flex min-h-9 items-center text-muted underline-offset-4 hover:text-ink hover:underline"
                  >
                    Not run
                  </Link>
                ) : (
                  <span className="inline-flex min-h-9 items-center text-muted">Not run</span>
                )}
              </td>
            );
          })}
        </tr>
      ))}
    </Table>
  );
}

function Cell({ run }: { run: Run }) {
  const label = runLabel(run);
  const detail = isActive(run)
    ? `${finishedTrials(run)} of ${run.planned_trials} done`
    : run.valid_trials === 0
      ? "no usable trial"
      : run.failed_trials > 0
        ? `${run.failed_trials} of ${run.valid_trials} failed`
        : `${run.valid_trials} of ${run.valid_trials} passed`;
  return (
    <Link
      href={`/runs/${run.id}`}
      className={`block w-fit min-w-32 rounded px-2.5 py-1.5 hover:underline ${SOFT[label.tone]}`}
    >
      <span className="block font-medium">{label.text}</span>
      <span className="block">{detail}</span>
    </Link>
  );
}
