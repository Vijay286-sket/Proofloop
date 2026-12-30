"use client";

import { useSearchParams } from "next/navigation";
import { Suspense } from "react";
import { Empty, Loading, Note, PageHeader, RowLink, Status, Table } from "@/components/ui";
import { CheckTally, Run } from "@/lib/api";
import { useApi } from "@/lib/data";
import { Label, ruleName, runLabel, when } from "@/lib/text";

const judged = (c: CheckTally) => c.passed + c.failed + c.errors;
const brokenShare = (c: CheckTally) => (c.failed + c.errors) / judged(c);

function change(before?: CheckTally, after?: CheckTally): Label {
  if (!before || !after) return { text: "Only in one run", tone: "none" };
  if (judged(before) === 0 || judged(after) === 0) return { text: "Cannot tell", tone: "none" };
  const difference = brokenShare(after) - brokenShare(before);
  if (difference > 0) return { text: "Worse", tone: "bad" };
  if (difference < 0) return { text: "Better", tone: "ok" };
  return { text: "Same", tone: "none" };
}

function broken(c?: CheckTally): string {
  if (!c) return "–";
  return judged(c) === 0 ? "Never applied" : `Broken in ${c.failed + c.errors} of ${judged(c)}`;
}

function Heading({ run }: { run: Run }) {
  return (
    <span className="block whitespace-normal">
      <RowLink href={`/runs/${run.id}`}>
        {run.agent_name} {run.version_label}
      </RowLink>
      <span className="block font-normal">{when(run.created_at)}</span>
      <Status label={runLabel(run)} />
    </span>
  );
}

function Comparison() {
  const params = useSearchParams();
  const [a, b] = [params.get("a"), params.get("b")];
  const first = useApi<Run>(a && `/trial-batches/${a}`);
  const second = useApi<Run>(b && `/trial-batches/${b}`);
  if (!a || !b) return <Empty title="Open a run and choose another one to compare it with" />;
  if (!first.data || !second.data) return <Loading of={[first, second]} />;

  // Older on the left, so that "better" and "worse" describe the newer one.
  const [before, after] =
    first.data.created_at <= second.data.created_at
      ? [first.data, second.data]
      : [second.data, first.data];
  const codes = [...new Set([...after.checks, ...before.checks].map((c) => c.criterion_code))];
  const sameTest = before.scenario_version_id === after.scenario_version_id;

  return (
    <>
      <PageHeader
        title={`Compare runs of ${after.scenario_name}`}
        parent={{ href: `/runs/${b}`, text: "Back to the run" }}
      />
      {!sameTest && (
        <Note tone="warn">
          These runs used different tests or versions of a test, so a difference may come from the
          test and not from the agent.
        </Note>
      )}
      <Table
        head={[
          "Rule",
          <Heading key="before" run={before} />,
          <Heading key="after" run={after} />,
          "Change",
        ]}
      >
        {codes.map((code) => {
          const x = before.checks.find((c) => c.criterion_code === code);
          const y = after.checks.find((c) => c.criterion_code === code);
          return (
            <tr key={code}>
              <td>{y?.description ?? x?.description ?? ruleName(code)}</td>
              <td className="tabular-nums">{broken(x)}</td>
              <td className="tabular-nums">{broken(y)}</td>
              <td>
                <Status label={change(x, y)} />
              </td>
            </tr>
          );
        })}
      </Table>
      <p className="mt-3 text-muted">
        Agents vary between trials. With few trials, a small difference can be chance.
      </p>
    </>
  );
}

export default function ComparePage() {
  return (
    <Suspense>
      <Comparison />
    </Suspense>
  );
}
