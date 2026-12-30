"use client";

import { useParams } from "next/navigation";
import React, { useState } from "react";
import { Connection, CONNECTIONS } from "@/components/Connection";
import { Matrix } from "@/components/Matrix";
import { ReleaseReports } from "@/components/ReleaseReports";
import { ButtonLink, Code, Empty, Facts, INPUT, Loading, PageHeader, Section } from "@/components/ui";
import { useAgents, useRecentRuns, useTests } from "@/lib/data";
import { useSession } from "@/lib/session";
import { when } from "@/lib/text";

export default function AgentPage() {
  const { id } = useParams<{ id: string }>();
  const { canEdit } = useSession();
  const agents = useAgents();
  const tests = useTests();
  const runs = useRecentRuns();
  const [chosen, setChosen] = useState<string | null>(null);
  if (!agents.data || !tests.data || !runs.data) return <Loading of={[agents, tests, runs]} />;

  const agent = agents.data.find((a) => a.id === id);
  if (!agent) return <Empty title="This agent is not in this project" />;
  const version = agent.versions.find((v) => v.id === chosen) ?? agent.versions[0];

  return (
    <>
      <PageHeader
        title={agent.name}
        parent={{ href: "/agents", text: "Agents" }}
        about={agent.description}
      >
        {canEdit && <ButtonLink href={`/agents/${id}/new-version`}>New version</ButtonLink>}
        {canEdit && version && version.adapter_type !== "trace" && (
          <ButtonLink main href={`/runs/new?version=${version.id}`}>
            Run tests
          </ButtonLink>
        )}
      </PageHeader>
      {!version ? (
        <Empty title="This agent has no version yet">
          Select New version to say which code runs it.
        </Empty>
      ) : (
        <>
          <Section
            title="Results by version"
            about="The latest result on the newest version of each test, among the last 100 runs."
          >
            <Matrix
              canRun={canEdit}
              tests={tests.data}
              runs={runs.data.items}
              rows={agent.versions.map((v) => ({
                versionId: v.id,
                agentVersionIds: agent.versions.map((other) => other.id),
                title: v.version_label,
              }))}
            />
          </Section>
          {agent.versions.length > 1 && (
            <label className="mb-4 flex max-w-xs items-center gap-3">
              <span className="font-medium">Version</span>
              <select
                className={INPUT}
                value={version.id}
                onChange={(e) => setChosen(e.target.value)}
              >
                {agent.versions.map((v) => (
                  <option key={v.id} value={v.id}>
                    {v.version_label}
                  </option>
                ))}
              </select>
            </label>
          )}
          <Facts
            items={[
              ...(["sdk", "trace"].includes(version.adapter_type)
                ? []
                : [["Code", <Code key="code">{version.entrypoint}</Code>] as [string, React.ReactNode]]),
              ["Connected by", CONNECTIONS[version.adapter_type] ?? version.adapter_type],
              ["Model", version.model_name ?? "Not given"],
              ["Git commit", version.source_revision ?? "Not given"],
              ["Added", when(version.created_at)],
            ]}
          />
          <Connection key={`c${version.id}`} agentId={id} version={version} />
          <ReleaseReports key={version.id} versionId={version.id} tests={tests.data} />
        </>
      )}
    </>
  );
}
