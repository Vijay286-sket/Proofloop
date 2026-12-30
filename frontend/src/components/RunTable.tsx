"use client";

import { RowLink, Status, Table } from "@/components/ui";
import { Run } from "@/lib/api";
import { isActive } from "@/lib/data";
import { finishedTrials, runLabel, when } from "@/lib/text";

export function RunTable({ runs }: { runs: Run[] }) {
  return (
    <Table head={["Test", "Agent", "Result", "Trials", "Started"]}>
      {runs.map((r) => (
        <tr key={r.id}>
          <td>
            <RowLink href={`/runs/${r.id}`}>{r.scenario_name}</RowLink>{" "}
            <span className="text-muted">v{r.scenario_version_number}</span>
          </td>
          <td>
            {r.agent_name} <span className="text-muted">{r.version_label}</span>
          </td>
          <td>
            <Status label={runLabel(r)} />
          </td>
          <td className="whitespace-nowrap tabular-nums">
            {isActive(r)
              ? `${finishedTrials(r)} of ${r.planned_trials} done`
              : r.valid_trials === 0
                ? "None usable"
                : `${r.failed_trials} of ${r.valid_trials} failed`}
          </td>
          <td className="whitespace-nowrap">{when(r.created_at)}</td>
        </tr>
      ))}
    </Table>
  );
}
