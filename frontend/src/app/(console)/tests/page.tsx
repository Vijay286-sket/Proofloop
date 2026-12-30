"use client";

import { ButtonLink, Empty, Loading, PageHeader, RowLink, Table } from "@/components/ui";
import { Environment, Page } from "@/lib/api";
import { useApi, useTests } from "@/lib/data";
import { useSession } from "@/lib/session";

export default function TestsPage() {
  const { canEdit } = useSession();
  const tests = useTests();
  const environments = useApi<Page<Environment>>("/environments?limit=100");
  const names = new Map(
    environments.data?.items.flatMap((e) => e.versions.map((v) => [v.id, e.name] as const)),
  );
  return (
    <>
      <PageHeader title="Tests" about="A situation for the agent, and rules for what must happen.">
        {canEdit && <ButtonLink href="/tests/suggest">Suggest tests</ButtonLink>}
        {canEdit && (
          <ButtonLink main href="/tests/new">
            New test
          </ButtonLink>
        )}
      </PageHeader>
      <Loading of={[tests, environments]} />
      {tests.data?.length === 0 && (
        <Empty title="No tests yet">
          Start with something your agent must never get wrong.
        </Empty>
      )}
      {tests.data && tests.data.length > 0 && (
        <Table head={["Test", "Environment", "Rules", "Version"]}>
          {tests.data.map((t) => {
            const latest = t.versions[0];
            const environment = latest?.environment_version_id;
            return (
              <tr key={t.id}>
                <td>
                  <RowLink href={`/tests/${t.id}`}>{t.name}</RowLink>
                  {t.description && <span className="block text-muted">{t.description}</span>}
                </td>
                <td>
                  {!latest
                    ? "–"
                    : environment
                      ? (names.get(environment) ?? "–")
                      : "None, cannot run"}
                </td>
                <td className="tabular-nums">{latest?.acceptance_criteria.length ?? "–"}</td>
                <td className="tabular-nums">{latest ? `v${latest.version_number}` : "Not finished"}</td>
              </tr>
            );
          })}
        </Table>
      )}
    </>
  );
}
