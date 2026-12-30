"use client";

import React, { useState } from "react";
import { Decision } from "@/components/Decision";
import { Button, Loading, Note, Section, Status, Table } from "@/components/ui";
import { Page, ReleaseReport } from "@/lib/api";
import { messageOf, TestWithVersions, useApi } from "@/lib/data";
import { useSession } from "@/lib/session";
import { Label, when } from "@/lib/text";

const ADVICE: Record<string, Label> = {
  ready: { text: "Ready", tone: "ok" },
  ready_with_conditions: { text: "Ready with conditions", tone: "warn" },
  not_recommended: { text: "Not recommended", tone: "bad" },
  insufficient_evidence: { text: "Not enough evidence", tone: "warn" },
};

/** One saved recommendation over many tests, for the person who decides about the release. */
export function ReleaseReports({
  versionId,
  tests,
}: {
  versionId: string;
  tests: TestWithVersions[];
}) {
  const { request, canEdit } = useSession();
  const history = useApi<Page<ReleaseReport>>(
    `/release-assessments/agent-versions/${versionId}/history`,
  );
  const usable = tests.filter((t) => t.versions.length > 0);
  const [open, setOpen] = useState(false);
  const [left, setLeft] = useState<string[]>([]);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const create = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setError(null);
    try {
      await request("/release-assessments", {
        method: "POST",
        body: {
          agent_version_id: versionId,
          required_scenario_version_ids: usable
            .filter((t) => !left.includes(t.id))
            .map((t) => t.versions[0].id),
        },
      });
      setOpen(false);
      history.reload();
    } catch (err) {
      setError(messageOf(err));
    }
    setSaving(false);
  };

  return (
    <Section
      title="Release reports"
      about="A saved recommendation based on every trial of this version. The decision stays yours."
      action={canEdit && !open && <Button onClick={() => setOpen(true)}>New report</Button>}
    >
      {open && (
        <form onSubmit={create} className="mb-4 rounded-md border border-line p-4">
          <fieldset>
            <legend className="font-medium">Which tests must it have passed?</legend>
            {usable.map((t) => (
              <label key={t.id} className="flex min-h-9 items-center gap-2">
                <input
                  type="checkbox"
                  checked={!left.includes(t.id)}
                  onChange={() =>
                    setLeft((ids) =>
                      ids.includes(t.id) ? ids.filter((id) => id !== t.id) : [...ids, t.id],
                    )
                  }
                />
                {t.name} <span className="text-muted">v{t.versions[0].version_number}</span>
              </label>
            ))}
          </fieldset>
          {error && <Note tone="bad">{error}</Note>}
          <div className="mt-3 flex gap-2">
            <Button main type="submit" disabled={saving}>
              {saving ? "Creating…" : "Create report"}
            </Button>
            <Button onClick={() => setOpen(false)}>Cancel</Button>
          </div>
        </form>
      )}
      <Loading of={[history]} />
      {history.data?.items.length === 0 && <p className="text-muted">None yet.</p>}
      {history.data && history.data.items.length > 0 && (
        <Table head={["Report", "Recommendation", "Why", "Decision", "Created"]}>
          {history.data.items.map((r) => {
            const reasons = [
              ...(r.summary.blocking_issues ?? []),
              ...(r.summary.insufficiency_issues ?? []),
              ...r.conditions.map((c) => (typeof c === "string" ? c : JSON.stringify(c))),
            ];
            return (
              <tr key={r.id}>
                <td className="tabular-nums">#{r.version_number}</td>
                <td>
                  <Status label={ADVICE[r.status] ?? { text: r.status, tone: "none" }} />
                </td>
                <td>
                  {r.rationale}
                  {reasons.length > 0 && (
                    <details className="mt-1">
                      <summary className="text-muted">
                        {reasons.length} {reasons.length === 1 ? "reason" : "reasons"}
                      </summary>
                      <ul className="mt-1 list-disc space-y-1 pl-5 break-words">
                        {reasons.map((reason, i) => (
                          <li key={i}>{reason}</li>
                        ))}
                      </ul>
                    </details>
                  )}
                </td>
                <td>
                  <Decision assessmentId={r.id} />
                </td>
                <td className="whitespace-nowrap">{when(r.created_at)}</td>
              </tr>
            );
          })}
        </Table>
      )}
    </Section>
  );
}
