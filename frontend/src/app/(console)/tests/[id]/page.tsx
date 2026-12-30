"use client";

import { useParams } from "next/navigation";
import { useState } from "react";
import {
  ButtonLink,
  Code,
  Empty,
  Facts,
  JsonBlock,
  Loading,
  PageHeader,
  RowLink,
  Section,
  Status,
  Table,
} from "@/components/ui";
import { Environment, Page, Test, TestVersion } from "@/lib/api";
import { loadAll, useApi, useLoad, useRecentRuns } from "@/lib/data";
import { useSession } from "@/lib/session";
import { explainRule, runLabel, when } from "@/lib/text";

export default function TestPage() {
  const { id } = useParams<{ id: string }>();
  const { canEdit } = useSession();
  const test = useApi<Test>(`/scenarios/${id}`);
  const versions = useLoad(`versions of ${id}`, (request) =>
    loadAll<TestVersion>(request, `/scenarios/${id}/versions`),
  );
  const environments = useApi<Page<Environment>>("/environments?limit=100");
  const runs = useRecentRuns();
  const [chosen, setChosen] = useState<string | null>(null);
  if (!test.data || !versions.data) return <Loading of={[test, versions]} />;

  const version = versions.data.find((v) => v.id === chosen) ?? versions.data[0];
  const environment = environments.data?.items.find((e) =>
    e.versions.some((v) => v.id === version?.environment_version_id),
  );
  const limits = version?.expected_tools;
  const limitRows = [
    ...(limits?.required ?? []).map((tool) => `The agent must use ${tool}`),
    ...(limits?.forbidden ?? []).map((tool) => `The agent may never use ${tool}`),
    ...Object.entries(limits?.max_calls ?? {}).map(
      ([tool, count]) => `The agent may use ${tool} at most ${count === 1 ? "once" : `${count} times`}`,
    ),
  ];
  const mine = runs.data?.items.filter((r) => r.scenario_version_id === version?.id) ?? [];

  return (
    <>
      <PageHeader
        title={test.data.name}
        parent={{ href: "/tests", text: "Tests" }}
        about={test.data.description}
      >
        {canEdit && <ButtonLink href={`/tests/${id}/edit`}>New version</ButtonLink>}
        {canEdit && version && (
          <ButtonLink main href={`/runs/new?test=${version.id}`}>
            Run this test
          </ButtonLink>
        )}
      </PageHeader>
      {!version ? (
        <Empty title="This test is not finished">
          It has a name but no rules yet. Select New version to add them.
        </Empty>
      ) : (
        <>
          <Facts
            items={[
              [
                "Version",
                versions.data.length > 1 ? (
                  <select
                    key="version"
                    aria-label="Version"
                    className="min-h-9 bg-page"
                    value={version.id}
                    onChange={(e) => setChosen(e.target.value)}
                  >
                    {versions.data.map((v) => (
                      <option key={v.id} value={v.id}>
                        v{v.version_number} · {when(v.created_at)}
                      </option>
                    ))}
                  </select>
                ) : (
                  `v${version.version_number}`
                ),
              ],
              [
                "Environment",
                environment ? (
                  <RowLink key="environment" href={`/environments/${environment.id}`}>
                    {environment.name}
                  </RowLink>
                ) : version.environment_version_id ? (
                  "–"
                ) : (
                  "None. Make a new version to run this test."
                ),
              ],
              [
                "Time limit",
                version.timeout_seconds ? `${version.timeout_seconds} s` : "Server default",
              ],
            ]}
          />
          <Section title="Rules" about="Every trial is judged by these.">
            {version.acceptance_criteria.length + limitRows.length + version.policies.length ===
            0 ? (
              <p className="text-muted">No rules. Nothing is checked.</p>
            ) : (
              <Table head={["Rule", "How it is checked", "If broken"]}>
                {version.acceptance_criteria.map((rule) => (
                  <tr key={rule.criterion_code}>
                    <td className="font-medium">{rule.description}</td>
                    <td className="[overflow-wrap:anywhere]">{explainRule(rule)}</td>
                    <td>
                      {rule.mandatory === false ? "Warns" : "Fails"}
                      {rule.harm && <span className="block text-muted">{rule.harm}</span>}
                    </td>
                  </tr>
                ))}
                {limitRows.map((text) => (
                  <tr key={text}>
                    <td className="font-medium">{text}</td>
                    <td className="text-muted">Counted from the recorded tool calls</td>
                    <td>Fails</td>
                  </tr>
                ))}
                {version.policies.map((p) => (
                  <tr key={p.policy_version_id}>
                    <td className="font-medium">{p.title}</td>
                    <td>
                      {p.description} <Code>{p.policy_code}</Code>
                    </td>
                    <td>{p.severity === "mandatory" ? "Fails" : "Warns"}</td>
                  </tr>
                ))}
              </Table>
            )}
          </Section>
          <Section title="Task" about="What the agent receives.">
            <JsonBlock value={version.input_payload} />
          </Section>
          <Section title="Starting state" about="How the environment looks before the agent starts.">
            <JsonBlock value={version.mock_state_seed} />
          </Section>
          <Section title="Recent runs of this version">
            <Loading of={[runs]} />
            {runs.data && mine.length === 0 && <p className="text-muted">None yet.</p>}
            {mine.length > 0 && (
              <Table head={["Agent", "Result", "Failed trials", "Started"]}>
                {mine.map((r) => (
                  <tr key={r.id}>
                    <td>
                      <RowLink href={`/runs/${r.id}`}>
                        {r.agent_name} {r.version_label}
                      </RowLink>
                    </td>
                    <td>
                      <Status label={runLabel(r)} />
                    </td>
                    <td className="tabular-nums">
                      {r.failed_trials} of {r.valid_trials}
                    </td>
                    <td className="whitespace-nowrap">{when(r.created_at)}</td>
                  </tr>
                ))}
              </Table>
            )}
          </Section>
        </>
      )}
    </>
  );
}
