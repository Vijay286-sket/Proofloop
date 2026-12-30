"use client";

import { ButtonLink, Empty, Loading, PageHeader, RowLink, Table } from "@/components/ui";
import { Environment, Page } from "@/lib/api";
import { useApi } from "@/lib/data";
import { useSession } from "@/lib/session";

export default function EnvironmentsPage() {
  const { canEdit } = useSession();
  const environments = useApi<Page<Environment>>("/environments?limit=100");
  return (
    <>
      <PageHeader
        title="Environments"
        about="Pretend worlds. The agent uses their tools as if they were real, and nothing real changes."
      >
        {canEdit && (
          <ButtonLink main href="/environments/new">
            Add environment
          </ButtonLink>
        )}
      </PageHeader>
      <Loading of={[environments]} />
      {environments.data?.items.length === 0 && (
        <Empty title="No environments yet">
          Every test needs one: a pretend world with the tools your agent uses.
        </Empty>
      )}
      {environments.data && environments.data.items.length > 0 && (
        <Table head={["Environment", "Tools", "Version"]}>
          {environments.data.items.map((e) => {
            const latest = [...e.versions].sort((a, b) => b.version_number - a.version_number)[0];
            return (
              <tr key={e.id}>
                <td>
                  <RowLink href={`/environments/${e.id}`}>{e.name}</RowLink>
                  {e.description && <span className="block text-muted">{e.description}</span>}
                </td>
                <td>{latest?.tools.map((t) => t.name).join(", ") ?? "–"}</td>
                <td className="tabular-nums">{latest ? `v${latest.version_number}` : "None yet"}</td>
              </tr>
            );
          })}
        </Table>
      )}
    </>
  );
}
