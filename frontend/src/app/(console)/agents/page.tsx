"use client";

import { ButtonLink, Empty, Loading, PageHeader, RowLink, Table } from "@/components/ui";
import { useAgents } from "@/lib/data";
import { useSession } from "@/lib/session";
import { when } from "@/lib/text";

export default function AgentsPage() {
  const { canEdit } = useSession();
  const agents = useAgents();
  return (
    <>
      <PageHeader title="Agents" about="The AI agents you test. Each change to an agent is a new version.">
        {canEdit && (
          <ButtonLink main href="/agents/new">
            Connect agent
          </ButtonLink>
        )}
      </PageHeader>
      <Loading of={[agents]} />
      {agents.data?.length === 0 && <Empty title="No agents yet" />}
      {agents.data && agents.data.length > 0 && (
        <Table head={["Agent", "Newest version", "Model", "Versions", "Updated"]}>
          {agents.data.map((a) => {
            const latest = a.versions[0];
            return (
              <tr key={a.id}>
                <td>
                  <RowLink href={`/agents/${a.id}`}>{a.name}</RowLink>
                  {a.description && <span className="block text-muted">{a.description}</span>}
                </td>
                <td>{latest?.version_label ?? "None yet"}</td>
                <td>{latest?.model_name ?? "–"}</td>
                <td className="tabular-nums">{a.versions.length}</td>
                <td className="whitespace-nowrap">{when((latest ?? a).created_at)}</td>
              </tr>
            );
          })}
        </Table>
      )}
    </>
  );
}
