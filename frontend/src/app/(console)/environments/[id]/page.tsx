"use client";

import { useParams } from "next/navigation";
import { useState } from "react";
import { EnvironmentForm } from "@/components/EnvironmentForm";
import { Button, Code, Empty, Facts, Loading, PageHeader, Section, Table } from "@/components/ui";
import { Environment } from "@/lib/api";
import { loadAll, useLoad } from "@/lib/data";
import { useSession } from "@/lib/session";
import { when } from "@/lib/text";

export default function EnvironmentPage() {
  const { id } = useParams<{ id: string }>();
  const { canEdit } = useSession();
  const [adding, setAdding] = useState(false);
  // The API has no call for a single environment.
  const environments = useLoad("all environments", (request) =>
    loadAll<Environment>(request, "/environments"),
  );
  if (!environments.data) return <Loading of={[environments]} />;
  const environment = environments.data.find((e) => e.id === id);
  if (!environment) return <Empty title="This environment is not in this project" />;
  const latest = [...environment.versions].sort((a, b) => b.version_number - a.version_number)[0];

  return (
    <>
      <PageHeader
        title={environment.name}
        parent={{ href: "/environments", text: "Environments" }}
        about={environment.description}
      >
        {canEdit && !adding && <Button onClick={() => setAdding(true)}>New version</Button>}
      </PageHeader>
      {adding && (
        <Section
          title="New version"
          about="Save one after you change the code. Existing tests keep the version they were written for."
        >
          <EnvironmentForm
            environment={environment}
            entrypoint={latest?.entrypoint}
            onSaved={() => {
              setAdding(false);
              environments.reload();
            }}
          />
        </Section>
      )}
      {!latest ? (
        <Empty title="This environment has no version yet" />
      ) : (
        <>
          <Facts
            items={[
              ["Version", `v${latest.version_number}`],
              ["Code", <Code key="code">{latest.entrypoint}</Code>],
              ["Added", when(latest.created_at)],
            ]}
          />
          <Section title="Tools" about="What the agent can do here. Read from the code.">
            <Table head={["Tool", "What it does", "Arguments", "Effect"]}>
              {latest.tools.map((t) => (
                <tr key={t.name}>
                  <td>
                    <Code>{t.name}</Code>
                  </td>
                  <td>{t.description}</td>
                  <td>
                    <Code>{Object.keys(t.input_schema.properties ?? {}).join(", ") || "none"}</Code>
                  </td>
                  <td className="whitespace-nowrap">
                    {t.effect === "read" ? "Only reads" : "Changes things"}
                    {t.irreversible && <span className="block text-muted">Cannot be undone</span>}
                  </td>
                </tr>
              ))}
            </Table>
          </Section>
        </>
      )}
    </>
  );
}
