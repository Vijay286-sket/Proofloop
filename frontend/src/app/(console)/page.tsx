"use client";

import Link from "next/link";
import { Matrix } from "@/components/Matrix";
import { RunTable } from "@/components/RunTable";
import { ButtonLink, Loading, PageHeader, RowLink, Section } from "@/components/ui";
import { Environment, Page } from "@/lib/api";
import { useAgents, useApi, useRecentRuns, useTests } from "@/lib/data";
import { useSession } from "@/lib/session";

export default function OverviewPage() {
  const { canEdit } = useSession();
  const agents = useAgents();
  const tests = useTests();
  const environments = useApi<Page<Environment>>("/environments?limit=100");
  const runs = useRecentRuns();

  if (!agents.data || !tests.data || !environments.data || !runs.data) {
    return (
      <>
        <PageHeader title="Overview" />
        <Loading of={[agents, tests, environments, runs]} />
      </>
    );
  }

  const hasAgent = agents.data.some((a) => a.versions.length > 0);
  const hasEnvironment = environments.data.items.some((e) => e.versions.length > 0);
  const hasTest = tests.data.some((t) => t.versions.length > 0);
  if (!hasAgent || !hasEnvironment || !hasTest || runs.data.total === 0) {
    const steps: Array<[boolean, string, string, string]> = [
      [hasAgent, "/agents/new", "Connect your agent", "Point ProofLoop at the function that runs it."],
      [
        hasEnvironment,
        "/environments/new",
        "Add an environment",
        "A pretend world with the tools your agent uses. Nothing real changes.",
      ],
      [hasTest, "/tests/new", "Write a test", "A situation, and rules for what must happen."],
      [
        runs.data.total > 0,
        "/runs/new",
        "Run it",
        "The agent does the test many times. You see each thing it did.",
      ],
    ];
    const next = steps.findIndex(([done]) => !done);
    return (
      <>
        <PageHeader
          title="Set up your first test"
          about="ProofLoop runs your AI agent many times in a pretend environment, then checks what it really did, not what it says it did."
        />
        <ol className="max-w-2xl divide-y divide-line rounded-md border border-line">
          {steps.map(([done, href, title, about], i) => (
            <li key={href} className="flex flex-wrap items-center gap-3 p-4">
              <span className="w-6 text-muted tabular-nums">{i + 1}.</span>
              <div className="min-w-0 flex-1">
                <p className="font-medium">{title}</p>
                <p className="text-muted">{about}</p>
              </div>
              {done ? (
                <span className="text-ok">Done</span>
              ) : (
                canEdit &&
                i === next && (
                  <ButtonLink main href={href}>
                    {title}
                  </ButtonLink>
                )
              )}
            </li>
          ))}
        </ol>
        {!canEdit && (
          <p className="mt-4 text-muted">You can look, but only an engineer or admin can set this up.</p>
        )}
      </>
    );
  }

  return (
    <>
      <PageHeader title="Overview">
        {canEdit && (
          <ButtonLink main href="/runs/new">
            New run
          </ButtonLink>
        )}
      </PageHeader>
      <Section
        title="Newest version of each agent"
        about={`The latest result on the newest version of each test.${
          runs.data.total > runs.data.items.length ? " Only the last 100 runs are counted." : ""
        }`}
      >
        <Matrix
          canRun={canEdit}
          tests={tests.data}
          runs={runs.data.items}
          rows={agents.data
            .filter((a) => a.versions.length > 0)
            .map((a) => ({
              versionId: a.versions[0].id,
              agentVersionIds: a.versions.map((v) => v.id),
              title: (
                <>
                  <RowLink href={`/agents/${a.id}`}>{a.name}</RowLink>
                  <span className="block text-muted">{a.versions[0].version_label}</span>
                </>
              ),
            }))}
        />
      </Section>
      <Section
        title="Recent runs"
        action={
          <Link href="/runs" className="text-muted underline-offset-4 hover:text-ink hover:underline">
            All runs
          </Link>
        }
      >
        <RunTable runs={runs.data.items.slice(0, 8)} />
      </Section>
    </>
  );
}
